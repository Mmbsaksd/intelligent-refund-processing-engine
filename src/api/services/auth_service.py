"""
Authentication and authorization service for JWT tokens, RBAC, and user management.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any
from jose import jwt
from pydantic import ValidationError
from db.connection import get_db_connection
from backend_config import settings
from schemas.auth import AuthContext, Token, TokenData, UserRole

class AuthService:
    """Service for authentication and authorization."""
    
    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        """
        Verify password against hash.
        
        For demo purposes, using simple SHA256. In production, use bcrypt or Argon2.
        
        Args:
            plain_password: Plain text password
            hashed_password: Hashed password
            
        Returns:
            True if password matches hash
        """
        if hashed_password.startswith("pbkdf2_sha256$"):
            _, salt, expected = hashed_password.split("$", 2)
            actual = hashlib.pbkdf2_hmac(
                "sha256", plain_password.encode(), salt.encode(), 260_000
            ).hex()
            return hmac.compare_digest(actual, expected)
        legacy_hash = hashlib.sha256(plain_password.encode()).hexdigest()
        return hmac.compare_digest(legacy_hash, hashed_password)
    
    @staticmethod
    def get_password_hash(password: str) -> str:
        """
        Hash password.
        
        Args:
            password: Plain text password
            
        Returns:
            Hashed password
        """
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt.encode(), 260_000
        ).hex()
        return f"pbkdf2_sha256${salt}${digest}"
    
    @staticmethod
    def authenticate_user(username: str, password: str) -> Optional[Dict[str, Any]]:
        """
        Authenticate user with username and password.
        
        Args:
            username: Username
            password: Password
            
        Returns:
            User dictionary if authenticated, None otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM users WHERE username = ? AND is_active = 1",
                (username,)
            )
            user = cursor.fetchone()
            
            if not user:
                return None
            
            # Verify password
            if not AuthService.verify_password(password, user["password_hash"]):
                return None
            
            return dict(user)
        finally:
            conn.close()
    
    @staticmethod
    def create_access_token(user_data: Dict[str, Any]) -> Token:
        """
        Create JWT access token.
        
        Args:
            user_data: User data from database
            
        Returns:
            JWT token
        """
        # Token payload
        payload = {
            "sub": user_data["username"],
            "user_id": user_data["user_id"],
            "role": user_data["role"],
            "linked_customer_id": user_data.get("linked_customer_id"),
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
        }
        
        # Create token
        access_token = jwt.encode(
            payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM
        )
        
        return Token(
            access_token=access_token,
            token_type="bearer",
            role=UserRole(user_data["role"]),
            user_id=user_data["user_id"]
        )
    
    @staticmethod
    def verify_token(token: str) -> Optional[TokenData]:
        """
        Verify JWT token and extract data.
        
        Args:
            token: JWT token
            
        Returns:
            Token data if valid, None otherwise
        """
        if not isinstance(token, str) or not token:
            return None
        try:
            payload = jwt.decode(
                token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM]
            )
            return TokenData(
                username=payload.get("sub"),
                user_id=payload.get("user_id"),
                role=UserRole(payload.get("role")),
                linked_customer_id=payload.get("linked_customer_id"),
            )
        except (jwt.JWTError, ValueError, KeyError, TypeError, ValidationError):
            return None
    
    @staticmethod
    def get_user_by_id(user_id: str) -> Optional[Dict[str, Any]]:
        """
        Get user by ID.
        
        Args:
            user_id: User ID
            
        Returns:
            User dictionary if found, None otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM users WHERE user_id = ? AND is_active = 1",
                (user_id,)
            )
            user = cursor.fetchone()
            return dict(user) if user else None
        finally:
            conn.close()
    
    @staticmethod
    def validate_customer_entitlement(
        customer_id: str,
        auth_context: AuthContext
    ) -> bool:
        """
        Validate customer entitlement (Anti-IDOR).
        
        Args:
            customer_id: Customer ID to check
            auth_context: Authentication context
            
        Returns:
            True if customer is authorized, False otherwise
        """
        if auth_context.role == UserRole.CUSTOMER:
            return auth_context.linked_customer_id == customer_id
        return True  # Non-customer roles have broader access
    
    @staticmethod
    def validate_step_up_verification(
        channel: str,
        auth_context: AuthContext,
        stepup_verified: Optional[bool] = None
    ) -> bool:
        """
        Validate step-up verification for contact center.
        
        Policy 11.4: No refund on voice assertion alone.
        
        Args:
            channel: Request channel
            auth_context: Authentication context
            stepup_verified: Whether step-up verification was provided
            
        Returns:
            True if step-up verification passes, False otherwise
        """
        if channel == "CONTACT_CENTER" and auth_context.role == UserRole.CUSTOMER:
            return stepup_verified is True
        return True
    
    @staticmethod
    def check_segregation_of_duties(
        maker_id: str,
        approver_id: str,
        tier: str
    ) -> bool:
        """
        Check segregation of duties (SoD).
        
        Args:
            maker_id: User ID of case maker
            approver_id: User ID of approver
            tier: Approval tier
            
        Returns:
            True if SoD is satisfied, False otherwise
        """
        # Maker cannot approve their own cases
        if maker_id == approver_id:
            return False
        
        # For OPS_MANAGER tier, checker and manager must be different
        # This check is performed at a higher level in approval service
        return True
    
    @staticmethod
    def mask_pii_for_ai_agent(data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Mask PII for AI agent access with comprehensive protection.
        
        Args:
            data: Data containing PII
            
        Returns:
            Data with masked PII
        """
        import re

        masked_data = data.copy()
        
        # Mask beneficiary information
        if "beneficiary_id" in masked_data:
            beneficiary_id = masked_data["beneficiary_id"]
            if beneficiary_id and len(beneficiary_id) > 4:
                masked_data["beneficiary_id"] = f"XXXX-{beneficiary_id[-4:]}"
            else:
                masked_data["beneficiary_id"] = "XXXX"
        
        # Mask beneficiary name (preserve first letter only)
        if "beneficiary_name" in masked_data:
            beneficiary_name = masked_data["beneficiary_name"]
            if beneficiary_name:
                parts = beneficiary_name.split()
                if len(parts) > 0:
                    masked_data["beneficiary_name"] = f"{parts[0][0]}******" if len(parts[0]) > 1 else "X******"

        # Mask customer name
        if "customer_name" in masked_data:
            customer_name = masked_data["customer_name"]
            if customer_name:
                parts = customer_name.split()
                if len(parts) > 0:
                    masked_data["customer_name"] = f"{parts[0][0]}******" if len(parts[0]) > 1 else "X******"

        # Mask full_name in customer profiles
        if "full_name" in masked_data:
            full_name = masked_data["full_name"]
            if full_name:
                parts = full_name.split()
                if len(parts) > 0:
                    masked_data["full_name"] = f"{parts[0][0]}******" if len(parts[0]) > 1 else "X******"

        # Mask other sensitive fields
        sensitive_fields = [
            "account_number", "iban", "swift_code", "routing_number",
            "payment_id", "customer_id", "case_id", "approval_id"
        ]

        for field in sensitive_fields:
            if field in masked_data and masked_data[field]:
                value = str(masked_data[field])
                # Extract digits and mask all but last 4
                digits = re.findall(r'\d+', value)
                if digits:
                    last_digits = digits[-1]
                    if len(last_digits) > 4:
                        masked_data[field] = f"****{last_digits[-4:]}"
                    else:
                        masked_data[field] = "****"
                else:
                    # No digits, just mask the whole thing
                    masked_data[field] = "****"
        
        return masked_data
    
    @staticmethod
    def generate_idempotency_key() -> str:
        """
        Generate a random idempotency key.
        
        Returns:
            Random idempotency key
        """
        return secrets.token_urlsafe(32)
