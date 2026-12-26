import random

import pytest
from pymongo.errors import DuplicateKeyError

from app.db import next_seq
from app.scoring import (
    compute_run_rate,
    compute_scorecard,
    counts_as_ball_faced,
    format_ball_label,
    format_overs,
    is_innings_complete,
    is_legal_delivery,
    over_number_for_ball,
    runs_charged_to_bowler,
    should_swap_strike_for_runs,
    total_runs_on_ball,
)
from app.simulator import DEMO_MATCH_ID, build_match_doc, simulate_next_ball


def _ball(
    seq: int,
    innings: int = 1,
    runs_off_bat: int = 0,
    extra_type: str | None = None,
    extra_runs: int = 0,
    is_wicket: bool = False,
    wicket_type: str | None = None,
    batter: str | None = None,
    bowler: str | None = None,
):
    return {
        "seq": seq,
        "innings": innings,
        "runs_off_bat": runs_off_bat,
        "extra_type": extra_type,
        "extra_runs": extra_runs,
        "is_wicket": is_wicket,
        "wicket_type": wicket_type,
        "batter": batter,
        "bowler": bowler,
    }


def test_pure_helper_functions():
    assert is_legal_delivery(None) is True
    assert is_legal_delivery("bye") is True
    assert is_legal_delivery("legbye") is True
    assert is_legal_delivery("wide") is False
    assert is_legal_delivery("noball") is False

    assert total_runs_on_ball(4, 1) == 5
    assert runs_charged_to_bowler(0, "bye", 2) == 0
    assert runs_charged_to_bowler(0, "legbye", 1) == 0
    assert runs_charged_to_bowler(4, "noball", 1) == 5
    assert runs_charged_to_bowler(0, "wide", 1) == 1

    assert counts_as_ball_faced("wide") is False
    assert counts_as_ball_faced("noball") is True
    assert counts_as_ball_faced(None) is True

    assert format_overs(0) == "0.0"
    assert format_overs(5) == "0.5"
    assert format_overs(6) == "1.0"
    assert format_overs(14) == "2.2"

    assert compute_run_rate(0, 0) == 0.0
    assert compute_run_rate(12, 6) == 12.0
    assert compute_run_rate(10, 8) == 7.5

    assert over_number_for_ball(0) == 1
    assert over_number_for_ball(5) == 1
    assert over_number_for_ball(6) == 2

    assert should_swap_strike_for_runs(1, None, 0) is True
    assert should_swap_strike_for_runs(2, None, 0) is False
    assert should_swap_strike_for_runs(0, "wide", 1) is False
    assert should_swap_strike_for_runs(0, "wide", 2) is True
    assert should_swap_strike_for_runs(1, "noball", 1) is True
    assert should_swap_strike_for_runs(0, "bye", 1) is True

    assert format_ball_label(4, None, 0, False) == "4"
    assert format_ball_label(6, None, 0, False) == "6"
    assert format_ball_label(0, "wide", 1, False) == "WD"
    assert format_ball_label(4, "noball", 1, False) == "NB+4"
    assert format_ball_label(0, "bye", 2, False) == "2B"
    assert format_ball_label(0, None, 0, True) == "W"


