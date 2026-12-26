from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends

from app.config import Settings
from app.email_service import EmailConfigError, EmailDeliveryError
from app.main import create_app
from app.security import require_admin, require_verified_user
from httpx import ASGITransport, AsyncClient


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
    assert data["user"]["email_verified"] is False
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
    ).status_code == 403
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


async def test_web_otp_signup_flow_and_single_use(app_client, fake_db, sent_otps):
    _, client = app_client

    req = await client.post(
        "/api/auth/otp/request",
        json={"email": "rohit@example.com", "password": "password123", "name": "Rohit"},
    )
    assert req.status_code == 200
    body = req.json()
    assert "token" not in body
    assert "user" not in body
    assert len(sent_otps) == 1
    otp = sent_otps[0]["otp"]
    assert len(otp) == 6 and otp.isdigit()

    # Pending user must not exist yet in users collection.
    assert await fake_db.users.find_one({"email": "rohit@example.com"}) is None

    # OTP must be stored hashed, never in plaintext.
    otp_doc = await fake_db.otps.find_one({"email": "rohit@example.com"})
    assert otp_doc["otp_hash"] != otp
    assert otp_doc["otp_hash"].startswith("$2")

    # Verify creates verified fan and returns {token, user}.
    verify = await client.post(
        "/api/auth/otp/verify",
        json={"email": "rohit@example.com", "otp": otp},
    )
    assert verify.status_code == 200
    data = verify.json()
    assert set(data.keys()) == {"token", "user"}
    assert data["user"]["email_verified"] is True
    assert data["user"]["role"] == "fan"

    # Single use: reusing the same OTP fails.
    reuse = await client.post(
        "/api/auth/otp/verify",
        json={"email": "rohit@example.com", "otp": otp},
    )
    assert reuse.status_code == 400


async def test_otp_max_five_attempts(app_client, sent_otps):
    _, client = app_client
    await client.post(
        "/api/auth/otp/request",
        json={"email": "jadeja@example.com", "password": "password123", "name": "Jadeja"},
    )
    correct = sent_otps[0]["otp"]
    wrong = "000000" if correct != "000000" else "999999"

    for i in range(4):
        r = await client.post(
            "/api/auth/otp/verify",
            json={"email": "jadeja@example.com", "otp": wrong},
        )
        assert r.status_code == 400, f"Attempt {i + 1} should return 400"

    fifth = await client.post(
        "/api/auth/otp/verify",
        json={"email": "jadeja@example.com", "otp": wrong},
    )
    assert fifth.status_code == 429

    # Even the correct OTP is blocked once max attempts are reached.
    sixth = await client.post(
        "/api/auth/otp/verify",
        json={"email": "jadeja@example.com", "otp": correct},
    )
    assert sixth.status_code == 429


async def test_otp_expiry_checked_in_code(app_client, fake_db, sent_otps):
    _, client = app_client
    await client.post(
        "/api/auth/otp/request",
        json={"email": "bumrah@example.com", "password": "password123", "name": "Bumrah"},
    )
    otp = sent_otps[0]["otp"]

    # Simulate MongoDB TTL monitor lag: doc is still present, but expires_at is in the past.
    await fake_db.otps.update_one(
        {"email": "bumrah@example.com"},
        {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)}},
    )

    resp = await client.post(
        "/api/auth/otp/verify",
        json={"email": "bumrah@example.com", "otp": otp},
    )
    assert resp.status_code == 400
    assert "expired" in resp.json()["detail"].lower()


