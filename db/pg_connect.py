# -*- coding: utf-8 -*-
"""
Shared lazy PostgreSQL connection helper for Windows Smart App Control compatibility.

On Windows systems where Application Control blocks the unsigned/local
`psycopg_binary._psycopg` wheel DLL, this helper falls back cleanly to the
official pure-Python `PSYCOPG_IMPL=python` backend backed by an installed,
signed PostgreSQL `libpq.dll` (e.g., `C:\\Program Files\\PostgreSQL\\18\\bin`).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

_DLL_DIR_HANDLES: list[Any] = []


def _version_key(path: Path) -> tuple[int, ...]:
    """Extract numeric version tuple from a PostgreSQL install path like .../PostgreSQL/18/bin."""
    parent_name = path.parent.name
    nums = [int(x) for x in re.findall(r"\d+", parent_name)]
    return tuple(nums) if nums else (0,)


def find_signed_libpq_dirs() -> list[Path]:
    """Return candidate Windows directories containing `libpq.dll`, newest version first."""
    candidates: list[Path] = []
    seen: set[str] = set()
    roots = [
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ]
    for root in roots:
        pg_root = Path(root) / "PostgreSQL"
        if not pg_root.is_dir():
            continue
        for entry in pg_root.iterdir():
            bin_dir = entry / "bin"
            if (bin_dir / "libpq.dll").is_file():
                key = str(bin_dir.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    candidates.append(bin_dir)
    candidates.sort(key=_version_key, reverse=True)
    return candidates


def _register_libpq_dirs(dirs: list[Path]) -> None:
    """Prepend `libpq.dll` directories to PATH and register via os.add_dll_directory."""
    current_path = os.environ.get("PATH", "")
    path_parts = [p for p in current_path.split(os.pathsep) if p]
    for d in reversed(dirs):
        d_str = str(d)
        if d_str.lower() not in {p.lower() for p in path_parts}:
            path_parts.insert(0, d_str)
        if hasattr(os, "add_dll_directory"):
            _DLL_DIR_HANDLES.append(os.add_dll_directory(d_str))
    os.environ["PATH"] = os.pathsep.join(path_parts)


def _clear_psycopg_modules() -> None:
    """Remove partially imported psycopg modules before retrying with PSYCOPG_IMPL=python."""
    for mod_name in list(sys.modules):
        if mod_name == "psycopg" or mod_name.startswith("psycopg.") or mod_name.startswith("psycopg_binary"):
            sys.modules.pop(mod_name, None)


def _is_blocked_psycopg_binary_error(exc: ImportError) -> bool:
    msg = str(exc)
    return ("_psycopg" in msg or "psycopg_binary" in msg) and "DLL load failed" in msg


def import_psycopg() -> Any:
    """Lazily import psycopg, falling back to PSYCOPG_IMPL=python + signed libpq on Windows."""
    try:
        import psycopg

        return psycopg
    except ImportError as exc:
        if os.name != "nt" or not _is_blocked_psycopg_binary_error(exc):
            raise
        libpq_dirs = find_signed_libpq_dirs()
        if not libpq_dirs:
            raise
        _clear_psycopg_modules()
        os.environ["PSYCOPG_IMPL"] = "python"
        _register_libpq_dirs(libpq_dirs)
        import psycopg

        return psycopg


def connect(database_url: str, **kwargs: Any) -> Any:
    """Open a PostgreSQL connection using lazy psycopg import with Windows fallback."""
    psycopg = import_psycopg()
    return psycopg.connect(database_url, **kwargs)
