"""Read-only, cached Sportmonks Cricket API v2.0 routes with scorecard, AI commentary & Ask."""

import re
import time

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.ai import REFUSAL_ANSWER, classify_intent, generate_commentary
from app.llm import generate_text
from app.scoring import compute_run_rate, format_overs

router = APIRouter(prefix="/api/real", tags=["real-cricket"])

SPORTMONKS_BASE = "https://cricket.sportmonks.com/api/v2.0"
CACHE_TTL_SECONDS = 20.0

_cache: dict[str, tuple[float, dict]] = {}


class RealAskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=300)


class RealCommentaryRequest(BaseModel):
    limit: int = Field(default=6, ge=1, le=20)


def _clear_cache() -> None:
    _cache.clear()


def _get_cached(key: str) -> dict | None:
    entry = _cache.get(key)
    if entry is None:
        return None
    expires_at, data = entry
    if time.monotonic() >= expires_at:
        _cache.pop(key, None)
        return None
    return data


def _set_cached(key: str, data: dict) -> None:
    _cache[key] = (time.monotonic() + CACHE_TTL_SECONDS, data)


def _format_team(team: dict | None, fallback: str) -> dict:
    if not team:
        return {"id": None, "name": fallback, "code": fallback[:3].upper(), "image_path": None}
    return {
        "id": team.get("id"),
        "name": team.get("name") or fallback,
        "code": team.get("code") or (team.get("name") or fallback)[:3].upper(),
        "image_path": team.get("image_path"),
    }


def _parse_inning_num(scoreboard: str | None) -> int:
    if not scoreboard:
        return 1
    m = re.search(r"(\d+)", str(scoreboard))
    return int(m.group(1)) if m else 1


def _parse_over_num(ball_val) -> int:
    """Sportmonks 'ball' is like 5.4 (meaning over 6, ball 4). Over numbers start at 1."""
    try:
        whole = int(float(ball_val))
        return whole + 1
    except (TypeError, ValueError):
        return 1


def _parse_ball_in_over(ball_val) -> int:
    try:
        s = f"{float(ball_val):.1f}"
        return max(1, int(s.split(".")[1]))
    except (TypeError, ValueError, IndexError):
        return 1


def _format_fixture_summary(f: dict) -> dict:
    local = _format_team(f.get("localteam"), "Team A")
    visitor = _format_team(f.get("visitorteam"), "Team B")
    team_names = {local["id"]: local["code"], visitor["id"]: visitor["code"]}

    runs = []
    for r in f.get("runs") or []:
        overs_val = r.get("overs", 0)
        try:
            parts = str(overs_val).split(".")
            legal_balls = int(parts[0]) * 6 + (int(parts[1]) if len(parts) > 1 else 0)
        except ValueError:
            legal_balls = 0
        score = int(r.get("score", 0) or 0)
        runs.append(
            {
                "inning": r.get("inning"),
                "team": team_names.get(r.get("team_id"), f"Team {r.get('team_id')}"),
                "score": score,
                "wickets": int(r.get("wickets", 0) or 0),
                "overs": overs_val,
                "legal_balls": legal_balls,
                "run_rate": compute_run_rate(score, legal_balls),
            }
        )
    runs.sort(key=lambda x: x["inning"] or 0)

    return {
        "id": f.get("id"),
        "title": f"{local['code']} vs {visitor['code']}",
        "type": f.get("type"),
        "status": f.get("status"),
        "note": f.get("note") or "",
        "starting_at": f.get("starting_at"),
        "localteam": local,
        "visitorteam": visitor,
        "runs": runs,
    }


