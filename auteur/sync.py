"""Load movie data from the Movie of the Night API into the local store.

Two ways in:

* ``backfill`` pages through every movie currently on your catalogs (search
  endpoint, 20 per page). Run it once to seed the database.
* ``sync_changes`` loads what changed since the last run (changes endpoint,
  25 per page). Run it every time the workflow runs.

Both save after every page and record how far they got, so a run that stops
early (page budget, quota reserve, network error) loses nothing and the next
run carries on from there.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from auteur.candidates import matches_catalog
from auteur.config import Config
from auteur.motn import MotnClient
from auteur.store import Store, sync_key

log = logging.getLogger(__name__)

DAY = 24 * 60 * 60
# The changes endpoint only accepts `from` values within the last 31 days.
# Stay an hour inside that limit so the request isn't rejected at the boundary.
MAX_LOOKBACK = 31 * DAY - 60 * 60
# Re-read a little before the last watermark in case changes are indexed late.
# Upserts are idempotent, so re-processing a change is harmless.
OVERLAP = 6 * 60 * 60


def scope_key(config: Config) -> str:
    return sync_key(config.country, config.catalogs, config.year_min, config.rating_min)


def backfill_key(config: Config) -> str:
    return f"backfill:{scope_key(config)}"


def _keep(show: dict[str, Any], config: Config) -> bool:
    if show.get("showType") != "movie":
        return False
    if config.year_min is not None:
        year = show.get("releaseYear")
        if year is None or year < config.year_min:
            return False
    if config.rating_min is not None:
        # A rating of 0 means "unrated", which this excludes too.
        if (show.get("rating") or 0) < config.rating_min:
            return False
    return True


def _trim(show: dict[str, Any], config: Config) -> dict[str, Any]:
    """Drop what auteur doesn't use, so the database stays small: other
    countries' and other catalogs' streaming options (including rent and buy,
    unless a catalog asks for them), the per-option service logos, and every
    image except one small poster. (Untrimmed, a movie is roughly 20 KB,
    almost all of it images and streaming options.)"""
    options = (show.get("streamingOptions") or {}).get(config.country, [])
    if config.catalogs:
        options = [o for o in options if any(matches_catalog(o, c) for c in config.catalogs)]
    options = [
        {**o, "service": {k: o.get("service", {}).get(k) for k in ("id", "name")}}
        for o in options
    ]
    poster = ((show.get("imageSet") or {}).get("verticalPoster") or {}).get("w240")
    return {
        **show,
        "streamingOptions": {config.country: options},
        "imageSet": {"verticalPoster": {"w240": poster}} if poster else {},
    }


def _stop_reason(client: MotnClient, config: Config, pages: int, max_pages: int | None) -> str | None:
    if max_pages is not None and pages >= max_pages:
        return "page budget reached"
    remaining = client.quota_remaining
    if remaining is not None and remaining <= config.quota_reserve:
        return f"quota reserve reached ({remaining} requests left this month)"
    return None


# Changes sync


@dataclass
class SyncResult:
    from_ts: int
    to_ts: int
    pages: int
    changes: int
    movies_upserted: int
    first_sync: bool
    # True when the previous sync is older than the API's lookback window,
    # so some changes may have been missed.
    gap: bool
    # Why the sync stopped before reaching the present, or None if it finished.
    stopped: str | None = None
    movie_ids: tuple[str, ...] = ()
    quota_remaining: int | None = None


def sync_changes(
    client: MotnClient,
    store: Store,
    config: Config,
    now: int | None = None,
    max_pages: int | None = None,
) -> SyncResult:
    """Fetch movie changes since the last run and upsert the affected movies.

    Uses the ``updated`` change type, which the API documents as covering
    additions and removals as well as other streaming option updates (links,
    quality, subtitles and so on), so one query catches every catalog change.
    Changes arrive oldest first, so after each page the watermark moves to the
    newest change processed; once all pages are in, it moves to ``now``.
    """
    config.require("motn_api_key")
    now = int(time.time()) if now is None else now
    key = scope_key(config)
    earliest = now - MAX_LOOKBACK

    synced_to = store.get_synced_to(key)
    first_sync = synced_to is None
    gap = synced_to is not None and synced_to < earliest
    from_ts = earliest if synced_to is None else max(synced_to - OVERLAP, earliest)

    if first_sync:
        log.warning(
            "No sync point for this scope yet, so loading up to 31 days of changes. "
            "To seed the whole catalog instead, run `auteur backfill` first."
        )
    if gap:
        log.warning(
            "Last sync was more than 31 days ago; changes before %s may have been missed.",
            time.strftime("%Y-%m-%d", time.gmtime(earliest)),
        )

    pages = changes = 0
    stopped = None
    seen: dict[str, None] = {}
    for page in client.iter_changes(
        change_type="updated",
        item_type="show",
        show_type="movie",
        catalogs=config.catalogs,
        from_ts=from_ts,
        to_ts=now,
    ):
        pages += 1
        changes += len(page.changes)
        movies = [_trim(s, config) for s in page.shows.values() if _keep(s, config)]
        seen.update(dict.fromkeys(m["id"] for m in movies))

        if not page.has_more:
            watermark = now
        else:
            stamps = [c["timestamp"] for c in page.changes if c.get("timestamp")]
            watermark = max(stamps) if stamps else None
        state = {key: {"syncedTo": watermark}} if watermark is not None else {}
        store.commit_sync(movies, synced_at=now, state=state)
        log.info("changes page %d: %d change(s), %d movie(s) kept", pages, len(page.changes), len(movies))

        if page.has_more:
            stopped = _stop_reason(client, config, pages, max_pages)
            if stopped:
                break

    return SyncResult(
        from_ts=from_ts,
        to_ts=now,
        pages=pages,
        changes=changes,
        movies_upserted=len(seen),
        first_sync=first_sync,
        gap=gap,
        stopped=stopped,
        movie_ids=tuple(seen),
        quota_remaining=client.quota_remaining,
    )


# Backfill


@dataclass
class BackfillResult:
    pages: int
    total_pages: int
    movies_upserted: int
    done: bool
    stopped: str | None = None
    last_title: str | None = None
    quota_remaining: int | None = None
    already_complete: bool = False


def backfill(
    client: MotnClient,
    store: Store,
    config: Config,
    now: int | None = None,
    max_pages: int | None = None,
    restart: bool = False,
) -> BackfillResult:
    """Load every movie currently on your catalogs, resuming any earlier partial run.

    When it completes, the changes watermark is set to when the backfill
    *started*, so the next ``sync_changes`` only fetches what changed since.
    """
    # Without these filters a backfill pages through far more of the API than
    # intended (every service, every year) and can burn the monthly quota.
    config.require("motn_api_key", "year_min", "rating_min", "catalogs")
    now = int(time.time()) if now is None else now
    key = backfill_key(config)
    state = {} if restart else (store.get_state(key) or {})
    if state.get("completedAt"):
        return BackfillResult(
            pages=0, total_pages=state.get("pages", 0), movies_upserted=0, done=True, already_complete=True
        )

    cursor = state.get("cursor")
    started_at = state.get("startedAt") or now
    total_pages = state.get("pages", 0)
    pages = upserted = 0
    stopped = last_title = None
    done = False

    while True:
        page = client.search_movies_page(
            catalogs=config.catalogs, year_min=config.year_min, rating_min=config.rating_min, cursor=cursor
        )
        pages += 1
        total_pages += 1
        movies = [_trim(s, config) for s in page.shows if _keep(s, config)]
        upserted += len(movies)
        if page.shows:
            last_title = page.shows[-1].get("originalTitle") or page.shows[-1].get("title")
        cursor = page.next_cursor
        done = not page.has_more or not cursor

        updates: dict[str, dict[str, Any]] = {
            key: {"cursor": cursor, "startedAt": started_at, "pages": total_pages,
                  "completedAt": now if done else None},
        }
        if done:
            # Everything that changed before the backfill started is already
            # reflected in what it loaded, so changes sync can start from there.
            changes_key = scope_key(config)
            current = store.get_synced_to(changes_key) or 0
            updates[changes_key] = {"syncedTo": max(current, started_at)}
        store.commit_sync(movies, synced_at=now, state=updates)
        log.info("backfill page %d: %d movie(s), up to %r", total_pages, len(movies), last_title)

        if done:
            break
        stopped = _stop_reason(client, config, pages, max_pages)
        if stopped:
            break

    return BackfillResult(
        pages=pages,
        total_pages=total_pages,
        movies_upserted=upserted,
        done=done,
        stopped=stopped,
        last_title=last_title,
        quota_remaining=client.quota_remaining,
    )
