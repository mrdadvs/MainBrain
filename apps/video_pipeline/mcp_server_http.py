#!/usr/bin/env python3
"""
MainBrain VideoDB MCP Server over official Streamable HTTP transport.

Reuses the existing tool handlers from mcp_server.py without duplicating logic.
"""

import contextlib
import logging
import os
import sys
from typing import AsyncIterator

from sqlalchemy import text
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
import uvicorn

from mcp.server import Server
from mcp.server.streamable_http_manager import (
    StreamableHTTPASGIApp,
    StreamableHTTPSessionManager,
)

from db import SessionLocal
from background_workers import BackgroundWorkers
from mcp_server import setup_server

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger(__name__)

HTTP_BIND = os.getenv("MCP_HTTP_BIND", "0.0.0.0")
HTTP_PORT = int(os.getenv("MCP_HTTP_PORT", "9001"))
MCP_HTTP_PATH = os.getenv("MCP_HTTP_PATH", "/mcp")
ENABLE_BACKGROUND_WORKERS = os.getenv("MB_ENABLE_BACKGROUND_WORKERS", "0") == "1"
WORKER_ROLE = os.getenv("MB_WORKER_ROLE", "api")
PRIMARY_WORKER_ROLE = os.getenv("MB_PRIMARY_WORKER_ROLE", "primary")


def should_run_background_workers() -> bool:
    return ENABLE_BACKGROUND_WORKERS and WORKER_ROLE == PRIMARY_WORKER_ROLE


def _normalize_path(path: str) -> str:
    normalized = path.strip() or "/mcp"
    if not normalized.startswith("/"):
        normalized = f"/{normalized}"
    return normalized.rstrip("/") or "/"


def _check_database() -> None:
    session = SessionLocal()
    try:
        session.execute(text("SELECT 1"))
    finally:
        session.close()


async def _health(_: Request) -> JSONResponse:
    try:
        _check_database()
        return JSONResponse({"status": "healthy"})
    except Exception as exc:
        logger.error("Health check failed: %s", exc)
        return JSONResponse({"status": "unhealthy", "error": str(exc)}, status_code=503)


def create_app() -> Starlette:
    server = Server("mainbrain-videodb-ro")
    server.instructions = "VideoDB access for ingest, processing, and search tools"
    setup_server(server)
    workers = BackgroundWorkers()

    session_manager = StreamableHTTPSessionManager(app=server)
    streamable_http_app = StreamableHTTPASGIApp(session_manager)
    mcp_path = _normalize_path(MCP_HTTP_PATH)

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        _check_database()
        logger.info("Database connection verified")
        should_run_workers = should_run_background_workers()
        if should_run_workers:
            workers.start()
            logger.info("Background workers enabled for role '%s'", WORKER_ROLE)
        else:
            logger.info(
                "Background workers disabled (MB_ENABLE_BACKGROUND_WORKERS=%s, MB_WORKER_ROLE=%s, MB_PRIMARY_WORKER_ROLE=%s)",
                int(ENABLE_BACKGROUND_WORKERS),
                WORKER_ROLE,
                PRIMARY_WORKER_ROLE,
            )
        async with session_manager.run():
            try:
                yield
            finally:
                if should_run_workers:
                    workers.stop()

    return Starlette(
        routes=[
            Route(
                mcp_path,
                endpoint=streamable_http_app,
                methods=["GET", "POST", "DELETE", "OPTIONS"],
            ),
            Route("/health", endpoint=_health, methods=["GET"]),
        ],
        lifespan=lifespan,
    )


def main() -> None:
    logger.info("Starting VideoDB MCP Streamable HTTP server on %s:%s", HTTP_BIND, HTTP_PORT)
    app = create_app()
    uvicorn.run(app, host=HTTP_BIND, port=HTTP_PORT, log_level="info")


if __name__ == "__main__":
    main()