def _format_ball(b: dict) -> dict:
    score = b.get("score") or {}
    batter = b.get("batsman") or {}
    bowler = b.get("bowler") or {}
    team = b.get("team") or {}
    name = score.get("name") or str(score.get("runs", 0))
    low = name.lower()
    runs_val = int(score.get("runs", 0) or 0)
    is_legal = bool(score.get("ball", True)) and "wide" not in low and "no ball" not in low
    extra_type = None
    extra_runs = 0
    if "wide" in low:
        extra_type = "wide"
        extra_runs = max(1, runs_val)
    elif "no ball" in low:
        extra_type = "noball"
        extra_runs = 1
    elif "leg bye" in low:
        extra_type = "legbye"
        extra_runs = runs_val
    elif "bye" in low:
        extra_type = "bye"
        extra_runs = runs_val

    runs_off_bat = 0 if extra_type in ("wide", "bye", "legbye") else max(0, runs_val - extra_runs)
    ball_val = b.get("ball")
    inn_num = _parse_inning_num(b.get("scoreboard"))
    over_num = _parse_over_num(ball_val)
    ball_in_over = _parse_ball_in_over(ball_val)

    return {
        "id": b.get("id"),
        "ball": ball_val,
        "scoreboard": b.get("scoreboard"),
        "innings": inn_num,
        "over": over_num,
        "ball_in_over": ball_in_over,
        "team": team.get("code") or team.get("name") or "",
        "batting_team": team.get("code") or team.get("name") or "",
        "bowling_team": "",
        "batter": batter.get("fullname") or batter.get("lastname") or "Batter",
        "bowler": bowler.get("fullname") or bowler.get("lastname") or "Bowler",
        "score_name": name,
        "runs": runs_val,
        "runs_off_bat": runs_off_bat,
        "extra_type": extra_type,
        "extra_runs": extra_runs,
        "total_runs": runs_val,
        "is_legal": is_legal,
        "is_wicket": bool(score.get("is_wicket", False)),
        "wicket_type": name if score.get("is_wicket") else None,
        "four": bool(score.get("four", False)),
        "six": bool(score.get("six", False)),
    }


def build_real_scorecard(formatted_balls: list[dict]) -> list[dict]:
    """Build per-innings batting & bowling tables from normalized Sportmonks balls."""
    by_inn: dict[int, dict] = {}
    for b in formatted_balls:
        inn = b["innings"]
        entry = by_inn.setdefault(
            inn,
            {
                "innings": inn,
                "team": b["team"],
                "runs": 0,
                "wickets": 0,
                "fours": 0,
                "sixes": 0,
                "legal_balls": 0,
                "batters": {},
                "bowlers": {},
            },
        )
        entry["runs"] += b["total_runs"]
        if b["team"]:
            entry["team"] = b["team"]
        if b["is_legal"]:
            entry["legal_balls"] += 1
        if b["four"]:
            entry["fours"] += 1
        if b["six"]:
            entry["sixes"] += 1
        if b["is_wicket"]:
            entry["wickets"] += 1

        bt = entry["batters"].setdefault(
            b["batter"],
            {"name": b["batter"], "runs": 0, "balls": 0, "fours": 0, "sixes": 0, "out": False},
        )
        bt["runs"] += b["runs_off_bat"]
        if b["extra_type"] != "wide":
            bt["balls"] += 1
        if b["four"]:
            bt["fours"] += 1
        if b["six"]:
            bt["sixes"] += 1
        if b["is_wicket"]:
            bt["out"] = True

        bw = entry["bowlers"].setdefault(
            b["bowler"],
            {"name": b["bowler"], "legal_balls": 0, "runs": 0, "wickets": 0},
        )
        if b["extra_type"] not in ("bye", "legbye"):
            bw["runs"] += b["total_runs"]
        if b["is_legal"]:
            bw["legal_balls"] += 1
        if b["is_wicket"] and "run out" not in (b["score_name"] or "").lower():
            bw["wickets"] += 1

    result = []
    for inn_num in sorted(by_inn.keys()):
        d = by_inn[inn_num]
        batters = []
        for bt in d["batters"].values():
            sr = round((bt["runs"] * 100) / bt["balls"], 1) if bt["balls"] > 0 else 0.0
            batters.append({**bt, "strike_rate": sr})
        bowlers = []
        for bw in d["bowlers"].values():
            bowlers.append(
                {
                    **bw,
                    "overs": format_overs(bw["legal_balls"]),
                    "economy": compute_run_rate(bw["runs"], bw["legal_balls"]),
                }
            )
        result.append(
            {
                "innings": inn_num,
                "team": d["team"],
                "runs": d["runs"],
                "wickets": d["wickets"],
                "fours": d["fours"],
                "sixes": d["sixes"],
                "overs": format_overs(d["legal_balls"]),
                "run_rate": compute_run_rate(d["runs"], d["legal_balls"]),
                "batters": batters,
                "bowlers": bowlers,
            }
        )
    return result


