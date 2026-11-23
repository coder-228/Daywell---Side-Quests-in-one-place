"""Idempotent schema setup. Safe to run on an existing Daywell database:
creates any new tables and adds the new columns to `tasks` without touching your data."""
from sqlalchemy import inspect, text

from backend.app import models  # noqa: F401  (registers tables)
from backend.app.database import Base, engine

NEW_TASK_COLUMNS = {
    "created_at": "TIMESTAMP",
    "updated_at": "TIMESTAMP",
    "completed_at": "TIMESTAMP",
    "steps": "JSON",
    "source_account": "VARCHAR(255)",
    "source_message_id": "VARCHAR(255)",
    "user_id": "INTEGER REFERENCES users(id) ON DELETE CASCADE",
}
OWNER_COLUMN = {  # tables that gained a user_id column in the multi-user milestone
    "email_accounts": "INTEGER REFERENCES users(id) ON DELETE CASCADE",
    "inbox_items": "INTEGER REFERENCES users(id) ON DELETE CASCADE",
}


def run_migrations() -> None:
    Base.metadata.create_all(bind=engine)  # creates email_accounts / inbox_items if missing

    insp = inspect(engine)
    existing = {col["name"] for col in insp.get_columns("tasks")}
    owner_missing = {t: ddl for t, ddl in OWNER_COLUMN.items()
                     if "user_id" not in {c["name"] for c in insp.get_columns(t)}}
    with engine.begin() as conn:
        for name, ddl in NEW_TASK_COLUMNS.items():
            if name not in existing:
                conn.execute(text(f"ALTER TABLE tasks ADD COLUMN {name} {ddl}"))
        for table, ddl in owner_missing.items():
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN user_id {ddl}"))
        if engine.dialect.name == "postgresql":  # accounts used to be unique by email alone
            conn.execute(text("ALTER TABLE email_accounts DROP CONSTRAINT IF EXISTS email_accounts_email_key"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_email_accounts_user_email "
                          "ON email_accounts (user_id, email)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_tasks_user_id ON tasks (user_id)"))
        conn.execute(text("UPDATE tasks SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL"))
        conn.execute(text("UPDATE tasks SET updated_at = created_at WHERE updated_at IS NULL"))
