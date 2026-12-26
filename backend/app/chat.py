"""Phase 6: Realtime public fan chat with rate limiting, moderation, and HTML escaping."""

import html
import json
import re
import time
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from app.llm import generate_text
from app.security import get_current_user

router = APIRouter(prefix="/api/matches", tags=["chat"])

RATE_LIMIT_MAX = 5
RATE_LIMIT_WINDOW_SECONDS = 10.0

_user_timestamps: dict[str, deque[float]] = {}

# Local blocklist covering English, Hindi (Devanagari + romanised), and Tamil (script + romanised).
_BLOCKLIST_WORDS = {
    # English
    "fuck", "fucking", "shit", "bitch", "asshole", "bastard", "idiot", "moron",
    "motherfucker", "dick", "cunt", "slut", "whore", "nigger", "retard",
    # Hindi (romanised & Devanagari)
    "madarchod", "bhenchod", "behenchod", "chutiya", "chutya", "bhosdike", "bhosdi",
    "harami", "kamina", "gandu", "randi", "lund", "lauda", "bsdk", "mc", "bc",
    "मादरचोद", "बहनचोद", "चूतिया", "भोसड़ीके", "हरामी", "गांडू", "रंडी",
    # Tamil (romanised & Tamil script)
    "punda", "pundai", "otha", "ootha", "thevdiya", "thevidiya", "sunni", "soothu",
    "koothi", "mayiru", "myru", "puluthi", "lavada", "oombu",
    "புண்டை", "ஓத்தா", "தேவடியா", "சுன்னி", "சூத்து", "கூத்தி", "மயிரு",
}

_LEET_MAP = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "@": "a", "$": "s", "!": "i"})


class ChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=300)


def reset_rate_limits() -> None:
    _user_timestamps.clear()


def _check_rate_limit(user_id: str, now: float | None = None) -> None:
    """Allow at most 5 messages per 10 seconds per user; raise 429 otherwise."""
    ts = now if now is not None else time.monotonic()
    bucket = _user_timestamps.setdefault(user_id, deque())
    cutoff = ts - RATE_LIMIT_WINDOW_SECONDS
    while bucket and bucket[0] <= cutoff:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_MAX:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded: max 5 messages per 10 seconds.",
        )
    bucket.append(ts)


def hits_local_blocklist(text: str) -> bool:
    """Check English, Hindi, Tamil, and romanised abuse terms (handles basic leetspeak)."""
    normalized = text.lower().translate(_LEET_MAP)
    # Tokenize keeping non-ASCII scripts (Devanagari/Tamil) intact.
    tokens = re.findall(r"[^\s.,!?;:\"'()\[\]{}<>/\\|@#$%^&*_+=-]+", normalized)
    if any(tok in _BLOCKLIST_WORDS for tok in tokens):
        return True
    # Catch obvious spaced-out or masked exact substrings for long words.
    compact = re.sub(r"[^a-z]", "", normalized)
    for word in _BLOCKLIST_WORDS:
        if len(word) >= 6 and word.isascii() and word in compact:
            return True
    return False


async def is_abusive_message(text: str, settings, llm_fn=generate_text) -> bool:
    """Local blocklist first, then short-timeout LLM check."""
    if hits_local_blocklist(text):
        return True

    prompt = (
        "Is this cricket fan chat message abusive, hateful, harassing, or profane "
        "in English, Hindi, Tamil, or romanised text? Reply JSON ONLY: {\"abusive\": true} or {\"abusive\": false}.\n"
        f"Message: {text}"
    )
    raw = await llm_fn(
        prompt,
        settings,
        system="You are a strict chat moderator. Reply JSON only.",
        timeout=3.0,
        max_tokens=100,
    )
    if not raw:
        return False
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return False
    try:
        data = json.loads(match.group(0))
        return bool(data.get("abusive", False))
    except (ValueError, TypeError):
        return False


def _serialize_chat(doc: dict) -> dict:
    ts = doc.get("timestamp")
    ts_iso = ts.isoformat() if isinstance(ts, datetime) else str(ts or "")
    return {
        "type": "chat",
        "id": str(doc["_id"]),
        "matchId": doc["matchId"],
        "userId": doc["userId"],
        "name": doc["name"],
        "text": doc["text"],
        "timestamp": ts_iso,
    }


@router.get("/{match_id}/chat")
async def get_chat_history(
    match_id: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
):
    """Return recent public chat messages for this match (oldest first)."""
    db = request.app.state.db
    cursor = db.chat_messages.find({"matchId": match_id}).sort(
        [("timestamp", -1), ("_id", -1)]
    )
    docs = []
    async for doc in cursor:
        docs.append(_serialize_chat(doc))
        if len(docs) >= limit:
            break
    docs.reverse()
    return {"messages": docs}


@router.post("/{match_id}/chat", status_code=status.HTTP_201_CREATED)
async def post_chat_message(
    match_id: str,
    body: ChatRequest,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Post a moderated, escaped public chat message and broadcast over WebSocket."""
    raw_text = body.text.strip()
    if not raw_text:
        raise HTTPException(status_code=400, detail="Message cannot be empty")

    # Enforce 5 messages / 10 seconds per user.
    _check_rate_limit(str(user["_id"]))

    llm_fn = getattr(request.app.state, "llm_fn", generate_text)
    if await is_abusive_message(raw_text, request.app.state.settings, llm_fn=llm_fn):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Message rejected by moderation filter.",
        )

    # Escape all user-supplied text before storing or broadcasting.
    safe_text = html.escape(raw_text, quote=True)
    safe_name = html.escape((user.get("name") or user["email"]).strip(), quote=True)

    doc = {
        "matchId": match_id,
        "userId": str(user["_id"]),
        "name": safe_name,
        "text": safe_text,
        "timestamp": datetime.now(timezone.utc),
    }
    res = await request.app.state.db.chat_messages.insert_one(doc)
    doc["_id"] = res.inserted_id
    payload = _serialize_chat(doc)

    hub = getattr(request.app.state, "ws_hub", None)
    if hub is not None:
        hub.broadcast(match_id, payload)

    return {"message": payload}
