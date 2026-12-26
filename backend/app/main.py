import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.ai import generate_commentary, router as ai_router
from app.auth import router as auth_router
from app.chat import router as chat_router
from app.config import load_settings
from app.db import create_mongo_client, ensure_indexes, seed_admin
from app.email_service import send_otp_email
from app.llm import generate_text
from app.matches import router as matches_router
from app.predictions import router as predictions_router, score_completed_overs
from app.simulator import (
    DEMO_MATCH_ID,
    ensure_match_exists,
    load_cycle_balls,
    run_demo_simulator,
    serialize_ball,
)
from app.sportmonks import router as sportmonks_router
from app.ws_hub import WebSocketHub

logger = logging.getLogger(__name__)


def create_app(
    *,
    settings=None,
    db=None,
    otp_sender=None,
    llm_fn=None,
    start_simulator: bool = True,
    enable_commentary: bool = True,
) -> FastAPI:
    cfg = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = cfg
        app.state.send_otp_email = otp_sender or send_otp_email
        app.state.llm_fn = llm_fn or generate_text
        app.state.ws_hub = WebSocketHub()

        async def _emit_commentary(ball: dict) -> None:
            try:
                text, source = await generate_commentary(
                    ball, cfg, llm_fn=app.state.llm_fn
                )
                app.state.ws_hub.broadcast(
                    ball["matchId"],
                    {
                        "type": "commentary",
                        "matchId": ball["matchId"],
                        "seq": ball["seq"],
                        "cycle": ball["cycle"],
                        "text": text,
                        "source": source,
                    },
                )
            except Exception:
                logger.exception("Commentary generation failed for seq=%s", ball.get("seq"))

        async def on_ball_saved(ball: dict) -> None:
            # 1) Ball is already saved in MongoDB; broadcast it FIRST immediately.
            app.state.ws_hub.broadcast(ball["matchId"], ball)

            # 2) Score any completed overs idempotently and notify leaderboard watchers.
            try:
                match_doc = await ensure_match_exists(app.state.db, ball["matchId"])
                cycle_balls = await load_cycle_balls(
                    app.state.db, ball["matchId"], ball["cycle"]
                )
                scored_count = await score_completed_overs(
                    app.state.db, match_doc, cycle_balls
                )
                if scored_count > 0:
                    app.state.ws_hub.broadcast(
                        ball["matchId"],
                        {
                            "type": "leaderboard",
                            "matchId": ball["matchId"],
                            "cycle": ball["cycle"],
                        },
                    )
            except Exception:
                logger.exception("Prediction scoring failed for seq=%s", ball.get("seq"))

            # 3) Generate one-line commentary asynchronously AFTER the ball broadcast.
            if enable_commentary and app.state.ws_hub.client_count(ball["matchId"]) > 0:
                asyncio.create_task(_emit_commentary(ball))

        app.state.on_ball_saved = on_ball_saved

        mongo_client = None
        if db is not None:
            app.state.db = db
        else:
            mongo_client = create_mongo_client(cfg)
            app.state.mongo_client = mongo_client
            app.state.db = mongo_client[cfg.mongodb_db]

        await ensure_indexes(app.state.db)
        await seed_admin(app.state.db, cfg)
        await ensure_match_exists(app.state.db, DEMO_MATCH_ID)

        stop_event = asyncio.Event()
        sim_task = None
        if start_simulator:
            sim_task = asyncio.create_task(run_demo_simulator(app, stop_event))

        try:
            yield
        finally:
            stop_event.set()
            if sim_task is not None:
                sim_task.cancel()
                try:
                    await sim_task
                except asyncio.CancelledError:
                    pass
            if mongo_client is not None:
                await mongo_client.close()

    app = FastAPI(title="Krikbuzz Live", version="0.6.0", lifespan=lifespan)

    if cfg.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    @app.websocket("/ws")
    async def websocket_endpoint(
        websocket: WebSocket,
        matchId: str = Query(default=DEMO_MATCH_ID),
        since: str | None = Query(default=None),
    ):
        parsed_since: int | None = None
        if since is not None and since != "":
            try:
                parsed_since = int(since)
            except ValueError:
                await websocket.close(code=1008, reason="Invalid since parameter")
                return
            if parsed_since < 0:
                await websocket.close(code=1008, reason="since must be >= 0")
                return

        await app.state.ws_hub.handle_connection(
            websocket=websocket,
            db=app.state.db,
            match_id=matchId,
            since=parsed_since,
            serialize_ball_fn=serialize_ball,
        )

    app.include_router(auth_router)
    app.include_router(matches_router)
    app.include_router(predictions_router)
    app.include_router(ai_router)
    app.include_router(chat_router)
    app.include_router(sportmonks_router)

    # Serve the built React app in production (one Docker service).
    static_dir = Path(cfg.static_dir) if cfg.static_dir else None
    if static_dir and static_dir.is_dir():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        index_file = static_dir / "index.html"

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path == "api":
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (static_dir / full_path).resolve()
            if (
                full_path
                and candidate.is_file()
                and static_dir.resolve() in candidate.parents
            ):
                return FileResponse(candidate)
            return FileResponse(index_file)

    return app


app = create_app()
