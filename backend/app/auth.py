import math
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.email_service import EmailConfigError, EmailDeliveryError
from app.security import (
    _to_object_id,
    bearer_scheme,
    create_access_token,
    decode_access_token,
    get_current_user,
    hash_value,
    serialize_user,
    verify_value,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

OTP_TTL_SECONDS = 300        # 5 minutes
OTP_RESEND_SECONDS = 60      # 60 second cooldown
OTP_MAX_ATTEMPTS = 5         # max 5 guesses per code
# Allows test domains like .local/.test while requiring a valid email shape.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class SignupRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=6, max_length=72)
    name: str = Field(min_length=1, max_length=80)


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=1, max_length=72)


class OtpResendRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=EMAIL_PATTERN)


class OtpVerifyRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=EMAIL_PATTERN)
    otp: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _generate_otp() -> str:
    """Cryptographically secure 6-digit numeric OTP."""
    return f"{secrets.randbelow(1_000_000):06d}"


def _auth_response(user_doc: dict, settings) -> dict:
    user = serialize_user(user_doc)
    token = create_access_token(user["id"], user["email"], user["role"], settings)
    return {"token": token, "user": user}


def _check_resend_cooldown(existing_otp: dict | None, now: datetime) -> None:
    if not existing_otp or not existing_otp.get("last_sent_at"):
        return
    elapsed = (now - _as_utc(existing_otp["last_sent_at"])).total_seconds()
    if elapsed < OTP_RESEND_SECONDS:
        wait = math.ceil(OTP_RESEND_SECONDS - elapsed)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {wait}s before requesting a new code",
        )


async def _dispatch_otp_email(request: Request, email: str, name: str, otp: str) -> None:
    sender = request.app.state.send_otp_email
    try:
        await sender(email, name, otp, request.app.state.settings)
    except EmailConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        )
    except EmailDeliveryError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        )


def _validate_password_bytes(password: str) -> None:
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be 72 bytes or fewer",
        )


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup(body: SignupRequest, request: Request):
    """Contract signup endpoint: always creates a fan and returns {token, user}."""
    _validate_password_bytes(body.password)
    db = request.app.state.db
    email = _normalize_email(body.email)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Name is required")

    doc = {
        "email": email,
        "name": name,
        "password_hash": hash_value(body.password),
        "role": "fan",
        "email_verified": False,
        "created_at": datetime.now(timezone.utc),
    }
    try:
        result = await db.users.insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )
    doc["_id"] = result.inserted_id
    return _auth_response(doc, request.app.state.settings)


@router.post("/login")
async def login(body: LoginRequest, request: Request):
    """Contract login endpoint: verifies credentials and returns {token, user}."""
    db = request.app.state.db
    email = _normalize_email(body.email)
    user = await db.users.find_one({"email": email})
    stored_hash = user.get("password_hash") if user else None
    if user is None or not stored_hash or not verify_value(body.password, stored_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    return _auth_response(user, request.app.state.settings)


@router.get("/me")
async def me(user: dict = Depends(get_current_user)):
    """Return the authenticated user's profile from the database."""
    return {"user": serialize_user(user)}


@router.post("/otp/request")
async def request_otp(body: SignupRequest, request: Request):
    """Web signup step 1: save pending signup and email a 6-digit OTP."""
    _validate_password_bytes(body.password)
    db = request.app.state.db
    email = _normalize_email(body.email)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Name is required")

    existing_user = await db.users.find_one({"email": email})
    if existing_user is not None:
        if existing_user.get("email_verified", False):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Account already exists. Please sign in to verify your email.",
        )

    now = datetime.now(timezone.utc)
    existing_otp = await db.otps.find_one({"email": email})
    _check_resend_cooldown(existing_otp, now)

    otp = _generate_otp()
    otp_doc = {
        "email": email,
        "purpose": "signup",
        "name": name,
        "password_hash": hash_value(body.password),
        "otp_hash": hash_value(otp),
        "attempts": 0,
        "used": False,
        "last_sent_at": now,
        "expires_at": now + timedelta(seconds=OTP_TTL_SECONDS),
    }
    await db.otps.update_one({"email": email}, {"$set": otp_doc}, upsert=True)

    try:
        await _dispatch_otp_email(request, email, name, otp)
    except HTTPException:
        # Undo cooldown record so the user can retry right after a delivery failure.
        await db.otps.delete_one({"email": email, "last_sent_at": now})
        raise

    return {
        "message": "Verification code sent",
        "email": email,
        "resend_after": OTP_RESEND_SECONDS,
    }


