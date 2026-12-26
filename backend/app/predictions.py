"""Next-over predictions, lock enforcement, idempotent scoring, and live leaderboard."""

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from app.scoring import compute_scorecard
from app.security import get_current_user
from app.simulator import ensure_match_exists, load_cycle_balls

router = APIRouter(prefix="/api/matches", tags=["predictions"])

BUCKETS = ("0-5", "6-10", "11+")


class PredictionRequest(BaseModel):
    innings: int = Field(ge=1, le=2)
    over: int = Field(ge=1)
    bucket: Literal["0-5", "6-10", "11+"]


def runs_to_bucket(runs: int) -> str:
    if runs <= 5:
        return "0-5"
    if runs <= 10:
        return "6-10"
    return "11+"


def score_prediction(predicted_bucket: str, actual_bucket: str) -> int:
    """Exact bucket = 10 pts, adjacent bucket = 3 pts, otherwise 0 pts."""
    pi = BUCKETS.index(predicted_bucket)
    ai = BUCKETS.index(actual_bucket)
    diff = abs(pi - ai)
    if diff == 0:
        return 10
    if diff == 1:
        return 3
    return 0


def get_open_prediction_target(match_meta: dict, cycle_balls: list[dict]) -> tuple[int, int] | None:
    """Return the single (innings, over) open for prediction, or None if all overs locked.

    Over numbers start at 1. Fans can predict the NEXT over only; once an over's
    first delivery (even a wide/no-ball) is recorded, it is locked.
    """
    max_overs = int(match_meta.get("max_overs", 5))
    card = compute_scorecard(match_meta, cycle_balls)
    inn1 = card["innings_scores"][0]
    inn2 = card["innings_scores"][1] if len(card["innings_scores"]) > 1 else None

    inn1_balls = [b for b in cycle_balls if int(b.get("innings", 1)) == 1]
    inn2_balls = [b for b in cycle_balls if int(b.get("innings", 1)) == 2]

    if not inn1_balls:
        return (1, 1)

    if not inn2_balls:
        highest_inn1_over = max(int(b.get("over", 1)) for b in inn1_balls)
        if not inn1["ended"] and highest_inn1_over < max_overs:
            return (1, highest_inn1_over + 1)
        return (2, 1)

    highest_inn2_over = max(int(b.get("over", 1)) for b in inn2_balls)
    if inn2 is not None and not inn2["ended"] and highest_inn2_over < max_overs:
        return (2, highest_inn2_over + 1)
    return None


def completed_over_runs(match_meta: dict, cycle_balls: list[dict]) -> dict[tuple[int, int], int]:
    """Return {(innings, over): total_runs_including_extras} for every finished over."""
    card = compute_scorecard(match_meta, cycle_balls)
    inn_map = {inn["innings"]: inn for inn in card["innings_scores"]}
    grouped: dict[tuple[int, int], list[dict]] = {}
    for b in cycle_balls:
        key = (int(b.get("innings", 1)), int(b.get("over", 1)))
        grouped.setdefault(key, []).append(b)

    finished: dict[tuple[int, int], int] = {}
    for (inn_num, over_num), over_balls in grouped.items():
        legal_count = sum(1 for b in over_balls if b.get("is_legal", True))
        inn_state = inn_map.get(inn_num)
        inn_ended = bool(inn_state and inn_state["ended"])
        max_over_in_inn = max(
            (ov for (i, ov) in grouped if i == inn_num),
            default=over_num,
        )
        # Over is done when 6 legal balls are bowled, OR innings ended on this over.
        if legal_count >= 6 or (inn_ended and over_num == max_over_in_inn):
            finished[(inn_num, over_num)] = sum(int(b.get("total_runs", 0)) for b in over_balls)
    return finished


async def score_completed_overs(db, match_doc: dict, cycle_balls: list[dict]) -> int:
    """Idempotently award points for any newly completed overs in the current cycle."""
    match_id = match_doc["matchId"]
    cycle = int(match_doc.get("cycle", 1))
    finished = completed_over_runs(match_doc, cycle_balls)
    if not finished:
        return 0

    cursor = db.predictions.find(
        {"matchId": match_id, "cycle": cycle, "scored": False}
    )
    unscored = [doc async for doc in cursor]
    updated_count = 0

    for pred in unscored:
        key = (int(pred["innings"]), int(pred["over"]))
        if key not in finished:
            continue
        actual_runs = finished[key]
        actual_bucket = runs_to_bucket(actual_runs)
        points = score_prediction(pred["bucket"], actual_bucket)

        # Atomic filter on scored=False guarantees points are never double-awarded.
        res = await db.predictions.update_one(
            {"_id": pred["_id"], "scored": False},
            {
                "$set": {
                    "scored": True,
                    "actual_runs": actual_runs,
                    "actual_bucket": actual_bucket,
                    "points": points,
                    "scored_at": datetime.now(timezone.utc),
                }
            },
        )
        if res.modified_count == 1:
            updated_count += 1

    return updated_count


def _serialize_prediction(doc: dict) -> dict:
    return {
        "id": str(doc["_id"]),
        "matchId": doc["matchId"],
        "cycle": int(doc["cycle"]),
        "innings": int(doc["innings"]),
        "over": int(doc["over"]),
        "bucket": doc["bucket"],
        "scored": bool(doc.get("scored", False)),
        "points": int(doc.get("points", 0)),
        "actual_runs": doc.get("actual_runs"),
        "actual_bucket": doc.get("actual_bucket"),
    }


