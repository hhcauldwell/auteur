from __future__ import annotations

from helpers import movie

from auteur.candidates import matches_catalog, select_candidates, weight
from auteur.config import Config


def test_matches_catalog_forms():
    sub = {"service": {"id": "prime"}, "type": "subscription"}
    addon = {"service": {"id": "hulu"}, "type": "addon", "addon": {"id": "hbo"}}
    assert matches_catalog(sub, "prime")
    assert matches_catalog(sub, "prime.subscription")
    assert not matches_catalog(sub, "prime.rent")
    assert not matches_catalog(sub, "netflix")
    assert matches_catalog(addon, "hulu.addon")
    assert matches_catalog(addon, "hulu.addon.hbo")
    assert not matches_catalog(addon, "hulu.addon.starz")


NOW = 1_800_000_000
DAY = 86400


def test_select_candidates_only_draws_eligible_movies():
    config = Config(catalogs=("netflix",), num_candidates=10)
    movies = [
        movie("ok1", "OK 1"), movie("ok2", "OK 2"),
        movie("seen", "Excluded", rating=99),
        movie("hulu", "Wrong service", rating=99, service="hulu"),
        movie("uk", "Wrong country", rating=99, country="gb"),
    ]
    picked = select_candidates(movies, config, exclude_ids={"seen"}, seed=1, now=NOW)
    assert sorted(m["id"] for m in picked) == ["ok1", "ok2"]


def test_draw_is_random_but_reproducible_and_favours_higher_ratings():
    config = Config(catalogs=("netflix",), rating_min=60, num_candidates=5)
    movies = [movie(str(i), f"M{i}", rating=60 + i, genres=[{"id": f"g{i}", "name": f"G{i}"}]) for i in range(30)]

    def draw(seed):
        return [m["id"] for m in select_candidates(movies, config, exclude_ids=set(), seed=seed, now=NOW)]

    assert draw(7) == draw(7)  # same seed, same draw
    assert len({tuple(draw(s)) for s in range(20)}) > 15  # different seeds, mostly different draws
    counts = {m["id"]: 0 for m in movies}
    for s in range(400):
        for movie_id in draw(s):
            counts[movie_id] += 1
    top, bottom = sum(counts[str(i)] for i in range(25, 30)), sum(counts[str(i)] for i in range(5))
    assert top > 5 * bottom > 0  # the best are far likelier, but the rest still appear


def test_genre_cap_limits_one_genre_to_a_third_when_there_is_choice():
    config = Config(catalogs=("netflix",), num_candidates=6)
    dramas = [movie(f"d{i}", f"Drama {i}", rating=90) for i in range(20)]
    others = [movie(f"o{i}", f"Other {i}", rating=60, genres=[{"id": f"x{i}", "name": "X"}]) for i in range(10)]
    picked = select_candidates(dramas + others, config, exclude_ids=set(), seed=3, now=NOW)
    assert sum(m["id"].startswith("d") for m in picked) == 2


def test_genre_cap_tops_up_when_the_pool_is_small():
    config = Config(catalogs=("netflix",), num_candidates=5)
    dramas = [movie(f"d{i}", f"Drama {i}") for i in range(5)]
    assert len(select_candidates(dramas, config, exclude_ids=set(), seed=1, now=NOW)) == 5


def test_recent_and_leaving_soon_bonuses():
    config = Config(catalogs=("netflix",), rating_min=60)
    old = movie("old", "Old", rating=70, since=NOW - 400 * DAY)
    new = movie("new", "New", rating=70, since=NOW - 3 * DAY)
    leaving = movie("leaving", "Leaving", rating=70, since=NOW - 400 * DAY)
    leaving["streamingOptions"]["us"][0]["expiresOn"] = NOW + 10 * DAY
    options = lambda m: m["streamingOptions"]["us"]  # noqa: E731
    base = weight(old, options(old), config, NOW)
    assert weight(new, options(new), config, NOW) == base * 1.5
    assert weight(leaving, options(leaving), config, NOW) == base * 1.5
    assert base == 2 ** ((70 - 60) / 5)


def test_select_candidates_applies_year_and_rating_floors():
    config = Config(catalogs=("netflix",), year_min=2000, rating_min=62)
    movies = [movie("ok", "OK", rating=62, releaseYear=2000), movie("low", "Low", rating=61, releaseYear=2010),
              movie("old", "Old", rating=90, releaseYear=1999)]
    assert [m["id"] for m in select_candidates(movies, config, exclude_ids=set())] == ["ok"]
