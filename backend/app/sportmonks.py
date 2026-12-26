"""Read-only, cached Sportmonks Cricket API v2.0 routes for real live scores."""

import time

import httpx
from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/real", tags=["real-cricket"])

SPORTMONKS_BASE = "https://cricket.sportmonks.com/api/v2.0"
CACHE_TTL_SECONDS = 20.0

_cache: dict[str, tuple[float, dict]] = {}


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


def _format_fixture_summary(f: dict) -> dict:
    local = _format_team(f.get("localteam"), "Team A")
    visitor = _format_team(f.get("visitorteam"), "Team B")
    team_names = {local["id"]: local["code"], visitor["id"]: visitor["code"]}

    runs = []
    for r in f.get("runs") or []:
        runs.append(
            {
                "inning": r.get("inning"),
                "team": team_names.get(r.get("team_id"), f"Team {r.get('team_id')}"),
                "score": r.get("score", 0),
                "wickets": r.get("wickets", 0),
                "overs": r.get("overs", 0),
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
    return {
        "id": b.get("id"),
        "ball": b.get("ball"),
        "scoreboard": b.get("scoreboard"),
        "team": team.get("code") or team.get("name") or "",
        "batter": batter.get("fullname") or batter.get("lastname") or "Batter",
        "bowler": bowler.get("fullname") or bowler.get("lastname") or "Bowler",
        "score_name": score.get("name") or str(score.get("runs", 0)),
        "runs": int(score.get("runs", 0) or 0),
        "is_wicket": bool(score.get("is_wicket", False)),
        "four": bool(score.get("four", False)),
        "six": bool(score.get("six", False)),
    }


async def _sportmonks_get(path: str, params: dict, token: str) -> dict:
    query = {**params, "api_token": token}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{SPORTMONKS_BASE}/{path}", params=query)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not reach Sportmonks API") from exc

    if resp.status_code == 401 or resp.status_code == 403:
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
    token = request.app.state.settings.sportmonks_api_token
    if not token:
        raise HTTPException(status_code=503, detail="SPORTMONKS_API_TOKEN is not set")

    cache_key = f"fixture:{fixture_id}"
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
    raw_balls = data.get("balls") or []
    recent_balls = [_format_ball(b) for b in reversed(raw_balls[-30:])]
    result = {
        "match": summary,
        "balls": recent_balls,
        "total_balls": len(raw_balls),
        "cached_seconds": int(CACHE_TTL_SECONDS),
    }
    _set_cached(cache_key, result)
    return result
