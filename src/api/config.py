"""
Configuration settings for the refund processing backend.
"""
from pathlib import Path
from typing import ClassVar, Literal, TypedDict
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

    # JWT Configuration (loaded automatically from env / .env)
    JWT_SECRET: str = "dev-only-secret-change-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480  # 8 hours for hackathon Swagger testing

    # Database Configuration (portable default relative to this module)
    DB_PATH: str = str(BASE_DIR / "hackathon.db")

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


settings = Settings()