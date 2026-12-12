"""Read-only viewer for the auteur database.

    python -m auteur db count                     # how many movies
    python -m auteur db count --by service        # ...grouped by service, genre, year or decade
    python -m auteur db list -n 10 --sort rating  # first N movies, with filters
    python -m auteur db search "godfather"        # title search
    python -m auteur db show 3267                 # one movie in detail (id, IMDb id or title)
    python -m auteur db stats                     # overview of the whole database
    python -m auteur db runs                      # past workflow runs and their picks
    python -m auteur db feedback                  # feedback you've given
    python -m auteur db prefs                     # the agent's learned taste profile

The database is opened in read-only mode, so nothing here can change it.
Use --db to point at another file (default: AUTEUR_DB_PATH or data/auteur.json)
and --json on list, search and show for machine-readable output.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from collections.abc import Iterable
from typing import Any

from auteur.config import SHARED_ENV_VARS, Config, ConfigError, load_env_file
from auteur.store import VERDICTS, Store

SORTS = ("title", "rating", "year", "recent")
GROUPS = ("service", "genre", "year", "decade")


# Helpers


def _date(ts: int | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "never"


def _options(movie: dict[str, Any]) -> list[dict[str, Any]]:
    return [o for opts in (movie.get("streamingOptions") or {}).values() for o in opts]


def _services(movie: dict[str, Any]) -> list[str]:
    return sorted({o.get("service", {}).get("id", "?") for o in _options(movie)})


def _genres(movie: dict[str, Any]) -> list[str]:
    return [g.get("name", g.get("id", "?")) for g in movie.get("genres", [])]


def _newest(movie: dict[str, Any]) -> int:
    return max((o.get("availableSince") or 0 for o in _options(movie)), default=0)


def _line(movie: dict[str, Any]) -> str:
    year = movie.get("releaseYear") or "----"
    rating = movie.get("rating")
    rating = f"{rating:>3}" if rating is not None else "  -"
    services = ",".join(_services(movie))
    return f"{movie['id']:>10}  {year}  {rating}  {movie.get('title', '?')}  [{services}]"


def _header() -> str:
    return f"{'id':>10}  year  rtg  title  [services]"


def _filter(movies: Iterable[dict[str, Any]], args: argparse.Namespace) -> list[dict[str, Any]]:
    out = []
    for m in movies:
        if args.genre and args.genre.lower() not in (g.lower() for g in _genres(m)):
            continue
        if args.service and args.service.lower() not in _services(m):
            continue
        if args.min_rating is not None and (m.get("rating") or 0) < args.min_rating:
            continue
        if args.year is not None and m.get("releaseYear") != args.year:
            continue
        out.append(m)
    return out


def _sort(movies: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    if key == "title":
        return sorted(movies, key=lambda m: (m.get("title") or "").lower())
    if key == "rating":
        return sorted(movies, key=lambda m: m.get("rating") or 0, reverse=True)
    if key == "year":
        return sorted(movies, key=lambda m: m.get("releaseYear") or 0, reverse=True)
    return sorted(movies, key=_newest, reverse=True)


def _print_movies(movies: list[dict[str, Any]], total: int, args: argparse.Namespace) -> None:
    shown = movies if args.n == 0 else movies[: args.n]
    if args.json:
        print(json.dumps(shown, indent=2))
        return
    if not shown:
        print("No matching movies.")
        return
    print(_header())
    for m in shown:
        print(_line(m))
    if len(shown) < total:
        print(f"... showing {len(shown)} of {total} (use -n 0 for all)")


# Commands


def cmd_count(store: Store, args: argparse.Namespace) -> None:
    movies = _filter(store.all_movies(), args)
    if not args.by:
        print(len(movies))
        return
    counts: Counter[str] = Counter()
    for m in movies:
        if args.by == "service":
            counts.update(_services(m) or ["(none)"])
        elif args.by == "genre":
            counts.update(_genres(m) or ["(none)"])
        elif args.by == "year":
            counts[str(m.get("releaseYear") or "?")] += 1
        else:
            year = m.get("releaseYear")
            counts[f"{year // 10 * 10}s" if year else "?"] += 1
    by_key = args.by in ("year", "decade")
    rows = sorted(counts.items(), reverse=True) if by_key else counts.most_common()
    width = max((len(k) for k in counts), default=0)
    for key, n in rows:
        print(f"{key:<{width}}  {n}")
    print(f"{'total':<{width}}  {len(movies)} movie(s)")


def cmd_list(store: Store, args: argparse.Namespace) -> None:
    movies = _sort(_filter(store.all_movies(), args), args.sort)
    _print_movies(movies, len(movies), args)


def cmd_search(store: Store, args: argparse.Namespace) -> None:
    q = args.query.lower()
    hits = [
        m for m in _filter(store.all_movies(), args)
        if q in (m.get("title") or "").lower() or q in (m.get("originalTitle") or "").lower()
    ]
    # Exact and prefix matches first, then alphabetical.
    def rank(m: dict[str, Any]) -> tuple[int, str]:
        title = (m.get("title") or "").lower()
        return (0 if title == q else 1 if title.startswith(q) else 2, title)

    hits.sort(key=rank)
    _print_movies(hits, len(hits), args)


def cmd_show(store: Store, args: argparse.Namespace) -> None:
    movies = store.all_movies()
    key = args.movie
    matches = [m for m in movies if key in (m.get("id"), m.get("imdbId"), m.get("tmdbId"))]
    if not matches:
        matches = [m for m in movies if (m.get("title") or "").lower() == key.lower()]
    if not matches:
        matches = [m for m in movies if key.lower() in (m.get("title") or "").lower()]
    if not matches:
        raise SystemExit(f"No movie matches {key!r}.")
    if len(matches) > 1:
        print(f"{len(matches)} movies match {key!r}; use an id:")
        print(_header())
        for m in matches[:20]:
            print(_line(m))
        return

    m = matches[0]
    if args.json:
        print(json.dumps(m, indent=2))
        return
    feedback = [f for f in store.list_feedback() if f["movieId"] == m["id"]]
    recommended = [r for r in store.list_runs() for rec in r.get("recommendations", []) if rec["movieId"] == m["id"]]
    fields = [
        ("Title", m.get("title")),
        ("Original title", m.get("originalTitle") if m.get("originalTitle") != m.get("title") else None),
        ("Year", m.get("releaseYear")),
        ("Rating", f"{m['rating']}/100" if m.get("rating") is not None else None),
        ("Runtime", f"{m['runtime']} min" if m.get("runtime") else None),
        ("Genres", ", ".join(_genres(m))),
        ("Directors", ", ".join(m.get("directors", []))),
        ("Cast", ", ".join(m.get("cast", [])[:8])),
        ("Ids", f"auteur {m['id']} · IMDb {m.get('imdbId')} · TMDB {m.get('tmdbId')}"),
        ("Last synced", _date(m.get("_syncedAt"))),
        ("Recommended", ", ".join(f"run {r['runId']} ({_date(r['createdAt'])})" for r in recommended) or "no"),
    ]
    for label, value in fields:
        if value:
            print(f"{label + ':':<16}{value}")
    if m.get("overview"):
        print(f"\n{m['overview']}")
    options = _options(m)
    if options:
        print("\nWhere to watch:")
        for o in options:
            extra = []
            if o.get("price"):
                extra.append(o["price"].get("formatted", ""))
            if o.get("expiresOn"):
                extra.append(f"leaves {_date(o['expiresOn'])[:10]}")
            if o.get("availableSince"):
                extra.append(f"since {_date(o['availableSince'])[:10]}")
            service = o.get("service", {}).get("name") or o.get("service", {}).get("id")
            print(f"  {service} ({o.get('type')}) {' · '.join(e for e in extra if e)}")
            if o.get("link"):
                print(f"    {o['link']}")
    for f in feedback:
        note = f" - {f['note']}" if f.get("note") else ""
        print(f"\nYour feedback ({_date(f['createdAt'])}): {VERDICTS[f['verdict']]}{note}")


def cmd_stats(store: Store, args: argparse.Namespace) -> None:
    movies = store.all_movies()
    runs = store.list_runs()
    feedback = store.list_feedback()
    prefs = store.get_preferences()
    size_kb = store.path.stat().st_size / 1024

    print(f"Database:      {store.path} ({size_kb:,.0f} KB)")
    print(f"Movies:        {len(movies)}")
    if movies:
        ratings = [m["rating"] for m in movies if m.get("rating") is not None]
        years = [m["releaseYear"] for m in movies if m.get("releaseYear")]
        if ratings:
            print(f"  rating:      avg {sum(ratings) / len(ratings):.0f}, range {min(ratings)}-{max(ratings)}")
        if years:
            print(f"  years:       {min(years)}-{max(years)}")
        services = Counter(s for m in movies for s in _services(m))
        print(f"  services:    {', '.join(f'{s} {n}' for s, n in services.most_common())}")
        genres = Counter(g for m in movies for g in _genres(m))
        print(f"  top genres:  {', '.join(f'{g} {n}' for g, n in genres.most_common(6))}")
        unavailable = sum(1 for m in movies if not _options(m))
        if unavailable:
            print(f"  no longer streaming on your catalogs: {unavailable}")
    states = store.sync_states()
    for state in states:
        if state["key"].startswith("backfill:"):
            status = (f"complete {_date(state['completedAt'])}" if state.get("completedAt")
                      else "in progress (run `auteur backfill` to continue)")
            print(f"Backfill:      {status}, {state.get('pages', 0)} page(s)  (scope {state['key'][9:]})")
        elif state.get("syncedTo"):
            print(f"Synced to:     {_date(state['syncedTo'])}  (scope {state['key']})")
    if not any(s.get("syncedTo") for s in states):
        print("Synced to:     never")
    statuses = Counter(r["status"] for r in runs)
    print(f"Runs:          {len(runs)}" + (f" ({', '.join(f'{s} {n}' for s, n in statuses.items())})" if runs else ""))
    if runs:
        print(f"  last run:    {_date(runs[-1]['createdAt'])}")
    verdicts = Counter(f["verdict"] for f in feedback)
    print(f"Feedback:      {len(feedback)}" + (f" ({', '.join(f'{v} {n}' for v, n in verdicts.items())})" if feedback else ""))
    print(f"Taste profile: {'updated ' + _date(prefs['updatedAt']) if prefs.get('updatedAt') else 'not written yet'}")


def cmd_runs(store: Store, args: argparse.Namespace) -> None:
    runs = store.list_runs()[::-1]
    if args.n:
        runs = runs[: args.n]
    if not runs:
        print("No runs yet.")
        return
    titles = {m["id"]: m.get("title", "?") for m in store.all_movies()}
    for r in runs:
        print(f"Run {r['runId']}  {_date(r['createdAt'])}  {r['status']}  ({len(r['candidateIds'])} candidates)")
        for i, rec in enumerate(r.get("recommendations", []), 1):
            print(f"  {i}. {titles.get(rec['movieId'], rec['movieId'])} - {rec['reason']}")


def cmd_feedback(store: Store, args: argparse.Namespace) -> None:
    feedback = store.list_feedback()[::-1]
    if args.n:
        feedback = feedback[: args.n]
    if not feedback:
        print("No feedback yet.")
        return
    titles = {m["id"]: m.get("title", "?") for m in store.all_movies()}
    for f in feedback:
        note = f" - {f['note']}" if f.get("note") else ""
        print(f"{_date(f['createdAt'])}  {titles.get(f['movieId'], f['movieId'])}: {VERDICTS[f['verdict']]}{note}")


def cmd_prefs(store: Store, args: argparse.Namespace) -> None:
    prefs = store.get_preferences()
    if not prefs.get("profile"):
        print("The agent hasn't written a taste profile yet.")
        return
    print(f"(updated {_date(prefs['updatedAt'])})\n")
    print(prefs["profile"])


# CLI


def build_parser() -> argparse.ArgumentParser:
    db_help = "database file (default: AUTEUR_DB_PATH or data/auteur.json)"
    # --db works before or after the command. SUPPRESS stops the subcommand's
    # copy from overwriting a value given before the command with its default.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=argparse.SUPPRESS, help=db_help)

    filters = argparse.ArgumentParser(add_help=False)
    filters.add_argument("--genre", help="only movies with this genre, e.g. comedy")
    filters.add_argument("--service", help="only movies on this service id, e.g. netflix")
    filters.add_argument("--min-rating", type=int, metavar="N", help="only movies rated N or higher (0-100)")
    filters.add_argument("--year", type=int, help="only movies released this year")

    listing = argparse.ArgumentParser(add_help=False)
    listing.add_argument("-n", type=int, default=20, help="how many to print (0 = all, default 20)")
    listing.add_argument("--json", action="store_true", help="print raw JSON")

    parser = argparse.ArgumentParser(prog="auteur db", description="Read-only viewer for the auteur database.")
    parser.add_argument("--db", default=None, help=db_help)
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    p = sub.add_parser("count", parents=[common, filters], help="count movies")
    p.add_argument("--by", choices=GROUPS, help="break the count down")
    p.set_defaults(fn=cmd_count)

    p = sub.add_parser("list", parents=[common, filters, listing], help="print N movies")
    p.add_argument("--sort", choices=SORTS, default="title", help="default: title")
    p.set_defaults(fn=cmd_list)

    p = sub.add_parser("search", parents=[common, filters, listing], help="search titles")
    p.add_argument("query")
    p.set_defaults(fn=cmd_search)

    p = sub.add_parser("show", parents=[common], help="details for one movie (id, IMDb id or title)")
    p.add_argument("movie")
    p.add_argument("--json", action="store_true", help="print the raw stored record")
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("stats", parents=[common], help="overview of the database")
    p.set_defaults(fn=cmd_stats)

    for name, fn, what in (("runs", cmd_runs, "runs"), ("feedback", cmd_feedback, "feedback entries")):
        p = sub.add_parser(name, parents=[common], help=f"recent {what}, newest first")
        p.add_argument("-n", type=int, default=10, help=f"how many {what} (0 = all, default 10)")
        p.set_defaults(fn=fn)

    p = sub.add_parser("prefs", parents=[common], help="the agent's learned taste profile")
    p.set_defaults(fn=cmd_prefs)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_env_file(only=SHARED_ENV_VARS)  # for AUTEUR_DB_PATH; the viewer needs no secrets
    try:
        db_path = args.db or Config.from_env().db_path
        store = Store(db_path, read_only=True)
    except (ConfigError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 2
    try:
        args.fn(store, args)
    except BrokenPipeError:  # e.g. piped into `head`
        sys.stderr.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