async def test_otp_resend_cooldown_and_recovery(app_client, fake_db, sent_otps):
    _, client = app_client
    await client.post(
        "/api/auth/otp/request",
        json={"email": "gill@example.com", "password": "password123", "name": "Gill"},
    )
    first_otp = sent_otps[0]["otp"]

    # Immediate resend blocked by 60-second cooldown.
    too_soon = await client.post(
        "/api/auth/otp/resend",
        json={"email": "gill@example.com"},
    )
    assert too_soon.status_code == 429

    # Advance past cooldown window.
    await fake_db.otps.update_one(
        {"email": "gill@example.com"},
        {"$set": {"last_sent_at": datetime.now(timezone.utc) - timedelta(seconds=61)}},
    )
    ok = await client.post(
        "/api/auth/otp/resend",
        json={"email": "gill@example.com"},
    )
    assert ok.status_code == 200
    assert len(sent_otps) == 2
    second_otp = sent_otps[1]["otp"]

    verify = await client.post(
        "/api/auth/otp/verify",
        json={"email": "gill@example.com", "otp": second_otp},
    )
    assert verify.status_code == 200
    assert verify.json()["user"]["email_verified"] is True
    assert first_otp is not None


async def test_unverified_existing_user_can_verify_with_otp(app_client, sent_otps):
    _, client = app_client

    signup = await client.post(
        "/api/auth/signup",
        json={"email": "sky@example.com", "password": "password123", "name": "SKY"},
    )
    token = signup.json()["token"]
    assert signup.json()["user"]["email_verified"] is False

    # Without Bearer token, resend is rejected for an existing user.
    unauth = await client.post("/api/auth/otp/resend", json={"email": "sky@example.com"})
    assert unauth.status_code == 401

    resend = await client.post(
        "/api/auth/otp/resend",
        json={"email": "sky@example.com"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resend.status_code == 200
    otp = sent_otps[-1]["otp"]

    verify = await client.post(
        "/api/auth/otp/verify",
        json={"email": "sky@example.com", "otp": otp},
    )
    assert verify.status_code == 200
    assert verify.json()["user"]["email_verified"] is True

    me = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["user"]["email_verified"] is True


async def test_email_failure_returns_502_and_clears_cooldown(test_settings, fake_db):
    async def broken_sender(email, name, otp, settings: Settings):
        raise EmailDeliveryError("Email service rejected request (500)")

    app = create_app(settings=test_settings, db=fake_db, otp_sender=broken_sender)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/auth/otp/request",
                json={"email": "fail@example.com", "password": "password123", "name": "Fail"},
            )
            assert resp.status_code == 502
            assert await fake_db.otps.find_one({"email": "fail@example.com"}) is None


async def test_missing_brevo_config_returns_503(test_settings, fake_db):
    async def unconfigured_sender(email, name, otp, settings: Settings):
        raise EmailConfigError("Brevo email service is not configured")

    app = create_app(settings=test_settings, db=fake_db, otp_sender=unconfigured_sender)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/auth/otp/request",
                json={"email": "cfg@example.com", "password": "password123", "name": "Cfg"},
            )
            assert resp.status_code == 503


async def test_resend_email_adapter_sends_expected_request(monkeypatch):
    from app import email_service

    captured = {}

    class FakeResp:
        status_code = 200

        def json(self):
            return {"id": "email_123"}

    class FakeAsyncClient:
        def __init__(self, timeout=10.0):
            captured["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return FakeResp()

    monkeypatch.setattr(email_service.httpx, "AsyncClient", FakeAsyncClient)

    cfg = Settings(
        mongodb_uri="mongodb://unused",
        mongodb_db="test",
        jwt_secret="secret",
        jwt_expire_minutes=60,
        admin_email="",
        admin_password="",
        admin_name="Admin",
        brevo_api_key="",
        brevo_sender_email="",
        brevo_sender_name="Krikbuzz Live",
        resend_api_key="re_fake_test_key",
        resend_sender_email="Krikbuzz Live <onboarding@resend.dev>",
        sportmonks_api_token="",
        llm_provider="gemini",
        llm_api_key="",
        llm_model="",
        gemini_api_key="",
        cors_origins=[],
        static_dir="",
    )
    await email_service.send_otp_email("fan@example.com", "Fan", "123456", cfg)

    assert captured["url"] == email_service.RESEND_API_URL
    assert captured["headers"]["Authorization"] == "Bearer re_fake_test_key"
    assert captured["json"]["from"] == "Krikbuzz Live <onboarding@resend.dev>"
    assert captured["json"]["to"] == ["fan@example.com"]
    assert "123456" in captured["json"]["html"]
    assert "123456" in captured["json"]["text"]