@router.post("/otp/resend")
async def resend_otp(
    body: OtpResendRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
):
    """Resend a fresh OTP for a pending signup or a signed-in unverified account."""
    db = request.app.state.db
    email = _normalize_email(body.email)
    now = datetime.now(timezone.utc)

    existing_user = await db.users.find_one({"email": email})
    if existing_user is not None:
        if existing_user.get("email_verified", False):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email is already verified",
            )
        # Require proof of account ownership (Bearer token from /api/auth/login).
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sign in first to request a verification code",
            )
        payload = decode_access_token(credentials.credentials, request.app.state.settings)
        token_user = await db.users.find_one({"_id": _to_object_id(payload.get("sub", ""))})
        if token_user is None or token_user.get("email") != email:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Token does not match this email",
            )
        name = existing_user["name"]
        purpose = "verify"
        extra_fields = {}
    else:
        pending = await db.otps.find_one({"email": email, "purpose": "signup"})
        if pending is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No pending signup found for this email",
            )
        name = pending["name"]
        purpose = "signup"
        extra_fields = {"name": name, "password_hash": pending["password_hash"]}

    existing_otp = await db.otps.find_one({"email": email})
    _check_resend_cooldown(existing_otp, now)

    otp = _generate_otp()
    otp_doc = {
        "email": email,
        "purpose": purpose,
        "otp_hash": hash_value(otp),
        "attempts": 0,
        "used": False,
        "last_sent_at": now,
        "expires_at": now + timedelta(seconds=OTP_TTL_SECONDS),
        **extra_fields,
    }
    await db.otps.update_one({"email": email}, {"$set": otp_doc}, upsert=True)

    try:
        await _dispatch_otp_email(request, email, name, otp)
    except HTTPException:
        if purpose == "verify":
            await db.otps.delete_one({"email": email, "last_sent_at": now})
        raise

    return {
        "message": "Verification code sent",
        "email": email,
        "resend_after": OTP_RESEND_SECONDS,
    }


@router.post("/otp/verify")
async def verify_otp(body: OtpVerifyRequest, request: Request):
    """Web signup/verify step 2: verify OTP, mark email verified, return {token, user}."""
    db = request.app.state.db
    email = _normalize_email(body.email)
    now = datetime.now(timezone.utc)

    # Atomically consume one attempt before checking the hash to block brute-force races.
    otp_doc = await db.otps.find_one_and_update(
        {"email": email, "used": False, "attempts": {"$lt": OTP_MAX_ATTEMPTS}},
        {"$inc": {"attempts": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if otp_doc is None:
        current = await db.otps.find_one({"email": email})
        if current is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No active verification code. Please request a new one.",
            )
        if current.get("used", False):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This verification code has already been used.",
            )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed attempts. Please request a new code.",
        )

    # Check expiry in code in addition to MongoDB's TTL index.
    if _as_utc(otp_doc["expires_at"]) <= now:
        await db.otps.delete_one({"email": email})
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification code has expired. Please request a new one.",
        )

    if not verify_value(body.otp, otp_doc["otp_hash"]):
        remaining = max(0, OTP_MAX_ATTEMPTS - int(otp_doc["attempts"]))
        if remaining == 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed attempts. Please request a new code.",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid verification code ({remaining} attempt(s) left)",
        )

    # Atomically mark single-use so concurrent requests cannot reuse the same OTP.
    consumed = await db.otps.find_one_and_update(
        {"email": email, "used": False},
        {"$set": {"used": True}},
        return_document=ReturnDocument.AFTER,
    )
    if consumed is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This verification code has already been used.",
        )

    if consumed["purpose"] == "signup":
        user_doc = {
            "email": email,
            "name": consumed["name"],
            "password_hash": consumed["password_hash"],
            "role": "fan",
            "email_verified": True,
            "created_at": now,
        }
        try:
            result = await db.users.insert_one(user_doc)
        except DuplicateKeyError:
            await db.otps.delete_one({"email": email})
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists",
            )
        user_doc["_id"] = result.inserted_id
    else:
        user_doc = await db.users.find_one_and_update(
            {"email": email},
            {"$set": {"email_verified": True}},
            return_document=ReturnDocument.AFTER,
        )
        if user_doc is None:
            await db.otps.delete_one({"email": email})
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Account not found",
            )

    await db.otps.delete_one({"email": email})
    return _auth_response(user_doc, request.app.state.settings)
