"""Settings, read from environment variables, then .env, then Streamlit secrets (for hosting)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent

# USD per million tokens (input, output). Used only when the API doesn't report a cost.
# An unlisted model is costed at the highest rate here, so the limit errs on the safe side.
PRICES = {
    "haiku-5.5": (0.10, 0.50),
    "sonnet-5.6": (2.00, 10.00),
    "opus-5.6": (4.00, 20.00),
}


@dataclass(frozen=True)
class Settings:
    provider: str | None
    api_key: str | None
    base_url: str
    model: str
    effort: str
    spend_limit: float
    google_key: str | None
    db_path: Path
    city_file: Path

    @property
    def price(self) -> tuple[float, float]:
        name = self.model.replace("5-", "5.")
        return next((p for k, p in PRICES.items() if k in name), max(PRICES.values()))


def load(secrets: dict | None = None, env_file: Path = ROOT / ".env") -> Settings:
    secrets = secrets or {}
    # utf-8-sig, because some Windows editors put a marker at the start of the file
    env = dotenv_values(env_file, encoding="utf-8-sig")

    def get(name: str, default=None):
        return os.environ.get(name) or env.get(name) or secrets.get(name) or default

    if get("OPENROUTER_API_KEY"):
        provider, key, model = "openrouter", get("OPENROUTER_API_KEY"), "anthropic/claude-haiku-5.5"
    elif get("ANTHROPIC_API_KEY"):
        provider, key, model = "anthropic", get("ANTHROPIC_API_KEY"), "claude-haiku-5-5"
    else:
        provider, key, model = None, None, "claude-haiku-5-5"
    return Settings(
        provider=provider,
        base_url=get("BASE_URL", "https://openrouter.ai/api" if provider == "openrouter" else "https://api.anthropic.com"),
        api_key=key,
        model=get("MODEL", model),
        effort=get("EFFORT", "low"),
        spend_limit=float(get("SPEND_LIMIT_USD", 1.5)),
        google_key=get("GOOGLE_PLACES_API_KEY"),
        db_path=Path(get("DB_PATH", ROOT / "guide.db")),
        city_file=Path(get("CITY_FILE", ROOT / "data" / "chennai.json")),
    )
