"""
Adds the indexes, the view application_full, the status-history trigger and the
application role registry_app to the database, then sets the role's password from .env.

Run once from the project folder:  python3 apply_db_additions.py
Safe to run again: every statement in db_additions.sql is idempotent.
"""
from pathlib import Path

import psycopg2

from db_config import DB_ADMIN_CONFIG, DB_CONFIG

SQL_FILE = Path(__file__).parent / "db_additions.sql"


def main():
    conn = psycopg2.connect(**DB_ADMIN_CONFIG)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(SQL_FILE.read_text(encoding="utf-8"))
            if DB_CONFIG["user"] == "registry_app" and DB_CONFIG["password"]:
                cur.execute("ALTER ROLE registry_app PASSWORD %s", (DB_CONFIG["password"],))
                print("Password for registry_app set from .env")
            cur.execute("SELECT COUNT(*) FROM pg_trigger WHERE tgname = 'trg_application_status'")
            print("Trigger trg_application_status:", "OK" if cur.fetchone()[0] == 1 else "MISSING")
            cur.execute("SELECT COUNT(*) FROM pg_views WHERE viewname = 'application_full'")
            print("View application_full:", "OK" if cur.fetchone()[0] == 1 else "MISSING")
            cur.execute("SELECT COUNT(*) FROM pg_indexes WHERE indexname LIKE 'idx_%%'")
            print("Indexes idx_*:", cur.fetchone()[0])
        print("Done. The changes are committed.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
