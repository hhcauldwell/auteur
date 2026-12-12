import time
from urllib.parse import urlparse

import pytest
from starlette.testclient import TestClient

from auteur.config import Config
from auteur.emailer import build_message
from auteur.feedback import feedback_url, movie_url
from auteur.store import Store
from auteur.web import create_app
from helpers import movie

NOW = int(time.time())


@pytest.fixture
def config(tmp_path) -> Config:
    return Config(catalogs=("netflix",), db_path=tmp_path / "db.json", public_url="https://app.example",
                  feedback_secret="s3cret", outbox_dir=tmp_path / "outbox")


@pytest.fixture
def setup(config):
    store = Store(config.db_path)
    pick = movie("1", "Room", overview="Jack has only known Room.", directors=["Lenny Abrahamson"],
                 cast=["Brie Larson", "Jacob Tremblay"], imdbId="tt3170832", tmdbId="movie/264644",
                 runtime=118, imageSet={"verticalPoster": {"w240": "https://cdn.example/815/poster.jpg?a=1&b=2"}})
    second = dict(pick["streamingOptions"]["us"][0], link="https://netflix.example/1-extended", expiresOn=NOW + 5 * 86400)
    pick["streamingOptions"]["us"][0]["expiresOn"] = NOW + 3 * 86400
    pick["streamingOptions"]["us"].append(second)
    earlier = movie("2", "Garden State")
    store.commit_sync([pick, earlier], synced_at=0)
    first_run = store.create_run(["2"])
    store.update_run(first_run, recommendations=[{"movieId": "2", "reason": "Quirky and warm."}], status="emailed")
    run_id = store.create_run(["1"], follow_up_ids=["2"])
    store.update_run(run_id, recommendations=[{"movieId": "1", "reason": "Earnest and moving."}])
    return store, run_id, TestClient(create_app(store, config))


def path(url):
    u = urlparse(url)
    return f"{u.path}?{u.query}"


def test_movie_page_shows_the_details(config, setup):
    store, run_id, web = setup
    page = web.get(path(movie_url(config, run_id, "1")))
    assert page.status_code == 200
    for text in ("Room", "Earnest and moving.", "Jack has only known Room.", "Lenny Abrahamson",
                 "Brie Larson, Jacob Tremblay", "Drama · 1h 58m · Rated 70", "2 versions",
                 "https://www.imdb.com/title/tt3170832/", "https://letterboxd.com/tmdb/264644",
                 "https://www.themoviedb.org/movie/264644", "Your verdict"):
        assert text in page.text, text
    # Both versions leave within a month: one "Leaving" badge in the hero and one under Where to watch.
    assert page.text.count("⏰") == 2
    # Blurred poster banner, with the poster URL HTML-escaped.
    assert "background-image:url('https://cdn.example/815/poster.jpg?a=1&amp;b=2')" in page.text
    assert store.list_feedback() == []


def test_one_tap_records_and_shows_it(config, setup):
    store, run_id, web = setup
    url = urlparse(movie_url(config, run_id, "1"))
    sig = url.query.removeprefix("sig=")
    resp = web.post(url.path, data={"sig": sig, "verdict": "seen_loved", "note": "Wow"}, follow_redirects=False)
    assert resp.status_code == 303 and "saved=seen_loved" in resp.headers["location"]
    page = web.get(resp.headers["location"])
    assert "Saved: <b>😍 Loved</b>" in page.text
    assert "You said <b>😍 Loved</b>" in page.text and '("Wow")' in page.text
    assert 'class="fb current" type="submit" name="verdict" value="seen_loved"' in page.text
    assert [(f["verdict"], f["source"], f["note"]) for f in store.list_feedback()] == [("seen_loved", "web", "Wow")]


def test_email_link_asks_to_confirm_and_records_nothing(config, setup):
    store, run_id, web = setup
    page = web.get(path(feedback_url(config, run_id, "1", "interested")))
    assert "You tapped <b>👍 Sounds good</b>" in page.text and "Confirm" in page.text
    assert store.list_feedback() == []
    # An answer that doesn't belong to this kind of movie isn't offered.
    page = web.get(path(feedback_url(config, run_id, "1", "watched_loved")))
    assert "You tapped" not in page.text


def test_follow_up_page(config, setup):
    store, run_id, web = setup
    page = web.get(path(movie_url(config, run_id, "2")))
    assert "How was it?" in page.text and "Quirky and warm." in page.text  # reason from the earlier run
    assert 'value="watched_loved"' in page.text and 'value="interested"' not in page.text


def test_bad_links(config, setup):
    store, run_id, web = setup
    assert web.get(f"/movie/{run_id}/1?sig={'0' * 32}").status_code == 403
    assert web.get(path(movie_url(config, run_id, "999"))).status_code == 404
    url = urlparse(movie_url(config, run_id, "1"))
    sig = url.query.removeprefix("sig=")
    assert web.post(url.path, data={"sig": sig, "verdict": "watched_loved"}).status_code == 400
    assert store.list_feedback() == []


def test_unsafe_poster_url_gets_no_banner(config, setup):
    store, run_id, web = setup
    bad = store.get_movie("1")
    bad["imageSet"] = {"verticalPoster": {"w240": "https://x.example/a.jpg');background:url('https://evil"}}
    store.commit_sync([bad], synced_at=0)
    page = web.get(path(movie_url(config, run_id, "1")))
    assert "evil" not in page.text and "banner" not in page.text.split("<body>")[1]


def test_far_off_expiry_is_not_leaving(config, setup):
    store, run_id, web = setup
    m = store.get_movie("1")
    for o in m["streamingOptions"]["us"]:
        o["expiresOn"] = NOW + 400 * 86400
    store.commit_sync([m], synced_at=0)
    page = web.get(path(movie_url(config, run_id, "1")))
    assert "⏰" not in page.text and "Available until" in page.text


def test_email_links_to_the_movie_page(config, setup):
    store, run_id, _ = setup
    run = store.get_run(run_id)
    msg = build_message(config, run, store.get_movies(["1", "2"]))
    html = msg.get_body(("html",)).get_content()
    text = msg.get_body(("plain",)).get_content()
    page = movie_url(config, run_id, "1").replace("&", "&amp;")
    assert html.count(f'href="{page}"') == 2  # poster and title
    # The follow-up (no poster in this test) links its title.
    assert html.count(f'href="{movie_url(config, run_id, "2")}"') == 1
    assert f"Details: {movie_url(config, run_id, '1')}" in text
