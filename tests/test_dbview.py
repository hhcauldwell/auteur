from __future__ import annotations

import hashlib
import json

import pytest
from helpers import movie

from auteur.dbview import main
from auteur.store import Store, sync_key


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "db.json"
    store = Store(path)
    movies = [
        movie("1", "The Godfather", rating=92, since=100, releaseYear=1972,
              genres=[{"id": "crime", "name": "Crime"}], directors=["Francis Ford Coppola"]),
        movie("2", "Godzilla", rating=60, since=300, releaseYear=2014,
              genres=[{"id": "scifi", "name": "Science Fiction"}]),
        movie("3", "Amélie", rating=83, since=200, releaseYear=2001, service="prime",
              genres=[{"id": "comedy", "name": "Comedy"}]),
    ]
    store.commit_sync(movies, synced_at=1_800_000_000, state={sync_key("us", []): {"syncedTo": 1_800_000_000}})
    run_id = store.create_run(["1", "2", "3"], now=1_800_000_100)
    store.update_run(run_id, status="emailed", recommendations=[{"movieId": "1", "reason": "A classic."}])
    store.record_feedback("1", "seen_liked", "Loved it", run_id=run_id, now=1_800_000_200)
    store.set_preferences("Likes crime epics.", now=1_800_000_300)
    return path


def run(capsys, *args) -> str:
    assert main(list(args)) == 0
    return capsys.readouterr().out


def test_count_and_breakdown(db, capsys):
    assert run(capsys, "--db", str(db), "count").strip() == "3"
    assert run(capsys, "count", "--db", str(db), "--service", "netflix").strip() == "2"
    out = run(capsys, "count", "--db", str(db), "--by", "decade")
    assert out.splitlines()[:3] == ["2010s  1", "2000s  1", "1970s  1"]


def test_list_sorting_limits_and_filters(db, capsys):
    out = run(capsys, "list", "--db", str(db), "--sort", "rating", "-n", "2")
    lines = out.splitlines()
    assert "The Godfather" in lines[1] and "Amélie" in lines[2]
    assert "showing 2 of 3" in lines[3]
    assert "Godzilla" in run(capsys, "list", "--db", str(db), "--sort", "recent").splitlines()[1]
    assert run(capsys, "list", "--db", str(db), "--genre", "COMEDY", "--json")  # case-insensitive
    data = json.loads(run(capsys, "list", "--db", str(db), "--min-rating", "80", "--json"))
    assert {m["title"] for m in data} == {"The Godfather", "Amélie"}


def test_search_ranks_prefix_matches_first(db, capsys):
    lines = run(capsys, "search", "--db", str(db), "god").splitlines()
    assert "Godzilla" in lines[1] and "The Godfather" in lines[2]
    assert "No matching movies." in run(capsys, "search", "--db", str(db), "zzz")


def test_show_details_include_history(db, capsys):
    out = run(capsys, "show", "--db", str(db), "the godfather")
    assert "Francis Ford Coppola" in out
    assert "Recommended:    run" in out
    assert "Seen before: liked it - Loved it" in out
    assert "https://netflix.example/1" in out
    assert "2 movies match 'god'" in run(capsys, "show", "--db", str(db), "god")


def test_stats_runs_feedback_prefs(db, capsys):
    stats = run(capsys, "stats", "--db", str(db))
    assert "Movies:        3" in stats and "Runs:          1 (emailed 1)" in stats
    assert "Feedback:      1 (seen_liked 1)" in stats
    assert "1. The Godfather - A classic." in run(capsys, "runs", "--db", str(db))
    assert "The Godfather: Seen before: liked it - Loved it" in run(capsys, "feedback", "--db", str(db))
    assert "Likes crime epics." in run(capsys, "prefs", "--db", str(db))


def test_viewer_never_modifies_or_creates_the_database(db, tmp_path, capsys):
    digest = hashlib.sha256(db.read_bytes()).hexdigest()
    for args in (["count"], ["list", "-n", "0"], ["search", "a"], ["show", "1"], ["stats"],
                 ["runs"], ["feedback"], ["prefs"]):
        run(capsys, *args, "--db", str(db))
    assert hashlib.sha256(db.read_bytes()).hexdigest() == digest

    with pytest.raises(OSError, match="Access mode"):
        Store(db, read_only=True).set_preferences("nope")

    missing = tmp_path / "missing.json"
    assert main(["--db", str(missing), "count"]) == 2
    assert not missing.exists()
