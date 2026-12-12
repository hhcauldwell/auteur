from __future__ import annotations

import pytest
from helpers import FakeResponse, FakeSession, changes_page, movie

from auteur.config import Config, ConfigError
from auteur.motn import MotnClient, MotnError
from auteur.store import Store, sync_key
from auteur.sync import DAY, MAX_LOOKBACK, OVERLAP, sync_changes

NOW = 1_800_000_000
KEY = sync_key("us", ["netflix"])  # scope for the default fixture (no filters)


@pytest.fixture
def config(tmp_path) -> Config:
    return Config(motn_api_key="test-key", catalogs=("netflix",), db_path=tmp_path / "db.json")


def test_first_sync_follows_pagination_and_stores_movies(config):
    session = FakeSession([
        changes_page([movie("1", "Alpha"), movie("2", "Beta")], has_more=True, cursor="abc:123"),
        changes_page([movie("3", "Gamma"), {"id": "4", "showType": "series", "title": "A Series"}]),
    ])
    store = Store(config.db_path)
    result = sync_changes(MotnClient(config, session=session), store, config, now=NOW)

    assert result.first_sync and not result.gap
    assert result.pages == 2
    assert result.movies_upserted == 3  # the series is skipped

    first, second = session.calls
    assert first["url"] == "https://api.movieofthenight.com/v4/changes"
    assert first["headers"] == {"X-API-Key": "test-key"}
    assert first["params"] == {
        "country": "us",
        "change_type": "updated",
        "item_type": "show",
        "show_type": "movie",
        "order_direction": "asc",
        "catalogs": "netflix",
        "from": NOW - MAX_LOOKBACK,
        "to": NOW,
    }
    assert second["params"]["cursor"] == "abc:123"

    # Persisted to disk, with other countries' streaming options trimmed off.
    reopened = Store(config.db_path)
    stored = reopened.all_movies()
    assert sorted(m["title"] for m in stored) == ["Alpha", "Beta", "Gamma"]
    assert all(list(m["streamingOptions"]) == ["us"] for m in stored)
    assert all(m["imageSet"] == {} for m in stored)  # fakes have no posters
    assert reopened.get_synced_to(KEY) == NOW


def test_sync_trims_to_catalogs_and_slims_services(config):
    show = movie("1", "Alpha", imageSet={
        "verticalPoster": {"w240": "https://img/240.jpg", "w720": "https://img/720.jpg"},
        "horizontalBackdrop": {"w1440": "https://img/bd.jpg"},
    })
    show["streamingOptions"]["us"] += [
        {"service": {"id": "netflix", "name": "Netflix", "imageSet": {"x": "logo"}}, "type": "subscription", "link": "n"},
        {"service": {"id": "apple", "name": "Apple TV"}, "type": "rent", "link": "a"},
    ]
    sync_changes(MotnClient(config, session=FakeSession([changes_page([show])])), Store(config.db_path), config, now=NOW)

    stored = Store(config.db_path).get_movie("1")
    assert stored["imageSet"] == {"verticalPoster": {"w240": "https://img/240.jpg"}}
    options = stored["streamingOptions"]["us"]
    assert [o["service"]["id"] for o in options] == ["netflix", "netflix"]  # apple rent dropped
    assert all(set(o["service"]) == {"id", "name"} for o in options)


def test_next_sync_resumes_from_watermark_and_replaces_existing(config):
    store = Store(config.db_path)
    first = FakeSession([changes_page([movie("1", "Alpha", rating=50)])])
    sync_changes(MotnClient(config, session=first), store, config, now=NOW)

    later = NOW + DAY
    session = FakeSession([changes_page([movie("1", "Alpha", rating=80)])])
    result = sync_changes(MotnClient(config, session=session), store, config, now=later)

    assert not result.first_sync
    assert session.calls[0]["params"]["from"] == NOW - OVERLAP
    assert store.count_movies() == 1
    assert store.get_movie("1")["rating"] == 80
    assert store.get_movie("1")["_syncedAt"] == later


