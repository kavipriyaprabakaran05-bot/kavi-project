"""Phase 5 AI: guarded ball commentary and template-based Ask the Match."""

import json
import re
from collections import OrderedDict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.llm import generate_text
from app.scoring import compute_scorecard
from app.simulator import ensure_match_exists, load_cycle_balls

router = APIRouter(prefix="/api/matches", tags=["ai"])

COMMENTARY_CACHE_MAX = 500
_commentary_cache: OrderedDict[tuple, str] = OrderedDict()

ALLOWED_INTENTS = {
    "top_scorer",
    "batter_runs",
    "bowler_wickets",
    "score",
    "run_rate",
    "fours",
    "sixes",
    "last_over",
    "unknown",
}

REFUSAL_ANSWER = (
    "I can only answer factual questions from the current match data "
    "(score, run rate, top scorer, batter runs, bowler wickets, fours, sixes, or last over)."
)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=300)


def _clear_commentary_cache() -> None:
    _commentary_cache.clear()


def _ball_cache_key(ball: dict) -> tuple:
    return (
        ball.get("batting_team"),
        ball.get("bowling_team"),
        ball.get("batter"),
        ball.get("bowler"),
        int(ball.get("runs_off_bat", 0)),
        ball.get("extra_type"),
        int(ball.get("extra_runs", 0)),
        int(ball.get("total_runs", 0)),
        bool(ball.get("is_wicket", False)),
        ball.get("wicket_type"),
    )


def allowed_numbers_for_ball(ball: dict) -> set[str]:
    """Numbers that are factually present in this single delivery's data."""
    nums = {
        str(int(ball.get("runs_off_bat", 0))),
        str(int(ball.get("extra_runs", 0))),
        str(int(ball.get("total_runs", 0))),
        str(int(ball.get("over", 0))),
        str(int(ball.get("ball_in_over", 0))),
    }
    return nums


def commentary_numbers_valid(line: str, ball: dict) -> bool:
    """Reject any generated commentary line containing numbers not in this ball's data."""
    found = re.findall(r"\d+(?:\.\d+)?", line)
    if not found:
        return True
    allowed = allowed_numbers_for_ball(ball)
    return all(token in allowed for token in found)


def template_commentary(ball: dict) -> str:
    batter = ball.get("batter", "The batter")
    bowler = ball.get("bowler", "the bowler")
    runs_bat = int(ball.get("runs_off_bat", 0))
    extra_type = ball.get("extra_type")
    extra_runs = int(ball.get("extra_runs", 0))
    is_wicket = bool(ball.get("is_wicket", False))
    wicket_type = ball.get("wicket_type") or "out"

    if is_wicket:
        return f"Huge breakthrough! {bowler} sends {batter} back ({wicket_type})."
    if extra_type == "wide":
        return f"Drifts down the side from {bowler}, called a wide ({extra_runs})."
    if extra_type == "noball":
        if runs_bat > 0:
            return f"No-ball from {bowler} and {batter} punishes it for {runs_bat}!"
        return f"Overstepped by {bowler} — no-ball signalled ({extra_runs})."
    if extra_type in ("bye", "legbye"):
        label = "bye" if extra_type == "bye" else "leg-bye"
        return f"Quick {label} ({extra_runs}) stolen by {batter} off {bowler}."
    if runs_bat == 0:
        return f"Tight line from {bowler}, {batter} defends cleanly for a dot."
    if runs_bat == 4:
        return f"Crisp timing! {batter} finds the fence off {bowler} for 4."
    if runs_bat == 6:
        return f"Massive strike! {batter} clears the ropes off {bowler} for 6."
    return f"Smart placement by {batter} off {bowler} for {runs_bat}."


async def generate_commentary(ball: dict, settings, llm_fn=generate_text) -> tuple[str, str]:
    """Return (one_line_commentary, source) where source is 'cache', 'llm', or 'template'."""
    key = _ball_cache_key(ball)
    if key in _commentary_cache:
        _commentary_cache.move_to_end(key)
        return _commentary_cache[key], "cache"

    prompt = (
        "Write exactly ONE short energetic cricket commentary sentence (max 18 words) "
        "using ONLY these ball facts. Do NOT invent any scores, overs, totals, or extra numbers:\n"
        f"batter={ball.get('batter')}, bowler={ball.get('bowler')}, "
        f"runs_off_bat={ball.get('runs_off_bat')}, extra_type={ball.get('extra_type')}, "
        f"extra_runs={ball.get('extra_runs')}, total_runs={ball.get('total_runs')}, "
        f"is_wicket={ball.get('is_wicket')}, wicket_type={ball.get('wicket_type')}"
    )
    raw = await llm_fn(
        prompt,
        settings,
        system="You are a concise cricket commentator. Never invent stats or numbers.",
        timeout=4.0,
        max_tokens=140,
    )

    source = "template"
    line = template_commentary(ball)
    if raw:
        cleaned = raw.splitlines()[0].strip().strip('"').strip("'")
        if cleaned and len(cleaned) <= 200 and commentary_numbers_valid(cleaned, ball):
            line = cleaned
            source = "llm"

    _commentary_cache[key] = line
    if len(_commentary_cache) > COMMENTARY_CACHE_MAX:
        _commentary_cache.popitem(last=False)
    return line, source


