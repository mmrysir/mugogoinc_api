"""Test bootstrap.

The production ``.env`` points at a remote Postgres instance; running the
suite against it fails with ``asyncpg.InvalidPasswordError`` and is unsafe.
Environment variables take precedence over ``.env`` in pydantic-settings, so
we pin the test suite to a throwaway SQLite database *before* any application
module imports ``app.core.config`` / ``app.core.database``.

This makes the persistence code (ci_runs, ci_competitors) genuinely testable
without Docker or production credentials.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_DB_PATH = Path(tempfile.gettempdir()) / "mugogo_pytest.db"
if _DB_PATH.exists():
    try:
        _DB_PATH.unlink()
    except OSError:
        pass

os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB_PATH}"
os.environ.setdefault("APP_ENV", "test")
