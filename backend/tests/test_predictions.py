import random

from app.predictions import (
    get_open_prediction_target,
    runs_to_bucket,
    score_completed_overs,
    score_prediction,
)
from app.simulator import DEMO_MATCH_ID, build_match_doc, simulate_next_ball


def test_bucket_mapping_and_scoring_rules():
    assert runs_to_bucket(0) == "0-5"
    assert runs_to_bucket(5) == "0-5"
    assert runs_to_bucket(6) == "6-10"
    assert runs_to_bucket(10) == "6-10"
    assert runs_to_bucket(11) == "11+"
    assert runs_to_bucket(24) == "11+"

    # Exact = 10, adjacent = 3, far = 0
    assert score_prediction("0-5", "0-5") == 10
    assert score_prediction("6-10", "6-10") == 10
    assert score_prediction("11+", "11+") == 10
    assert score_prediction("0-5", "6-10") == 3
    assert score_prediction("6-10", "11+") == 3
    assert score_prediction("0-5", "11+") == 0
    assert score_prediction("11+", "0-5") == 0


async def test_predictions_locking_duplicates_and_idempotent_scoring(app_client, fake_db):
    app, client = app_client

    # Register two fans.
    f1 = await client.post(
        "/api/auth/signup",
        json={"email": "p1@example.com", "password": "password123", "name": "Fan One"},
    )
    f2 = await client.post(
        "/api/auth/signup",
        json={"email": "p2@example.com", "password": "password123", "name": "Fan Two"},
    )
    h1 = {"Authorization": f"Bearer {f1.json()['token']}"}
    h2 = {"Authorization": f"Bearer {f2.json()['token']}"}

    # Unique index on (userId, matchId, cycle, innings, over) must exist.
    assert any(
        i.get("unique")
        and i["keys"] == [("userId", 1), ("matchId", 1), ("cycle", 1), ("innings", 1), ("over", 1)]
        for i in fake_db.predictions.indexes
    )

    # Before ball 1, only (innings=1, over=1) is open.
    far_future = await client.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 2, "bucket": "6-10"},
        headers=h1,
    )
    assert far_future.status_code == 409

    # Valid predictions for innings 1, over 1.
    ok1 = await client.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 1, "bucket": "6-10"},
        headers=h1,
    )
    ok2 = await client.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 1, "bucket": "11+"},
        headers=h2,
    )
    assert ok1.status_code == 201 and ok2.status_code == 201

    # Duplicate prediction -> 409.
    dup = await client.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 1, "bucket": "0-5"},
        headers=h1,
    )
    assert dup.status_code == 409

    # Invalid bucket -> 422.
    bad_bucket = await client.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 2, "bucket": "20+"},
        headers=h1,
    )
    assert bad_bucket.status_code == 422

    # Deterministic RNG: bowl 1 wide (+1 extra) then 6 singles (+6 runs) -> total 7 runs ("6-10")!
    sequence = [
        {"runs_off_bat": 0, "extra_type": "wide", "extra_runs": 1, "is_wicket": False, "wicket_type": None},
    ] + [
        {"runs_off_bat": 1, "extra_type": None, "extra_runs": 0, "is_wicket": False, "wicket_type": None}
        for _ in range(6)
    ]

    class SeqRng(random.Random):
        def __init__(self, items):
            super().__init__()
            self._items = iter(items)

        def choices(self, population, weights=None, k=1):
            return [next(self._items)]

    rng = SeqRng(sequence)

    # First delivery (even a wide!) locks over 1.
    await simulate_next_ball(fake_db, DEMO_MATCH_ID, rng=rng, on_ball_saved=app.state.on_ball_saved)
    late = await client.post(
        "/api/matches/demo/predictions",
        json={"innings": 1, "over": 1, "bucket": "0-5"},
        headers=h1,
    )
    assert late.status_code == 409

    # Remaining 6 legal balls finish over 1 with 7 total runs (extras included -> bucket "6-10").
    for _ in range(6):
        await simulate_next_ball(fake_db, DEMO_MATCH_ID, rng=rng, on_ball_saved=app.state.on_ball_saved)

    # Call scoring repeatedly to prove idempotency (points never double-count).
    match_doc = await fake_db.matches.find_one({"matchId": DEMO_MATCH_ID})
    cycle_balls = [b async for b in fake_db.balls.find({"matchId": DEMO_MATCH_ID, "cycle": 1}).sort("seq", 1)]
    assert await score_completed_overs(fake_db, match_doc, cycle_balls) == 0

    lb_resp = await client.get("/api/matches/demo/leaderboard")
    assert lb_resp.status_code == 200
    rows = lb_resp.json()["leaderboard"]
    assert len(rows) == 2
    assert rows[0]["name"] == "Fan One" and rows[0]["points"] == 10 and rows[0]["exact"] == 1
    assert rows[1]["name"] == "Fan Two" and rows[1]["points"] == 3 and rows[1]["exact"] == 0

    # Open target has advanced to innings 1, over 2.
    assert get_open_prediction_target(match_doc, cycle_balls) == (1, 2)
