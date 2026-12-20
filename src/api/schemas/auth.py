"""
Authentication schemas for JWT tokens, RBAC roles, and user context.
"""
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field

class UserRole(str, Enum):
    """RBAC roles for the refund processing system."""
    CUSTOMER = "CUSTOMER"
    OPS_MAKER = "OPS_MAKER"
    OPS_CHECKER = "OPS_CHECKER"
    OPS_MANAGER = "OPS_MANAGER"
    COMPLIANCE_OFFICER = "COMPLIANCE_OFFICER"
    AI_AGENT_SERVICE = "AI_AGENT_SERVICE"

class Token(BaseModel):
    """JWT token response schema."""
    access_token: str = Field(..., description="JWT access token")
    token_type: str = Field(default="bearer", description="Token type")
    role: UserRole = Field(..., description="User's RBAC role")
    user_id: str = Field(..., description="User ID")

class TokenData(BaseModel):
    """Data encoded in JWT token."""
    username: str
    role: UserRole
    user_id: str
    linked_customer_id: Optional[str] = None

class AuthContext(BaseModel):
    """Authentication context for request processing."""
    user_id: str
    username: str
    role: UserRole
    linked_customer_id: Optional[str] = None
    
    def is_ai_agent(self) -> bool:
        """Check if the user is an AI agent service."""
        return self.role == UserRole.AI_AGENT_SERVICE
    
    def is_customer(self) -> bool:
        """Check if the user is a customer."""
        return self.role == UserRole.CUSTOMER
    
    def can_approve(self) -> bool:
        """Check if the user can approve refunds."""
        return self.role in {UserRole.OPS_CHECKER, UserRole.OPS_MANAGER, UserRole.COMPLIANCE_OFFICER}
    
    def can_execute(self) -> bool:
        """Check if the user can execute refunds."""
        return self.role in {UserRole.OPS_MAKER, UserRole.OPS_CHECKER, UserRole.OPS_MANAGER}
    
    def requires_step_up(self, channel: str) -> bool:
        """Check if contact center requests require step-up verification."""
        return channel == "CONTACT_CENTER" and self.role == UserRole.CUSTOMER

class LoginRequest(BaseModel):
    """Login request schema for Swagger UI."""
    username: str = Field(..., description="Username for authentication")
    password: str = Field(..., description="Password for authentication")