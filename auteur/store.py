"""TinyDB-backed storage for movies, workflow runs, feedback and learned preferences.

Several processes share the database file: the workflow, the MCP server the
agent talks to, and the feedback web app. TinyDB has no concurrency control,
so every public method opens the file under an exclusive file lock, does its
work and closes it again. Keep calls short and never hold a transaction open
across network calls.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from filelock import FileLock
from tinydb import Query, TinyDB
from tinydb.middlewares import CachingMiddleware
from tinydb.storages import JSONStorage

LOCK_TIMEOUT = 60  # seconds

# Every feedback answer, with a description the agent and web pages show.
VERDICTS = {
    # Reactions to a new pick
    "interested": "Sounds good (wants to watch it)",
    "not_interested": "Not for me",
    # Seen before otteur recommended it
    "seen_loved": "Seen before: loved it",
    "seen_liked": "Seen before: liked it",
    "seen_disliked": "Seen before: didn't like it",
    # Watched after otteur recommended it: a direct verdict on the recommendation
    "watched_loved": "Watched after otteur's pick: loved it",
    "watched_liked": "Watched after otteur's pick: liked it",
    "watched_disliked": "Watched after otteur's pick: didn't like it",
    # Follow-up answers about an earlier pick
    "not_yet": "Hasn't watched it yet",
    "no_longer_interested": "No longer interested",
}
PICK_VERDICTS = ("interested", "not_interested", "seen_loved", "seen_liked", "seen_disliked")
FOLLOW_UP_VERDICTS = ("watched_loved", "watched_liked", "watched_disliked", "not_yet", "no_longer_interested")
# Latest verdicts that keep an earlier pick on the "Did you watch these?" list.
FOLLOW_UP_PENDING = ("interested", "not_yet")
MAX_FOLLOW_UP_ASKS = 3


def sync_key(
    country: str, catalogs: Sequence[str], year_min: int | None = None, rating_min: int | None = None
) -> str:
    """Identify a sync scope, so changing country, catalogs or filters starts fresh."""
    key = f"{country}:{','.join(sorted(catalogs)) or '*'}"
    if year_min:
        key += f":{year_min}+"
    if rating_min:
        key += f":r{rating_min}+"
    return key


class Store:
    def __init__(self, path: Path | str, read_only: bool = False):
        """With ``read_only``, the file is opened in mode "r": it is never
        created, and any attempted write raises instead of touching the data."""
        self.path = Path(path)
        self.read_only = read_only
        if read_only:
            if not self.path.is_file():
                raise FileNotFoundError(f"No database at {self.path}")
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = FileLock(str(self.path) + ".lock", timeout=LOCK_TIMEOUT)

    @contextmanager
    def _tx(self) -> Iterator[TinyDB]:
        # Readers take the lock too, so they never see a half-written file.
        with self._lock:
            if self.read_only:
                db = TinyDB(self.path, storage=JSONStorage, access_mode="r")
            else:
                db = TinyDB(self.path, storage=CachingMiddleware(JSONStorage))
            try:
                yield db
            finally:
                db.close()  # flushes cached writes

    # Movies and sync state

    def commit_sync(
        self,
        shows: Iterable[dict[str, Any]],
        synced_at: int,
        state: dict[str, dict[str, Any]] | None = None,
    ) -> int:
        """Replace the given movies and update sync state records, in one transaction.

        ``state`` maps a state key (e.g. a sync scope) to fields to set on it,
        such as ``{"syncedTo": ts}`` for the changes watermark."""
        shows = list(shows)
        with self._tx() as db:
            movies = db.table("movies")
            ids = {s["id"] for s in shows}
            stale = [doc.doc_id for doc in movies.all() if doc.get("id") in ids]
            movies.remove(doc_ids=stale)
            movies.insert_multiple({**s, "_syncedAt": synced_at} for s in shows)
            for key, fields in (state or {}).items():
                db.table("sync_state").upsert({"key": key, **fields}, Query().key == key)
        return len(shows)

    def get_state(self, key: str) -> dict[str, Any] | None:
        with self._tx() as db:
            doc = db.table("sync_state").get(Query().key == key)
        return dict(doc) if doc else None

    def get_synced_to(self, key: str) -> int | None:
        return (self.get_state(key) or {}).get("syncedTo")

    def sync_states(self) -> list[dict[str, Any]]:
        with self._tx() as db:
            return [dict(d) for d in db.table("sync_state").all()]

    def all_movies(self) -> list[dict[str, Any]]:
        with self._tx() as db:
            return [dict(d) for d in db.table("movies").all()]

    def get_movies(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        wanted = set(ids)
        with self._tx() as db:
            return {d["id"]: dict(d) for d in db.table("movies").all() if d.get("id") in wanted}

    def get_movie(self, movie_id: str) -> dict[str, Any] | None:
        return self.get_movies([movie_id]).get(movie_id)

    def count_movies(self) -> int:
        with self._tx() as db:
            return len(db.table("movies"))

    # Runs

    def create_run(
        self,
        candidate_ids: Sequence[str],
        now: int | None = None,
        follow_up_ids: Sequence[str] = (),
        seed: int | None = None,
    ) -> str:
        run_id = uuid.uuid4().hex[:12]
        with self._tx() as db:
            db.table("runs").insert({
                "runId": run_id,
                "createdAt": int(time.time()) if now is None else now,
                "status": "pending",
                "candidateIds": list(candidate_ids),
                "recommendations": [],
                # Earlier picks this run asks "Did you watch it?" about.
                "followUps": list(follow_up_ids),
                # Seed of the random candidate draw, so a run can be replayed.
                "seed": seed,
            })
        return run_id

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._tx() as db:
            doc = db.table("runs").get(Query().runId == run_id)
        return dict(doc) if doc else None

    def update_run(self, run_id: str, **fields: Any) -> None:
        with self._tx() as db:
            db.table("runs").update(fields, Query().runId == run_id)

    def list_runs(self) -> list[dict[str, Any]]:
        with self._tx() as db:
            return sorted((dict(d) for d in db.table("runs").all()), key=lambda r: r["createdAt"])

    def previously_recommended_ids(self) -> set[str]:
        with self._tx() as db:
            return {
                rec["movieId"]
                for run in db.table("runs").all()
                for rec in run.get("recommendations", [])
            }

    def last_recommending_run(self, movie_id: str) -> dict[str, Any] | None:
        """The most recent run that recommended this movie, if any."""
        runs = [r for r in self.list_runs() if any(x["movieId"] == movie_id for x in r.get("recommendations", []))]
        return runs[-1] if runs else None

    def follow_up_ids(self, max_asks: int = MAX_FOLLOW_UP_ASKS) -> list[str]:
        """Earlier picks to ask "Did you watch it?" about: the latest answer was
        "Sounds good" or "Not yet", and it hasn't been asked about ``max_asks``
        times already. Most recently recommended first."""
        runs = self.list_runs()
        latest = self.latest_feedback()
        asked: dict[str, int] = {}
        for run in runs:
            if run.get("status") != "emailed":
                continue  # only emailed questions count as asked
            for movie_id in run.get("followUps", []):
                asked[movie_id] = asked.get(movie_id, 0) + 1
        ids: list[str] = []
        for run in reversed(runs):
            for rec in run.get("recommendations", []):
                movie_id = rec["movieId"]
                if movie_id in ids or asked.get(movie_id, 0) >= max_asks:
                    continue
                if latest.get(movie_id, {}).get("verdict") in FOLLOW_UP_PENDING:
                    ids.append(movie_id)
        return ids

    # Feedback

    def record_feedback(
        self,
        movie_id: str,
        verdict: str,
        note: str = "",
        run_id: str | None = None,
        source: str = "email",
        now: int | None = None,
    ) -> None:
        """Append one feedback answer. History is kept; the latest answer about
        a movie is its current status."""
        if verdict not in VERDICTS:
            raise ValueError(f"Unknown verdict {verdict!r}")
        doc = {
            "runId": run_id,
            "movieId": movie_id,
            "verdict": verdict,
            "note": note.strip(),
            "source": source,
            "createdAt": int(time.time()) if now is None else now,
        }
        with self._tx() as db:
            db.table("feedback").insert(doc)

    def list_feedback(self, since: int | None = None) -> list[dict[str, Any]]:
        with self._tx() as db:
            docs = db.table("feedback").all()
        docs = [dict(d) for d in docs if since is None or d["createdAt"] > since]
        return sorted(docs, key=lambda d: d["createdAt"])

    def latest_feedback(self) -> dict[str, dict[str, Any]]:
        """The most recent feedback answer for each movie."""
        return {d["movieId"]: d for d in self.list_feedback()}

    def feedback_movie_ids(self) -> set[str]:
        return {d["movieId"] for d in self.list_feedback()}

    # Learned preferences

    def get_preferences(self) -> dict[str, Any]:
        with self._tx() as db:
            doc = db.table("preferences").get(doc_id=1)
        return dict(doc) if doc else {"profile": "", "updatedAt": None}

    def set_preferences(self, profile: str, now: int | None = None) -> None:
        doc = {"profile": profile.strip(), "updatedAt": int(time.time()) if now is None else now}
        with self._tx() as db:
            table = db.table("preferences")
            if table.contains(doc_id=1):
                table.update(doc, doc_ids=[1])
            else:
                table.insert(doc)
