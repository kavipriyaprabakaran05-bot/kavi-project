from datetime import datetime, timezone

from pymongo import AsyncMongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.config import Settings
from app.security import hash_value


def create_mongo_client(settings: Settings) -> AsyncMongoClient:
    if not settings.mongodb_uri:
        raise RuntimeError("MONGODB_URI is not configured")
    return AsyncMongoClient(settings.mongodb_uri, tz_aware=True)


async def ensure_indexes(db) -> None:
    """Create all MongoDB indexes required for Phases 1 and 2."""
    await db.users.create_index("email", unique=True)
    await db.otps.create_index("email", unique=True)
    # MongoDB removes OTP documents once expires_at passes (code also checks expiry).
    await db.otps.create_index("expires_at", expireAfterSeconds=0)
    # Unique delivery sequence per match; never resets across simulator cycles.
    await db.balls.create_index([("matchId", 1), ("seq", 1)], unique=True)
    await db.balls.create_index([("matchId", 1), ("cycle", 1), ("seq", 1)])
    # One prediction per user per match/cycle/innings/over.
    await db.predictions.create_index(
        [
            ("userId", 1),
            ("matchId", 1),
            ("cycle", 1),
            ("innings", 1),
            ("over", 1),
        ],
        unique=True,
    )
    await db.predictions.create_index([("matchId", 1), ("cycle", 1), ("scored", 1)])
    # Public chat lookup by match ordered by newest.
    await db.chat_messages.create_index([("matchId", 1), ("timestamp", -1)])


async def next_seq(db, match_id: str) -> int:
    """Atomically increment and return the next delivery sequence number for a match."""
    doc = await db.counters.find_one_and_update(
        {"_id": f"ball_seq:{match_id}"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(doc["seq"])


async def sync_seq_counter(db, match_id: str) -> int:
    """Ensure the sequence counter is at least the max existing seq in balls."""
    latest = await db.balls.find_one({"matchId": match_id}, sort=[("seq", -1)])
    max_existing = int(latest["seq"]) if latest and "seq" in latest else 0
    if max_existing <= 0:
        return 0
    doc = await db.counters.find_one_and_update(
        {"_id": f"ball_seq:{match_id}"},
        {"$max": {"seq": max_existing}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(doc["seq"])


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
