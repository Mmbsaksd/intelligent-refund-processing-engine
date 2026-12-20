"""
Authentication endpoints for JWT token generation.
"""
from typing import Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from services.auth_service import AuthService
from schemas.auth import Token, LoginRequest
from endpoints.deps import get_current_user
from schemas.auth import AuthContext

router = APIRouter()

@router.post("/auth/token", response_model=Token)
async def login_for_access_token(
    form_data: OAuth2PasswordRequestForm = Depends()
) -> Token:
    """
    OAuth2 compatible token login for Swagger UI.
    
    Uses the 6 seeded demo accounts for testing.
    
    Args:
        form_data: OAuth2 password form with username and password
        
    Returns:
        JWT access token
        
    Raises:
        HTTPException: If credentials are invalid
    """
    # Authenticate user
    user = AuthService.authenticate_user(form_data.username, form_data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    # Create access token
    token = AuthService.create_access_token(user)
    return token

@router.post("/auth/login", response_model=Token)
async def login_with_json(
    login_request: LoginRequest
) -> Token:
    """
    JSON-based login endpoint.
    
    Alternative to OAuth2 form for API clients.
    
    Args:
        login_request: Login request with username and password
        
    Returns:
        JWT access token
        
    Raises:
        HTTPException: If credentials are invalid
    """
    # Authenticate user
    user = AuthService.authenticate_user(
        login_request.username, 
        login_request.password
    )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    # Create access token
    token = AuthService.create_access_token(user)
    return token

@router.get("/auth/me")
async def get_current_user_info(
    current_user: AuthContext = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get current user information.
    
    Args:
        current_user: Authenticated user from dependency
        
    Returns:
        User information
    """
    return {
        "user_id": current_user.user_id,
        "username": current_user.username,
        "role": current_user.role.value,
        "linked_customer_id": current_user.linked_customer_id,
        "permissions": {
            "can_approve": current_user.can_approve(),
            "can_execute": current_user.can_execute(),
            "is_ai_agent": current_user.is_ai_agent(),
            "is_customer": current_user.is_customer(),
        }
    }