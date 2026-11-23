import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from backend.app import config
from backend.app.database import SessionLocal
from backend.app.migrate import run_migrations
from backend.app.services import crypto, scan_worker
from backend.app.routers import ai, analytics, auth, gmail, inbox, tasks


def _production_checks() -> None:
    """When served over https (SESSION_HTTPS_ONLY=true) refuse to start with unsafe settings."""
    if not config.SESSION_HTTPS_ONLY:
        if not crypto.enabled():
            logging.getLogger("daywell").warning(
                "TOKEN_ENCRYPTION_KEY is not set: Gmail tokens are stored unencrypted. Fine locally, not when deployed.")
        return
    problems = []
    if not config.SECRET_KEY:
        problems.append("SECRET_KEY")
    if not crypto.enabled():
        problems.append("TOKEN_ENCRYPTION_KEY")
    if not config.ALLOWED_EMAILS:
        problems.append("ALLOWED_EMAILS")
    if problems:
        raise RuntimeError("Refusing to start in production without: " + ", ".join(problems))


@asynccontextmanager
async def lifespan(app: FastAPI):
    _production_checks()
    run_migrations()  # idempotent: creates new tables / columns, keeps your data
    with SessionLocal() as db:
        encrypted = crypto.encrypt_existing(db)  # encrypts tokens saved before a key was set
        if encrypted:
            logging.getLogger("daywell").info("Encrypted %s stored Gmail token(s).", encrypted)
    scan_worker.start()
    yield
    scan_worker.stop()


app = FastAPI(
    title="Daywell",
    description="Your personal AI productivity assistant",
    version="2.0.0",
    lifespan=lifespan,
    docs_url=None if config.SESSION_HTTPS_ONLY else "/docs",  # no public API docs in production
    redoc_url=None, openapi_url=None if config.SESSION_HTTPS_ONLY else "/openapi.json",
)

_secret = config.SECRET_KEY
if not _secret:
    _secret = secrets.token_urlsafe(32)
    logging.getLogger("daywell").warning(
        "SECRET_KEY is not set: using a temporary one, so everyone is signed out on every restart. "
        "Set SECRET_KEY in .env (required for deployment).")
if not config.ALLOWED_EMAILS:
    logging.getLogger("daywell").warning("ALLOWED_EMAILS is empty: nobody can sign in. Set it in .env.")

app.add_middleware(
    SessionMiddleware, secret_key=_secret, max_age=config.SESSION_DAYS * 86400,
    same_site="lax", https_only=config.SESSION_HTTPS_ONLY, session_cookie="daywell_session",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(tasks.router)
app.include_router(ai.router)
app.include_router(analytics.router)
app.include_router(gmail.router)
app.include_router(inbox.router)


@app.get("/api/health")
def health_check():
    return {"status": "healthy", "application": "Daywell"}


# Serve the existing frontend at /app/ so the Gmail sign-in can redirect back to it.
_frontend = config.BASE_DIR / "frontend"
if Path(_frontend).exists():
    app.mount("/app", StaticFiles(directory=_frontend, html=True), name="frontend")


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/app/")
