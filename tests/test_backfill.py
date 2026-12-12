from __future__ import annotations

import pytest
from helpers import FakeResponse, FakeSession, changes_page, movie, search_page

from auteur.config import Config, ConfigError
from auteur.motn import MotnClient, MotnError
from auteur.store import Store
from auteur.sync import backfill, backfill_key, scope_key, sync_changes

NOW = 1_800_000_000
CATALOGS = ("netflix", "prime.subscription", "prime.addon.acorn")


@pytest.fixture
def config(tmp_path) -> Config:
    return Config(motn_api_key="k", catalogs=CATALOGS, year_min=2000, rating_min=62, db_path=tmp_path / "db.json")


def page_of(*ids, cursor=None, quota_used=None):
    return search_page([movie(i, f"Movie {i}", releaseYear=2010) for i in ids], cursor=cursor, quota_used=quota_used)


def test_backfill_pages_through_search_and_hands_off_to_changes_sync(config):
    session = FakeSession([page_of("1", "2", cursor="c1"), page_of("3")])
    store = Store(config.db_path)
    result = backfill(MotnClient(config, session=session), store, config, now=NOW)

    assert result.done and result.pages == 2 and result.movies_upserted == 3
    first, second = session.calls
    assert first["url"].endswith("/shows/search/filters")
    assert first["params"] == {"country": "us", "show_type": "movie", "year_min": 2000, "rating_min": 62,
                               "catalogs": "netflix,prime.subscription,prime.addon.acorn"}
    assert second["params"]["cursor"] == "c1"
    assert store.count_movies() == 3
    # Changes sync now starts from when the backfill started.
    assert store.get_synced_to(scope_key(config)) == NOW
    changes = FakeSession([changes_page([])])
    sync_changes(MotnClient(config, session=changes), store, config, now=NOW + 3600)
    assert changes.calls[0]["params"]["from"] == NOW - 6 * 3600


def test_backfill_resumes_across_runs_keeping_original_start(config):
    store = Store(config.db_path)
    first = backfill(MotnClient(config, session=FakeSession([page_of("1", cursor="c1")])),
                     store, config, now=NOW, max_pages=1)
    assert not first.done and first.stopped == "page budget reached"
    assert store.get_synced_to(scope_key(config)) is None  # not handed off yet

    later = NOW + 86400
    session = FakeSession([page_of("2", cursor="c2"), page_of("3")])
    second = backfill(MotnClient(config, session=session), store, config, now=later)
    assert session.calls[0]["params"]["cursor"] == "c1"
    assert second.done and second.total_pages == 3
    assert store.count_movies() == 3
    # Watermark is the *original* start, so changes during the backfill aren't missed.
    assert store.get_synced_to(scope_key(config)) == NOW

    again = backfill(MotnClient(config, session=FakeSession([])), store, config, now=later)
    assert again.already_complete


def test_backfill_survives_errors_and_stops_at_quota_reserve(config):
    store = Store(config.db_path)
    session = FakeSession([page_of("1", cursor="c1"), FakeResponse(500, {"message": "boom"})])
    with pytest.raises(MotnError):
        backfill(MotnClient(config, session=session), store, config, now=NOW)
    assert store.count_movies() == 1
    assert store.get_state(backfill_key(config))["cursor"] == "c1"

    session = FakeSession([page_of("2", cursor="c2", quota_used=955), page_of("3")])
    result = backfill(MotnClient(config, session=session), store, config, now=NOW)
    assert result.stopped.startswith("quota reserve reached (45 requests left")
    assert len(session.calls) == 1 and store.count_movies() == 2


def test_backfill_keeps_only_catalog_options_no_rent_or_buy(config):
    show = movie("1", "Alpha", releaseYear=2010, service="prime")
    show["streamingOptions"]["us"] = [
        {"service": {"id": "prime", "name": "Prime Video"}, "type": "subscription", "link": "s"},
        {"service": {"id": "prime", "name": "Prime Video"}, "type": "rent", "link": "r"},
        {"service": {"id": "prime", "name": "Prime Video"}, "type": "buy", "link": "b"},
        {"service": {"id": "prime", "name": "Prime Video"}, "type": "addon", "addon": {"id": "acorn"}, "link": "a"},
        {"service": {"id": "prime", "name": "Prime Video"}, "type": "addon", "addon": {"id": "starzSub"}, "link": "z"},
    ]
    store = Store(config.db_path)
    backfill(MotnClient(config, session=FakeSession([search_page([show])])), store, config, now=NOW)
    assert [o["link"] for o in store.get_movie("1")["streamingOptions"]["us"]] == ["s", "a"]


@pytest.mark.parametrize("missing, env_name", [
    ("year_min", "AUTEUR_YEAR_MIN"), ("rating_min", "AUTEUR_RATING_MIN"), ("catalogs", "AUTEUR_CATALOGS"),
])
def test_backfill_refuses_to_run_without_filters(config, missing, env_name):
    unfiltered = Config(**{**config.__dict__, missing: () if missing == "catalogs" else None})
    session = FakeSession([])
    with pytest.raises(ConfigError, match=env_name):
        backfill(MotnClient(unfiltered, session=session), Store(unfiltered.db_path), unfiltered, now=NOW)
    assert session.calls == []  # no API request made


def test_backfill_drops_low_rated_and_unrated_movies_the_api_returns(config):
    shows = [movie("1", "Good", releaseYear=2010, rating=62), movie("2", "Meh", releaseYear=2010, rating=61),
             movie("3", "Unrated", releaseYear=2010, rating=0)]
    store = Store(config.db_path)
    backfill(MotnClient(config, session=FakeSession([search_page(shows)])), store, config, now=NOW)
    assert [m["title"] for m in store.all_movies()] == ["Good"]
