"""Pick the subset of stored movies the agent will consider.

Self-contained so the strategy can be swapped out later. ``select_candidates``
is the only function the workflow calls.

The default strategy is a weighted random draw: better-rated movies are more
likely to be drawn, but any eligible movie can come up, so each run shows the
agent something different. Small bonuses go to movies that arrived recently or
are leaving soon, and no genre may take more than a third of the draw.
"""

from __future__ import annotations

import math
import random
import time
from collections.abc import Sequence
from typing import Any

from auteur.config import Config

# How adventurous the draw is: every this-many rating points doubles a movie's
# chance. Lower = stick to the best-rated; higher = more hidden gems.
RATING_POINTS_PER_DOUBLING = 5
# Bonus multipliers.
RECENT_BONUS = 1.5  # arrived on one of your catalogs in the last RECENT_DAYS
LEAVING_BONUS = 1.5  # leaving one of your catalogs within LEAVING_DAYS
RECENT_DAYS = 30
LEAVING_DAYS = 30
# No single (first-listed) genre may fill more than this share of the draw.
MAX_GENRE_SHARE = 1 / 3

DAY = 24 * 60 * 60


def matches_catalog(option: dict[str, Any], catalog: str) -> bool:
    """Whether a streaming option belongs to a catalog filter such as
    ``netflix``, ``prime.subscription`` or ``hulu.addon.hbo``."""
    service_id, _, rest = catalog.partition(".")
    if option.get("service", {}).get("id") != service_id:
        return False
    if not rest:
        return True
    option_type, _, addon_id = rest.partition(".")
    if option.get("type") != option_type:
        return False
    return not addon_id or (option.get("addon") or {}).get("id") == addon_id


def available_options(movie: dict[str, Any], config: Config) -> list[dict[str, Any]]:
    """Streaming options for the configured country, limited to the configured catalogs."""
    options = (movie.get("streamingOptions") or {}).get(config.country, [])
    if not config.catalogs:
        return list(options)
    return [o for o in options if any(matches_catalog(o, c) for c in config.catalogs)]


def _newest_since(options: Sequence[dict[str, Any]]) -> int:
    return max((o.get("availableSince") or 0 for o in options), default=0)


def _leaving_by(options: Sequence[dict[str, Any]]) -> int | None:
    """When the movie leaves the last of your catalogs it's on, if all are known to end."""
    ends = [o.get("expiresOn") for o in options]
    if not ends or any(e is None for e in ends):
        return None
    return max(ends)


def weight(movie: dict[str, Any], options: Sequence[dict[str, Any]], config: Config, now: int) -> float:
    rating = movie.get("rating") or 0
    w = 2 ** ((rating - (config.rating_min or 0)) / RATING_POINTS_PER_DOUBLING)
    if _newest_since(options) >= now - RECENT_DAYS * DAY:
        w *= RECENT_BONUS
    leaving = _leaving_by(options)
    if leaving is not None and now <= leaving <= now + LEAVING_DAYS * DAY:
        w *= LEAVING_BONUS
    return w


def select_candidates(
    movies: Sequence[dict[str, Any]],
    config: Config,
    exclude_ids: set[str],
    limit: int | None = None,
    seed: int | None = None,
    now: int | None = None,
) -> list[dict[str, Any]]:
    """Weighted random draw of up to ``limit`` eligible movies.

    Eligible: watchable on your catalogs, within the year and rating floors,
    and not in ``exclude_ids`` (already recommended, seen, or dismissed).
    The same ``seed`` always gives the same draw.
    """
    limit = config.num_candidates if limit is None else limit
    now = int(time.time()) if now is None else now
    rng = random.Random(seed)

    keyed = []
    for movie in movies:
        if movie["id"] in exclude_ids:
            continue
        if config.year_min is not None and (movie.get("releaseYear") or 0) < config.year_min:
            continue
        if config.rating_min is not None and (movie.get("rating") or 0) < config.rating_min:
            continue
        options = available_options(movie, config)
        if not options:
            continue
        # Weighted sampling without replacement (Efraimidis-Spirakis): sort by u^(1/w).
        key = math.log(rng.random() or 1e-12) / weight(movie, options, config, now)
        keyed.append((key, movie))
    keyed.sort(key=lambda kv: kv[0], reverse=True)

    cap = max(1, math.ceil(limit * MAX_GENRE_SHARE))
    per_genre: dict[str, int] = {}
    chosen: list[dict[str, Any]] = []
    overflow: list[dict[str, Any]] = []
    for _, movie in keyed:
        if len(chosen) >= limit:
            break
        genres = movie.get("genres") or [{}]
        genre = genres[0].get("id") or genres[0].get("name") or "?"
        if per_genre.get(genre, 0) >= cap:
            overflow.append(movie)
            continue
        per_genre[genre] = per_genre.get(genre, 0) + 1
        chosen.append(movie)
    # If the genre cap left the draw short (a small pool), top up from what it held back.
    chosen.extend(overflow[: limit - len(chosen)])
    return chosen