def test_wides_noballs_byes_and_legal_ball_count():
    meta = build_match_doc("m1")
    meta["max_overs"] = 2

    balls = [
        _ball(1, runs_off_bat=0, extra_type="wide", extra_runs=1),      # illegal, +1 team/bowler
        _ball(2, runs_off_bat=4, extra_type="noball", extra_runs=1),    # illegal, +5 team/bowler, +4 batter
        _ball(3, runs_off_bat=0, extra_type="bye", extra_runs=2),       # legal (0.1), +2 team, +0 bowler
        _ball(4, runs_off_bat=1),                                       # legal (0.2), +1, strike swaps
        _ball(5, runs_off_bat=6),                                       # legal (0.3), +6 (non-striker V. Kohli)
        _ball(6, runs_off_bat=0, extra_type="legbye", extra_runs=1),    # legal (0.4), +1, +0 bowler, swaps
        _ball(7, runs_off_bat=0),                                       # legal (0.5)
        _ball(8, runs_off_bat=1),                                       # legal (1.0), odd + end of over = double swap
    ]
    card = compute_scorecard(meta, balls)
    inn1 = card["innings_scores"][0]

    assert inn1["runs"] == 17
    assert inn1["wickets"] == 0
    assert inn1["legal_balls"] == 6
    assert inn1["overs"] == "1.0"
    assert inn1["run_rate"] == 17.0
    assert inn1["extras"] == {"wide": 1, "noball": 1, "bye": 2, "legbye": 1, "total": 5}
    assert inn1["fours"] == 1
    assert inn1["sixes"] == 1

    # Byes (2) + leg-bye (1) are NOT charged to the bowler -> 17 - 3 = 14.
    bowler = inn1["bowlers"][0]
    assert bowler["runs"] == 14
    assert bowler["overs"] == "1.0"
    assert bowler["wides"] == 1
    assert bowler["noballs"] == 1

    # Double swap on last ball (odd run + end of over) keeps striker on strike!
    assert inn1["striker"] == "R. Sharma"
    assert inn1["non_striker"] == "V. Kohli"
    # Bowler rotates at end of over (team_b bowlers: P. Cummins -> M. Starc).
    assert inn1["current_bowler"] == "M. Starc"


def test_wickets_runout_and_innings_end():
    meta = build_match_doc("m2")
    meta["max_overs"] = 1

    balls = [
        _ball(1, is_wicket=True, wicket_type="bowled"),
        _ball(2, is_wicket=True, wicket_type="runout"),
        _ball(3, runs_off_bat=4),
        _ball(4, runs_off_bat=2),
        _ball(5, runs_off_bat=0),
        _ball(6, runs_off_bat=0),
    ]
    card = compute_scorecard(meta, balls)
    inn1 = card["innings_scores"][0]

    assert inn1["ended"] is True
    assert inn1["wickets"] == 2
    assert inn1["runs"] == 6
    assert inn1["overs"] == "1.0"
    # Only the bowled wicket counts for the bowler; runout does not.
    assert inn1["bowlers"][0]["wickets"] == 1
    assert len(inn1["fall_of_wickets"]) == 2
    assert card["target"] == 7
    assert card["innings"] == 2

    # Second innings chases down 7 cleanly.
    balls.extend([
        _ball(7, innings=2, runs_off_bat=6),
        _ball(8, innings=2, runs_off_bat=1),
    ])
    final_card = compute_scorecard(meta, balls)
    assert final_card["status"] == "completed"
    assert final_card["result"] == "AUS won by 10 wicket(s)"


def test_is_innings_complete_rules():
    assert is_innings_complete(wickets=10, legal_balls=12, runs=50, max_overs=5) is True
    assert is_innings_complete(wickets=2, legal_balls=30, runs=50, max_overs=5) is True
    assert is_innings_complete(wickets=1, legal_balls=6, runs=40, max_overs=5, target=40) is True
    assert is_innings_complete(wickets=1, legal_balls=6, runs=39, max_overs=5, target=40) is False


async def test_unique_ball_seq_index_and_atomic_counter(app_client, fake_db):
    assert any(
        i["keys"] == [("matchId", 1), ("seq", 1)] and i.get("unique")
        for i in fake_db.balls.indexes
    )

    s1 = await next_seq(fake_db, "demo")
    s2 = await next_seq(fake_db, "demo")
    s3 = await next_seq(fake_db, "other")
    assert (s1, s2, s3) == (1, 2, 1)

    await fake_db.balls.insert_one({"matchId": "demo", "seq": 100})
    with pytest.raises(DuplicateKeyError):
        await fake_db.balls.insert_one({"matchId": "demo", "seq": 100})