async def _sportmonks_get(path: str, params: dict, token: str) -> dict:
    query = {**params, "api_token": token}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{SPORTMONKS_BASE}/{path}", params=query)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not reach Sportmonks API") from exc

    if resp.status_code in (401, 403):
        raise HTTPException(
            status_code=502,
            detail="Sportmonks API token was rejected or trial has expired",
        )
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=f"Sportmonks API error ({resp.status_code})",
        )
    return resp.json()


async def fetch_normalized_real_fixture(fixture_id: int, settings) -> dict:
    """Return cached normalized real match data including all balls & scorecard."""
    token = settings.sportmonks_api_token
    if not token:
        raise HTTPException(status_code=503, detail="SPORTMONKS_API_TOKEN is not set")

    cache_key = f"fixture_full:{fixture_id}"
    cached = _get_cached(cache_key)
    if cached is not None:
        return cached

    payload = await _sportmonks_get(
        f"fixtures/{fixture_id}",
        {"include": "localteam,visitorteam,runs,balls"},
        token,
    )
    data = payload.get("data")
    if not data:
        raise HTTPException(status_code=404, detail="Fixture not found")

    summary = _format_fixture_summary(data)
    all_balls = [_format_ball(b) for b in (data.get("balls") or [])]
    scorecard = build_real_scorecard(all_balls)

    # Determine open prediction target for this real match (over numbers start at 1).
    open_target = None
    if all_balls:
        last_b = all_balls[-1]
        inn = last_b["innings"]
        max_ov = max(b["over"] for b in all_balls if b["innings"] == inn)
        if inn == 1 and len(scorecard) == 1:
            open_target = {"innings": 1, "over": max_ov + 1}
        elif inn >= 2:
            open_target = {"innings": inn, "over": max_ov + 1}
    else:
        open_target = {"innings": 1, "over": 1}

    result = {
        "match": summary,
        "all_balls": all_balls,
        "scorecard": scorecard,
        "open_target": open_target,
        "total_balls": len(all_balls),
        "cached_seconds": int(CACHE_TTL_SECONDS),
    }
    _set_cached(cache_key, result)
    return result


@router.get("/livescores")
async def get_real_livescores(request: Request):
    """Return live real-world matches from Sportmonks (cached 20s)."""
    token = request.app.state.settings.sportmonks_api_token
    if not token:
        return {"configured": False, "matches": [], "message": "SPORTMONKS_API_TOKEN is not set."}

    cached = _get_cached("livescores")
    if cached is not None:
        return cached

    payload = await _sportmonks_get(
        "livescores",
        {"include": "localteam,visitorteam,runs"},
        token,
    )
    matches = [_format_fixture_summary(f) for f in (payload.get("data") or [])]
    result = {
        "configured": True,
        "matches": matches,
        "cached_seconds": int(CACHE_TTL_SECONDS),
    }
    _set_cached("livescores", result)
    return result


@router.get("/fixtures/{fixture_id}")
async def get_real_fixture(fixture_id: int, request: Request):
    """Return a real-world match scorecard + latest 30 balls from Sportmonks (cached 20s)."""
    full = await fetch_normalized_real_fixture(fixture_id, request.app.state.settings)
    recent_balls = list(reversed(full["all_balls"][-30:]))
    return {
        "match": full["match"],
        "balls": recent_balls,
        "scorecard": full["scorecard"],
        "open_target": full["open_target"],
        "total_balls": full["total_balls"],
        "cached_seconds": full["cached_seconds"],
    }


@router.post("/fixtures/{fixture_id}/commentary")
async def get_real_commentary(
    fixture_id: int,
    body: RealCommentaryRequest,
    request: Request,
):
    """Generate guarded one-line AI commentary for the latest deliveries of a real match."""
    full = await fetch_normalized_real_fixture(fixture_id, request.app.state.settings)
    recent = list(reversed(full["all_balls"][-body.limit :]))
    llm_fn = getattr(request.app.state, "llm_fn", generate_text)
    commentary = {}
    for ball in recent:
        text, source = await generate_commentary(
            ball, request.app.state.settings, llm_fn=llm_fn
        )
        commentary[str(ball["id"])] = {"text": text, "source": source}
    return {"fixture_id": fixture_id, "commentary": commentary}


