from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import migrations
from .config import Settings, get_settings
from .crynux.catalog import Catalog
from .crynux.client import CrynuxError
from .db import ensure_columns, make_engine, make_session_factory
from .errors import ScrubFilter, StudioHTTPError, ValidationProblem, register_secret, scrub
from .routers import auth, credentials, generations, prompts, system, telegram as telegram_router, uploads
from .runtime_secrets import ensure_dev_secrets
from .security.crypto import CredentialCipher
from .security.sessions import SessionService
from .services.credentials import ClientFactory, CredentialService
from .services.generations import AppSettings, GenerationService
from .services.jobs import JobManager
from .services.media import MediaStore
from .services.media_inputs import MediaInputs
from .services.users import UserService
from .telegram.bot import TelegramBot
from .telegram.handlers import BotHandlers
from .telegram.notifier import Notifier

log = logging.getLogger("studio")

STATUS_FOR = {"not_configured": 503, "credential_invalid": 409, "credential_unreadable": 409, "credits": 402, "rate_limit": 429,
              "invalid_request": 422, "model_unavailable": 422, "timeout": 504, "network": 502}
SENSITIVE_FIELDS = ("api_key", "base_url", "init_data", "token", "secret", "password", "hash")
CACHE_NO_STORE = ("/api/auth", "/api/credentials", "/api/config")
FRAME_ANCESTORS = "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org; base-uri 'self'; object-src 'none'; form-action 'self'"


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or get_settings()
    problems = settings.production_errors()
    if problems:
        raise RuntimeError("Refusing to start in production:\n  - " + "\n  - ".join(problems))
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    ensure_dev_secrets(settings)
    for handler in logging.getLogger().handlers:
        handler.addFilter(ScrubFilter())
    # httpx logs full request URLs at INFO, which would include endpoint tokens and the Telegram bot token.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    for w in settings.warnings():
        log.warning(w)
    if settings.bot_token:
        register_secret(settings.bot_token)

    engine = make_engine(settings.db_url)
    for note in migrations.migrate(engine):
        log.info("Database: %s", note)
    for col in ensure_columns(engine):
        log.info("Upgraded database: added column %s", col)
    sessions = make_session_factory(engine)

    cipher = CredentialCipher(settings.api_key_encryption_secret.get_secret_value(),
                              [p for p in settings.api_key_encryption_secret_previous.get_secret_value().split(",") if p.strip()])
    factory = ClientFactory(settings, transport)
    creds = CredentialService(sessions, settings, cipher, factory)
    store = MediaStore(settings.data_dir)
    inputs = MediaInputs(sessions, store)
    catalog = Catalog(creds, settings.catalog_ttl_seconds)
    jobs = JobManager(sessions=sessions, creds=creds, store=store, inputs=inputs, settings=settings)
    app_settings = AppSettings(sessions, settings)
    gens = GenerationService(sessions=sessions, creds=creds, catalog=catalog, jobs=jobs, store=store, app_settings=app_settings)
    users = UserService(sessions, settings)
    auth_sessions = SessionService(sessions, settings.session_ttl_seconds, settings.app_secret.get_secret_value())

    bot = TelegramBot(settings.bot_token, settings.telegram_api_base, http=httpx.AsyncClient(transport=transport)) if settings.telegram_configured else None
    notifier = Notifier(sessions, settings, bot, store)
    jobs.on_event = notifier.enqueue
    ctx = SimpleNamespace(
        settings=settings, sessions=sessions, creds=creds, catalog=catalog, jobs=jobs, store=store, inputs=inputs,
        app_settings=app_settings, gens=gens, users=users, auth_sessions=auth_sessions, bot=bot, notifier=notifier,
        factory=factory, bot_handlers=BotHandlers(SimpleNamespace(settings=settings, users=users, creds=creds, sessions=sessions), bot) if bot else None,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        seed = settings.legacy_seed
        if seed and settings.dev_auth_allowed:
            owner = users.dev_user(None)           # the local owner; their credential is theirs alone
            try:
                if creds.seed(owner.id, *seed):
                    log.info("Development: seeded the local owner's credential from CRYNUX_API_KEY / CRYNUX_BASE_URL")
            except Exception:
                log.exception("Could not seed the local owner's credential")
        jobs.resume_all()
        notifier.start()
        yield
        await notifier.stop()
        await jobs.shutdown()
        await factory.aclose()
        if bot:
            await bot.aclose()
            await ctx.bot._http.aclose()
        engine.dispose()

    app = FastAPI(title="Crynux Creator Studio", version="2.0.0", lifespan=lifespan)
    app.state.ctx = ctx
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.origins, allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"], allow_headers=["Content-Type", "X-CSRF-Token"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Content-Security-Policy", FRAME_ANCESTORS)
        if request.url.path.startswith(CACHE_NO_STORE):
            response.headers["Cache-Control"] = "no-store"
        return response

    def err(status: int, code: str, message: str, *, category: str, hint: str | None = None, details=None,
            field: str | None = None, upstream_status: int | None = None, upstream_message: str | None = None,
            retryable: bool | None = None) -> JSONResponse:
        """One error envelope for every failure: what happened, which category, the upstream facts, what to do."""
        body = {"code": code, "category": category, "message": message, "status": status, "field": field,
                "upstream_status": upstream_status, "upstream_message": upstream_message, "details": details,
                "hint": hint, "retryable": retryable}
        return JSONResponse(status_code=status, content={"error": {k: v for k, v in body.items() if v is not None}})

    @app.exception_handler(CrynuxError)
    async def _crynux(request: Request, exc: CrynuxError):
        log.warning("%s %s -> Crynux error [%s]: %s", request.method, request.url.path, exc.code, exc.message[:300])
        return err(STATUS_FOR.get(exc.code, 502), exc.code, exc.message, category=exc.category, hint=exc.hint, details=exc.details,
                   upstream_status=exc.status_code, upstream_message=exc.upstream, retryable=exc.retryable)

    @app.exception_handler(StudioHTTPError)
    async def _studio_http(request: Request, exc: StudioHTTPError):
        log.info("%s %s -> %s %s: %s", request.method, request.url.path, exc.status, exc.code, exc.message[:200])
        return err(exc.status, exc.code, exc.message, category=exc.category, hint=exc.hint, details=exc.details)

    @app.exception_handler(ValidationProblem)
    async def _validation_problem(request: Request, exc: ValidationProblem):
        log.info("%s %s -> 422 validation: %s", request.method, request.url.path, exc.message[:200])
        return err(422, exc.code, exc.message, category="validation_error", hint=exc.hint or "Fix the input named in the message and try again.",
                   details=exc.details, field=exc.field)

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException):
        cat = "validation_error" if 400 <= exc.status_code < 500 else "internal_error"
        return err(exc.status_code, "not_found" if exc.status_code == 404 else "http_error", str(exc.detail), category=cat)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        items = exc.errors()
        parts = []
        for e in items[:4]:
            loc = ".".join(str(x) for x in e["loc"] if x not in ("body", "query"))
            sensitive = any(w in loc.lower() for w in SENSITIVE_FIELDS)
            got = f" (got {e['input']!r})" if not sensitive and "input" in e and not isinstance(e["input"], (dict, list)) and len(repr(e["input"])) < 40 else ""
            parts.append(f"{loc}: {e['msg']}{got}" if loc else e["msg"])
        more = f" (and {len(items) - 4} more)" if len(items) > 4 else ""
        first_loc = ".".join(str(x) for x in items[0]["loc"] if x not in ("body", "query")) if items else None
        return err(422, "validation_error", "Invalid request: " + "; ".join(parts) + more, category="validation_error", field=first_loc,
                   hint="Correct the value named in the message and try again.",
                   details=[{"field": ".".join(str(x) for x in e["loc"] if x not in ("body", "query")), "message": e["msg"], "type": e["type"]} for e in items[:10]])

    @app.exception_handler(LookupError)
    async def _lookup(_: Request, exc: LookupError):
        return err(404, "not_found", str(exc.args[0]) if exc.args else "Not found.", category="validation_error")

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        eid = uuid.uuid4().hex[:8]
        log.error("Unhandled error %s on %s %s: %s", eid, request.method, request.url.path, type(exc).__name__, exc_info=True)
        text = scrub(f"{type(exc).__name__}: {exc}")[:300]
        return err(500, "internal_error", f"Internal error in the studio ({text}). Error id {eid}; the backend log has the full details.",
                   category="internal_error", details={"error_id": eid, "exception": type(exc).__name__},
                   hint=f"This is a bug in the studio, not a problem with your request. Look for error id {eid} in the backend log.")

    for r in (system.router, auth.router, credentials.router, uploads.router, generations.router, prompts.router, telegram_router.router):
        app.include_router(r)

    dist = settings.frontend_dist
    if dist and Path(dist).is_dir():
        dist = Path(dist).resolve()
        if (dist / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(404, "Not found.")
            candidate = (dist / full_path).resolve()
            if full_path and dist in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app


def app_factory() -> FastAPI:
    """Entry point for `uvicorn app.main:app_factory --factory`."""
    return create_app()
