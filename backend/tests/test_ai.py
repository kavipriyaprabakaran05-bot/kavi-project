from app.ai import (
    _clear_commentary_cache,
    build_answer_from_data,
    commentary_numbers_valid,
    generate_commentary,
    template_commentary,
)
from app.simulator import build_match_doc


def _sample_ball():
    return {
        "matchId": "demo",
        "seq": 1,
        "cycle": 1,
        "innings": 1,
        "over": 1,
        "ball_in_over": 1,
        "batting_team": "IND",
        "bowling_team": "AUS",
        "batter": "R. Sharma",
        "bowler": "P. Cummins",
        "runs_off_bat": 4,
        "extra_type": None,
        "extra_runs": 0,
        "total_runs": 4,
        "is_legal": True,
        "is_wicket": False,
        "wicket_type": None,
        "label": "4",
    }


def test_commentary_number_guardrail():
    ball = _sample_ball()
    assert commentary_numbers_valid("R. Sharma slams a crisp boundary for 4!", ball) is True
    assert commentary_numbers_valid("Lovely cover drive, races to the rope!", ball) is True
    # Hallucinated total/strike rate/extra number must be rejected.
    assert commentary_numbers_valid("That moves him to 50 runs off 22 balls!", ball) is False
    assert commentary_numbers_valid("India are now 145 for 2!", ball) is False


async def test_commentary_caches_by_facts_and_rejects_bad_llm_numbers(test_settings):
    _clear_commentary_cache()
    ball = _sample_ball()
    calls = {"count": 0}

    async def hallucinating_llm(prompt, settings, **kwargs):
        calls["count"] += 1
        return "What a shot! He reaches 100 in 35 balls!"

    line1, src1 = await generate_commentary(ball, test_settings, llm_fn=hallucinating_llm)
    assert src1 == "template"
    assert line1 == template_commentary(ball)
    assert calls["count"] == 1

    # Same ball facts hit cache without calling LLM again.
    line2, src2 = await generate_commentary(ball, test_settings, llm_fn=hallucinating_llm)
    assert src2 == "cache"
    assert line2 == line1
    assert calls["count"] == 1


async def test_commentary_falls_back_on_timeout_or_missing_key(test_settings):
    _clear_commentary_cache()
    ball = _sample_ball()

    async def timeout_llm(prompt, settings, **kwargs):
        return None

    line, source = await generate_commentary(ball, test_settings, llm_fn=timeout_llm)
    assert source == "template"
    assert line == template_commentary(ball)


async def test_ask_the_match_matches_scorecard_and_refuses_predictions(app_client, fake_db):
    _, client = app_client
    match_doc = build_match_doc("demo")

    # Seed 3 deterministic deliveries in cycle 1.
    balls = [
        {
            "matchId": "demo", "seq": 1, "cycle": 1, "innings": 1, "over": 1, "ball_in_over": 1,
            "over_label": "0.1", "batting_team": "IND", "bowling_team": "AUS",
            "batter": "R. Sharma", "bowler": "P. Cummins",
            "runs_off_bat": 4, "extra_type": None, "extra_runs": 0, "total_runs": 4,
            "is_legal": True, "is_wicket": False, "wicket_type": None, "label": "4",
            "description": "FOUR",
        },
        {
            "matchId": "demo", "seq": 2, "cycle": 1, "innings": 1, "over": 1, "ball_in_over": 2,
            "over_label": "0.2", "batting_team": "IND", "bowling_team": "AUS",
            "batter": "R. Sharma", "bowler": "P. Cummins",
            "runs_off_bat": 6, "extra_type": None, "extra_runs": 0, "total_runs": 6,
            "is_legal": True, "is_wicket": False, "wicket_type": None, "label": "6",
            "description": "SIX",
        },
        {
            "matchId": "demo", "seq": 3, "cycle": 1, "innings": 1, "over": 1, "ball_in_over": 3,
            "over_label": "0.3", "batting_team": "IND", "bowling_team": "AUS",
            "batter": "R. Sharma", "bowler": "P. Cummins",
            "runs_off_bat": 0, "extra_type": None, "extra_runs": 0, "total_runs": 0,
            "is_legal": True, "is_wicket": True, "wicket_type": "bowled", "label": "W",
            "description": "OUT",
        },
    ]
    for b in balls:
        await fake_db.balls.insert_one(b)

    # No LLM key configured -> keyword fallback handles everything accurately.
    r_score = await client.post("/api/matches/demo/ask", json={"question": "What is the score?"})
    assert r_score.status_code == 200
    assert "10/1" in r_score.json()["answer"] and "0.3 ov" in r_score.json()["answer"]

    r_top = await client.post("/api/matches/demo/ask", json={"question": "Who is the top scorer?"})
    assert "R. Sharma" in r_top.json()["answer"] and "10 run(s)" in r_top.json()["answer"]

    r_batter = await client.post("/api/matches/demo/ask", json={"question": "How many runs did Sharma score?"})
    assert "R. Sharma" in r_batter.json()["answer"] and "10 run(s)" in r_batter.json()["answer"]

    r_wkts = await client.post("/api/matches/demo/ask", json={"question": "How many wickets for Cummins?"})
    assert "P. Cummins" in r_wkts.json()["answer"] and "1 wicket(s)" in r_wkts.json()["answer"]

    r_fours = await client.post("/api/matches/demo/ask", json={"question": "How many fours?"})
    assert "1 four(s)" in r_fours.json()["answer"]

    r_sixes = await client.post("/api/matches/demo/ask", json={"question": "How many sixes?"})
    assert "1 six(es)" in r_sixes.json()["answer"]

    r_rr = await client.post("/api/matches/demo/ask", json={"question": "What is the run rate?"})
    assert "20.00" in r_rr.json()["answer"]

    r_last = await client.post("/api/matches/demo/ask", json={"question": "What happened in the last over?"})
    assert "10 run(s)" in r_last.json()["answer"] and "1 wicket(s)" in r_last.json()["answer"]

    # Refusal for non-data questions.
    r_refuse = await client.post("/api/matches/demo/ask", json={"question": "Who will win?"})
    assert r_refuse.status_code == 200
    assert "only answer factual" in r_refuse.json()["answer"].lower()
    assert build_answer_from_data("unknown", None, match_doc, balls) == r_refuse.json()["answer"]
