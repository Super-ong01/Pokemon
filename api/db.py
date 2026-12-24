"""Lazy PostgreSQL connection and row serialization helpers."""
from __future__ import annotations

import sys
from collections.abc import Generator, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from api.config import DATABASE_URL

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


class DatabaseUnavailableError(Exception):
    """Raised when a PostgreSQL connection cannot be established."""


def serialize_value(value: Any) -> Any:
    """Convert PostgreSQL types (Decimal, date/datetime) into JSON-safe Python primitives."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, list):
        return [serialize_value(item) for item in value]
    if isinstance(value, dict):
        return {k: serialize_value(v) for k, v in value.items()}
    return value


def row_to_dict(
    columns: Sequence[str],
    row: Sequence[Any] | Mapping[str, Any],
) -> dict[str, Any]:
    """Convert a DB cursor row (tuple or mapping) to a JSON-safe dictionary."""
    if isinstance(row, Mapping):
        return {k: serialize_value(v) for k, v in row.items()}
    return {col: serialize_value(val) for col, val in zip(columns, row)}


def _cursor_columns(cursor: Any) -> list[str]:
    desc = getattr(cursor, "description", None)
    if not desc:
        return []
    return [col[0] for col in desc]


def fetch_one_dict(cursor: Any) -> dict[str, Any] | None:
    """Fetch a single row from a cursor and serialize it as a dictionary."""
    row = cursor.fetchone()
    if row is None:
        return None
    return row_to_dict(_cursor_columns(cursor), row)


def fetch_all_dicts(cursor: Any) -> list[dict[str, Any]]:
    """Fetch all rows from a cursor and serialize them as dictionaries."""
    rows = cursor.fetchall()
    if not rows:
        return []
    columns = _cursor_columns(cursor)
    return [row_to_dict(columns, row) for row in rows]


def get_connection() -> Any:
    """Lazily open a PostgreSQL connection via db.pg_connect.connect."""
    from db import pg_connect

    try:
        return pg_connect.connect(DATABASE_URL)
    except Exception as exc:
        raise DatabaseUnavailableError(str(exc)) from exc


def get_db() -> Generator[Any, None, None]:
    """FastAPI dependency yielding a PostgreSQL connection and closing it cleanly."""
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()
