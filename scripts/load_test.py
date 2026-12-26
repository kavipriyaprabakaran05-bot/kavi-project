"""Load test for Krikbuzz Live realtime WebSocket delivery and reconnect replay.

Usage:
    python scripts/load_test.py --url http://127.0.0.1:5000 --clients 50 --duration 15
"""

import argparse
import asyncio
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import websockets


@dataclass
class ClientStats:
    client_id: int
    seqs: list[int] = field(default_factory=list)
    seen: set[int] = field(default_factory=set)
    duplicates: int = 0
    out_of_order: int = 0
    latencies_ms: list[float] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    reconnected: bool = False
    missed_on_reconnect: int = 0
    reconnect_gap_start: int | None = None
    reconnected_at: datetime | None = None

    def record_ball(self, msg: dict) -> None:
        seq = int(msg["seq"])
        if seq in self.seen:
            self.duplicates += 1
            return
        if self.seqs and seq <= self.seqs[-1]:
            self.out_of_order += 1
        self.seen.add(seq)
        self.seqs.append(seq)

        if msg.get("timestamp"):
            try:
                sent_at = datetime.fromisoformat(msg["timestamp"].replace("Z", "+00:00"))
                if sent_at.tzinfo is None:
                    sent_at = sent_at.replace(tzinfo=timezone.utc)
                # Exclude balls produced during an intentional reconnect pause from live latency.
                if self.reconnected_at is not None and sent_at < self.reconnected_at:
                    return
                latency_ms = (datetime.now(timezone.utc) - sent_at).total_seconds() * 1000.0
                if latency_ms >= 0:
                    self.latencies_ms.append(latency_ms)
            except ValueError:
                pass


def _ws_url(base_url: str, match_id: str, since: int | None = None) -> str:
    clean = base_url.rstrip("/")
    if clean.startswith("https://"):
        ws_base = "wss://" + clean[len("https://") :]
    elif clean.startswith("http://"):
        ws_base = "ws://" + clean[len("http://") :]
    else:
        ws_base = clean
    url = f"{ws_base}/ws?matchId={match_id}"
    if since is not None:
        url += f"&since={since}"
    return url


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((p / 100.0) * len(ordered)) - 1))
    return ordered[idx]


def _count_gaps(seqs: list[int]) -> int:
    if len(seqs) < 2:
        return 0
    ordered = sorted(seqs)
    return sum(max(0, ordered[i] - ordered[i - 1] - 1) for i in range(1, len(ordered)))


async def _run_client(
    stats: ClientStats,
    base_url: str,
    match_id: str,
    duration: float,
    will_reconnect: bool,
    reconnect_at: float,
    reconnect_pause: float,
) -> None:
    loop = asyncio.get_running_loop()
    end_time = loop.time() + duration
    reconnect_done = False

    # First connection: live only (no since param).
    since: int | None = None
    while loop.time() < end_time:
        phase_end = end_time
        if will_reconnect and not reconnect_done:
            phase_end = min(end_time, loop.time() + reconnect_at)

        try:
            async with websockets.connect(
                _ws_url(base_url, match_id, since=since),
                ping_interval=20,
                close_timeout=5,
            ) as ws:
                while loop.time() < phase_end:
                    timeout = max(0.1, phase_end - loop.time())
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                    except asyncio.TimeoutError:
                        continue
                    msg = json.loads(raw)
                    if msg.get("type") != "ball":
                        continue
                    stats.record_ball(msg)
        except Exception as exc:
            stats.errors.append(f"{type(exc).__name__}: {exc}")
            await asyncio.sleep(0.5)
            continue

        if will_reconnect and not reconnect_done and loop.time() < end_time:
            reconnect_done = True
            stats.reconnected = True
            last_seq = max(stats.seen) if stats.seen else 0
            stats.reconnect_gap_start = last_seq
            since = last_seq
            await asyncio.sleep(reconnect_pause)
            # Reconnect with since=<last_seq>; replay must fill every ball missed during pause.
            stats.reconnected_at = datetime.now(timezone.utc)
            continue
        break


async def main() -> int:
    parser = argparse.ArgumentParser(description="Krikbuzz Live WS load test")
    parser.add_argument("--url", default="http://127.0.0.1:5000", help="Server base URL")
    parser.add_argument("--match-id", default="demo", help="Match ID to subscribe to")
    parser.add_argument("--clients", type=int, default=50, help="Concurrent WS clients")
    parser.add_argument("--duration", type=float, default=15.0, help="Test duration in seconds")
    parser.add_argument(
        "--reconnect-clients",
        type=int,
        default=5,
        help="How many clients disconnect mid-test and replay via ?since=",
    )
    args = parser.parse_args()

    print(
        f"Starting load test: {args.clients} clients on {_ws_url(args.url, args.match_id)} "
        f"for {args.duration}s ({args.reconnect_clients} reconnect replay test clients)..."
    )

    all_stats = [ClientStats(client_id=i) for i in range(args.clients)]
    reconnect_at = max(3.0, args.duration * 0.35)
    reconnect_pause = min(4.5, max(2.5, args.duration * 0.25))

    tasks = [
        asyncio.create_task(
            _run_client(
                stats=s,
                base_url=args.url,
                match_id=args.match_id,
                duration=args.duration,
                will_reconnect=(s.client_id < args.reconnect_clients),
                reconnect_at=reconnect_at,
                reconnect_pause=reconnect_pause,
            )
        )
        for s in all_stats
    ]
    await asyncio.gather(*tasks)

    all_latencies = [lat for s in all_stats for lat in s.latencies_ms]
    total_dups = sum(s.duplicates for s in all_stats)
    total_ooo = sum(s.out_of_order for s in all_stats)
    total_gaps = sum(_count_gaps(s.seqs) for s in all_stats)
    total_errors = sum(len(s.errors) for s in all_stats)
    counts = [len(s.seqs) for s in all_stats]

    # Compare reconnecting clients against the highest seq seen by continuous clients.
    steady_seqs = set()
    for s in all_stats:
        if not s.reconnected:
            steady_seqs.update(s.seen)
    reconnect_missed = 0
    for s in all_stats:
        if not s.reconnected or not s.seen:
            continue
        start = min(s.seen)
        end = max(s.seen)
        expected = {seq for seq in steady_seqs if start <= seq <= end}
        missing = expected - s.seen
        s.missed_on_reconnect = len(missing)
        reconnect_missed += len(missing)

    p50 = _percentile(all_latencies, 50)
    p95 = _percentile(all_latencies, 95)
    mx = max(all_latencies) if all_latencies else 0.0

    print("\n=== Krikbuzz Live Load Test Report ===")
    print(f"Clients           : {args.clients}")
    print(f"Balls per client  : min={min(counts)}, max={max(counts)}")
    print(f"Missed balls (gap): {total_gaps}")
    print(f"Reconnect missed  : {reconnect_missed}")
    print(f"Duplicates        : {total_dups}")
    print(f"Out-of-order      : {total_ooo}")
    print(f"Connection errors : {total_errors}")
    print(f"Latency samples   : {len(all_latencies)}")
    print(f"Latency p50       : {p50:.1f} ms")
    print(f"Latency p95       : {p95:.1f} ms")
    print(f"Latency max       : {mx:.1f} ms")

    if total_errors:
        sample_errs = [e for s in all_stats for e in s.errors][:3]
        print(f"Sample errors     : {sample_errs}")

    passed = (
        total_gaps == 0
        and reconnect_missed == 0
        and total_ooo == 0
        and total_errors == 0
        and min(counts) > 0
        and p95 < 1000.0
    )
    print(f"RESULT            : {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
