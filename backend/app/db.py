from datetime import datetime, timezone

from pymongo import AsyncMongoClient
from pymongo.errors import DuplicateKeyError

from app.config import Settings
from app.security import hash_value


def create_mongo_client(settings: Settings) -> AsyncMongoClient:
    if not settings.mongodb_uri:
        raise RuntimeError("MONGODB_URI is not configured")
    return AsyncMongoClient(settings.mongodb_uri, tz_aware=True)


async def ensure_indexes(db) -> None:
    """Create all MongoDB indexes required for Phase 1."""
    await db.users.create_index("email", unique=True)
    await db.otps.create_index("email", unique=True)
    # MongoDB removes OTP documents once expires_at passes (code also checks expiry).
    await db.otps.create_index("expires_at", expireAfterSeconds=0)


async def seed_admin(db, settings: Settings) -> None:
    """Create the seeded admin account from env vars if it does not already exist."""
    if not settings.admin_email or not settings.admin_password:
        return

    existing = await db.users.find_one({"email": settings.admin_email})
    if existing is not None:
        return

    now = datetime.now(timezone.utc)
    doc = {
        "email": settings.admin_email,
        "name": settings.admin_name,
        "password_hash": hash_value(settings.admin_password),
        "role": "admin",
        "email_verified": True,
        "created_at": now,
    }
    try:
        await db.users.insert_one(doc)
    except DuplicateKeyError:
        # Another startup call created it first; safe to ignore.
        pass
