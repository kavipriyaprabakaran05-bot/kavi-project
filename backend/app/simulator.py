"""Match simulator for the endless 'demo' match and admin-triggered deliveries."""

import asyncio
import logging
import random
from datetime import datetime, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.db import next_seq, sync_seq_counter
from app.scoring import (
    compute_scorecard,
    format_ball_label,
    is_legal_delivery,
    next_innings_state_for_simulator,
    over_number_for_ball,
    total_runs_on_ball,
)

logger = logging.getLogger(__name__)

DEMO_MATCH_ID = "demo"
SIMULATOR_INTERVAL_SECONDS = 2.0  # Always <= 3s, including cycle/innings transitions

DEFAULT_TEAM_A = {
    "code": "IND",
    "name": "India",
    "batters": [
        "R. Sharma",
        "V. Kohli",
        "S. Gill",
        "S. Yadav",
        "H. Pandya",
        "R. Pant",
        "R. Jadeja",
        "A. Patel",
        "K. Yadav",
        "J. Bumrah",
        "M. Siraj",
    ],
    "bowlers": ["J. Bumrah", "M. Siraj", "H. Pandya", "R. Jadeja", "K. Yadav"],
}

DEFAULT_TEAM_B = {
    "code": "AUS",
    "name": "Australia",
    "batters": [
        "T. Head",
        "M. Marsh",
        "S. Smith",
        "G. Maxwell",
        "M. Stoinis",
        "T. David",
        "J. Inglis",
        "P. Cummins",
        "M. Starc",
        "A. Zampa",
        "J. Hazlewood",
    ],
    "bowlers": ["P. Cummins", "M. Starc", "J. Hazlewood", "A. Zampa", "G. Maxwell"],
}

# Weighted delivery outcomes for realistic T20-style scoring.
_OUTCOME_POOL = [
    {"runs_off_bat": 0, "extra_type": None, "extra_runs": 0, "is_wicket": False, "wicket_type": None, "w": 24},
    {"runs_off_bat": 1, "extra_type": None, "extra_runs": 0, "is_wicket": False, "wicket_type": None, "w": 28},
    {"runs_off_bat": 2, "extra_type": None, "extra_runs": 0, "is_wicket": False, "wicket_type": None, "w": 11},
    {"runs_off_bat": 3, "extra_type": None, "extra_runs": 0, "is_wicket": False, "wicket_type": None, "w": 2},
    {"runs_off_bat": 4, "extra_type": None, "extra_runs": 0, "is_wicket": False, "wicket_type": None, "w": 12},
    {"runs_off_bat": 6, "extra_type": None, "extra_runs": 0, "is_wicket": False, "wicket_type": None, "w": 7},
    {"runs_off_bat": 0, "extra_type": "wide", "extra_runs": 1, "is_wicket": False, "wicket_type": None, "w": 4},
    {"runs_off_bat": 0, "extra_type": "noball", "extra_runs": 1, "is_wicket": False, "wicket_type": None, "w": 2},
    {"runs_off_bat": 4, "extra_type": "noball", "extra_runs": 1, "is_wicket": False, "wicket_type": None, "w": 1},
    {"runs_off_bat": 0, "extra_type": "bye", "extra_runs": 1, "is_wicket": False, "wicket_type": None, "w": 2},
    {"runs_off_bat": 0, "extra_type": "legbye", "extra_runs": 1, "is_wicket": False, "wicket_type": None, "w": 2},
    {"runs_off_bat": 0, "extra_type": None, "extra_runs": 0, "is_wicket": True, "wicket_type": "caught", "w": 3},
    {"runs_off_bat": 0, "extra_type": None, "extra_runs": 0, "is_wicket": True, "wicket_type": "bowled", "w": 2},
    {"runs_off_bat": 0, "extra_type": None, "extra_runs": 0, "is_wicket": True, "wicket_type": "lbw", "w": 1},
]
_OUTCOME_WEIGHTS = [o["w"] for o in _OUTCOME_POOL]

_match_locks: dict[str, asyncio.Lock] = {}


def _get_lock(match_id: str) -> asyncio.Lock:
    lock = _match_locks.get(match_id)
    if lock is None:
        lock = asyncio.Lock()
        _match_locks[match_id] = lock
    return lock


