import os

from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker, declarative_base

from backend.app import config  # noqa: F401  (loads .env before we read DB_PASSWORD)

# DATABASE_URL (optional) overrides the default local PostgreSQL connection.


def normalise_database_url(url: str) -> str:
    """Hosts hand out postgres:// or postgresql:// URLs; we use the psycopg 3 driver."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


_override = os.getenv("DATABASE_URL")
if _override:
    _override = normalise_database_url(_override)

DATABASE_URL = _override or URL.create(
    drivername="postgresql+psycopg",
    username=os.getenv("DB_USER", "postgres"),
    password=os.getenv("DB_PASSWORD"),
    host=os.getenv("DB_HOST", "localhost"),
    port=int(os.getenv("DB_PORT", "5432")),
    database=os.getenv("DB_NAME", "daywell"),
)

_is_sqlite = str(DATABASE_URL).startswith("sqlite")
# prepare_threshold=None keeps psycopg compatible with pooled (PgBouncer) connection strings.
_connect_args = {"check_same_thread": False} if _is_sqlite else {"prepare_threshold": None}
# pool_recycle: serverless Postgres (e.g. Neon) closes idle connections.
engine = create_engine(DATABASE_URL, pool_pre_ping=True, pool_recycle=240, connect_args=_connect_args)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
