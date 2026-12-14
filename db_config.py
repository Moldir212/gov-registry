"""
Database connection settings for the site and the scripts.

Values come from environment variables. Locally they are kept in the file .env
next to this file; .env is listed in .gitignore and is never committed.
See .env.example for the variable names.
"""
import os
from pathlib import Path


def load_env(path=Path(__file__).parent / ".env"):
    """Read KEY=VALUE lines from .env into os.environ (variables already set win)."""
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())


load_env()

# The web application (main.py) connects with these settings.
DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": os.getenv("DB_PORT", "5432"),
    "database": os.getenv("DB_NAME", "government_registry"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
}

# Maintenance scripts (migrate_i18n.py, fix_data.py, dump_schema.py, export_data.py)
# change the schema, so they connect as the database owner.
DB_ADMIN_CONFIG = {
    **DB_CONFIG,
    "user": os.getenv("DB_ADMIN_USER", "postgres"),
    "password": os.getenv("DB_ADMIN_PASSWORD", os.getenv("DB_PASSWORD", "")),
}