def build_match_doc(match_id: str) -> dict:
    title = "India vs Australia" if match_id == DEMO_MATCH_ID else f"Match {match_id}"
    return {
        "_id": match_id,
        "matchId": match_id,
        "title": title,
        "team_a": DEFAULT_TEAM_A,
        "team_b": DEFAULT_TEAM_B,
        "max_overs": 5,
        "max_wickets": 10,
        "cycle": 1,
        "created_at": datetime.now(timezone.utc),
    }


async def ensure_match_exists(db, match_id: str) -> dict:
    doc = await db.matches.find_one({"matchId": match_id})
    if doc is None:
        new_doc = build_match_doc(match_id)
        await db.matches.update_one(
            {"matchId": match_id},
            {"$setOnInsert": new_doc},
            upsert=True,
        )
        doc = await db.matches.find_one({"matchId": match_id})
    await sync_seq_counter(db, match_id)
    return doc


def _pick_random_outcome(rng: random.Random) -> dict:
    return rng.choices(_OUTCOME_POOL, weights=_OUTCOME_WEIGHTS, k=1)[0]


def _describe_ball(
    batter: str,
    bowler: str,
    runs_off_bat: int,
    extra_type: str | None,
    extra_runs: int,
    is_wicket: bool,
    wicket_type: str | None,
) -> str:
    if is_wicket:
        return f"OUT! {batter} {wicket_type or 'out'} b {bowler}"
    if extra_type == "wide":
        return f"Wide ball ({extra_runs} extra) from {bowler}"
    if extra_type == "noball":
        if runs_off_bat > 0:
            return f"No-ball! {batter} hits {runs_off_bat} off {bowler}"
        return f"No-ball from {bowler} (1 extra)"
    if extra_type == "bye":
        return f"{extra_runs} bye(s) — {bowler} to {batter}"
    if extra_type == "legbye":
        return f"{extra_runs} leg-bye(s) — {bowler} to {batter}"
    if runs_off_bat == 0:
        return f"Dot ball — {bowler} to {batter}"
    if runs_off_bat == 4:
        return f"FOUR! {batter} drives {bowler} to the boundary"
    if runs_off_bat == 6:
        return f"SIX! {batter} launches {bowler} over the ropes"
    return f"{runs_off_bat} run(s) — {batter} off {bowler}"


def serialize_ball(doc: dict) -> dict:
    ts = doc.get("timestamp")
    ts_iso = ts.isoformat() if isinstance(ts, datetime) else str(ts or "")
    return {
        "type": "ball",
        "matchId": doc["matchId"],
        "seq": int(doc["seq"]),
        "cycle": int(doc["cycle"]),
        "innings": int(doc["innings"]),
        "over": int(doc["over"]),
        "ball_in_over": int(doc["ball_in_over"]),
        "over_label": doc["over_label"],
        "batting_team": doc["batting_team"],
        "bowling_team": doc["bowling_team"],
        "batter": doc["batter"],
        "bowler": doc["bowler"],
        "runs_off_bat": int(doc["runs_off_bat"]),
        "extra_type": doc.get("extra_type"),
        "extra_runs": int(doc.get("extra_runs", 0)),
        "total_runs": int(doc["total_runs"]),
        "is_legal": bool(doc["is_legal"]),
        "is_wicket": bool(doc["is_wicket"]),
        "wicket_type": doc.get("wicket_type"),
        "label": doc["label"],
        "description": doc["description"],
        "timestamp": ts_iso,
    }


async def load_cycle_balls(db, match_id: str, cycle: int) -> list[dict]:
    cursor = db.balls.find({"matchId": match_id, "cycle": cycle}).sort("seq", 1)
    return [doc async for doc in cursor]


