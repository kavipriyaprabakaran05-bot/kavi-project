from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.security import require_admin
from app.simulator import (
    build_match_summary,
    ensure_match_exists,
    serialize_ball,
    simulate_next_ball,
)

router = APIRouter(prefix="/api/matches", tags=["matches"])


@router.get("")
async def list_matches(request: Request):
    """Return all matches with their live current-cycle scorecard."""
    db = request.app.state.db
    cursor = db.matches.find(
        {
            "matchId": {"$exists": True},
            "team_a": {"$exists": True},
            "team_b": {"$exists": True},
        }
    )
    docs = [doc async for doc in cursor]
    matches = [await build_match_summary(db, doc) for doc in docs]
    return {"matches": matches}


@router.get("/{match_id}/balls")
async def get_balls(
    match_id: str,
    request: Request,
    since: int = Query(default=0, ge=0),
):
    """Return every delivery for this match with seq > since, ordered by seq."""
    db = request.app.state.db
    cursor = db.balls.find(
        {
            "matchId": match_id,
            "cycle": {"$exists": True},
            "seq": {"$gt": since},
        }
    ).sort("seq", 1)
    balls = [serialize_ball(doc) async for doc in cursor]
    return {"balls": balls}


@router.post("/{match_id}/simulate", status_code=status.HTTP_201_CREATED)
async def admin_simulate_ball(
    match_id: str,
    request: Request,
    _admin: dict = Depends(require_admin),
):
    """Admin-only endpoint to immediately simulate and store the next delivery."""
    db = request.app.state.db
    if not match_id.strip():
        raise HTTPException(status_code=400, detail="Invalid match id")
    ball = await simulate_next_ball(
        db,
        match_id,
        on_ball_saved=getattr(request.app.state, "on_ball_saved", None),
    )
    match_doc = await ensure_match_exists(db, match_id)
    summary = await build_match_summary(db, match_doc)
    return {"ball": ball, "match": summary}
