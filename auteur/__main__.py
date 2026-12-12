"""Command line entry point: ``python -m auteur <command>``.

Commands:
  run    Run the full workflow: sync, select, recommend, email (default).
  sync   Only load the latest catalog changes.
  backfill  Load every movie currently on your catalogs (run once, resumable).
  recommend Run the agent and print its picks instead of emailing them.
  feedback  Record feedback on a movie, e.g. `feedback "Exhuma" loved`.
  rate      Rate movies you've seen, one at a time, to seed your taste profile.
  page      Preview a movie's web page as an HTML file, e.g. `page "Room"`.
  serve  Run the feedback web app.
  mcp    Run the MCP server on stdio (the workflow starts this itself).
  db     Read-only database viewer (`python -m auteur db --help`).
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from auteur.config import SHARED_ENV_VARS, Config, ConfigError, load_env_file
from auteur.emailer import MailerError
from auteur.motn import MotnError


def _fmt(ts: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts))


def _quota(remaining: int | None) -> str:
    return f" {remaining} API request(s) left this month." if remaining is not None else ""


def _cmd_sync(config: Config, max_pages: int | None) -> int:
    from auteur.motn import MotnClient
    from auteur.store import Store
    from auteur.sync import sync_changes

    store = Store(config.db_path)
    result = sync_changes(MotnClient(config), store, config, max_pages=max_pages)
    print(
        f"Synced changes {_fmt(result.from_ts)} -> {_fmt(result.to_ts)}: "
        f"{result.changes} change(s) across {result.pages} page(s), "
        f"{result.movies_upserted} movie(s) updated. {store.count_movies()} movie(s) stored."
        + _quota(result.quota_remaining)
    )
    if result.stopped:
        print(f"Stopped early: {result.stopped}. Progress is saved; the next sync continues from there.")
    if len(result.movie_ids) <= 50:
        movies = store.get_movies(result.movie_ids)
        for movie_id in result.movie_ids:
            m = movies[movie_id]
            print(f"  {movie_id:>10}  {m.get('title')} ({m.get('releaseYear')})")
    return 0


def _cmd_backfill(config: Config, max_pages: int | None, restart: bool) -> int:
    from auteur.motn import MotnClient
    from auteur.store import Store
    from auteur.sync import backfill

    store = Store(config.db_path)
    result = backfill(MotnClient(config), store, config, max_pages=max_pages, restart=restart)
    if result.already_complete:
        print(f"Backfill already complete ({result.total_pages} pages). Use --restart to run it again.")
        return 0
    print(
        f"Backfill: {result.pages} page(s) this run ({result.total_pages} in total), "
        f"{result.movies_upserted} movie(s) loaded. {store.count_movies()} movie(s) stored."
        + _quota(result.quota_remaining)
    )
    if result.done:
        print("Backfill complete. From now on `auteur sync` only loads changes since it started.")
    else:
        print(
            f"Stopped early: {result.stopped}. Last title loaded: {result.last_title!r}. "
            "Run `auteur backfill` again to continue."
        )
    return 0


def _cmd_run(config: Config, sync: bool, outbox: bool) -> int:
    from auteur.emailer import OutboxMailer
    from auteur.workflow import run_workflow

    mailer = OutboxMailer(config.outbox_dir) if outbox else None
    result = run_workflow(config, sync=sync, mailer=mailer)
    synced = f"Synced {result.sync.movies_upserted} movie(s); " if result.sync else ""
    print(f"{synced}{result.num_candidates} candidate(s).")
    if result.run_id:
        print(f"Run {result.run_id}: recommendations delivered to {result.delivered_to}")
    else:
        print("No candidates to recommend from this run.")
    return 0


def _cmd_serve(config: Config, host: str, port: int) -> int:
    import uvicorn

    from auteur.store import Store
    from auteur.web import create_app

    uvicorn.run(create_app(Store(config.db_path), config), host=host, port=port)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # Settings come from the environment, falling back to ./.env. The MCP
    # server only gets auteur's own settings: it has no use for API keys.
    load_env_file(only=SHARED_ENV_VARS if argv[:1] == ["mcp"] else None)
    if argv[:1] == ["db"]:
        from auteur.dbview import main as db_main

        return db_main(argv[1:])

    parser = argparse.ArgumentParser(prog="auteur", description="Movie recommendation workflow.")
    sub = parser.add_subparsers(dest="command")
    run = sub.add_parser("run", help="run the full workflow (default)")
    run.add_argument("--no-sync", action="store_true", help="skip the catalog sync (no API requests)")
    run.add_argument("--outbox", action="store_true", help="write the email to the outbox instead of sending it")
    sync = sub.add_parser("sync", help="only load the latest catalog changes")
    sync.add_argument("--max-pages", type=int, help="stop after N pages (25 changes each); resumable")
    bf = sub.add_parser("backfill", help="load every movie currently on your catalogs (run once)")
    bf.add_argument("--max-pages", type=int, help="stop after N pages (20 movies each); resumable")
    bf.add_argument("--restart", action="store_true", help="start over instead of resuming")
    serve = sub.add_parser("serve", help="run the feedback web app")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    sub.add_parser("mcp", help="run the MCP server on stdio")

    from auteur.commands import FEEDBACK_WORDS

    rec = sub.add_parser("recommend", help="run the agent and print its picks (no email)")
    rec.add_argument("--no-sync", action="store_true", help="skip the catalog sync (no API requests)")
    fb = sub.add_parser("feedback", help="record feedback on a movie")
    fb.add_argument("movie", help="id, IMDb id (tt...) or title")
    fb.add_argument("verdict", choices=FEEDBACK_WORDS,
                    help="loved/liked/disliked if you've seen it; otherwise interested, not-interested, ...")
    fb.add_argument("--note", default="", help="anything else, e.g. what you liked")
    fb.add_argument("--before", action="store_true",
                    help="you'd seen it before otteur recommended it (default: assume you watched it after)")
    rate = sub.add_parser("rate", help="rate movies you've seen, one at a time")
    rate.add_argument("-n", type=int, default=20, help="stop after this many ratings (default 20)")
    from auteur.store import FOLLOW_UP_VERDICTS, PICK_VERDICTS

    pg = sub.add_parser("page", help="preview a movie's web page as an HTML file (no server needed)")
    pg.add_argument("movie", help="id, IMDb id (tt...) or title")
    pg.add_argument("--follow-up", action="store_true", help='show it as a "Did you watch it?" follow-up')
    pg.add_argument("--confirm", metavar="VERDICT", choices=(*PICK_VERDICTS, *FOLLOW_UP_VERDICTS),
                    help="show the confirm box an email tap opens, e.g. --confirm interested")
    pg.add_argument("--saved", metavar="VERDICT", choices=(*PICK_VERDICTS, *FOLLOW_UP_VERDICTS),
                    help="show the page just after saving, e.g. --saved seen_loved")
    pg.add_argument("--out", help="where to write the file (default: data/previews/movie-<id>.html)")
    pg.add_argument("--no-open", action="store_true", help="don't open it in the browser")
    sub.add_parser("db", help="read-only database viewer (see `auteur db --help`)")
    args = parser.parse_args(argv)

    if args.command == "mcp":
        # stdout carries the MCP protocol, so nothing else may print to it.
        from auteur.mcp_server import main as mcp_main

        mcp_main()
        return 0

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        config = Config.from_env()
        if args.command == "sync":
            return _cmd_sync(config, args.max_pages)
        if args.command in ("recommend", "feedback", "rate", "page"):
            from auteur import commands

            if args.command == "page":
                return commands.cmd_page(config, args.movie, follow_up=args.follow_up, confirm=args.confirm,
                                         saved=args.saved, out_path=args.out, open_browser=not args.no_open)
            if args.command == "recommend":
                return commands.cmd_recommend(config, sync=not args.no_sync)
            if args.command == "feedback":
                return commands.cmd_feedback(config, args.movie, args.verdict, args.note, args.before)
            return commands.cmd_rate(config, args.n)
        if args.command == "backfill":
            return _cmd_backfill(config, args.max_pages, args.restart)
        if args.command == "serve":
            return _cmd_serve(config, args.host, args.port)
        return _cmd_run(config, sync=not getattr(args, "no_sync", False), outbox=getattr(args, "outbox", False))
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    except MotnError as exc:
        print(f"Movie of the Night API error: {exc}", file=sys.stderr)
        return 1
    except MailerError as exc:
        print(f"Email error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
