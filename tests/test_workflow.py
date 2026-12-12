"""End-to-end: sync -> candidates -> agent over MCP -> email -> feedback -> learning."""

from __future__ import annotations

import json
import re
from urllib.parse import urlparse

import pytest
from helpers import FakeSession, ScriptedLLM, changes_page, last_tool_output, movie, tool_call
from starlette.testclient import TestClient
from tinydb import TinyDB

from auteur.config import Config, ConfigError
from auteur.emailer import OutboxMailer
from auteur.mcp_server import build_server
from auteur.motn import MotnClient
from auteur.store import Store
from auteur.web import create_app
from auteur.workflow import run_workflow


@pytest.fixture
def config(tmp_path) -> Config:
    return Config(
        motn_api_key="k",
        catalogs=("netflix",),
        db_path=tmp_path / "db.json",
        model="test/model",
        num_candidates=4,
        num_recommendations=2,
        rating_min=60,
        public_url="https://auteur.example.com",
        feedback_secret="s3cret",
        outbox_dir=tmp_path / "outbox",
    )


def run_id_of(messages) -> str:
    return messages[1]["content"].removeprefix("Start run ").rstrip(".")


def candidate_ids(messages, call_id) -> list[str]:
    return [c["id"] for c in _parse_list(last_tool_output(messages, call_id))]


def _parse_list(text: str) -> list[dict]:
    # MCP returns list results as one JSON text block per item.
    return [json.loads(chunk) for chunk in re.split(r"\n(?=\{)", text) if chunk.strip()]


def run(config, llm, shows):
    session = FakeSession([changes_page(shows)])
    return run_workflow(
        config,
        motn=MotnClient(config, session=session),
        mcp_server=build_server(Store(config.db_path), config),
        completion=llm,
        mailer=OutboxMailer(config.outbox_dir),
    )


def test_full_loop_recommends_emails_and_learns_from_feedback(config):
    shows = [movie(str(i), f"Movie {i}", rating=60 + i, since=i) for i in range(1, 7)]

    # Run 1: no profile yet; the agent first submits the wrong count, then corrects itself.
    llm = ScriptedLLM([
        lambda m: [tool_call("a", "get_preferences", {}), tool_call("b", "get_feedback", {})],
        lambda m: [tool_call("c", "get_candidates", {"run_id": run_id_of(m)})],
        lambda m: [tool_call("d", "submit_recommendations", {
            "run_id": run_id_of(m),
            "picks": [{"movie_id": candidate_ids(m, "c")[0], "reason": "x"}],
        })],
        lambda m: [tool_call("e", "submit_recommendations", {
            "run_id": run_id_of(m),
            "picks": [{"movie_id": i, "reason": f"Because you'll love {i}."} for i in candidate_ids(m, "c")[:2]],
        })],
    ])
    result = run(config, llm, shows)

    assert result.num_candidates == 4
    msgs = llm.requests[-1]["messages"]
    assert last_tool_output(msgs, "b") == ""  # no feedback yet
    assert "Pick exactly 2 movies" in last_tool_output(msgs, "d")
    assert {t["function"]["name"] for t in llm.requests[0]["tools"]} == {
        "get_preferences", "update_preferences", "get_feedback",
        "get_candidates", "get_movie", "submit_recommendations",
    }
    # Tool schemas are sent to the model without $refs, for provider portability.
    assert "$ref" not in json.dumps(llm.requests[0]["tools"])

    store = Store(config.db_path)
    run1 = store.get_run(result.run_id)
    assert run1["status"] == "emailed"
    picked = [r["movieId"] for r in run1["recommendations"]]

    # The email has signed feedback links and a deep link to watch.
    html = (config.outbox_dir / f"{result.run_id}.html").read_text()
    assert "Because you&#x27;ll love" in html
    assert f"https://netflix.example/{picked[0]}" in html
    links = re.findall(r'href="(https://auteur\.example\.com/feedback/[^"]+)"', html)
    assert len(links) == 2 * 5  # per pick: 2 reactions + 3 "already seen" levels
    assert "Nothing to follow up on yet" in html

    # Feedback via the web app: GET shows a form without recording anything...
    web = TestClient(create_app(store, config))
    link = urlparse(links[0].replace("&amp;", "&"))
    page = web.get(f"{link.path}?{link.query}")
    assert page.status_code == 200 and "You tapped <b>👍 Sounds good</b>" in page.text
    assert store.list_feedback() == []

    # ...POST records it. A forged signature is rejected.
    sig = re.search(r"sig=([0-9a-f]+)", link.query).group(1)
    assert web.post(link.path, data={"sig": "0" * 32, "verdict": "seen_liked"}).status_code == 403
    ok = web.post(link.path, data={"sig": sig, "verdict": "seen_liked", "note": "Loved the score"})
    assert ok.status_code == 200 and "Saved: <b>😀 Liked</b>" in ok.text  # redirected to the movie page
    assert [(f["movieId"], f["verdict"], f["note"]) for f in store.list_feedback()] == [
        (picked[0], "seen_liked", "Loved the score")
    ]

    # Run 2: the agent sees the new feedback, updates its profile, and gets fresh candidates.
    llm2 = ScriptedLLM([
        lambda m: [tool_call("a", "get_feedback", {})],
        lambda m: [tool_call("b", "update_preferences", {"profile": "Likes great scores."}),
                   tool_call("c", "get_candidates", {"run_id": run_id_of(m)})],
        lambda m: [tool_call("d", "submit_recommendations", {
            "run_id": run_id_of(m),
            "picks": [{"movie_id": i, "reason": "More like that."} for i in candidate_ids(m, "c")[:2]],
        })],
    ])
    result2 = run(config, llm2, [])

    msgs = llm2.requests[-1]["messages"]
    feedback = json.loads(last_tool_output(msgs, "a"))
    assert feedback["verdict"] == "Seen before: liked it" and feedback["note"] == "Loved the score"
    assert store.get_preferences()["profile"] == "Likes great scores."
    assert not set(candidate_ids(msgs, "c")) & set(picked)
    assert store.get_run(result2.run_id)["status"] == "emailed"

    # Feedback already folded into the profile is no longer "new".
    assert store.list_feedback(since=store.get_preferences()["updatedAt"]) == []


