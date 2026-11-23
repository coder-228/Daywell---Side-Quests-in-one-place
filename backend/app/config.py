"""Central configuration. Everything can be overridden with environment variables or a .env file."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]  # the "dashboard" folder
load_dotenv(BASE_DIR / ".env")

# --- LLM provider ---
# "ollama" (local) or "openai" (any OpenAI-compatible API: Groq, OpenRouter, Gemini's
# OpenAI endpoint, OpenAI itself...). If it is unreachable, Daywell falls back to simple rules.
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama").lower()
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
OLLAMA_TIMEOUT = float(os.getenv("OLLAMA_TIMEOUT", "90"))
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").rstrip("/")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "60"))
# Free tiers are rate limited: minimum seconds between hosted-LLM calls (e.g. 2.5 for ~25/min).
LLM_MIN_INTERVAL = float(os.getenv("LLM_MIN_INTERVAL", "0"))

# --- Gmail / Google OAuth ---
# Alternative to the file, for hosts without file uploads: paste the whole JSON into this variable.
GOOGLE_CLIENT_SECRETS_JSON = os.getenv("GOOGLE_CLIENT_SECRETS_JSON", "")
GOOGLE_CLIENT_SECRETS = Path(
    os.getenv("GOOGLE_CLIENT_SECRETS", BASE_DIR / "backend" / "client_secret.json")
)
GOOGLE_REDIRECT_URI = os.getenv(  # linking a Gmail inbox
    "GOOGLE_REDIRECT_URI", "http://127.0.0.1:8000/api/gmail/callback"
)
GOOGLE_LOGIN_REDIRECT_URI = os.getenv(  # signing in to Daywell
    "GOOGLE_LOGIN_REDIRECT_URI", "http://127.0.0.1:8000/api/auth/callback"
)
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
LOGIN_SCOPES = ["openid", "https://www.googleapis.com/auth/userinfo.email",
                "https://www.googleapis.com/auth/userinfo.profile"]

# --- Sessions / access control ---
SECRET_KEY = os.getenv("SECRET_KEY", "")  # REQUIRED in production; python -c "import secrets;print(secrets.token_urlsafe(32))"
SESSION_HTTPS_ONLY = os.getenv("SESSION_HTTPS_ONLY", "false").lower() in ("1", "true", "yes")
SESSION_DAYS = int(os.getenv("SESSION_DAYS", "14"))
# Comma-separated Google emails allowed to sign in. "*" lets any Google account in.
ALLOWED_EMAILS = [e.strip().lower() for e in os.getenv("ALLOWED_EMAILS", "").split(",") if e.strip()]

# Where the browser is sent after Google's consent screen. The backend also serves the
# frontend at /app/, so this default works without Live Server.
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://127.0.0.1:8000/app/")

CORS_ORIGINS = [
    o.strip()
    for o in os.getenv(
        "CORS_ORIGINS",
        "http://127.0.0.1:5500,http://localhost:5500,http://127.0.0.1:8000,http://localhost:8000",
    ).split(",")
    if o.strip()
]

NEGLECT_DAYS = int(os.getenv("NEGLECT_DAYS", "7"))

# --- Encryption of stored Gmail tokens ---
# Any long random string (same generator as SECRET_KEY). Comma-separate several to rotate keys:
# the first encrypts new data, the others can still decrypt old data. REQUIRED when deployed.
TOKEN_ENCRYPTION_KEY = os.getenv("TOKEN_ENCRYPTION_KEY", "")

# Background scan worker
WORKER_POLL_SECONDS = float(os.getenv("WORKER_POLL_SECONDS", "2"))
JOB_STALE_SECONDS = int(os.getenv("JOB_STALE_SECONDS", "180"))  # a running job with no heartbeat this long is resumed
JOB_MAX_ATTEMPTS = int(os.getenv("JOB_MAX_ATTEMPTS", "3"))