def _match_player_name(question: str, names: list[str]) -> str | None:
    low = question.lower()
    for full in names:
        if full.lower() in low:
            return full
    for full in names:
        parts = [p.lower() for p in re.split(r"[\s.]+", full) if len(p) >= 3]
        if any(re.search(rf"\b{re.escape(p)}\b", low) for p in parts):
            return full
    return None


def classify_intent_keyword(question: str, batters: list[str], bowlers: list[str]) -> tuple[str, str | None]:
    """Deterministic keyword fallback so Ask the Match works even without an LLM key."""
    low = question.lower().strip()

    # Explicitly refuse predictions, opinions, or off-topic questions.
    refuse_terms = (
        "who will win",
        "going to win",
        "will india win",
        "will australia win",
        "predict",
        "prediction",
        "chances",
        "odds",
        "weather",
        "pitch report",
        "why did",
        "should they",
        "best player",
        "favourite",
        "favorite",
    )
    if any(t in low for t in refuse_terms):
        return ("unknown", None)

    if any(k in low for k in ("top scorer", "highest scorer", "most runs", "leading scorer")):
        return ("top_scorer", None)
    if any(k in low for k in ("last over", "previous over", "recent over")):
        return ("last_over", None)
    if "run rate" in low or re.search(r"\bcrr\b", low) or re.search(r"\brr\b", low):
        return ("run_rate", None)
    if re.search(r"\bsixes\b|\bsix\b|\b6s\b", low):
        return ("sixes", None)
    if re.search(r"\bfours\b|\bfour\b|\b4s\b", low):
        return ("fours", None)
    if "wicket" in low:
        return ("bowler_wickets", _match_player_name(question, bowlers))
    if any(k in low for k in ("how many runs", "runs did", "batter runs", "score of", "batting")):
        player = _match_player_name(question, batters)
        if player:
            return ("batter_runs", player)
    if any(k in low for k in ("score", "total", "what is the match")):
        return ("score", None)

    return ("unknown", None)


async def classify_intent(
    question: str,
    batters: list[str],
    bowlers: list[str],
    settings,
    llm_fn=generate_text,
) -> tuple[str, str | None]:
    """Use LLM ONLY to pick an intent + optional player name (never answers/numbers)."""
    # Refuse obvious unanswerable questions immediately.
    kw_intent, kw_player = classify_intent_keyword(question, batters, bowlers)
    if kw_intent == "unknown" and any(
        w in question.lower() for w in ("who will win", "predict", "odds", "weather")
    ):
        return ("unknown", None)

    prompt = (
        "Classify this cricket question into JSON ONLY with keys \"intent\" and \"player\" (or null).\n"
        "Allowed intents: top_scorer, batter_runs, bowler_wickets, score, run_rate, fours, sixes, last_over, unknown.\n"
        "Use \"unknown\" for predictions (like who will win), opinions, or anything not in live stats.\n"
        f"Question: {question}"
    )
    raw = await llm_fn(
        prompt,
        settings,
        system="Return strict JSON only: {\"intent\":\"...\",\"player\":null}.",
        timeout=4.0,
        max_tokens=120,
    )
    if raw:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                intent = str(parsed.get("intent", "unknown")).strip().lower()
                player_raw = parsed.get("player")
                if intent in ALLOWED_INTENTS:
                    player = None
                    if isinstance(player_raw, str) and player_raw.strip():
                        pool = bowlers if intent == "bowler_wickets" else batters
                        player = _match_player_name(player_raw, pool) or _match_player_name(
                            question, pool
                        )
                    if intent != "unknown":
                        return (intent, player)
            except (ValueError, TypeError):
                pass

    return (kw_intent, kw_player)


