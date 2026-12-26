from httpx import ASGITransport, AsyncClient

from app import sportmonks
from app.config import Settings
from app.main import create_app


async def test_real_livescores_unconfigured(app_client):
    sportmonks._clear_cache()
    _, client = app_client
    resp = await client.get("/api/real/livescores")
    assert resp.status_code == 200
    assert resp.json()["configured"] is False
    assert resp.json()["matches"] == []


async def test_real_livescores_and_fixture_cached(monkeypatch, fake_db):
    sportmonks._clear_cache()
    calls = {"count": 0}

    async def fake_get(path, params, token):
        calls["count"] += 1
        assert token == "fake-sm-token"
        if path == "livescores":
            return {
                "data": [
                    {
                        "id": 70808,
                        "status": "2nd Innings",
                        "note": "Target 170 runs",
                        "localteam": {"id": 1, "name": "Sydney Sixers", "code": "SS"},
                        "visitorteam": {"id": 2, "name": "Brisbane Heat", "code": "BH"},
                        "runs": [
                            {"inning": 1, "team_id": 1, "score": 169, "wickets": 7, "overs": 20},
                            {"inning": 2, "team_id": 2, "score": 34, "wickets": 2, "overs": 5.4},
                        ],
                    }
                ]
            }
        return {
            "data": {
                "id": 70808,
                "status": "2nd Innings",
                "note": "Target 170 runs",
                "localteam": {"id": 1, "name": "Sydney Sixers", "code": "SS"},
                "visitorteam": {"id": 2, "name": "Brisbane Heat", "code": "BH"},
                "runs": [{"inning": 1, "team_id": 1, "score": 169, "wickets": 7, "overs": 20}],
                "balls": [
                    {
                        "id": 1001,
                        "ball": 5.5,
                        "scoreboard": "S2",
                        "team": {"code": "BH"},
                        "batsman": {"fullname": "Test Batter"},
                        "bowler": {"fullname": "Test Bowler"},
                        "score": {"name": "Four", "runs": 4, "four": True, "six": False, "is_wicket": False},
                    }
                ],
            }
        }

    monkeypatch.setattr(sportmonks, "_sportmonks_get", fake_get)

    cfg = Settings(
        mongodb_uri="mongodb://unused",
        mongodb_db="test",
        jwt_secret="secret-key-for-tests-32-characters!",
        jwt_expire_minutes=60,
        admin_email="",
        admin_password="",
        admin_name="Admin",
        brevo_api_key="",
        brevo_sender_email="",
        brevo_sender_name="Krikbuzz Live",
        resend_api_key="",
        resend_sender_email="Krikbuzz Live <onboarding@resend.dev>",
        sportmonks_api_token="fake-sm-token",
        llm_provider="gemini",
        llm_api_key="",
        llm_model="",
        gemini_api_key="",
        cors_origins=[],
        static_dir="",
    )
    app = create_app(settings=cfg, db=fake_db, start_simulator=False)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r1 = await client.get("/api/real/livescores")
            r2 = await client.get("/api/real/livescores")
            assert r1.status_code == 200 and r2.status_code == 200
            assert r1.json()["matches"][0]["title"] == "SS vs BH"
            assert calls["count"] == 1  # Second request served from 20s cache

            rf = await client.get("/api/real/fixtures/70808")
            assert rf.status_code == 200
            assert rf.json()["balls"][0]["four"] is True
            assert rf.json()["balls"][0]["batter"] == "Test Batter"
            assert rf.json()["scorecard"][0]["fours"] == 1
            assert calls["count"] == 2

            # Guarded AI commentary on real match data (works with no LLM key).
            rc = await client.post("/api/real/fixtures/70808/commentary", json={"limit": 5})
            assert rc.status_code == 200
            assert "1001" in rc.json()["commentary"]
            assert rc.json()["commentary"]["1001"]["text"]

            # Ask AI strictly from real match stats (and refuses predictions).
            ra_score = await client.post(
                "/api/real/fixtures/70808/ask",
                json={"question": "What is the current score?"},
            )
            assert ra_score.status_code == 200
            assert "169/7" in ra_score.json()["answer"]

            ra_refuse = await client.post(
                "/api/real/fixtures/70808/ask",
                json={"question": "Who will win?"},
            )
            assert "only answer factual" in ra_refuse.json()["answer"].lower()

            # Predictions work on real matches via matchId="real-70808".
            signup = await client.post(
                "/api/auth/signup",
                json={"email": "realfan@example.com", "password": "password123", "name": "RealFan"},
            )
            headers = {"Authorization": f"Bearer {signup.json()['token']}"}
            open_target = rf.json()["open_target"]
            pred = await client.post(
                "/api/matches/real-70808/predictions",
                json={
                    "innings": open_target["innings"],
                    "over": open_target["over"],
                    "bucket": "6-10",
                },
                headers=headers,
            )
            assert pred.status_code == 201
            lb = await client.get("/api/matches/real-70808/leaderboard")
            assert lb.status_code == 200
            assert lb.json()["leaderboard"][0]["name"] == "RealFan"
