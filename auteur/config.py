"""Runtime configuration, read from environment variables."""

from __future__ import annotations

import os
from collections.abc import Iterable, MutableMapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

DIRECT_BASE_URL = "https://api.movieofthenight.com/v4"
RAPIDAPI_BASE_URL = "https://streaming-availability.p.rapidapi.com"


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class Config:
    # Movie of the Night API
    motn_api_key: str = ""
    # "direct" for keys from developers.movieofthenight.com, "rapidapi" for RapidAPI keys.
    motn_api_provider: str = "direct"
    country: str = "us"
    # Catalog filters such as "netflix" or "prime.subscription". Empty means every catalog in the country.
    catalogs: tuple[str, ...] = ()
    # Only keep movies released in or after this year (None = no limit).
    year_min: int | None = None
    # Only keep movies with a Movie of the Night rating (0-100) at least this.
    # About IMDb score x 10 minus 1 near the cutoff: 62 is roughly IMDb 6.3-6.4.
    rating_min: int | None = None
    # Stop syncing/backfilling when remaining monthly API quota falls to this,
    # so routine runs still have requests left. The API hard-blocks at zero.
    quota_reserve: int = 50

    # Storage
    db_path: Path = Path("data/auteur.json")

    # Agent. Any LiteLLM model string, e.g. "anthropic/claude-sonnet-5-5" or "openai/gpt-5".
    model: str = "anthropic/claude-sonnet-5-5"
    num_candidates: int = 30
    num_recommendations: int = 5

    # Email and feedback
    public_url: str = ""  # Where the feedback web app is reachable, e.g. https://auteur.example.com
    feedback_secret: str = ""  # Signs feedback links so they can't be forged.
    email_to: str = ""
    email_from: str = ""
    resend_api_key: str = ""  # Send through Resend; without it emails go to the outbox.
    outbox_dir: Path = Path("data/outbox")

    @property
    def motn_base_url(self) -> str:
        return RAPIDAPI_BASE_URL if self.motn_api_provider == "rapidapi" else DIRECT_BASE_URL

    def require(self, *fields: str) -> None:
        """Raise ConfigError naming the env vars for any of ``fields`` that are empty."""
        missing = [_ENV_NAMES[f] for f in fields if not getattr(self, f)]
        if missing:
            raise ConfigError(f"Missing required setting(s): {', '.join(missing)}")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        env = os.environ if env is None else env

        def get(field: str, default: str = "") -> str:
            return env.get(_ENV_NAMES[field], default).strip()

        provider = get("motn_api_provider", "direct").lower()
        if provider not in ("direct", "rapidapi"):
            raise ConfigError(f"MOTN_API_PROVIDER must be 'direct' or 'rapidapi', got {provider!r}.")

        catalogs = tuple(c.strip() for c in get("catalogs").split(",") if c.strip())
        if len(catalogs) > 32:
            raise ConfigError("AUTEUR_CATALOGS accepts at most 32 catalogs.")

        def get_int(field: str, default: int | None, minimum: int = 1) -> int | None:
            raw = get(field)
            try:
                value = int(raw) if raw else default
            except ValueError:
                raise ConfigError(f"{_ENV_NAMES[field]} must be an integer, got {raw!r}.") from None
            if value is not None and value < minimum:
                raise ConfigError(f"{_ENV_NAMES[field]} must be at least {minimum}.")
            return value

        rating_min = get_int("rating_min", None, minimum=0)
        if rating_min is not None and rating_min > 100:
            raise ConfigError("AUTEUR_RATING_MIN must be between 0 and 100.")

        return cls(
            motn_api_key=get("motn_api_key"),
            motn_api_provider=provider,
            country=get("country", "us").lower(),
            catalogs=catalogs,
            year_min=get_int("year_min", None),
            rating_min=rating_min,
            quota_reserve=get_int("quota_reserve", cls.quota_reserve, minimum=0),
            db_path=Path(get("db_path", "data/auteur.json")),
            model=get("model", cls.model),
            num_candidates=get_int("num_candidates", cls.num_candidates),
            num_recommendations=get_int("num_recommendations", cls.num_recommendations),
            public_url=get("public_url").rstrip("/"),
            feedback_secret=get("feedback_secret"),
            email_to=get("email_to"),
            email_from=get("email_from"),
            resend_api_key=get("resend_api_key"),
            outbox_dir=Path(get("outbox_dir", "data/outbox")),
        )


_ENV_NAMES = {
    "motn_api_key": "MOTN_API_KEY",
    "motn_api_provider": "MOTN_API_PROVIDER",
    "country": "AUTEUR_COUNTRY",
    "catalogs": "AUTEUR_CATALOGS",
    "year_min": "AUTEUR_YEAR_MIN",
    "rating_min": "AUTEUR_RATING_MIN",
    "quota_reserve": "AUTEUR_QUOTA_RESERVE",
    "db_path": "AUTEUR_DB_PATH",
    "model": "AUTEUR_MODEL",
    "num_candidates": "AUTEUR_NUM_CANDIDATES",
    "num_recommendations": "AUTEUR_NUM_RECOMMENDATIONS",
    "public_url": "AUTEUR_PUBLIC_URL",
    "feedback_secret": "AUTEUR_FEEDBACK_SECRET",
    "email_to": "AUTEUR_EMAIL_TO",
    "email_from": "AUTEUR_EMAIL_FROM",
    "resend_api_key": "RESEND_API_KEY",
    "outbox_dir": "AUTEUR_OUTBOX_DIR",
}

# Settings the MCP server subprocess gets, so it sees the same database and
# scope. Secrets are left out: the agent's tool server never needs them.
_SECRETS = {"motn_api_key", "feedback_secret", "resend_api_key"}
SHARED_ENV_VARS = tuple(v for k, v in _ENV_NAMES.items() if k not in _SECRETS)


def load_env_file(
    path: str | Path = ".env",
    only: Iterable[str] | None = None,
    environ: MutableMapping[str, str] | None = None,
) -> list[str]:
    """Load settings from a .env file (default: in the current directory).

    Non-empty variables already in the environment win, so the shell, cron or systemd
    can always override the file. With ``only``, just those names are loaded.
    Returns the names loaded (never the values). A missing file is not an error.
    """
    environ = os.environ if environ is None else environ
    path = Path(path)
    if not path.is_file():
        return []
    allowed = set(only) if only is not None else None
    loaded = []
    for name, value in dotenv_values(path).items():
        # An empty variable counts as unset, so it can't hide the file's value.
        if value is None or environ.get(name) or (allowed is not None and name not in allowed):
            continue
        environ[name] = value
        loaded.append(name)
    return loaded