async def _resolve_match_context(db, match_id: str, settings):
    """Return (cycle, open_target, finished_over_runs) for either demo or real-{fixture_id}."""
    if match_id.startswith("real-"):
        raw_id = match_id[5:]
        if not raw_id.isdigit():
            raise HTTPException(status_code=400, detail="Invalid real match id")
        from app.sportmonks import fetch_normalized_real_fixture

        full = await fetch_normalized_real_fixture(int(raw_id), settings)
        all_balls = full["all_balls"]
        open_t = full["open_target"]
        open_tuple = (int(open_t["innings"]), int(open_t["over"])) if open_t else None

        grouped: dict[tuple[int, int], list[dict]] = {}
        for b in all_balls:
            key = (int(b["innings"]), int(b["over"]))
            grouped.setdefault(key, []).append(b)

        finished: dict[tuple[int, int], int] = {}
        for (inn_num, over_num), over_balls in grouped.items():
            legal_count = sum(1 for b in over_balls if b.get("is_legal", True))
            if legal_count >= 6:
                finished[(inn_num, over_num)] = sum(
                    int(b.get("total_runs", 0)) for b in over_balls
                )
        return 1, open_tuple, finished

    match_doc = await ensure_match_exists(db, match_id)
    cycle = int(match_doc.get("cycle", 1))
    cycle_balls = await load_cycle_balls(db, match_id, cycle)
    return (
        cycle,
        get_open_prediction_target(match_doc, cycle_balls),
        completed_over_runs(match_doc, cycle_balls),
    )


async def _score_finished_overs(
    db, match_id: str, cycle: int, finished: dict[tuple[int, int], int]
) -> int:
    if not finished:
        return 0
    cursor = db.predictions.find(
        {"matchId": match_id, "cycle": cycle, "scored": False}
    )
    unscored = [doc async for doc in cursor]
    updated_count = 0
    for pred in unscored:
        key = (int(pred["innings"]), int(pred["over"]))
        if key not in finished:
            continue
        actual_runs = finished[key]
        actual_bucket = runs_to_bucket(actual_runs)
        points = score_prediction(pred["bucket"], actual_bucket)
        res = await db.predictions.update_one(
            {"_id": pred["_id"], "scored": False},
            {
                "$set": {
                    "scored": True,
                    "actual_runs": actual_runs,
                    "actual_bucket": actual_bucket,
                    "points": points,
                    "scored_at": datetime.now(timezone.utc),
                }
            },
        )
        if res.modified_count == 1:
            updated_count += 1
    return updated_count


@router.post("/{match_id}/predictions", status_code=status.HTTP_201_CREATED)
async def create_prediction(
    match_id: str,
    body: PredictionRequest,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Submit a next-over run bucket prediction. Locked or duplicate over -> 409."""
    db = request.app.state.db
    cycle, open_target, _ = await _resolve_match_context(
        db, match_id, request.app.state.settings
    )
    if open_target is None or (body.innings, body.over) != open_target:
        msg = (
            "No upcoming over is currently open for predictions."
            if open_target is None
            else f"Over is locked or invalid. Predict innings {open_target[0]}, over {open_target[1]} only."
        )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=msg)

    doc = {
        "userId": str(user["_id"]),
        "userName": user.get("name") or user["email"],
        "matchId": match_id,
        "cycle": cycle,
        "innings": body.innings,
        "over": body.over,
        "bucket": body.bucket,
        "scored": False,
        "points": 0,
        "actual_runs": None,
        "actual_bucket": None,
        "created_at": datetime.now(timezone.utc),
    }
    try:
        res = await db.predictions.insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already submitted a prediction for this over.",
        )
    doc["_id"] = res.inserted_id
    return {"prediction": _serialize_prediction(doc)}


@router.get("/{match_id}/predictions/me")
async def get_my_predictions(
    match_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """Return the signed-in user's predictions for the current cycle and open target."""
    db = request.app.state.db
    cycle, open_target, finished = await _resolve_match_context(
        db, match_id, request.app.state.settings
    )
    await _score_finished_overs(db, match_id, cycle, finished)

    cursor = db.predictions.find(
        {"matchId": match_id, "cycle": cycle, "userId": str(user["_id"])}
    )
    preds = [_serialize_prediction(doc) async for doc in cursor]
    preds.sort(key=lambda p: (p["innings"], p["over"]), reverse=True)
    return {
        "matchId": match_id,
        "cycle": cycle,
        "open_target": (
            {"innings": open_target[0], "over": open_target[1]} if open_target else None
        ),
        "predictions": preds,
    }


@router.get("/{match_id}/leaderboard")
async def get_leaderboard(match_id: str, request: Request):
    """Return the live prediction leaderboard for the current match cycle."""
    db = request.app.state.db
    cycle, open_target, finished = await _resolve_match_context(
        db, match_id, request.app.state.settings
    )
    await _score_finished_overs(db, match_id, cycle, finished)

    cursor = db.predictions.find({"matchId": match_id, "cycle": cycle})
    totals: dict[str, dict] = {}
    async for doc in cursor:
        uid = doc["userId"]
        entry = totals.setdefault(
            uid,
            {
                "userId": uid,
                "name": doc.get("userName") or "Fan",
                "points": 0,
                "predictions": 0,
                "exact": 0,
            },
        )
        entry["predictions"] += 1
        if doc.get("scored"):
            pts = int(doc.get("points", 0))
            entry["points"] += pts
            if pts == 10:
                entry["exact"] += 1

    ranked = sorted(
        totals.values(),
        key=lambda e: (-e["points"], -e["exact"], e["name"].lower()),
    )
    for idx, row in enumerate(ranked, start=1):
        row["rank"] = idx

    return {
        "matchId": match_id,
        "cycle": cycle,
        "open_target": (
            {"innings": open_target[0], "over": open_target[1]} if open_target else None
        ),
        "leaderboard": ranked,
    }
