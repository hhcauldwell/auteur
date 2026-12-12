"""Minimal client for the Movie of the Night Streaming Availability API (v4).

API reference: https://docs.movieofthenight.com/
"""

from __future__ import annotations

import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import requests

from auteur.config import Config


class MotnError(RuntimeError):
    """Raised when the API returns an error response."""


@dataclass
class ChangesPage:
    changes: list[dict[str, Any]]
    shows: dict[str, dict[str, Any]]
    has_more: bool
    next_cursor: str | None = None


@dataclass
class SearchPage:
    shows: list[dict[str, Any]]
    has_more: bool
    next_cursor: str | None = None


@dataclass
class MotnClient:
    config: Config
    session: requests.Session = field(default_factory=requests.Session)
    timeout: float = 30.0
    max_retries: int = 3
    # Monthly quota, as reported by the X-Quota-* headers of the latest response.
    quota_granted: int | None = field(default=None, init=False)
    quota_used: int | None = field(default=None, init=False)

    @property
    def quota_remaining(self) -> int | None:
        if self.quota_granted is None or self.quota_used is None:
            return None
        return self.quota_granted - self.quota_used

    def _record_quota(self, headers: Any) -> None:
        try:
            self.quota_granted = int(headers["X-Quota-Granted"])
            self.quota_used = int(headers["X-Quota-Used"])
        except (KeyError, TypeError, ValueError):
            pass  # e.g. RapidAPI, which reports quota differently

    def _headers(self) -> dict[str, str]:
        if self.config.motn_api_provider == "rapidapi":
            return {
                "X-RapidAPI-Key": self.config.motn_api_key,
                "X-RapidAPI-Host": "streaming-availability.p.rapidapi.com",
            }
        return {"X-API-Key": self.config.motn_api_key}

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.config.motn_base_url}{path}"
        for attempt in range(self.max_retries + 1):
            resp = self.session.get(url, params=params, headers=self._headers(), timeout=self.timeout)
            self._record_quota(resp.headers)
            if resp.status_code == 429 and attempt < self.max_retries:
                # Back off on rate limiting, honouring Retry-After when given.
                retry_after = resp.headers.get("Retry-After", "")
                time.sleep(float(retry_after) if retry_after.isdigit() else 2 ** attempt)
                continue
            if not resp.ok:
                try:
                    message = resp.json().get("message", resp.text)
                except ValueError:
                    message = resp.text
                raise MotnError(f"GET {path} failed with HTTP {resp.status_code}: {message}")
            return resp.json()
        raise MotnError(f"GET {path} was still rate limited after {self.max_retries} retries")

    def get_changes_page(
        self,
        *,
        change_type: str,
        item_type: str = "show",
        show_type: str | None = None,
        catalogs: Sequence[str] = (),
        from_ts: int | None = None,
        to_ts: int | None = None,
        cursor: str | None = None,
    ) -> ChangesPage:
        params: dict[str, Any] = {
            "country": self.config.country,
            "change_type": change_type,
            "item_type": item_type,
            "order_direction": "asc",
        }
        if show_type:
            params["show_type"] = show_type
        if catalogs:
            params["catalogs"] = ",".join(catalogs)
        if from_ts is not None:
            params["from"] = from_ts
        if to_ts is not None:
            params["to"] = to_ts
        if cursor:
            params["cursor"] = cursor

        data = self._get("/changes", params)
        return ChangesPage(
            changes=data.get("changes", []),
            shows=data.get("shows", {}),
            has_more=bool(data.get("hasMore")),
            next_cursor=data.get("nextCursor"),
        )

    def iter_changes(self, **kwargs: Any) -> Iterator[ChangesPage]:
        """Yield every page of changes, following ``nextCursor`` until exhausted."""
        cursor = None
        while True:
            page = self.get_changes_page(cursor=cursor, **kwargs)
            yield page
            if not page.has_more or not page.next_cursor:
                return
            cursor = page.next_cursor

    def search_movies_page(
        self,
        *,
        catalogs: Sequence[str] = (),
        year_min: int | None = None,
        rating_min: int | None = None,
        cursor: str | None = None,
    ) -> SearchPage:
        """One page (20 movies) of every movie currently on the given catalogs.
        Ordered by original title (non-Latin titles come first), so a cursor
        resumes where it left off."""
        params: dict[str, Any] = {"country": self.config.country, "show_type": "movie"}
        if catalogs:
            params["catalogs"] = ",".join(catalogs)
        if year_min is not None:
            params["year_min"] = year_min
        if rating_min is not None:
            params["rating_min"] = rating_min
        if cursor:
            params["cursor"] = cursor
        data = self._get("/shows/search/filters", params)
        return SearchPage(
            shows=data.get("shows", []),
            has_more=bool(data.get("hasMore")),
            next_cursor=data.get("nextCursor"),
        )

    def search_title(self, title: str) -> list[dict[str, Any]]:
        """Movies matching a title (up to 20; includes ones not streaming here). One request."""
        data = self._get("/shows/search/title", {"country": self.config.country, "title": title, "show_type": "movie"})
        return list(data) if isinstance(data, list) else []

    def get_show(self, show_id: str) -> dict[str, Any]:
        """Fetch a show by its MOTN id, IMDb id (tt...) or TMDB id (movie/123)."""
        return self._get(f"/shows/{show_id}", {"country": self.config.country})
