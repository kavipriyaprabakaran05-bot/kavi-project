import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Load .env from the project root if present (no error if absent).
_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(_ROOT_ENV)


@dataclass(frozen=True)
class Settings:
    mongodb_uri: str
    mongodb_db: str
    jwt_secret: str
    jwt_expire_minutes: int
    admin_email: str
    admin_password: str
    admin_name: str
    brevo_api_key: str
    brevo_sender_email: str
    brevo_sender_name: str
    resend_api_key: str
    resend_sender_email: str
    sportmonks_api_token: str
    llm_provider: str
    llm_api_key: str
    llm_model: str
    gemini_api_key: str
    cors_origins: list[str]
    static_dir: str


def load_settings() -> Settings:
    raw_origins = os.getenv("CORS_ORIGINS", "")
    origins = [o.strip() for o in raw_origins.split(",") if o.strip()]
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    llm_key = os.getenv("LLM_API_KEY", "").strip()
    raw_provider = os.getenv("LLM_PROVIDER", "").strip().lower()
    # Auto-select Gemini when only GEMINI_API_KEY is present.
    if not raw_provider:
        raw_provider = "gemini" if (gemini_key and not llm_key) else "groq"
    return Settings(
        mongodb_uri=os.getenv("MONGODB_URI", "").strip(),
        mongodb_db=os.getenv("MONGODB_DB", "krikbuzz").strip() or "krikbuzz",
        jwt_secret=os.getenv("JWT_SECRET", "").strip(),
        jwt_expire_minutes=int(os.getenv("JWT_EXPIRE_MINUTES", "1440")),
        admin_email=os.getenv("ADMIN_EMAIL", "").strip().lower(),
        admin_password=os.getenv("ADMIN_PASSWORD", ""),
        admin_name=os.getenv("ADMIN_NAME", "Admin").strip() or "Admin",
        brevo_api_key=os.getenv("BREVO_API_KEY", "").strip(),
        brevo_sender_email=os.getenv("BREVO_SENDER_EMAIL", "").strip(),
        brevo_sender_name=os.getenv("BREVO_SENDER_NAME", "Krikbuzz Live").strip() or "Krikbuzz Live",
        resend_api_key=os.getenv("RESEND_API_KEY", "").strip(),
        resend_sender_email=os.getenv("RESEND_SENDER_EMAIL", "Krikbuzz Live <onboarding@resend.dev>").strip()
        or "Krikbuzz Live <onboarding@resend.dev>",
        sportmonks_api_token=os.getenv("SPORTMONKS_API_TOKEN", "").strip(),
        llm_provider=raw_provider,
        llm_api_key=llm_key,
        llm_model=os.getenv("LLM_MODEL", "").strip(),
        gemini_api_key=gemini_key,
        cors_origins=origins,
        static_dir=os.getenv("STATIC_DIR", "").strip(),
    )
