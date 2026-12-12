from __future__ import annotations

import pytest
from helpers import FakeResponse, FakeSession, ScriptedLLM, movie, tool_call

from auteur import commands
from auteur.config import Config
from auteur.mcp_server import build_server
from auteur.motn import MotnClient
from auteur.store import Store


@pytest.fixture
def config(tmp_path) -> Config:
    return Config(catalogs=("netflix",), rating_min=60, num_recommendations=1, db_path=tmp_path / "db.json",
                  outbox_dir=tmp_path / "outbox")


@pytest.fixture
def store(config) -> Store:
    store = Store(config.db_path)
    store.commit_sync([
        movie("1", "Exhuma", rating=70, imdbId="tt27802170"),
        movie("2", "The Call", rating=71),
        movie("3", "The Caller", rating=65),
    ], synced_at=0)
    return store


def capture():
    lines: list[str] = []
    return lines, lines.append


def test_feedback_by_title_records_seen_before(config, store):
    lines, out = capture()
    assert commands.cmd_feedback(config, "exhuma", "loved", note="Great score", out=out) == 0
    [fb] = store.list_feedback()
    assert (fb["movieId"], fb["verdict"], fb["note"], fb["source"], fb["runId"]) == (
        "1", "seen_loved", "Great score", "cli", None)
    assert lines == ["Recorded for Exhuma (2020): Seen before: loved it (Great score)"]


def test_feedback_on_a_recommended_movie_counts_as_watched_after_the_pick(config, store):
    run_id = store.create_run(["2"])
    store.update_run(run_id, recommendations=[{"movieId": "2", "reason": ""}])
    commands.cmd_feedback(config, "The Call", "disliked", out=lambda _: None)
    commands.cmd_feedback(config, "The Call", "liked", before=True, out=lambda _: None)
    assert [(f["verdict"], f["runId"]) for f in store.list_feedback()] == [
        ("watched_disliked", run_id), ("seen_liked", run_id)]


def test_feedback_by_imdb_id_and_other_verdicts(config, store):
    commands.cmd_feedback(config, "tt27802170", "not-interested", out=lambda _: None)
    assert store.list_feedback()[0]["verdict"] == "not_interested"


def test_ambiguous_title_lists_matches_and_records_nothing(config, store):
    lines, out = capture()
    assert commands.cmd_feedback(config, "the cal", "liked", out=out) == 2
    assert "2 movies match" in lines[0] and "The Caller" in lines[0]
    assert store.list_feedback() == []


def test_unknown_title_is_looked_up_through_the_api_and_stored(config, store):
    config = Config(**{**config.__dict__, "motn_api_key": "k"})
    found = [movie("99", "Parasite", rating=85, releaseYear=2019),
             {"id": "98", "title": "Parasite", "showType": "series"}]
    session = FakeSession([FakeResponse(200, found)])  # type: ignore[arg-type]
    original = commands.MotnClient
    commands.MotnClient = lambda c: MotnClient(c, session=session)  # type: ignore[assignment]
    try:
        assert commands.cmd_feedback(config, "Parasite", "loved", out=lambda _: None) == 0
    finally:
        commands.MotnClient = original
    assert session.calls[0]["url"].endswith("/shows/search/title")
    assert session.calls[0]["params"]["title"] == "Parasite"
    assert store.get_movie("99")["title"] == "Parasite"
    assert store.list_feedback()[0]["verdict"] == "seen_loved"


def test_unknown_title_without_api_key_says_so(config, store):
    lines, out = capture()
    assert commands.cmd_feedback(config, "Nope", "liked", out=out) == 2
    assert "No movie matching 'Nope'" in lines[0]


def test_rate_records_seen_answers_and_skips_unseen(config, store):
    answers = iter(["1", "", "3", "q"])
    lines, out = capture()
    commands.cmd_rate(config, count=10, seed=1, ask=lambda _: next(answers), out=out)
    verdicts = sorted(f["verdict"] for f in store.list_feedback())
    assert verdicts == ["seen_disliked", "seen_loved"]
    assert lines[-1].startswith("Recorded 2 rating(s).")


def test_rate_stops_at_count_and_on_end_of_input(config, store):
    commands.cmd_rate(config, count=1, seed=1, ask=lambda _: "2", out=lambda _: None)
    assert len(store.list_feedback()) == 1

    def eof(_):
        raise EOFError

    commands.cmd_rate(config, count=5, seed=1, ask=eof, out=lambda _: None)
    assert len(store.list_feedback()) == 1


def test_recommend_prints_picks_without_email_or_sync(config, store):
    llm = ScriptedLLM([
        lambda m: [tool_call("c", "get_candidates", {"run_id": m[1]["content"].split()[-1].rstrip(".")})],
        lambda m: [tool_call("d", "submit_recommendations", {
            "run_id": m[1]["content"].split()[-1].rstrip("."),
            "picks": [{"movie_id": "1", "reason": "Folk horror done right."}],
        })],
    ])
    lines, out = capture()
    # No MOTN key, public URL or feedback secret: recommend needs none of them.
    code = commands.cmd_recommend(config, sync=False, out=out,
                                  mcp_server=build_server(store, config), completion=llm)
    assert code == 0
    text = "\n".join(lines)
    assert "1. Exhuma (2020)  [id 1]" in text and "Folk horror done right." in text
    [run] = store.list_runs()
    assert run["status"] == "recommended" and run["seed"] is not None
    assert not (config.outbox_dir).exists()


def test_page_previews_a_movie_without_touching_the_database(config, store, tmp_path):
    run_id = store.create_run(["1"])
    store.update_run(run_id, recommendations=[{"movieId": "1", "reason": "Folk horror done right."}])
    before = config.db_path.read_bytes()
    lines, out = capture()
    assert commands.cmd_page(config, "exhuma", confirm="interested", open_browser=False, out=out) == 0
    path = config.db_path.parent / "previews" / "movie-1.html"
    html = path.read_text()
    assert "Exhuma" in html and "Folk horror done right." in html
    assert "You tapped <b>👍 Sounds good</b>" in html and "Preview: the buttons" in html
    assert 'src="file://' in html and "/auteur/static/otteur-header.png" in html  # works without a server
    assert lines == [f"Wrote Exhuma (2020) to {path}"]
    assert config.db_path.read_bytes() == before


def test_page_options_and_errors(config, store, tmp_path):
    lines, out = capture()
    target = tmp_path / "x.html"
    assert commands.cmd_page(config, "The Call", follow_up=True, out_path=str(target), open_browser=False, out=out) == 0
    assert "How was it?" in target.read_text() and "no reason" in lines[0]
    assert commands.cmd_page(config, "The Call", follow_up=True, confirm="interested", open_browser=False, out=out) == 2
    assert "--confirm must be one of" in lines[-1]
    assert commands.cmd_page(config, "Nope", open_browser=False, out=out) == 2
    assert commands.cmd_page(config, "The Cal", open_browser=False, out=out) == 2  # ambiguous
    assert "use an id" in lines[-1]
