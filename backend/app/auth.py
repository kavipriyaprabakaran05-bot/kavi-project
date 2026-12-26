from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from app.security import (
    create_access_token,
    get_current_user,
    hash_value,
    serialize_user,
    verify_value,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Allows test domains like .local/.test while requiring a valid email shape.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class SignupRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=6, max_length=72)
    name: str = Field(min_length=1, max_length=80)


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=1, max_length=72)


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _auth_response(user_doc: dict, settings) -> dict:
    user = serialize_user(user_doc)
    token = create_access_token(user["id"], user["email"], user["role"], settings)
    return {"token": token, "user": user}


def _validate_password_bytes(password: str) -> None:
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be 72 bytes or fewer",
        )


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup(body: SignupRequest, request: Request):
    """Create a fan account and return {token, user} immediately without OTP."""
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
        "email_verified": True,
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
    """Verify credentials and return {token, user}."""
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
