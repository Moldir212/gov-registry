# Gov Registry

A unified state registry of Kazakhstan: citizens, ministries, institutions, the services they provide,
citizens' applications and the documents issued for them. Built for the KBTU Databases course.

**Team:** Moldir Tasbaltaeva, Balnur, Dina

- **Database:** PostgreSQL 18 — 8 tables in 3NF, 8 primary keys, 8 foreign keys, 7 CHECK and 4 UNIQUE constraints,
  a status-history trigger, a view, indexes on foreign keys and a limited application role.
- **Backend:** Python 3.9+, FastAPI, psycopg2 (plain SQL, no ORM), transactions in `db_cursor()`.
- **Frontend:** HTML + CSS rendered on the server with Jinja2 (made with AI help); English, Russian and Kazakh.

## Project structure

```
main.py                 FastAPI app: routes, SQL queries, transactions, validation
db_config.py            database settings read from .env (no passwords in code)
i18n.py                 interface translations EN / RU / KZ
templates/              Jinja2 HTML templates (base.html + one per page)
schema.sql              CREATE TABLE for the 8 tables
db_additions.sql        indexes, view application_full, trigger trg_application_status, role registry_app
data.sql                demo data (INSERT statements)
tests_constraints.sql   21 database tests; runs inside a transaction and rolls back
apply_db_additions.py   runs db_additions.sql and sets the role password from .env
export_data.py          regenerates data.sql from the database
dump_schema.py          writes the live schema to schema_report.txt
migrate_i18n.py         adds and fills the *_en / *_kk translation columns
fix_data.py             one-off data cleaning (makes a backup schema first)
.env.example            names of the environment variables
```

## Requirements

- PostgreSQL 14 or newer (developed on 18.6) and, optionally, pgAdmin 4
- Python 3.9 or newer

## Setup

1. **Create the database** (psql or pgAdmin Query Tool):

   ```sql
   CREATE DATABASE government_registry;
   ```

2. **Create the tables and load the data**, connected to `government_registry`:

   ```bash
   psql -U postgres -d government_registry -f schema.sql
   psql -U postgres -d government_registry -f data.sql
   ```

3. **Configure the connection:** copy `.env.example` to `.env` and fill in the passwords.

   | Variable | Example | Meaning |
   | --- | --- | --- |
   | `DB_HOST` | `localhost` | PostgreSQL host |
   | `DB_PORT` | `5432` | Port |
   | `DB_NAME` | `government_registry` | Database |
   | `DB_USER` | `registry_app` | Role the web application uses |
   | `DB_PASSWORD` | — | Its password (you choose it) |
   | `DB_ADMIN_USER` | `postgres` | Owner role for the scripts |
   | `DB_ADMIN_PASSWORD` | — | Its password |

   `.env` is listed in `.gitignore` and must never be committed.

4. **Install the Python packages:**

   ```bash
   pip3 install -r requirements.txt
   ```

5. **Add the indexes, view, trigger and the application role** (also sets the `registry_app` password from `.env`):

   ```bash
   python3 apply_db_additions.py
   ```

6. **Run the application:**

   ```bash
   uvicorn main:app --reload
   ```

   Open http://127.0.0.1:8000

## Tests

Open `tests_constraints.sql` in the pgAdmin Query Tool (or run `psql -d government_registry -f tests_constraints.sql`).
It tries invalid writes against every CHECK, UNIQUE, FOREIGN KEY and NOT NULL constraint and checks the cascade,
column defaults, a rolled-back transaction, the trigger, the view and the role — 21 tests. Everything runs in one
transaction that ends with `ROLLBACK`, so no data is changed. Expected result: `21 / 21 PASS`.

## Main pages

| Path | What it does |
| --- | --- |
| `/` | Home: search by IIN, service categories, statistics chart |
| `POST /search` | Citizen extract by IIN |
| `/services/{type}` → `/apply/{service_id}` | Choose a service and submit an application |
| `/track` | Track an application by number and IIN |
| `/citizens`, `/citizens/new` | Citizens list, register a citizen |
| `/workspace` | Staff queue: change status, issue a document |
| `/documents/{document_id}` | Printable certificate |
| `/dashboard` | Statistics |
| `/directory` | Ministries and institutions |

Full API, schema and design: see the Technical Documentation and the Project Report.

## Deployment

For a server, set the environment variables, run without `--reload`
(`uvicorn main:app --host 0.0.0.0 --port 8000`) and put a reverse proxy with HTTPS (for example nginx) in front.
