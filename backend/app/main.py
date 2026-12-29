"""Application factory and server entry point."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from backend import __version__
from backend.intelligence.registry import Predictor

from .api import routes, streams
from .database import Database
from .experiments import Experiments
from .service import Conflict, SimulationService
from .settings import Settings

logger = logging.getLogger("uvicorn.error")


class OriginGuard:
    """Refuses state changes and WebSockets that come from other websites.

    CORS only stops foreign pages from reading responses. Without this check, any page open in the
    same browser could start or alter a simulation on localhost.
    """

    def __init__(self, app: ASGIApp, allowed: set[str]) -> None:
        self.app, self.allowed = app, allowed

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = Headers(scope=scope)
            origin = headers.get("origin")
            own = {f"{s}://{headers.get('host')}" for s in ("http", "https")}
            foreign = origin is not None and origin not in self.allowed | own
            if foreign and scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            if foreign and scope["method"] not in ("GET", "HEAD", "OPTIONS"):
                response = JSONResponse({"detail": "origin not allowed"}, 403)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_environment()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = Database(settings.database)
        predictor = None
        try:
            predictor = Predictor(settings.models)
        except (FileNotFoundError, ValueError) as error:
            logger.warning("Predictions are off: %s", error)
        service = SimulationService(database, settings.kept_runs, settings.max_links, predictor)
        app.state.settings, app.state.database = settings, database
        app.state.service = service
        app.state.experiments = experiments = Experiments(
            database, settings.experiments, settings.experiment_jobs, settings.max_links
        )
        app.state.presets = routes.load_presets(settings.scenarios)
        service.create(app.state.presets["default"])
        yield
        service.shutdown()
        experiments.shutdown()
        database.close()

    app = FastAPI(
        title="Aether6",
        version=__version__,
        lifespan=lifespan,
        description="Local research API. All data is simulated.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type"],
    )
    app.add_middleware(OriginGuard, allowed=set(settings.allowed_origins))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))

    @app.exception_handler(Conflict)
    async def conflict(_: Request, error: Any) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, 409)

    @app.exception_handler(ValueError)
    async def invalid(_: Request, error: Any) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, 422)

    app.include_router(routes.router)
    app.include_router(streams.router)
    if settings.frontend.is_dir():
        app.mount("/", StaticFiles(directory=settings.frontend, html=True), name="frontend")
    return app


def serve() -> None:
    settings = Settings.from_environment()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info")
