"""
FastAPI dependencies for database, authentication, and authorization.
"""
from typing import Generator, Optional, List
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from db.connection import get_db_connection
from backend_config import settings
from schemas.auth import AuthContext, TokenData, UserRole

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)

def get_db() -> Generator:
    """Get database connection."""
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()

async def get_current_user(
    token: Optional[str] = Depends(oauth2_scheme),
) -> AuthContext:
    """
    Get current user from JWT token with RBAC verification.
    
    Args:
        token: JWT token from Authorization header
    Returns:
        AuthContext with user information
        
    Raises:
        HTTPException: If token is invalid or user is not active
    """
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    try:
        payload = jwt.decode(
            token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM]
        )
        username: str = payload.get("sub")
        role: str = payload.get("role")
        user_id: str = payload.get("user_id")
        linked_customer_id: Optional[str] = payload.get("linked_customer_id")
        
        if username is None or role is None or user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token payload",
                headers={"WWW-Authenticate": "Bearer"},
            )
        
        # Verify user is still active in database
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT user_id, username, role, linked_customer_id, is_active FROM users WHERE user_id = ?",
                (user_id,)
            )
            user_row = cursor.fetchone()
            
            if not user_row:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="User not found",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            
            if user_row["is_active"] != 1:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="User is inactive",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            if (
                user_row["username"] != username
                or user_row["role"] != role
                or user_row["linked_customer_id"] != linked_customer_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Token identity no longer matches the active account",
                    headers={"WWW-Authenticate": "Bearer"},
                )
        finally:
            conn.close()
        
        # Create auth context
        auth_context = AuthContext(
            user_id=user_id,
            username=username,
            role=UserRole(role),
            linked_customer_id=linked_customer_id,
        )
        
        return auth_context
        
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

def require_roles(required_roles: List[UserRole]):
    """
    Dependency to require specific roles.
    
    Args:
        required_roles: List of allowed roles
        
    Returns:
        Dependency that checks role authorization
    """
    async def role_checker(
        current_user: AuthContext = Depends(get_current_user)
    ) -> AuthContext:
        if current_user.role not in required_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role {current_user.role} not authorized for this operation",
            )
        
        return current_user
    
    return role_checker


def is_demo_mode_enabled() -> bool:
    """Return True only when Demo Mode is explicitly/implicitly active outside production."""
    env = settings.APP_ENV.strip().lower()
    if env in {"production", "prod"}:
        return False
    if settings.DEMO_MODE is not None:
        return bool(settings.DEMO_MODE)
    return bool(settings.SEED_DEMO_DATA)


def require_demo_or_roles(required_roles: List[UserRole]):
    """Allow any authenticated user in Demo Mode (non-production); enforce RBAC otherwise."""
    async def role_checker(
        current_user: AuthContext = Depends(get_current_user),
    ) -> AuthContext:
        if is_demo_mode_enabled():
            return current_user
        if current_user.role not in required_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role {current_user.role} not authorized for this operation",
            )
        return current_user

    return role_checker

def get_payment_for_customer(
    payment_id: str,
    current_user: AuthContext = Depends(get_current_user)
):
    """
    Get payment and verify customer entitlement (Anti-IDOR).
    
    Args:
        payment_id: Payment ID to retrieve
        current_user: Authenticated user
        
    Returns:
        Payment row from database
        
    Raises:
        HTTPException: If payment not found or customer not authorized
    """
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        
        # Get payment
        cursor.execute(
            "SELECT * FROM payments WHERE payment_id = ?",
            (payment_id,)
        )
        payment = cursor.fetchone()
        
        if not payment:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Payment not found",
            )
        
        # Anti-IDOR check for CUSTOMER role
        if current_user.role == UserRole.CUSTOMER:
            if current_user.linked_customer_id != payment["customer_id"]:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Not authorized to access this payment",
                )
        
        return dict(payment)
    finally:
        conn.close()