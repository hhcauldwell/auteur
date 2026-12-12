"""Fakes shared by the tests: a scripted HTTP session and a scripted LLM."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any


class FakeResponse:
    def __init__(self, status: int, body: dict[str, Any], quota_used: int | None = None, quota: int = 1000):
        self.status_code = status
        self.ok = 200 <= status < 300
        self._body = body
        self.text = json.dumps(body)
        self.headers: dict[str, str] = {}
        if quota_used is not None:
            self.headers = {"X-Quota-Granted": str(quota), "X-Quota-Used": str(quota_used)}

    def json(self) -> dict[str, Any]:
        return self._body


class FakeSession:
    """Returns queued responses and records each request."""

    def __init__(self, responses: list[FakeResponse]):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": headers})
        return self.responses.pop(0)


def movie(show_id: str, title: str, *, rating: int = 70, since: int = 0,
          service: str = "netflix", country: str = "us", **extra: Any) -> dict[str, Any]:
    return {
        "id": show_id,
        "itemType": "show",
        "showType": "movie",
        "title": title,
        "releaseYear": 2020,
        "overview": f"Overview of {title}.",
        "genres": [{"id": "drama", "name": "Drama"}],
        "rating": rating,
        "streamingOptions": {
            country: [{
                "service": {"id": service, "name": service.title()},
                "type": "subscription",
                "link": f"https://{service}.example/{show_id}",
                "availableSince": since,
            }],
            "zz": [{"service": {"id": "other"}, "type": "free", "link": "x"}],
        },
        **extra,
    }


def changes_page(
    shows: list[dict[str, Any]],
    has_more: bool = False,
    cursor: str | None = None,
    timestamps: list[int] | None = None,
    quota_used: int | None = None,
) -> FakeResponse:
    timestamps = timestamps or [1_700_000_000 + i for i in range(len(shows))]
    body: dict[str, Any] = {
        "changes": [{"showId": s["id"], "changeType": "updated", "timestamp": t} for s, t in zip(shows, timestamps)],
        "shows": {s["id"]: s for s in shows},
        "hasMore": has_more,
    }
    if cursor:
        body["nextCursor"] = cursor
    return FakeResponse(200, body, quota_used=quota_used)


def search_page(
    shows: list[dict[str, Any]], cursor: str | None = None, quota_used: int | None = None
) -> FakeResponse:
    body: dict[str, Any] = {"shows": shows, "hasMore": cursor is not None}
    if cursor:
        body["nextCursor"] = cursor
    return FakeResponse(200, body, quota_used=quota_used)


def tool_call(call_id: str, name: str, args: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=json.dumps(args)))


class ScriptedLLM:
    """Stands in for litellm.acompletion. Each script step is a function that
    receives the conversation so far and returns a list of tool calls (or a
    string for a plain text reply)."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.requests: list[dict[str, Any]] = []

    async def __call__(self, *, model, messages, tools):
        self.requests.append({"model": model, "messages": [dict(m) for m in messages], "tools": tools})
        out = self.steps.pop(0)(messages)
        if isinstance(out, str):
            message = SimpleNamespace(content=out, tool_calls=None)
        else:
            message = SimpleNamespace(content=None, tool_calls=out)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def last_tool_output(messages: list[dict[str, Any]], call_id: str) -> str:
    return next(m["content"] for m in messages if m.get("role") == "tool" and m["tool_call_id"] == call_id)
