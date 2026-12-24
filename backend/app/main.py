"""The server: the API, the web page, and the turns running behind them."""

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.datastructures import MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import areas
from app.accounts.api import Limits
from app.accounts.api import router as accounts
from app.chat.api import router as chat
from app.chat.runner import Runner
from app.core.config import Settings, get_settings
from app.core.db import Database
from app.core.hub import Hub
from app.kernel.api import router as shared
from app.kernel.domain import Domain, Kit, agenda, briefs
from app.kernel.loop import Loop
from app.llm.model import HttpModel, Model
from app.phone.api import router as phone
from app.phone.oldest import TooOld

WEB = Path(__file__).resolve().parents[2] / "web"
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)


class Headers:
    """Adds the safety headers. Plain ASGI, so that event streams pass through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = POLICY
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                if not scope["path"].startswith("/api/"):
                    headers["Cache-Control"] = "no-cache"
            await send(message)

        await self._app(scope, receive, with_headers)


def create_app(
    settings: Settings | None = None,
    model: Model | None = None,
    domains: Sequence[Domain] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    domains = areas.everything(settings) if domains is None else areas.checked(domains)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(settings.database_url)
        own = None
        if model is None:
            own = HttpModel(
                settings.llm_base_url,
                settings.llm_api_key.get_secret_value(),
                settings.llm_model,
                effort=settings.llm_reasoning_effort,
                max_tokens=settings.llm_max_tokens,
            )
        hub = Hub()
        kit = Kit(db, hub, model or own, partial(briefs, domains), partial(agenda, domains))
        runner = Runner(db, hub, kit.model, domains)
        loop = Loop(
            db, [chore for domain in domains if domain.chores for chore in domain.chores(kit)]
        )
        app.state.db, app.state.hub, app.state.runner = db, hub, runner
        runner.start()
        loop.start(runner.ready)
        try:
            yield
        finally:
            await loop.stop()
            await runner.stop()
            if own is not None:
                await own.close()
            db.close()

    app = FastAPI(title="Personal Agent", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.limits = Limits()
    app.state.undo = {kind: how for domain in domains for kind, how in domain.undo.items()}
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(TooOld)
    app.add_middleware(Headers)

    @app.exception_handler(RequestValidationError)
    def not_understood(request: Request, error: RequestValidationError) -> JSONResponse:
        """Without what was sent, which the answer would repeat otherwise: it may be a password."""
        wrong = [(one["loc"], one["type"]) for one in error.errors()]
        logging.getLogger(__name__).info("%s: %s", request.url.path, wrong)
        return JSONResponse({"detail": "发来的内容不对"}, 422)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        with app.state.db.begin() as session:
            session.execute(text("SELECT 1"))
        return {"status": "ok"}

    app.include_router(accounts)
    app.include_router(chat)
    app.include_router(shared)
    app.include_router(phone)
    for domain in domains:
        if domain.router is not None:
            app.include_router(domain.router)
    if WEB.is_dir():
        app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app


def app() -> FastAPI:
    """For uvicorn: `uvicorn app.main:app --factory`."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return create_app()
