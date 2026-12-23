"""Apply small forward-only SQL migrations before the HTTP server starts."""
import logging
from pathlib import Path

from .store import connect


MIGRATIONS = Path(__file__).resolve().parents[1] / "db" / "migrations"


def run() -> None:
    with connect() as conn:
        # Serialize simultaneous API starts, including the first creation of the ledger.
        conn.execute("SELECT pg_advisory_xact_lock(761432905)")
        conn.execute("""CREATE TABLE IF NOT EXISTS analytics_schema_migrations (
            name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
        applied = {row["name"] for row in conn.execute("SELECT name FROM analytics_schema_migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name not in applied:
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO analytics_schema_migrations(name) VALUES (%s)", (path.name,))
                logging.info("Applied migration %s", path.name)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run()
