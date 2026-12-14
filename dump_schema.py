"""
Reads the REAL structure of the government_registry database and saves it to schema_report.txt.
Nothing in the database is changed: the script only runs SELECT queries.
Run:  python3 dump_schema.py
"""
import psycopg2

from db_config import DB_ADMIN_CONFIG as DB_CONFIG  # settings from .env, no password in code

OUT = "schema_report.txt"


def q(cur, sql, params=None):
    cur.execute(sql, params)
    return cur.fetchall()


def main():
    conn = psycopg2.connect(**DB_CONFIG)
    conn.set_session(readonly=True)
    cur = conn.cursor()
    lines = []
    w = lines.append

    w("=== SERVER ===")
    w(q(cur, "SELECT version()")[0][0])
    w("")

    w("=== SCHEMAS ===")
    for (s,) in q(cur, """SELECT nspname FROM pg_namespace
                          WHERE nspname NOT LIKE 'pg_%' AND nspname <> 'information_schema' ORDER BY 1"""):
        w(s)
    w("")

    tables = [t for (t,) in q(cur, """SELECT table_name FROM information_schema.tables
                                       WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                                       ORDER BY 1""")]

    w("=== TABLES (public) + ROW COUNTS ===")
    for t in tables:
        n = q(cur, f'SELECT COUNT(*) FROM public."{t}"')[0][0]
        w(f"{t}: {n} rows")
    w("")

    w("=== TABLE DEFINITIONS (reconstructed from the catalog) ===")
    for t in tables:
        cols = q(cur, """
            SELECT column_name, data_type, character_maximum_length, numeric_precision, numeric_scale,
                   is_nullable, column_default, is_identity
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            ORDER BY ordinal_position""", (t,))
        w(f"CREATE TABLE {t} (")
        parts = []
        for name, dtype, clen, nprec, nscale, nullable, default, ident in cols:
            typ = dtype.upper()
            if clen:
                typ += f"({clen})"
            elif dtype == "numeric" and nprec:
                typ += f"({nprec},{nscale})"
            s = f"    {name} {typ}"
            if ident == "YES":
                s += " GENERATED AS IDENTITY"
            if default:
                s += f" DEFAULT {default}"
            if nullable == "NO":
                s += " NOT NULL"
            parts.append(s)
        cons = q(cur, """
            SELECT c.conname, c.contype, pg_get_constraintdef(c.oid)
            FROM pg_constraint c
            JOIN pg_class r ON r.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = r.relnamespace
            WHERE n.nspname = 'public' AND r.relname = %s
            ORDER BY CASE c.contype WHEN 'p' THEN 1 WHEN 'u' THEN 2 WHEN 'f' THEN 3 WHEN 'c' THEN 4 ELSE 5 END, 1""", (t,))
        for cname, ctype, cdef in cons:
            parts.append(f"    CONSTRAINT {cname} {cdef}")
        w(",\n".join(parts))
        w(");")
        w("")

    w("=== CONSTRAINT COUNTS (public) ===")
    for ctype, label in [("p", "PRIMARY KEY"), ("f", "FOREIGN KEY"), ("c", "CHECK"), ("u", "UNIQUE")]:
        n = q(cur, """SELECT COUNT(*) FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace
                      WHERE n.nspname = 'public' AND c.contype = %s""", (ctype,))[0][0]
        w(f"{label}: {n}")
    n = q(cur, """SELECT COUNT(*) FROM information_schema.columns
                  WHERE table_schema = 'public' AND is_nullable = 'NO'""")[0][0]
    w(f"NOT NULL columns: {n}")
    w("")

    w("=== INDEXES (public) ===")
    for t, i, d in q(cur, "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2"):
        w(f"{t}: {d}")
    w("")

    w("=== VIEWS (public) ===")
    rows = q(cur, "SELECT viewname, definition FROM pg_views WHERE schemaname = 'public' ORDER BY 1")
    w("(none)" if not rows else "")
    for v, d in rows:
        w(f"CREATE VIEW {v} AS{d}")
    rows = q(cur, "SELECT matviewname FROM pg_matviews WHERE schemaname = 'public'")
    w("Materialized views: " + (", ".join(r[0] for r in rows) if rows else "(none)"))
    w("")

    w("=== TRIGGERS (public, user-defined) ===")
    rows = q(cur, """SELECT c.relname, t.tgname, pg_get_triggerdef(t.oid)
                     FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                     JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE n.nspname = 'public' AND NOT t.tgisinternal ORDER BY 1, 2""")
    w("(none)" if not rows else "")
    for r in rows:
        w(f"{r[0]}: {r[2]}")
    w("")

    w("=== FUNCTIONS / PROCEDURES (public) ===")
    rows = q(cur, """SELECT p.proname, p.prokind, pg_get_functiondef(p.oid)
                     FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                     WHERE n.nspname = 'public' ORDER BY 1""")
    w("(none)" if not rows else "")
    for name, kind, d in rows:
        w(f"-- {name} ({'procedure' if kind == 'p' else 'function'})")
        w(d)
    w("")

    w("=== ROLES (non-system) ===")
    for r in q(cur, """SELECT rolname, rolsuper, rolcanlogin FROM pg_roles
                       WHERE rolname NOT LIKE 'pg_%' ORDER BY 1"""):
        w(f"{r[0]}  superuser={r[1]}  can_login={r[2]}")
    w("")
    w("=== GRANTS on public tables (to roles other than postgres) ===")
    rows = q(cur, """SELECT grantee, table_name, string_agg(privilege_type, ', ' ORDER BY privilege_type)
                     FROM information_schema.role_table_grants
                     WHERE table_schema = 'public' AND grantee NOT IN ('postgres', 'PUBLIC')
                     GROUP BY 1, 2 ORDER BY 1, 2""")
    w("(none)" if not rows else "")
    for r in rows:
        w(f"{r[0]} on {r[1]}: {r[2]}")
    w("")

    w("=== DATA SANITY CHECKS ===")
    if "application" in tables:
        for s, n in q(cur, "SELECT status, COUNT(*) FROM application GROUP BY 1 ORDER BY 1"):
            w(f"application status {s}: {n}")
    if "document" in tables:
        for s, n in q(cur, "SELECT status, COUNT(*) FROM document GROUP BY 1 ORDER BY 1"):
            w(f"document status {s}: {n}")
    if "institution" in tables:
        for s, n in q(cur, "SELECT type, COUNT(*) FROM institution GROUP BY 1 ORDER BY 1"):
            w(f"institution type {s}: {n}")

    w("")
    w("=== PYTHON PACKAGES (versions installed on this computer) ===")
    import sys
    from importlib import metadata
    w(f"python {sys.version.split()[0]}")
    for pkg in ["fastapi", "starlette", "uvicorn", "jinja2", "psycopg2", "psycopg2-binary", "python-multipart"]:
        try:
            w(f"{pkg} {metadata.version(pkg)}")
        except metadata.PackageNotFoundError:
            w(f"{pkg} (not installed)")

    conn.close()
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(str(x) for x in lines) + "\n")
    print(f"Done: {OUT} saved ({len(tables)} tables).")


if __name__ == "__main__":
    main()
