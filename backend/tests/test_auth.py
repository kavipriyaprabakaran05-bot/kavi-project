from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends

from app.security import require_admin, require_verified_user


async def test_health_endpoint(app_client):
    _, client = app_client
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_indexes_created_on_startup(app_client, fake_db):
    user_indexes = fake_db.users.indexes
    otp_indexes = fake_db.otps.indexes

    assert any(i["keys"] == "email" and i.get("unique") for i in user_indexes)
    assert any(i["keys"] == "email" and i.get("unique") for i in otp_indexes)
    assert any(
        i["keys"] == "expires_at" and i.get("expireAfterSeconds") == 0
        for i in otp_indexes
    )


async def test_contract_signup_and_login(app_client, fake_db):
    _, client = app_client

    resp = await client.post(
        "/api/auth/signup",
        json={"email": "Virat@Example.com", "password": "secretpassword", "name": "Virat"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert set(data.keys()) == {"token", "user"}
    assert data["user"]["email"] == "virat@example.com"
    assert data["user"]["name"] == "Virat"
    assert data["user"]["role"] == "fan"
    assert data["user"]["email_verified"] is True
    assert "password_hash" not in data["user"]

    # Password must be stored hashed with bcrypt, never in plaintext.
    stored = await fake_db.users.find_one({"email": "virat@example.com"})
    assert stored["password_hash"] != "secretpassword"
    assert stored["password_hash"].startswith("$2")

    # Duplicate signup rejected.
    dup = await client.post(
        "/api/auth/signup",
        json={"email": "virat@example.com", "password": "otherpassword", "name": "Other"},
    )
    assert dup.status_code == 409

    # Login returns {token, user} exactly.
    login_ok = await client.post(
        "/api/auth/login",
        json={"email": "virat@example.com", "password": "secretpassword"},
    )
    assert login_ok.status_code == 200
    assert set(login_ok.json().keys()) == {"token", "user"}

    # Wrong password rejected.
    login_bad = await client.post(
        "/api/auth/login",
        json={"email": "virat@example.com", "password": "wrong"},
    )
    assert login_bad.status_code == 401


async def test_seeded_admin_and_role_guards(app_client):
    app, client = app_client

    @app.get("/api/test-admin")
    async def admin_only(user=Depends(require_admin)):
        return {"ok": True, "role": user["role"]}

    @app.get("/api/test-verified")
    async def verified_only(user=Depends(require_verified_user)):
        return {"ok": True}

    admin_resp = await client.post(
        "/api/auth/login",
        json={"email": "admin@krikbuzz.test", "password": "AdminPassword123!"},
    )
    assert admin_resp.status_code == 200
    admin_data = admin_resp.json()
    assert admin_data["user"]["role"] == "admin"
    assert admin_data["user"]["email_verified"] is True

    fan_resp = await client.post(
        "/api/auth/signup",
        json={"email": "fan@example.com", "password": "fanpassword", "name": "Fan"},
    )
    fan_token = fan_resp.json()["token"]
    admin_token = admin_data["token"]

    assert (
        await client.get("/api/test-admin", headers={"Authorization": f"Bearer {admin_token}"})
    ).status_code == 200
    assert (
        await client.get("/api/test-admin", headers={"Authorization": f"Bearer {fan_token}"})
    ).status_code == 403
    assert (
        await client.get("/api/test-verified", headers={"Authorization": f"Bearer {fan_token}"})
    ).status_code == 200
    assert (await client.get("/api/test-admin")).status_code == 401


async def test_expired_jwt_is_rejected(app_client, test_settings):
    _, client = app_client
    expired = jwt.encode(
        {
            "sub": "123",
            "email": "a@b.com",
            "role": "fan",
            "exp": int((datetime.now(timezone.utc) - timedelta(minutes=5)).timestamp()),
        },
        test_settings.jwt_secret,
        algorithm="HS256",
    )
    resp = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert resp.status_code == 401
