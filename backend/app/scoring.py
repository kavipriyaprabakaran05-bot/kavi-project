"""Pure cricket scoring functions (no database or I/O)."""

from dataclasses import dataclass

LEGAL_EXTRA_TYPES = {None, "bye", "legbye"}
PENALTY_EXTRA_TYPES = {"wide", "noball"}


@dataclass(frozen=True)
class TeamConfig:
    code: str
    name: str
    batters: tuple[str, ...]
    bowlers: tuple[str, ...]


def is_legal_delivery(extra_type: str | None) -> bool:
    """Return True if the delivery counts toward the 6 legal balls of an over."""
    return extra_type in LEGAL_EXTRA_TYPES


def total_runs_on_ball(runs_off_bat: int, extra_runs: int) -> int:
    """Total runs added to the team score on a single delivery."""
    return int(runs_off_bat) + int(extra_runs)


def runs_charged_to_bowler(
    runs_off_bat: int, extra_type: str | None, extra_runs: int
) -> int:
    """Byes and leg-byes are not charged to the bowler."""
    if extra_type in ("bye", "legbye"):
        return 0
    return int(runs_off_bat) + int(extra_runs)


def counts_as_ball_faced(extra_type: str | None) -> bool:
    """Wides do not count as a ball faced; no-balls, byes, leg-byes and legal balls do."""
    return extra_type != "wide"


def format_overs(legal_balls: int) -> str:
    """Format legal balls as cricket overs string, e.g. 14 -> '2.2'."""
    return f"{legal_balls // 6}.{legal_balls % 6}"


def compute_run_rate(runs: int, legal_balls: int) -> float:
    """Calculate runs per over, rounded to 2 decimal places."""
    if legal_balls <= 0:
        return 0.0
    return round((runs * 6) / legal_balls, 2)