def build_answer_from_data(
    intent: str,
    player: str | None,
    match_doc: dict,
    cycle_balls: list[dict],
) -> str:
    """Compute factual answers strictly from MongoDB ball data via Python templates."""
    if intent == "unknown":
        return REFUSAL_ANSWER

    card = compute_scorecard(match_doc, cycle_balls)
    innings_list = card["innings_scores"]
    active = next(
        (i for i in innings_list if i["innings"] == card["innings"]),
        innings_list[-1],
    )

    if not cycle_balls:
        return "No deliveries have been bowled in the current cycle yet."

    if intent == "score":
        parts = [f"{i['batting_team']} {i['runs']}/{i['wickets']} ({i['overs']} ov)" for i in innings_list]
        text = "Current score: " + " | ".join(parts) + "."
        if card["result"]:
            text += f" {card['result']}."
        elif card["target"] is not None:
            text += f" Target: {card['target']}."
        return text

    if intent == "run_rate":
        return (
            f"{active['batting_team']}'s current run rate is "
            f"{active['run_rate']:.2f} ({active['runs']}/{active['wickets']} in {active['overs']} ov)."
        )

    if intent == "fours":
        total = sum(i["fours"] for i in innings_list)
        return f"There have been {total} four(s) hit in this match ({active['fours']} in innings {active['innings']})."

    if intent == "sixes":
        total = sum(i["sixes"] for i in innings_list)
        return f"There have been {total} six(es) hit in this match ({active['sixes']} in innings {active['innings']})."

    if intent == "top_scorer":
        all_batters = [b for i in innings_list for b in i["batters"]]
        if not all_batters:
            return "No batting stats are available yet."
        top = max(all_batters, key=lambda b: (b["runs"], -b["balls"]))
        return f"The top scorer is {top['name']} with {top['runs']} run(s) off {top['balls']} ball(s)."

    if intent == "batter_runs":
        all_batters = [b for i in innings_list for b in i["batters"]]
        if not player:
            return "Please name a batter so I can look up their runs from the scorecard."
        found = next((b for b in all_batters if b["name"].lower() == player.lower()), None)
        if not found:
            return f"{player} has not batted yet in this cycle."
        return f"{found['name']} has scored {found['runs']} run(s) off {found['balls']} ball(s)."

    if intent == "bowler_wickets":
        all_bowlers = [bw for i in innings_list for bw in i["bowlers"]]
        if not player:
            top_bw = max(all_bowlers, key=lambda bw: (bw["wickets"], -bw["runs"]))
            return (
                f"Leading wicket-taker is {top_bw['name']} with "
                f"{top_bw['wickets']} wicket(s) for {top_bw['runs']} run(s) in {top_bw['overs']} ov."
            )
        found = next((bw for bw in all_bowlers if bw["name"].lower() == player.lower()), None)
        if not found:
            return f"{player} has not bowled yet in this cycle."
        return (
            f"{found['name']} has taken {found['wickets']} wicket(s) "
            f"for {found['runs']} run(s) in {found['overs']} ov."
        )

    if intent == "last_over":
        latest_inn = int(cycle_balls[-1]["innings"])
        latest_over = int(cycle_balls[-1]["over"])
        over_balls = [
            b
            for b in cycle_balls
            if int(b["innings"]) == latest_inn and int(b["over"]) == latest_over
        ]
        runs = sum(int(b["total_runs"]) for b in over_balls)
        wkts = sum(1 for b in over_balls if b.get("is_wicket"))
        chips = ", ".join(b["label"] for b in over_balls)
        return (
            f"Innings {latest_inn}, Over {latest_over}: {runs} run(s), {wkts} wicket(s) "
            f"[{chips}]."
        )

    return REFUSAL_ANSWER


@router.post("/{match_id}/ask")
async def ask_the_match(match_id: str, body: AskRequest, request: Request):
    """Answer factual match questions strictly from MongoDB data (LLM picks intent only)."""
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question cannot be empty")

    db = request.app.state.db
    match_doc = await ensure_match_exists(db, match_id)
    cycle = int(match_doc.get("cycle", 1))
    cycle_balls = await load_cycle_balls(db, match_id, cycle)

    batters = list(match_doc["team_a"]["batters"]) + list(match_doc["team_b"]["batters"])
    bowlers = list(match_doc["team_a"]["bowlers"]) + list(match_doc["team_b"]["bowlers"])

    llm_fn = getattr(request.app.state, "llm_fn", generate_text)
    intent, player = await classify_intent(
        question, batters, bowlers, request.app.state.settings, llm_fn=llm_fn
    )
    answer = build_answer_from_data(intent, player, match_doc, cycle_balls)
    return {"answer": answer}