def test_max_pages_saves_progress_and_next_run_resumes(config):
    session = FakeSession([
        changes_page([movie("1", "Alpha")], has_more=True, cursor="next", timestamps=[NOW - 10 * DAY]),
        changes_page([movie("2", "Beta")]),
    ])
    store = Store(config.db_path)
    result = sync_changes(MotnClient(config, session=session), store, config, now=NOW, max_pages=1)

    assert result.stopped == "page budget reached" and result.pages == 1
    assert len(session.calls) == 1
    assert [m["title"] for m in store.all_movies()] == ["Alpha"]
    # The watermark moved to the newest change processed, not to "now".
    assert store.get_synced_to(KEY) == NOW - 10 * DAY

    resumed = FakeSession([changes_page([movie("2", "Beta")])])
    sync_changes(MotnClient(config, session=resumed), store, config, now=NOW + 60)
    assert resumed.calls[0]["params"]["from"] == NOW - 10 * DAY - OVERLAP
    assert store.get_synced_to(KEY) == NOW + 60


def test_stops_at_quota_reserve(config):
    config = Config(**{**config.__dict__, "quota_reserve": 50})
    session = FakeSession([
        changes_page([movie("1", "Alpha")], has_more=True, cursor="c1", quota_used=940),
        changes_page([movie("2", "Beta")], has_more=True, cursor="c2", quota_used=950),
        changes_page([movie("3", "Gamma")]),
    ])
    result = sync_changes(MotnClient(config, session=session), Store(config.db_path), config, now=NOW)
    assert len(session.calls) == 2
    assert result.stopped.startswith("quota reserve reached (50 requests left")
    assert result.quota_remaining == 50


def test_year_and_rating_filters_skip_movies(config):
    config = Config(**{**config.__dict__, "year_min": 2000, "rating_min": 62})
    shows = [movie("1", "Old", releaseYear=1999), movie("2", "New", releaseYear=2000),
             movie("3", "Unknown", releaseYear=None), movie("4", "Low", releaseYear=2010, rating=61)]
    store = Store(config.db_path)
    sync_changes(MotnClient(config, session=FakeSession([changes_page(shows)])), store, config, now=NOW)
    assert [m["title"] for m in store.all_movies()] == ["New"]


def test_stale_watermark_is_clamped_and_flagged(config):
    store = Store(config.db_path)
    store.commit_sync([], synced_at=NOW, state={KEY: {"syncedTo": NOW - 60 * DAY}})
    session = FakeSession([changes_page([])])
    result = sync_changes(MotnClient(config, session=session), store, config, now=NOW)

    assert result.gap
    assert session.calls[0]["params"]["from"] == NOW - MAX_LOOKBACK


def test_failed_sync_keeps_pages_already_saved(config):
    session = FakeSession([
        changes_page([movie("1", "Alpha")], has_more=True, cursor="next", timestamps=[NOW - DAY]),
        FakeResponse(401, {"message": "Invalid API key"}),
    ])
    store = Store(config.db_path)
    with pytest.raises(MotnError, match="Invalid API key"):
        sync_changes(MotnClient(config, session=session), store, config, now=NOW)
    assert [m["title"] for m in store.all_movies()] == ["Alpha"]
    assert store.get_synced_to(KEY) == NOW - DAY


def test_sync_requires_api_key(tmp_path):
    config = Config(db_path=tmp_path / "db.json")
    with pytest.raises(ConfigError, match="MOTN_API_KEY"):
        sync_changes(MotnClient(config, session=FakeSession([])), Store(config.db_path), config, now=NOW)


def test_rapidapi_provider_uses_rapidapi_host_and_headers(tmp_path):
    config = Config(motn_api_key="k", motn_api_provider="rapidapi", db_path=tmp_path / "db.json")
    session = FakeSession([changes_page([])])
    sync_changes(MotnClient(config, session=session), Store(config.db_path), config, now=NOW)

    call = session.calls[0]
    assert call["url"] == "https://streaming-availability.p.rapidapi.com/changes"
    assert call["headers"]["X-RapidAPI-Key"] == "k"
    assert "catalogs" not in call["params"]
