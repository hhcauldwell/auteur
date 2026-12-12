"""Command-line feedback and recommendations, for seeding your taste profile and
testing the agent without email.

    auteur feedback "Exhuma" loved          # record one answer
    auteur rate                             # rate movies one at a time
    auteur recommend --no-sync              # run the agent, print the picks
    auteur page "Room"                      # preview a movie's web page in your browser
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable
from typing import Any

from auteur.config import Config
from auteur.motn import MotnClient
from auteur.store import FOLLOW_UP_VERDICTS, PICK_VERDICTS, VERDICTS, Store

# Words accepted by `auteur feedback`. loved/liked/disliked become "seen before"
# or "watched after otteur's pick" depending on whether otteur recommended it.
LEVELS = {"loved": "loved", "liked": "liked", "disliked": "disliked"}
OTHER_VERDICTS = {
    "interested": "interested",
    "not-interested": "not_interested",
    "not-yet": "not_yet",
    "no-longer-interested": "no_longer_interested",
}
FEEDBACK_WORDS = (*LEVELS, *OTHER_VERDICTS)


class MovieLookupError(Exception):
    """A movie couldn't be identified; the message says why (and lists matches)."""


def _describe(movie: dict[str, Any]) -> str:
    return f"{movie.get('title', '?')} ({movie.get('releaseYear', '?')})"


def _match_list(movies: list[dict[str, Any]]) -> str:
    return "\n".join(f"  {m['id']:>10}  {_describe(m)}" for m in movies[:15])


def resolve_movie(store: Store, query: str, config: Config, motn: MotnClient | None = None) -> dict[str, Any]:
    """Find a movie by id, IMDb id, TMDB id or title: locally first, then (if
    a client is given) through the API, storing what it finds. Raises
    MovieLookupError listing the options when the query is ambiguous."""
    movies = store.all_movies()
    by_id = [m for m in movies if query in (m.get("id"), m.get("imdbId"), m.get("tmdbId"))]
    if by_id:
        return by_id[0]
    q = query.casefold()
    exact = [m for m in movies if (m.get("title") or "").casefold() == q]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise MovieLookupError(f"Several movies are titled {query!r}; use an id:\n{_match_list(exact)}")
    partial = [m for m in movies if q in (m.get("title") or "").casefold()]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        raise MovieLookupError(f"{len(partial)} movies match {query!r}; use an id or the exact title:\n{_match_list(partial)}")

    if motn is None:
        raise MovieLookupError(f"No movie matching {query!r} in the database.")
    # Not stored: ask the API (one request). Ids go to /shows/{id}, titles to title search.
    from auteur.sync import _trim

    if re.fullmatch(r"tt\d+|\d+|movie/\d+", query):
        found = [motn.get_show(query)]
    else:
        found = [s for s in motn.search_title(query) if s.get("showType") == "movie"]
        exact = [s for s in found if (s.get("title") or "").casefold() == q]
        found = exact or found
    if not found:
        raise MovieLookupError(f"No movie matching {query!r}, locally or on Movie of the Night.")
    if len(found) > 1:
        raise MovieLookupError(
            f"Movie of the Night has {len(found)} movies matching {query!r}; use an id:\n{_match_list(found)}"
        )
    movie = _trim(found[0], config)
    store.commit_sync([movie], synced_at=int(time.time()))
    return movie


def verdict_for(store: Store, movie_id: str, word: str, before: bool = False) -> tuple[str, str | None]:
    """Map a feedback word to (verdict, run id it relates to)."""
    run = store.last_recommending_run(movie_id)
    run_id = run["runId"] if run else None
    if word in LEVELS:
        kind = "watched" if run and not before else "seen"
        return f"{kind}_{LEVELS[word]}", run_id
    return OTHER_VERDICTS[word], run_id


def cmd_feedback(config: Config, query: str, word: str, note: str = "", before: bool = False,
                 out: Callable[[str], None] = print) -> int:
    store = Store(config.db_path)
    motn = MotnClient(config) if config.motn_api_key else None
    try:
        movie = resolve_movie(store, query, config, motn)
    except MovieLookupError as exc:
        out(str(exc))
        return 2
    verdict, run_id = verdict_for(store, movie["id"], word, before)
    store.record_feedback(movie["id"], verdict, note, run_id=run_id, source="cli")
    out(f"Recorded for {_describe(movie)}: {VERDICTS[verdict]}" + (f" ({note})" if note else ""))
    return 0


RATE_KEYS = {"1": "seen_loved", "2": "seen_liked", "3": "seen_disliked"}