@router.post("/fixtures/{fixture_id}/ask")
async def ask_real_fixture(fixture_id: int, body: RealAskRequest, request: Request):
    """Answer factual questions strictly from real Sportmonks match data."""
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question cannot be empty")

    full = await fetch_normalized_real_fixture(fixture_id, request.app.state.settings)
    all_balls = full["all_balls"]
    scorecard = full["scorecard"]
    runs_summary = full["match"].get("runs") or []

    batters = sorted({b["batter"] for b in all_balls})
    bowlers = sorted({b["bowler"] for b in all_balls})

    llm_fn = getattr(request.app.state, "llm_fn", generate_text)
    intent, player = await classify_intent(
        question, batters, bowlers, request.app.state.settings, llm_fn=llm_fn
    )

    if intent == "unknown":
        return {"answer": REFUSAL_ANSWER}
    if not all_balls and not runs_summary:
        return {"answer": "No live deliveries are available for this match yet."}

    if intent == "score":
        parts = [
            f"{r['team']} {r['score']}/{r['wickets']} ({r['overs']} ov)"
            for r in runs_summary
        ]
        note = full["match"].get("note")
        text = "Current score: " + (" | ".join(parts) if parts else "unavailable") + "."
        if note:
            text += f" {note}."
        return {"answer": text}

    if intent == "run_rate" and runs_summary:
        cur = runs_summary[-1]
        return {
            "answer": (
                f"{cur['team']}'s current run rate is {cur['run_rate']:.2f} "
                f"({cur['score']}/{cur['wickets']} in {cur['overs']} ov)."
            )
        }

    if intent == "fours":
        total = sum(inn["fours"] for inn in scorecard)
        return {"answer": f"There have been {total} four(s) hit in this match."}

    if intent == "sixes":
        total = sum(inn["sixes"] for inn in scorecard)
        return {"answer": f"There have been {total} six(es) hit in this match."}

    if intent == "top_scorer":
        all_bt = [bt for inn in scorecard for bt in inn["batters"]]
        if not all_bt:
            return {"answer": "No batting stats are available yet."}
        top = max(all_bt, key=lambda x: (x["runs"], -x["balls"]))
        return {
            "answer": f"The top scorer is {top['name']} with {top['runs']} run(s) off {top['balls']} ball(s)."
        }

    if intent == "batter_runs":
        all_bt = [bt for inn in scorecard for bt in inn["batters"]]
        if not player:
            return {"answer": "Please name a batter so I can look up their runs."}
        found = next((x for x in all_bt if x["name"].lower() == player.lower()), None)
        if not found:
            return {"answer": f"{player} has not batted yet in this match."}
        return {
            "answer": f"{found['name']} has scored {found['runs']} run(s) off {found['balls']} ball(s)."
        }

    if intent == "bowler_wickets":
        all_bw = [bw for inn in scorecard for bw in inn["bowlers"]]
        if not all_bw:
            return {"answer": "No bowling stats are available yet."}
        if not player:
            top_bw = max(all_bw, key=lambda x: (x["wickets"], -x["runs"]))
            return {
                "answer": (
                    f"Leading wicket-taker is {top_bw['name']} with "
                    f"{top_bw['wickets']} wicket(s) for {top_bw['runs']} run(s) in {top_bw['overs']} ov."
                )
            }
        found = next((x for x in all_bw if x["name"].lower() == player.lower()), None)
        if not found:
            return {"answer": f"{player} has not bowled yet in this match."}
        return {
            "answer": (
                f"{found['name']} has taken {found['wickets']} wicket(s) "
                f"for {found['runs']} run(s) in {found['overs']} ov."
            )
        }

    if intent == "last_over" and all_balls:
        last_inn = all_balls[-1]["innings"]
        last_over = all_balls[-1]["over"]
        ov_balls = [b for b in all_balls if b["innings"] == last_inn and b["over"] == last_over]
        runs = sum(b["total_runs"] for b in ov_balls)
        wkts = sum(1 for b in ov_balls if b["is_wicket"])
        chips = ", ".join(
            "W" if b["is_wicket"] else ("6" if b["six"] else ("4" if b["four"] else str(b["runs"])))
            for b in ov_balls
        )
        return {
            "answer": (
                f"Innings {last_inn}, Over {last_over}: {runs} run(s), {wkts} wicket(s) [{chips}]."
            )
        }

    return {"answer": REFUSAL_ANSWER}
