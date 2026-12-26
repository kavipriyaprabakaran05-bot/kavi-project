import asyncio
import json
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import create_app
from app.simulator import DEMO_MATCH_ID, serialize_ball, simulate_next_ball
from app.ws_hub import WebSocketHub


class DummyWebSocket:
    def __init__(self, *, block_send: bool = False):
        self.sent: list[str] = []
        self.closed_code: int | None = None
        self.block_send = block_send

    async def accept(self):
        return None

    async def send_text(self, text: str):
        if self.block_send:
            await asyncio.sleep(60)
        self.sent.append(text)

    async def close(self, code: int = 1000, reason: str = ""):
        self.closed_code = code


async def test_hub_serializes_once_for_multiple_clients():
    hub = WebSocketHub(queue_maxsize=10)
    ws1, ws2, ws3 = DummyWebSocket(), DummyWebSocket(), DummyWebSocket()
    c1 = hub.register(ws1, "demo", replaying=False)
    c2 = hub.register(ws2, "demo", replaying=False)
    c3 = hub.register(ws3, "demo", replaying=False)

    payload = {"type": "ball", "matchId": "demo", "seq": 1, "runs_off_bat": 4}
    with patch("app.ws_hub.json.dumps", wraps=json.dumps) as mock_dumps:
        sent_count = hub.broadcast("demo", payload)

    assert sent_count == 3
    assert mock_dumps.call_count == 1
    assert c1.queue.qsize() == 1
    assert c2.queue.qsize() == 1
    assert c3.queue.qsize() == 1


async def test_hub_drops_slow_client_without_blocking_fast_client():
    hub = WebSocketHub(queue_maxsize=2)
    slow_ws = DummyWebSocket(block_send=True)
    fast_ws = DummyWebSocket(block_send=False)
    slow = hub.register(slow_ws, "demo", replaying=False)
    fast = hub.register(fast_ws, "demo", replaying=False)
    hub.start_writer(fast)

    for seq in range(1, 5):
        hub.broadcast("demo", {"type": "ball", "matchId": "demo", "seq": seq})
        await asyncio.sleep(0.01)

    await asyncio.sleep(0.05)
    assert slow.closed is True
    assert hub.client_count("demo") == 1
    assert [json.loads(m)["seq"] for m in fast_ws.sent] == [1, 2, 3, 4]
    hub.unregister(fast)


async def test_replay_buffer_deduplicates_overlap_without_gap():
    hub = WebSocketHub(queue_maxsize=20)
    ws = DummyWebSocket()
    client = hub.register(ws, "demo", replaying=True)
    hub.start_writer(client)

    # DB replay yields seq 1, 2, 3.
    for seq in (1, 2, 3):
        client.sent_seqs.add(seq)
        hub._enqueue_or_drop(client, json.dumps({"type": "ball", "seq": seq}))

    # Meanwhile, live broadcasts arrive with seq 3 (duplicate!) and seq 4 (new!).
    hub.broadcast("demo", {"type": "ball", "seq": 3})
    hub.broadcast("demo", {"type": "ball", "seq": 4})

    # Finish replay flushes buffer skipping seq=3, keeping seq=4, then switches to live.
    hub.finish_replay(client)
    hub.broadcast("demo", {"type": "ball", "seq": 5})

    await asyncio.sleep(0.05)
    assert [json.loads(m)["seq"] for m in ws.sent] == [1, 2, 3, 4, 5]
    assert client.replaying is False
    hub.unregister(client)


def test_ws_replay_modes_and_live_delivery(test_settings, fake_db):
    app = create_app(settings=test_settings, db=fake_db, start_simulator=False)

    with TestClient(app) as client:
        # Seed 3 persisted deliveries before any WS client connects.
        async def seed_three():
            for _ in range(3):
                await simulate_next_ball(
                    fake_db,
                    DEMO_MATCH_ID,
                    on_ball_saved=app.state.on_ball_saved,
                )

        import anyio

        anyio.run(seed_three)

        # since=0 replays all 3 balls in order.
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            replayed = [ws.receive_json() for _ in range(3)]
            assert [b["seq"] for b in replayed] == [1, 2, 3]
            assert all(b["type"] == "ball" for b in replayed)

        # since=1 replays only seq > 1 (2 and 3).
        with client.websocket_connect("/ws?matchId=demo&since=1") as ws:
            replayed = [ws.receive_json() for _ in range(2)]
            assert [b["seq"] for b in replayed] == [2, 3]

        # No since = live only (does not replay 1..3, receives 4).
        with client.websocket_connect("/ws?matchId=demo") as ws:
            admin_resp = client.post(
                "/api/auth/login",
                json={"email": "admin@krikbuzz.test", "password": "AdminPassword123!"},
            )
            token = admin_resp.json()["token"]
            sim = client.post(
                "/api/matches/demo/simulate",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert sim.status_code == 201
            live_ball = ws.receive_json()
            assert live_ball["type"] == "ball"
            assert live_ball["seq"] == 4


def test_ws_invalid_since_rejected(test_settings, fake_db):
    app = create_app(settings=test_settings, db=fake_db, start_simulator=False)
    with TestClient(app) as client:
        try:
            with client.websocket_connect("/ws?matchId=demo&since=-5") as ws:
                ws.receive_json()
            assert False, "Expected WebSocketDisconnect for negative since"
        except WebSocketDisconnect as exc:
            assert exc.code == 1008
