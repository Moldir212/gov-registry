"""
Exports the data of the 8 application tables to data.sql, so anyone can load the
same demo data after schema.sql:   python3 export_data.py
Nothing in the database is changed: the script only reads.
"""
from pathlib import Path

import psycopg2

from db_config import DB_ADMIN_CONFIG

# Parents before children, so foreign keys are satisfied while loading.
TABLES = ["ministry", "institution", "service", "official",
          "citizen", "citizen_phone", "application", "document"]
OUT = Path(__file__).parent / "data.sql"


def main():
    conn = psycopg2.connect(**DB_ADMIN_CONFIG)
    conn.set_session(readonly=True)
    lines = ["-- Gov Registry demo data. Load after schema.sql:  psql -d government_registry -f data.sql",
             "BEGIN;"]
    try:
        with conn.cursor() as cur:
            for table in TABLES:
                cur.execute(f"SELECT * FROM {table} ORDER BY 1")
                cols = [d.name for d in cur.description]
                rows = cur.fetchall()
                lines.append(f"\n-- {table}: {len(rows)} rows")
                for row in rows:
                    values = cur.mogrify(", ".join(["%s"] * len(cols)), row).decode()
                    lines.append(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({values});")
                pk = cols[0]
                lines.append(f"SELECT setval(pg_get_serial_sequence('{table}', '{pk}'), "
                             f"COALESCE((SELECT MAX({pk}) FROM {table}), 1));")
                print(f"{table}: {len(rows)} rows")
    finally:
        conn.close()
    lines.append("COMMIT;")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved {OUT.name}")


if __name__ == "__main__":
    main()
