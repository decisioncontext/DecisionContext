"""Shared test setup. pytest loads this before any test module, so before the app is imported."""
import os
import sqlite3
import tempfile

# The app opens its database on import. Without this, a test module that imports the app before
# setting DATABASE_URL would use the one in backend/.env: the developer's own data.
_TMP_DIR = tempfile.mkdtemp(prefix="decisioncontext_tests_")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DIR}/default.db"
os.environ["UPLOAD_DIR"] = f"{_TMP_DIR}/uploads"

from sqlalchemy import event  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402


# SQLite ignores foreign keys unless asked. Postgres never does, so the tests must not either.
@event.listens_for(Engine, "connect")
def _enforce_sqlite_foreign_keys(dbapi_connection, _record) -> None:
    driver = getattr(dbapi_connection, "driver_connection", dbapi_connection)
    if isinstance(driver, sqlite3.Connection) or type(driver).__module__.startswith("aiosqlite"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