async def test_simulator_loops_cycles_without_resetting_seq(fake_db):
    from app.db import ensure_indexes

    await ensure_indexes(fake_db)
    match_doc = build_match_doc(DEMO_MATCH_ID)
    match_doc["max_overs"] = 1
    await fake_db.matches.insert_one(match_doc)

    # Custom deterministic RNG that always bowls dot balls (0 runs)
    class DotRng(random.Random):
        def choices(self, population, weights=None, k=1):
            return [population[0]]  # 0 runs, legal ball

    rng = DotRng()
    seqs = []
    cycles = []
    for _ in range(13):  # 6 inn1 + 6 inn2 (match ends tied) + 1st ball of cycle 2
        b = await simulate_next_ball(fake_db, DEMO_MATCH_ID, rng=rng)
        seqs.append(b["seq"])
        cycles.append(b["cycle"])

    assert seqs == list(range(1, 14))
    assert cycles[:12] == [1] * 12
    assert cycles[12] == 2


async def test_matches_balls_and_admin_simulate_endpoints(app_client):
    _, client = app_client

    # Fan cannot simulate.
    fan_resp = await client.post(
        "/api/auth/signup",
        json={"email": "viewer@example.com", "password": "password123", "name": "Viewer"},
    )
    fan_token = fan_resp.json()["token"]
    assert (await client.post("/api/matches/demo/simulate")).status_code == 401
    assert (
        await client.post(
            "/api/matches/demo/simulate",
            headers={"Authorization": f"Bearer {fan_token}"},
        )
    ).status_code == 403

    # Admin can simulate.
    admin_resp = await client.post(
        "/api/auth/login",
        json={"email": "admin@krikbuzz.test", "password": "AdminPassword123!"},
    )
    admin_token = admin_resp.json()["token"]
    headers = {"Authorization": f"Bearer {admin_token}"}

    b1 = await client.post("/api/matches/demo/simulate", headers=headers)
    b2 = await client.post("/api/matches/demo/simulate", headers=headers)
    assert b1.status_code == 201 and b2.status_code == 201
    assert b1.json()["ball"]["seq"] == 1
    assert b2.json()["ball"]["seq"] == 2

    matches_resp = await client.get("/api/matches")
    assert matches_resp.status_code == 200
    demo = matches_resp.json()["matches"][0]
    assert demo["id"] == "demo"
    assert demo["cycle"] == 1
    assert demo["last_seq"] == 2

    all_balls = await client.get("/api/matches/demo/balls?since=0")
    assert [b["seq"] for b in all_balls.json()["balls"]] == [1, 2]

    after_one = await client.get("/api/matches/demo/balls?since=1")
    assert [b["seq"] for b in after_one.json()["balls"]] == [2]


async def test_legacy_atlas_docs_do_not_break_endpoints(app_client, fake_db):
    _, client = app_client

    # Simulate legacy Mongoose documents in users, matches, and balls.
    await fake_db.users.insert_one(
        {"email": "legacy@example.com", "name": "Legacy", "passwordHash": "old", "role": "fan"}
    )
    await fake_db.matches.insert_one({"title": "Old Match", "teams": []})
    await fake_db.balls.insert_one({"matchId": "demo", "seq": 19})

    # Legacy user login returns clean 401 instead of 500 KeyError.
    bad_login = await client.post(
        "/api/auth/login",
        json={"email": "legacy@example.com", "password": "secret"},
    )
    assert bad_login.status_code == 401

    # GET /api/matches skips legacy match doc without matchId/team_a/team_b.
    matches_resp = await client.get("/api/matches")
    assert matches_resp.status_code == 200
    assert [m["id"] for m in matches_resp.json()["matches"]] == ["demo"]

    # GET /api/matches/demo/balls skips legacy ball without cycle.
    balls_resp = await client.get("/api/matches/demo/balls?since=0")
    assert balls_resp.status_code == 200
    assert balls_resp.json()["balls"] == []

    # Admin simulate syncs counter past legacy seq=19 and stores seq=20.
    admin_resp = await client.post(
        "/api/auth/login",
        json={"email": "admin@krikbuzz.test", "password": "AdminPassword123!"},
    )
    sim = await client.post(
        "/api/matches/demo/simulate",
        headers={"Authorization": f"Bearer {admin_resp.json()['token']}"},
    )
    assert sim.status_code == 201
    assert sim.json()["ball"]["seq"] == 20
