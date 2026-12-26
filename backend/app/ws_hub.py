"""In-memory WebSocket hub with single serialization, bounded queues, and gap-free replay."""

import asyncio
import json
import logging
from dataclasses import dataclass, field

from fastapi import WebSocket, WebSocketDisconnect

logger = logging.getLogger(__name__)

CLIENT_QUEUE_MAXSIZE = 100
MAX_REPLAY_BUFFER = 500


@dataclass(eq=False)
class ClientSession:
    websocket: WebSocket
    match_id: str
    queue: asyncio.Queue = field(
        default_factory=lambda: asyncio.Queue(maxsize=CLIENT_QUEUE_MAXSIZE)
    )
    replaying: bool = False
    replay_buffer: list[tuple[int | None, str]] = field(default_factory=list)
    sent_seqs: set[int] = field(default_factory=set)
    closed: bool = False
    writer_task: asyncio.Task | None = None


class WebSocketHub:
    """Broadcasts live match events with one bounded queue per connected client."""

    def __init__(self, *, queue_maxsize: int = CLIENT_QUEUE_MAXSIZE) -> None:
        self._queue_maxsize = queue_maxsize
        self._clients: dict[str, set[ClientSession]] = {}

    def client_count(self, match_id: str | None = None) -> int:
        if match_id is not None:
            return len(self._clients.get(match_id, ()))
        return sum(len(s) for s in self._clients.values())

    def register(
        self, websocket: WebSocket, match_id: str, *, replaying: bool
    ) -> ClientSession:
        client = ClientSession(
            websocket=websocket,
            match_id=match_id,
            queue=asyncio.Queue(maxsize=self._queue_maxsize),
            replaying=replaying,
        )
        self._clients.setdefault(match_id, set()).add(client)
        return client

    def unregister(self, client: ClientSession) -> None:
        client.closed = True
        group = self._clients.get(client.match_id)
        if group is not None:
            group.discard(client)
            if not group:
                self._clients.pop(client.match_id, None)
        if client.writer_task is not None and not client.writer_task.done():
            client.writer_task.cancel()

    def _enqueue_or_drop(self, client: ClientSession, raw: str) -> bool:
        """Push a pre-serialized message onto the client's bounded queue, or drop if slow."""
        if client.closed:
            return False
        try:
            client.queue.put_nowait(raw)
            return True
        except asyncio.QueueFull:
            logger.warning(
                "Dropping slow WebSocket client for match=%s (queue full)",
                client.match_id,
            )
            self.unregister(client)
            try:
                asyncio.get_running_loop().create_task(
                    client.websocket.close(code=1013, reason="Slow consumer dropped")
                )
            except RuntimeError:
                pass
            return False

    def broadcast(self, match_id: str, payload: dict) -> int:
        """Serialize payload once and fan it out to all clients watching match_id."""
        group = self._clients.get(match_id)
        if not group:
            return 0

        # Serialize once for all connected fans (saves CPU under fan-out).
        raw = json.dumps(payload, separators=(",", ":"))
        seq = payload.get("seq") if payload.get("type") == "ball" else None
        if seq is not None:
            seq = int(seq)

        delivered = 0
        for client in list(group):
            if client.closed:
                self.unregister(client)
                continue
            if client.replaying:
                if len(client.replay_buffer) >= MAX_REPLAY_BUFFER:
                    logger.warning(
                        "Dropping slow replaying client for match=%s",
                        client.match_id,
                    )
                    self.unregister(client)
                    continue
                client.replay_buffer.append((seq, raw))
                delivered += 1
            elif self._enqueue_or_drop(client, raw):
                delivered += 1
        return delivered

    async def _writer_loop(self, client: ClientSession) -> None:
        try:
            while not client.closed:
                raw = await client.queue.get()
                await client.websocket.send_text(raw)
        except asyncio.CancelledError:
            pass
        except Exception:
            # Disconnect or broken pipe; clean up quietly.
            pass
        finally:
            self.unregister(client)

    def start_writer(self, client: ClientSession) -> None:
        client.writer_task = asyncio.create_task(self._writer_loop(client))

    def finish_replay(self, client: ClientSession) -> None:
        """Flush buffered live events after DB replay, skipping any already-sent seqs."""
        for buf_seq, buf_raw in client.replay_buffer:
            if client.closed:
                break
            if buf_seq is not None and buf_seq in client.sent_seqs:
                continue
            if buf_seq is not None:
                client.sent_seqs.add(buf_seq)
            if not self._enqueue_or_drop(client, buf_raw):
                break
        client.replay_buffer.clear()
        client.sent_seqs.clear()
        client.replaying = False

    async def handle_connection(
        self,
        websocket: WebSocket,
        db,
        match_id: str,
        since: int | None,
        serialize_ball_fn,
    ) -> None:
        """Accept a WS client, optionally replay seq > since with zero gaps, and stream live."""
        await websocket.accept()
        need_replay = since is not None
        # Step 1: Register FIRST so live events arriving during DB replay are buffered.
        client = self.register(websocket, match_id, replaying=need_replay)
        self.start_writer(client)

        try:
            if need_replay:
                # Step 2: Query every ball with seq > since in ascending order.
                cursor = db.balls.find(
                    {
                        "matchId": match_id,
                        "cycle": {"$exists": True},
                        "seq": {"$gt": since},
                    }
                ).sort("seq", 1)
                async for doc in cursor:
                    if client.closed:
                        return
                    ball = serialize_ball_fn(doc)
                    seq = int(ball["seq"])
                    if seq in client.sent_seqs:
                        continue
                    client.sent_seqs.add(seq)
                    raw = json.dumps(ball, separators=(",", ":"))
                    if not self._enqueue_or_drop(client, raw):
                        return

                # Step 3: Atomically flush buffer & switch to live mode (no await inside).
                self.finish_replay(client)

            # Keep connection alive until client disconnects.
            while not client.closed:
                try:
                    msg = await websocket.receive_text()
                    if msg == "ping":
                        self._enqueue_or_drop(client, '{"type":"pong"}')
                except WebSocketDisconnect:
                    break
                except Exception:
                    break
        finally:
            self.unregister(client)
