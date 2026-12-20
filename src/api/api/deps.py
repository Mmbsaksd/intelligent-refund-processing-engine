"""
FastAPI dependencies for database, authentication, and authorization.
"""
import hashlib
import json
from typing import Generator, Optional, List
from fastapi import Depends, HTTPException, status, Header, Request
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from db.connection import get_db_connection
from config import settings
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
    x_stepup_verified: Optional[str] = Header(None),
) -> AuthContext:
    """
    Get current user from JWT token with RBAC verification.
    
    Args:
        token: JWT token from Authorization header
        x_stepup_verified: Step-up verification header for contact center
        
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
                "SELECT user_id, is_active FROM users WHERE user_id = ?",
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
        finally:
            conn.close()
        
        # Create auth context
        auth_context = AuthContext(
            user_id=user_id,
            username=username,
            role=UserRole(role),
            linked_customer_id=linked_customer_id,
        )
        
        # Store step-up verification in auth context (for contact center rule)
        auth_context._stepup_verified = x_stepup_verified == "true"
        
        return auth_context
        
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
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
        
        # Check contact center step-up rule for CUSTOMER role
        if current_user.role == UserRole.CUSTOMER:
            # This check will be performed at endpoint level using request headers
            pass
            
        return current_user
    
    return role_checker

def require_not_ai_agent(
    current_user: AuthContext = Depends(get_current_user)
) -> AuthContext:
    """
    Dependency to block AI_AGENT_SERVICE from human-only endpoints.
    """
    if current_user.role == UserRole.AI_AGENT_SERVICE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="AI_AGENT_SERVICE cannot access human-only endpoints",
        )
    return current_user

def check_idempotency(
    request: Request,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """
    Check idempotency key to prevent duplicate POST requests.
    
    Args:
        request: FastAPI request
        idempotency_key: Idempotency key from header
        
    Returns:
        Tuple of (is_cached, cached_response) or (False, None)
    """
    if not idempotency_key:
        return False, None
    
    # Calculate request hash
    body = await request.body()
    request_hash = hashlib.sha256(body).hexdigest()
    
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT response_status, response_body 
            FROM idempotency_keys 
            WHERE idempotency_key = ? AND endpoint = ? AND request_hash = ?
            """,
            (idempotency_key, request.url.path, request_hash)
        )
        cached = cursor.fetchone()
        
        if cached:
            return True, (cached["response_status"], cached["response_body"])
        return False, None
    finally:
        conn.close()

def save_idempotency_key(
    idempotency_key: str,
    endpoint: str,
    request_hash: str,
    response_status: int,
    response_body: str,
):
    """
    Save idempotency key response.
    
    Args:
        idempotency_key: Idempotency key
        endpoint: Request endpoint path
        request_hash: SHA256 hash of request body
        response_status: HTTP response status
        response_body: JSON response body
    """
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT OR REPLACE INTO idempotency_keys 
            (idempotency_key, endpoint, request_hash, response_status, response_body)
            VALUES (?, ?, ?, ?, ?)
            """,
            (idempotency_key, endpoint, request_hash, response_status, response_body)
        )
        conn.commit()
    finally:
        conn.close()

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