def test_agent_failure_marks_run_failed(config, monkeypatch):
    monkeypatch.setattr("auteur.agent.MAX_TURNS", 3)
    llm = ScriptedLLM([lambda m: "I refuse."] * 3)
    with pytest.raises(RuntimeError, match="did not submit"):
        run(config, llm, [movie("1", "Alpha")])

    # The model was nudged to submit after each plain-text reply.
    assert llm.requests[-1]["messages"][-1]["content"].startswith("You haven't submitted")
    with TinyDB(config.db_path) as db:
        assert [r["status"] for r in db.table("runs").all()] == ["failed"]
    assert not list(config.outbox_dir.glob("*"))


def test_workflow_requires_rating_min_before_any_request(config):
    session = FakeSession([])
    unrated = Config(**{**config.__dict__, "rating_min": None})
    with pytest.raises(ConfigError, match="AUTEUR_RATING_MIN"):
        run_workflow(unrated, motn=MotnClient(unrated, session=session), completion=ScriptedLLM([]))
    assert session.calls == []


def picker(n=2):
    """A scripted agent that just picks the first n candidates."""
    return ScriptedLLM([
        lambda m: [tool_call("c", "get_candidates", {"run_id": run_id_of(m)})],
        lambda m: [tool_call("d", "submit_recommendations", {
            "run_id": run_id_of(m),
            "picks": [{"movie_id": i, "reason": "Try it."} for i in candidate_ids(m, "c")[:n]],
        })],
    ])


def test_follow_up_loop_asks_about_interested_picks_until_answered(config):
    shows = [movie(str(i), f"Movie {i}", rating=70) for i in range(1, 11)]
    store = Store(config.db_path)
    first = run(config, picker(), shows)
    picked = [r["movieId"] for r in store.get_run(first.run_id)["recommendations"]]
    store.record_feedback(picked[0], "interested", run_id=first.run_id)

    second = run(config, picker(), [])
    assert store.get_run(second.run_id)["followUps"] == [picked[0]]
    html = (config.outbox_dir / f"{second.run_id}.html").read_text()
    assert "Did you watch these?" in html and "Lost interest" in html
    follow_links = [l.replace("&amp;", "&") for l in re.findall(r'href="(https://auteur\.example\.com/feedback/[^"]+)"', html)
                    if f"/{picked[0]}?" in l]
    assert len(follow_links) == 5

    web = TestClient(create_app(store, config))
    link = urlparse(follow_links[0])
    page = web.get(f"{link.path}?{link.query}")
    assert "You tapped <b>😍 Loved</b>" in page.text and 'value="interested"' not in page.text
    sig = re.search(r"sig=([0-9a-f]+)", link.query).group(1)
    assert web.post(link.path, data={"sig": sig, "verdict": "interested"}).status_code == 400
    assert web.post(link.path, data={"sig": sig, "verdict": "watched_loved"}).status_code == 200

    third = run(config, picker(), [])
    assert store.get_run(third.run_id)["followUps"] == []
    # History is kept: the movie's answers in order.
    assert [f["verdict"] for f in store.list_feedback() if f["movieId"] == picked[0]] == ["interested", "watched_loved"]


def test_follow_ups_stop_after_three_emailed_asks(tmp_path):
    store = Store(tmp_path / "db.json")
    run_id = store.create_run(["m"], now=1)
    store.update_run(run_id, status="emailed", recommendations=[{"movieId": "m", "reason": ""}])
    store.record_feedback("m", "interested", run_id=run_id, now=2)
    for i in range(3):
        assert store.follow_up_ids() == ["m"]
        asked = store.create_run([], now=10 + i, follow_up_ids=["m"])
        store.update_run(asked, status="emailed")
        store.record_feedback("m", "not_yet", run_id=asked, now=11 + i)
    assert store.follow_up_ids() == []
    # Runs that were never emailed (e.g. `auteur recommend`) don't count as asking.
    store2 = Store(tmp_path / "db2.json")
    rid = store2.create_run(["m"], now=1)
    store2.update_run(rid, status="emailed", recommendations=[{"movieId": "m", "reason": ""}])
    store2.record_feedback("m", "interested", run_id=rid, now=2)
    for i in range(5):
        store2.create_run([], now=10 + i, follow_up_ids=["m"])  # status stays "pending"
    assert store2.follow_up_ids() == ["m"]