def cmd_rate(config: Config, count: int = 20, seed: int | None = None,
             ask: Callable[[str], str] = input, out: Callable[[str], None] = print) -> int:
    """Show stored movies one at a time and record how you felt about the ones you've seen."""
    store = Store(config.db_path)
    rated = store.feedback_movie_ids() | store.previously_recommended_ids()
    pool = [m for m in store.all_movies() if m["id"] not in rated and (m.get("rating") or 0) > 0]
    if not pool:
        out("Nothing left to rate.")
        return 0
    # Favour well-rated movies (more likely to be ones you've seen), but keep it varied.
    rng = random.Random(seed)
    pool.sort(key=lambda m: rng.random() ** (1 / 2 ** (((m.get("rating") or 0) - 60) / 5)), reverse=True)

    out("Rate movies you've seen to teach otteur your taste.")
    out("  1 loved it   2 liked it   3 didn't like it   Enter = haven't seen   q = quit\n")
    recorded = 0
    for movie in pool:
        if recorded >= count:
            break
        genres = ", ".join(g.get("name", "") for g in movie.get("genres", []))
        out(f"{_describe(movie)}  ·  {genres}  ·  rated {movie.get('rating')}")
        overview = movie.get("overview", "")
        if overview:
            out(f"  {overview[:220]}{'...' if len(overview) > 220 else ''}")
        try:
            answer = ask("> ").strip().lower()
        except EOFError:
            break
        if answer == "q":
            break
        if answer in RATE_KEYS:
            store.record_feedback(movie["id"], RATE_KEYS[answer], source="cli")
            recorded += 1
            out(f"  {VERDICTS[RATE_KEYS[answer]]}\n")
        else:
            out("")
    out(f"Recorded {recorded} rating(s). The agent folds them into your profile on its next run.")
    return 0


def cmd_recommend(config: Config, sync: bool = True, out: Callable[[str], None] = print, **workflow_kwargs: Any) -> int:
    """Run the agent and print its picks instead of emailing them."""
    from auteur.workflow import run_workflow

    result = run_workflow(config, sync=sync, deliver=False, **workflow_kwargs)
    if not result.run_id:
        out("No candidate movies to recommend from.")
        return 0
    store = Store(config.db_path)
    run = store.get_run(result.run_id)
    movies = store.get_movies([r["movieId"] for r in run["recommendations"]] + run.get("followUps", []))
    out(f"Run {result.run_id}: picked from {result.num_candidates} candidates\n")
    for i, rec in enumerate(run["recommendations"], 1):
        movie = movies.get(rec["movieId"], {"title": rec["movieId"]})
        out(f"{i}. {_describe(movie)}  [id {rec['movieId']}]")
        out(f"   {rec['reason']}\n")
    if run.get("followUps"):
        out("Did you watch these?")
        for movie_id in run["followUps"]:
            out(f"  - {_describe(movies.get(movie_id, {'title': movie_id}))}  [id {movie_id}]")
        out("")
    out('Give feedback with: auteur feedback <id or title> loved|liked|disliked|interested|not-interested')
    return 0


def cmd_page(
    config: Config,
    query: str,
    *,
    follow_up: bool = False,
    confirm: str | None = None,
    saved: str | None = None,
    out_path: str | None = None,
    open_browser: bool = True,
    out: Callable[[str], None] = print,
) -> int:
    """Write a movie's web page to an HTML file (and open it), straight from the
    local database: no server, no API requests, nothing recorded."""
    import webbrowser
    from pathlib import Path

    from auteur import pages
    from auteur.web import STATIC_DIR

    store = Store(config.db_path, read_only=True)
    try:
        movie = resolve_movie(store, query, config)
    except MovieLookupError as exc:
        out(str(exc))
        return 2
    choices = FOLLOW_UP_VERDICTS if follow_up else PICK_VERDICTS
    for flag, verdict in (("--confirm", confirm), ("--saved", saved)):
        if verdict and verdict not in choices:
            out(f"{flag} must be one of: {', '.join(choices)}")
            return 2
    run = store.last_recommending_run(movie["id"]) or {}
    reason = next((r.get("reason") for r in run.get("recommendations", []) if r["movieId"] == movie["id"]), None)
    html = pages.movie_page(
        config=config,
        movie=movie,
        reason=reason,
        follow_up=follow_up,
        action="",
        sig="",
        now=int(time.time()),
        latest=store.latest_feedback().get(movie["id"]),
        saved=saved,
        confirm=confirm,
        static=STATIC_DIR.resolve().as_uri(),
        notice="Preview: the buttons don't record anything here.",
    )
    path = Path(out_path) if out_path else Path(config.db_path).parent / "previews" / f"movie-{movie['id']}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
    out(f"Wrote {_describe(movie)} to {path}" + ("" if reason else " (otteur hasn't recommended it, so no reason)"))
    if open_browser:
        webbrowser.open(path.resolve().as_uri())
    return 0
