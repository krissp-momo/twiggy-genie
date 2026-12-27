from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route

from app.api import router as api_router
from app.mcp_server import mcp_asgi_app, mcp_server

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Start the MCP StreamableHTTP session manager for the lifetime of the FastAPI app."""
    async with mcp_server.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, bool]:
    """Liveness check for Render and uptime monitors."""
    return {"ok": True}


app.include_router(api_router)

# Exact-path /mcp mount (no trailing-slash 307 redirect) with full Bearer auth middleware.
app.router.routes.append(Route("/mcp", endpoint=mcp_asgi_app))

if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
