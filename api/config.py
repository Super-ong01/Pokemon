"""Environment configuration for the PokeMarket TH FastAPI backend."""
from __future__ import annotations

import os

DATABASE_URL: str = os.environ.get(
    "DATABASE_URL",
    "postgresql://postgres:changeme_local_only@localhost:5433/pokemon_marketplace",
)

_RAW_CORS_ORIGINS: str = os.environ.get(
    "CORS_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173",
)

CORS_ORIGINS: list[str] = [
    origin.strip() for origin in _RAW_CORS_ORIGINS.split(",") if origin.strip()
]
