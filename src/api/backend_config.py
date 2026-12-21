"""
Configuration settings for the refund processing backend.
"""
from pathlib import Path
from typing import ClassVar, Literal, TypedDict
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class WindowRule(TypedDict):
    value: int
    unit: Literal["hours", "calendar_days", "business_days"]


BASE_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    """Application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Runtime environment ('development', 'test', 'production')
    APP_ENV: str = "development"
    SEED_DEMO_DATA: bool = True
    ALLOW_DEV_AUTO_AUTH: bool = True
    DEMO_MODE: bool | None = None

    # JWT Configuration (loaded automatically from env / .env)
    JWT_SECRET: str = "dev-only-secret-change-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=480, ge=1, le=10080)

    def validate_runtime_security(self) -> None:
        """Fail closed if weak/default secrets, wildcard CORS, or demo seeding are enabled in production."""
        env = self.APP_ENV.strip().lower()
        if env in {"production", "prod"}:
            if (
                not self.JWT_SECRET
                or self.JWT_SECRET == "dev-only-secret-change-in-production"
                or len(self.JWT_SECRET) < 32
            ):
                raise RuntimeError(
                    "JWT_SECRET must be a strong secret (>= 32 chars) in production."
                )
            if self.SEED_DEMO_DATA:
                raise RuntimeError(
                    "SEED_DEMO_DATA must be disabled in production."
                )
            if self.DEMO_MODE is True:
                raise RuntimeError(
                    "DEMO_MODE must be disabled in production."
                )
            origins = [o.strip() for o in self.BACKEND_CORS_ORIGINS.split(",") if o.strip()]
            if "*" in origins:
                raise RuntimeError(
                    "BACKEND_CORS_ORIGINS must not contain '*' in production."
                )

    # Database Configuration (portable default relative to this module)
    DB_PATH: str = str(BASE_DIR / "hackathon.db")
    SQLITE_BUSY_TIMEOUT_MS: int = Field(default=5000, ge=100, le=60000)
    EVIDENCE_DIR: str = str(BASE_DIR / "evidence")

    # Upload limits (MB)
    MAX_POLICY_UPLOAD_MB: int = Field(default=25, ge=1, le=200)
    MAX_EVIDENCE_UPLOAD_MB: int = Field(default=10, ge=1, le=100)

    # Customer fraud-risk escalation threshold (0.0 - 1.0)
    FRAUD_RISK_THRESHOLD: float = Field(default=0.7, ge=0.0, le=1.0)

    # Comma-separated CORS origins allowed in local/deployed browser clients
    BACKEND_CORS_ORIGINS: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:3000,http://127.0.0.1:3000"
    )

    # Application / Static Policy v0.4 Constants (ClassVar -> excluded from env parsing)
    POLICY_VERSION: str = "v0.4"
    BANK_TIMEZONE: str = "America/New_York"

    # Normalize inputs with .strip().upper() before checking membership
    ALLOWED_DESTINATIONS: ClassVar[frozenset[str]] = frozenset({
        "UNITED STATES", "CANADA", "UNITED KINGDOM", "GERMANY", "INDIA", "SINGAPORE",
        "US", "CA", "GB", "UK", "DE", "IN", "SG",
    })

    # Financial ceilings in USD equivalent (dollars)
    FINANCIAL_CEILINGS: ClassVar[dict[str, dict[str, int]]] = {
        "P01": {"MOB": 20000, "WEB": 20000, "BR": 50000, "API": 50000},
        "P02": {"WEB": 100000, "BR": 100000, "API": 100000},
        "P03": {"WEB": 50000, "BR": 50000, "API": 50000},
        "P04": {"MOB": 10000, "WEB": 10000},
        "P05": {"WEB": 25000, "BR": 25000},
        "P06": {"WEB": 25000, "BR": 25000},
        "P07": {"WEB": 100000, "API": 100000, "BR": 100000},
    }

    # Processing windows with explicit units (Policy v0.4 Section 5.4 & 6)
    PROCESSING_WINDOWS: ClassVar[dict[str, dict[str, WindowRule]]] = {
        "P01": {
            "MOB": {"value": 2, "unit": "hours"},
            "WEB": {"value": 2, "unit": "hours"},
            "BR":  {"value": 1, "unit": "calendar_days"},
            "API": {"value": 1, "unit": "calendar_days"},
        },
        "P02": {
            "WEB": {"value": 3, "unit": "business_days"},
            "BR":  {"value": 3, "unit": "business_days"},
            "API": {"value": 3, "unit": "business_days"},
        },
        "P03": {
            "WEB": {"value": 5, "unit": "calendar_days"},
            "BR":  {"value": 5, "unit": "calendar_days"},
            "API": {"value": 5, "unit": "calendar_days"},
        },
        "P04": {
            "MOB": {"value": 15, "unit": "calendar_days"},
            "WEB": {"value": 15, "unit": "calendar_days"},
        },
        "P05": {
            "WEB": {"value": 10, "unit": "calendar_days"},
            "BR":  {"value": 10, "unit": "calendar_days"},
        },
        "P06": {
            "WEB": {"value": 10, "unit": "calendar_days"},
            "BR":  {"value": 10, "unit": "calendar_days"},
        },
        "P07": {
            "WEB": {"value": 5, "unit": "business_days"},
            "API": {"value": 5, "unit": "business_days"},
            "BR":  {"value": 5, "unit": "business_days"},
        },
    }

    # Approval tier thresholds in USD equivalent
    STANDARD_TIER_MAX: ClassVar[int] = 50000       # <= $50,000
    MAKER_CHECKER_TIER_MAX: ClassVar[int] = 200000 # > $50,000 to $200,000

    # Reason codes exempt from ordinary customer processing windows (Policy v0.4)
    DEADLINE_OVERRIDE_REASONS: ClassVar[frozenset[str]] = frozenset({
        "BANK_ERROR",
        "DUPLICATE_DEBIT",
        "UNAUTHORIZED",
        "PROCESSING_ERROR",
        "STATUTORY_REMEDY",
    })

    # Reason codes eligible for GOODS/SERVICES refunds (no discretionary auto-approve)
    GOODS_SERVICES_ELIGIBLE_REASONS: ClassVar[frozenset[str]] = frozenset({
        "BANK_ERROR",
        "DUPLICATE_DEBIT",
        "UNAUTHORIZED",
        "BENEFICIARY_RETURN",
        "MERCHANT_CANCEL",
        "PROCESSING_ERROR",
        "STATUTORY_REMEDY",
    })

    # Reason codes requiring supporting evidence before an APPROVE decision
    EVIDENCE_REQUIRED_REASONS: ClassVar[frozenset[str]] = frozenset({
        "BANK_ERROR",
        "DUPLICATE_DEBIT",
        "UNAUTHORIZED",
        "BENEFICIARY_RETURN",
        "MERCHANT_CANCEL",
        "PROCESSING_ERROR",
        "STATUTORY_REMEDY",
    })

    # US Federal Holidays for business day calculations (2025-2027)
    US_FEDERAL_HOLIDAYS: ClassVar[frozenset[str]] = frozenset({
        # 2025
        "2025-01-01", "2025-01-20", "2025-02-17", "2025-05-26", "2025-06-19",
        "2025-07-04", "2025-09-01", "2025-10-13", "2025-11-11", "2025-11-27",
        "2025-12-25",
        # 2026
        "2026-01-01", "2026-01-19", "2026-02-16", "2026-05-25", "2026-06-19",
        "2026-07-03", "2026-09-07", "2026-10-12", "2026-11-11", "2026-11-26",
        "2026-12-25",
        # 2027
        "2027-01-01", "2027-01-18", "2027-02-15", "2027-05-31", "2027-06-18",
        "2027-07-05", "2027-09-06", "2027-10-11", "2027-11-11", "2027-11-25",
        "2027-12-24", "2027-12-31"
    })

settings = Settings()
