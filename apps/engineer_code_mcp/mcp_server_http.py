#!/usr/bin/env python3

import contextlib
import hmac
import logging
import os
from typing import AsyncIterator

import uvicorn
from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp, StreamableHTTPSessionManager
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from server import EngineerCodeService, setup_server

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

HTTP_BIND = os.getenv("ENGINEER_CODE_MCP_BIND", "0.0.0.0")
HTTP_PORT = int(os.getenv("ENGINEER_CODE_MCP_PORT", "9010"))
HTTP_PATH = os.getenv("ENGINEER_CODE_MCP_PATH", "/mcp")
AUTH_TOKEN_FILE_ENV = "ENGINEER_CODE_MCP_AUTH_TOKEN_FILE"
PUBLIC_PATHS = frozenset({"/health"})


def _normalize_path(path: str) -> str:
    candidate = path.strip() or "/mcp"
    if not candidate.startswith("/"):
        candidate = f"/{candidate}"
    return candidate.rstrip("/") or "/"


def _health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "healthy"})


def load_auth_token(token_file: str | None) -> str | None:
    """Read the MCP bearer token from a file; unset means authentication is disabled."""
    if not token_file:
        return None
    with open(token_file, encoding="utf-8") as handle:
        token = handle.read().strip()
    if not token:
        raise RuntimeError(f"{AUTH_TOKEN_FILE_ENV} points to an empty token file")
    return token


class BearerAuthMiddleware:
    """Rejects requests without exactly one matching `Authorization: Bearer <token>` header."""

    def __init__(self, app: ASGIApp, token: str, public_paths: frozenset[str] = PUBLIC_PATHS) -> None:
        self.app = app
        self._expected = token.encode("utf-8")
        self._public_paths = public_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in self._public_paths or self._is_authorized(scope):
            await self.app(scope, receive, send)
            return
        response = JSONResponse(
            {"error": "unauthorized"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
        await response(scope, receive, send)

    def _is_authorized(self, scope: Scope) -> bool:
        values = [value for name, value in scope.get("headers", []) if name == b"authorization"]
        if len(values) != 1:
            return False
        scheme, _, credential = values[0].partition(b" ")
        if scheme.lower() != b"bearer" or not credential:
            return False
        return hmac.compare_digest(credential.strip(), self._expected)


def create_app() -> Starlette:
    auth_token = load_auth_token(os.getenv(AUTH_TOKEN_FILE_ENV))
    service = EngineerCodeService.from_env()
    server = Server("engineer-code-mcp")
    server.instructions = (
        "Safe code-repository assistant tools with strict allowlist and path-boundary enforcement"
    )
    setup_server(server, service)

    session_manager = StreamableHTTPSessionManager(app=server)
    streamable_http_app = StreamableHTTPASGIApp(session_manager)
    mcp_path = _normalize_path(HTTP_PATH)

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        logger.info("Loaded %d allowlisted project(s)", len(service.projects))
        async with session_manager.run():
            yield

    app = Starlette(
        routes=[
            Route(mcp_path, endpoint=streamable_http_app, methods=["GET", "POST", "DELETE", "OPTIONS"]),
            Route("/health", endpoint=_health, methods=["GET"]),
        ],
        lifespan=lifespan,
    )
    if auth_token is not None:
        app.add_middleware(BearerAuthMiddleware, token=auth_token)
        logger.info("Bearer authentication enabled for %s", mcp_path)
    else:
        logger.warning("%s is unset; MCP endpoint accepts unauthenticated requests", AUTH_TOKEN_FILE_ENV)
    return app


def main() -> None:
    app = create_app()
    logger.info("Starting engineer-code-mcp on %s:%s", HTTP_BIND, HTTP_PORT)
    uvicorn.run(app, host=HTTP_BIND, port=HTTP_PORT, log_level="info")


if __name__ == "__main__":
    main()