async def simulate_next_ball(
    db,
    match_id: str,
    *,
    rng: random.Random | None = None,
    on_ball_saved=None,
) -> dict:
    """Generate, score, and persist one delivery atomically for the given match."""
    chooser = rng or random
    async with _get_lock(match_id):
        match_doc = await ensure_match_exists(db, match_id)
        cycle = int(match_doc.get("cycle", 1))
        cycle_balls = await load_cycle_balls(db, match_id, cycle)
        ctx = next_innings_state_for_simulator(match_doc, cycle_balls)

        # Match finished: roll over immediately to the next cycle (seq never resets).
        if ctx["action"] == "new_cycle":
            match_doc = await db.matches.find_one_and_update(
                {"matchId": match_id},
                {"$inc": {"cycle": 1}},
                return_document=ReturnDocument.AFTER,
            )
            cycle = int(match_doc["cycle"])
            cycle_balls = []
            ctx = next_innings_state_for_simulator(match_doc, cycle_balls)

        outcome = _pick_random_outcome(chooser)
        runs_off_bat = int(outcome["runs_off_bat"])
        extra_type = outcome["extra_type"]
        extra_runs = int(outcome["extra_runs"])
        is_wicket = bool(outcome["is_wicket"])
        wicket_type = outcome["wicket_type"]
        legal = is_legal_delivery(extra_type)

        over_num = over_number_for_ball(ctx["legal_balls"])
        ball_in_over = (ctx["legal_balls"] % 6) + (1 if legal else 0)
        over_label = (
            f"{over_num - 1}.{ball_in_over}"
            if legal
            else f"{ctx['legal_balls'] // 6}.{ctx['legal_balls'] % 6} ({extra_type})"
        )

        seq = await next_seq(db, match_id)
        now = datetime.now(timezone.utc)
        total_runs = total_runs_on_ball(runs_off_bat, extra_runs)
        ball_doc = {
            "matchId": match_id,
            "seq": seq,
            "cycle": cycle,
            "innings": ctx["innings"],
            "over": over_num,
            "ball_in_over": max(1, ball_in_over),
            "over_label": over_label,
            "batting_team": ctx["batting_team"],
            "bowling_team": ctx["bowling_team"],
            "batter": ctx["striker"],
            "bowler": ctx["bowler"],
            "runs_off_bat": runs_off_bat,
            "extra_type": extra_type,
            "extra_runs": extra_runs,
            "total_runs": total_runs,
            "is_legal": legal,
            "is_wicket": is_wicket,
            "wicket_type": wicket_type,
            "label": format_ball_label(runs_off_bat, extra_type, extra_runs, is_wicket),
            "description": _describe_ball(
                ctx["striker"],
                ctx["bowler"],
                runs_off_bat,
                extra_type,
                extra_runs,
                is_wicket,
                wicket_type,
            ),
            "timestamp": now,
        }
        try:
            await db.balls.insert_one(ball_doc)
        except DuplicateKeyError:
            await sync_seq_counter(db, match_id)
            ball_doc["seq"] = await next_seq(db, match_id)
            await db.balls.insert_one(ball_doc)
        serialized = serialize_ball(ball_doc)

    if on_ball_saved is not None:
        await on_ball_saved(serialized)
    return serialized


async def build_match_summary(db, match_doc: dict) -> dict:
    match_id = match_doc["matchId"]
    cycle = int(match_doc.get("cycle", 1))
    cycle_balls = await load_cycle_balls(db, match_id, cycle)
    scorecard = compute_scorecard(match_doc, cycle_balls)
    # Use the monotonic counter (or latest ball in any cycle) for last_seq.
    counter = await db.counters.find_one({"_id": f"ball_seq:{match_id}"})
    last_seq = int(counter["seq"]) if counter else scorecard["last_seq"]
    return {
        "id": match_id,
        "matchId": match_id,
        "title": match_doc.get("title", match_id),
        "cycle": cycle,
        "team_a": {
            "code": match_doc["team_a"]["code"],
            "name": match_doc["team_a"]["name"],
        },
        "team_b": {
            "code": match_doc["team_b"]["code"],
            "name": match_doc["team_b"]["name"],
        },
        **scorecard,
        "last_seq": last_seq,
    }


async def run_demo_simulator(app, stop_event: asyncio.Event) -> None:
    """Background loop producing 1 delivery every 2 seconds for match 'demo'."""
    await ensure_match_exists(app.state.db, DEMO_MATCH_ID)
    while not stop_event.is_set():
        started = asyncio.get_running_loop().time()
        try:
            await simulate_next_ball(
                app.state.db,
                DEMO_MATCH_ID,
                on_ball_saved=getattr(app.state, "on_ball_saved", None),
            )
        except Exception:
            logger.exception("Simulator failed to emit a ball")

        elapsed = asyncio.get_running_loop().time() - started
        sleep_for = max(0.05, SIMULATOR_INTERVAL_SECONDS - elapsed)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=sleep_for)
        except asyncio.TimeoutError:
            pass