def over_number_for_ball(legal_balls_before: int) -> int:
    """1-indexed over number for the delivery about to be bowled."""
    return (legal_balls_before // 6) + 1


def should_swap_strike_for_runs(
    runs_off_bat: int, extra_type: str | None, extra_runs: int
) -> bool:
    """Swap batters when an odd number of running runs are completed."""
    if extra_type in (None, "noball"):
        running_runs = runs_off_bat
    elif extra_type in ("bye", "legbye"):
        running_runs = extra_runs
    else:
        # Wide: first run is the penalty, extra runs beyond 1 are completed runs.
        running_runs = max(0, extra_runs - 1)
    return running_runs % 2 == 1


def is_innings_complete(
    *,
    wickets: int,
    legal_balls: int,
    runs: int,
    max_overs: int,
    max_wickets: int = 10,
    target: int | None = None,
) -> bool:
    """Check whether an innings has ended by wickets, overs, or target chased."""
    if target is not None and runs >= target:
        return True
    if wickets >= max_wickets:
        return True
    if legal_balls >= max_overs * 6:
        return True
    return False


def format_ball_label(
    runs_off_bat: int,
    extra_type: str | None,
    extra_runs: int,
    is_wicket: bool,
) -> str:
    """Short badge label for a delivery chip (e.g. '4', '6', 'W', 'WD', 'NB+4', '2B')."""
    if is_wicket:
        return "W" if not extra_type else f"W+{extra_type[0].upper()}"
    if extra_type == "wide":
        return "WD" if extra_runs <= 1 else f"WD+{extra_runs - 1}"
    if extra_type == "noball":
        return "NB" if runs_off_bat == 0 else f"NB+{runs_off_bat}"
    if extra_type == "bye":
        return f"{extra_runs}B"
    if extra_type == "legbye":
        return f"{extra_runs}LB"
    return str(runs_off_bat)


def _new_batter_stats(name: str) -> dict:
    return {
        "name": name,
        "runs": 0,
        "balls": 0,
        "fours": 0,
        "sixes": 0,
        "out": False,
        "dismissal": "not out",
    }


def _new_bowler_stats(name: str) -> dict:
    return {
        "name": name,
        "legal_balls": 0,
        "runs": 0,
        "wickets": 0,
        "wides": 0,
        "noballs": 0,
    }


def _init_innings_state(
    innings_num: int,
    batting: dict,
    bowling: dict,
    target: int | None,
) -> dict:
    batters_list = batting["batters"]
    bowlers_list = bowling["bowlers"]
    striker = batters_list[0]
    non_striker = batters_list[1]
    bowler = bowlers_list[0]

    return {
        "innings": innings_num,
        "batting_team": batting["code"],
        "batting_team_name": batting["name"],
        "bowling_team": bowling["code"],
        "bowling_team_name": bowling["name"],
        "runs": 0,
        "wickets": 0,
        "legal_balls": 0,
        "fours": 0,
        "sixes": 0,
        "extras": {"wide": 0, "noball": 0, "bye": 0, "legbye": 0, "total": 0},
        "target": target,
        "striker": striker,
        "non_striker": non_striker,
        "next_batter_idx": 2,
        "current_bowler": bowler,
        "batters": {
            striker: _new_batter_stats(striker),
            non_striker: _new_batter_stats(non_striker),
        },
        "bowlers": {bowler: _new_bowler_stats(bowler)},
        "fall_of_wickets": [],
        "balls_in_current_over": [],
        "ended": False,
        "_chip_over": 1,
    }


def _apply_ball(
    state: dict,
    ball: dict,
    batting_roster: list[str],
    bowling_roster: list[str],
    max_overs: int,
    max_wickets: int,
) -> None:
    runs_off_bat = int(ball.get("runs_off_bat", 0))
    extra_type = ball.get("extra_type")
    extra_runs = int(ball.get("extra_runs", 0))
    is_wicket = bool(ball.get("is_wicket", False))
    wicket_type = ball.get("wicket_type")

    legal = is_legal_delivery(extra_type)
    over_num = over_number_for_ball(state["legal_balls"])

    # Reset current-over chip strip whenever a new over begins (even on a wide/no-ball).
    if over_num != state["_chip_over"]:
        state["balls_in_current_over"] = []
        state["_chip_over"] = over_num

    batter_name = ball.get("batter") or state["striker"]
    bowler_name = ball.get("bowler") or state["current_bowler"]
    state["batters"].setdefault(batter_name, _new_batter_stats(batter_name))
    state["bowlers"].setdefault(bowler_name, _new_bowler_stats(bowler_name))
    batter = state["batters"][batter_name]
    bowler = state["bowlers"][bowler_name]

    # Team runs & extras
    total = total_runs_on_ball(runs_off_bat, extra_runs)
    state["runs"] += total
    if extra_type in ("wide", "noball", "bye", "legbye"):
        state["extras"][extra_type] += extra_runs
        state["extras"]["total"] += extra_runs

    # Batter stats
    batter["runs"] += runs_off_bat
    if counts_as_ball_faced(extra_type):
        batter["balls"] += 1
    if runs_off_bat == 4:
        batter["fours"] += 1
        state["fours"] += 1
    elif runs_off_bat == 6:
        batter["sixes"] += 1
        state["sixes"] += 1

    # Bowler stats
    bowler["runs"] += runs_charged_to_bowler(runs_off_bat, extra_type, extra_runs)
    if extra_type == "wide":
        bowler["wides"] += extra_runs
    elif extra_type == "noball":
        bowler["noballs"] += 1
    if legal:
        bowler["legal_balls"] += 1
        state["legal_balls"] += 1

    state["balls_in_current_over"].append(
        {
            "seq": ball.get("seq"),
            "label": ball.get("label")
            or format_ball_label(runs_off_bat, extra_type, extra_runs, is_wicket),
            "runs": total,
            "is_wicket": is_wicket,
            "extra_type": extra_type,
        }
    )

    # Wicket handling
    if is_wicket:
        state["wickets"] += 1
        batter["out"] = True
        batter["dismissal"] = wicket_type or "out"
        if wicket_type != "runout":
            bowler["wickets"] += 1
        state["fall_of_wickets"].append(
            {
                "wicket": state["wickets"],
                "runs": state["runs"],
                "overs": format_overs(state["legal_balls"]),
                "batter": batter_name,
            }
        )
        if state["wickets"] < max_wickets and state["next_batter_idx"] < len(batting_roster):
            incoming = batting_roster[state["next_batter_idx"]]
            state["next_batter_idx"] += 1
            state["striker"] = incoming
            state["batters"].setdefault(incoming, _new_batter_stats(incoming))

    # Strike rotation for odd running runs
    if should_swap_strike_for_runs(runs_off_bat, extra_type, extra_runs):
        state["striker"], state["non_striker"] = state["non_striker"], state["striker"]

    # End-of-over strike rotation & bowler rotation
    if legal and state["legal_balls"] > 0 and state["legal_balls"] % 6 == 0:
        state["striker"], state["non_striker"] = state["non_striker"], state["striker"]
        completed_over = state["legal_balls"] // 6
        if bowling_roster:
            next_bowler = bowling_roster[completed_over % len(bowling_roster)]
            state["current_bowler"] = next_bowler
            state["bowlers"].setdefault(next_bowler, _new_bowler_stats(next_bowler))

    state["ended"] = is_innings_complete(
        wickets=state["wickets"],
        legal_balls=state["legal_balls"],
        runs=state["runs"],
        max_overs=max_overs,
        max_wickets=max_wickets,
        target=state["target"],
    )


def _finalize_innings(state: dict) -> dict:
    batters = []
    for b in state["batters"].values():
        sr = round((b["runs"] * 100) / b["balls"], 1) if b["balls"] > 0 else 0.0
        batters.append({**b, "strike_rate": sr})

    bowlers = []
    for bw in state["bowlers"].values():
        econ = compute_run_rate(bw["runs"], bw["legal_balls"])
        bowlers.append(
            {
                **bw,
                "overs": format_overs(bw["legal_balls"]),
                "economy": econ,
            }
        )

    return {
        "innings": state["innings"],
        "batting_team": state["batting_team"],
        "batting_team_name": state["batting_team_name"],
        "bowling_team": state["bowling_team"],
        "bowling_team_name": state["bowling_team_name"],
        "runs": state["runs"],
        "wickets": state["wickets"],
        "legal_balls": state["legal_balls"],
        "overs": format_overs(state["legal_balls"]),
        "run_rate": compute_run_rate(state["runs"], state["legal_balls"]),
        "fours": state["fours"],
        "sixes": state["sixes"],
        "extras": dict(state["extras"]),
        "target": state["target"],
        "striker": state["striker"],
        "non_striker": state["non_striker"],
        "current_bowler": state["current_bowler"],
        "batters": batters,
        "bowlers": bowlers,
        "fall_of_wickets": state["fall_of_wickets"],
        "current_over_balls": state["balls_in_current_over"],
        "ended": state["ended"],
    }


def compute_result_text(innings1: dict, innings2: dict | None) -> str | None:
    """Produce a human-readable match result once the match ends."""
    if innings2 is None or not innings2["ended"]:
        return None
    if innings2["runs"] > innings1["runs"]:
        wickets_left = 10 - innings2["wickets"]
        return f"{innings2['batting_team']} won by {wickets_left} wicket(s)"
    if innings1["runs"] > innings2["runs"]:
        margin = innings1["runs"] - innings2["runs"]
        return f"{innings1['batting_team']} won by {margin} run(s)"
    return "Match tied"


def compute_scorecard(match_meta: dict, balls: list[dict]) -> dict:
    """Replay a single cycle's deliveries from scratch to produce the full scorecard."""
    team_a = match_meta["team_a"]
    team_b = match_meta["team_b"]
    max_overs = int(match_meta.get("max_overs", 5))
    max_wickets = int(match_meta.get("max_wickets", 10))

    ordered = sorted(balls, key=lambda b: b["seq"])
    inn1_state = _init_innings_state(1, team_a, team_b, target=None)
    inn2_state: dict | None = None

    for ball in ordered:
        inn_num = int(ball.get("innings", 1))
        if inn_num == 1:
            _apply_ball(
                inn1_state,
                ball,
                list(team_a["batters"]),
                list(team_b["bowlers"]),
                max_overs,
                max_wickets,
            )
        else:
            if inn2_state is None:
                target = inn1_state["runs"] + 1
                inn2_state = _init_innings_state(2, team_b, team_a, target=target)
            _apply_ball(
                inn2_state,
                ball,
                list(team_b["batters"]),
                list(team_a["bowlers"]),
                max_overs,
                max_wickets,
            )

    inn1 = _finalize_innings(inn1_state)
    inn2 = _finalize_innings(inn2_state) if inn2_state is not None else None
    innings_list = [inn1] + ([inn2] if inn2 is not None else [])

    if inn2 is not None:
        active = inn2
        target = inn2["target"]
    elif inn1["ended"]:
        target = inn1["runs"] + 1
        active = inn1
    else:
        target = None
        active = inn1

    result_text = compute_result_text(inn1, inn2)
    status = "completed" if result_text else "live"

    if inn1["ended"] and inn2 is None:
        current_innings = 2
        current_over = 1
        batting_team = team_b["code"]
        bowling_team = team_a["code"]
        display_score = 0
        display_wickets = 0
        display_overs = "0.0"
        display_rr = 0.0
    else:
        current_innings = active["innings"]
        current_over = (
            over_number_for_ball(active["legal_balls"])
            if not active["ended"]
            else max_overs
        )
        batting_team = active["batting_team"]
        bowling_team = active["bowling_team"]
        display_score = active["runs"]
        display_wickets = active["wickets"]
        display_overs = active["overs"]
        display_rr = active["run_rate"]

    return {
        "status": status,
        "result": result_text,
        "max_overs": max_overs,
        "innings": current_innings,
        "over": current_over,
        "batting_team": batting_team,
        "bowling_team": bowling_team,
        "runs": display_score,
        "wickets": display_wickets,
        "overs": display_overs,
        "run_rate": display_rr,
        "target": target,
        "striker": active["striker"],
        "non_striker": active["non_striker"],
        "current_bowler": active["current_bowler"],
        "innings_scores": innings_list,
        "last_seq": ordered[-1]["seq"] if ordered else 0,
        "total_balls": len(ordered),
    }


def next_innings_state_for_simulator(match_meta: dict, cycle_balls: list[dict]) -> dict:
    """Return the live batting/bowling context needed to generate the next ball."""
    team_a = match_meta["team_a"]
    team_b = match_meta["team_b"]
    max_overs = int(match_meta.get("max_overs", 5))
    max_wickets = int(match_meta.get("max_wickets", 10))

    card = compute_scorecard(match_meta, cycle_balls)
    inn1 = card["innings_scores"][0]
    inn2 = card["innings_scores"][1] if len(card["innings_scores"]) > 1 else None

    if card["status"] == "completed":
        return {"action": "new_cycle"}

    if inn1["ended"] and inn2 is None:
        return {
            "action": "bowl",
            "innings": 2,
            "legal_balls": 0,
            "wickets": 0,
            "runs": 0,
            "target": inn1["runs"] + 1,
            "striker": team_b["batters"][0],
            "non_striker": team_b["batters"][1],
            "bowler": team_a["bowlers"][0],
            "batting_team": team_b["code"],
            "bowling_team": team_a["code"],
            "max_overs": max_overs,
            "max_wickets": max_wickets,
        }

    active = inn2 if inn2 is not None else inn1
    return {
        "action": "bowl",
        "innings": active["innings"],
        "legal_balls": active["legal_balls"],
        "wickets": active["wickets"],
        "runs": active["runs"],
        "target": active["target"],
        "striker": active["striker"],
        "non_striker": active["non_striker"],
        "bowler": active["current_bowler"],
        "batting_team": active["batting_team"],
        "bowling_team": active["bowling_team"],
        "max_overs": max_overs,
        "max_wickets": max_wickets,
    }
