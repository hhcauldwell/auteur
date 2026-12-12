"""otteur web app: movie pages and feedback from the recommendation emails.

Every page for a movie is signed per run and movie, like the email links, so
only links otteur emailed can open one.

- ``GET /movie/<run>/<movie>``: the movie's page, where each answer button
  records with one tap (a POST).
- ``GET /feedback/<run>/<movie>?v=...``: where the email's answer buttons go.
  It shows the movie page with a "Confirm" box and records nothing. This is
  deliberate: email security scanners often fetch every link in a message,
  and recording on GET would log feedback the user never gave.
- ``POST`` to either path records the answer, then redirects to the movie
  page with a "Saved" message.
"""

from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import quote, urlencode

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from auteur import pages
from auteur.config import Config
from auteur.feedback import verify
from auteur.store import FOLLOW_UP_VERDICTS, PICK_VERDICTS, Store

MAX_NOTE_CHARS = pages.MAX_NOTE_CHARS
# Logo, icon and favicon, served at /static/.
STATIC_DIR = Path(__file__).with_name("static")


def _html(body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(body, status_code=status)


def create_app(store: Store, config: Config) -> Starlette:
    config.require("feedback_secret")

    def _load(request: Request, signature: str):
        """(run_id, movie_id, movie, choices, follow_up), or an error response."""
        run_id = request.path_params["run_id"]
        movie_id = request.path_params["movie_id"]
        if not verify(config.feedback_secret, run_id, movie_id, signature):
            return None, _html(pages.message("This link isn't valid."), 403)
        run = store.get_run(run_id)
        if run and movie_id in {r["movieId"] for r in run.get("recommendations", [])}:
            choices, follow_up = PICK_VERDICTS, False
        elif run and movie_id in run.get("followUps", []):
            choices, follow_up = FOLLOW_UP_VERDICTS, True
        else:
            return None, _html(pages.message("We couldn't find that recommendation."), 404)
        return (run_id, movie_id, store.get_movie(movie_id) or {"id": movie_id}, choices, follow_up), None

    def _reason(run_id: str, movie_id: str) -> str | None:
        """Why otteur picked it: from this run, or the run that first recommended it."""
        run = store.get_run(run_id) or {}
        for source in (run, store.last_recommending_run(movie_id) or {}):
            for rec in source.get("recommendations", []):
                if rec["movieId"] == movie_id:
                    return rec.get("reason")
        return None

    def _render(request: Request, *, confirm: str | None = None, saved: str | None = None) -> Response:
        signature = request.query_params.get("sig", "")
        loaded, error = _load(request, signature)
        if error:
            return error
        run_id, movie_id, movie, choices, follow_up = loaded
        return _html(pages.movie_page(
            config=config,
            movie=movie,
            reason=_reason(run_id, movie_id),
            follow_up=follow_up,
            action=f"/movie/{quote(run_id, safe='')}/{quote(movie_id, safe='')}",
            sig=signature,
            now=int(time.time()),
            latest=store.latest_feedback().get(movie_id),
            saved=saved if saved in choices else None,
            confirm=confirm if confirm in choices else None,
        ))

    async def movie_view(request: Request) -> Response:
        return _render(request, saved=request.query_params.get("saved"))

    async def feedback_view(request: Request) -> Response:
        return _render(request, confirm=request.query_params.get("v"))

    async def submit(request: Request) -> Response:
        form = await request.form()
        signature = str(form.get("sig", ""))
        loaded, error = _load(request, signature)
        if error:
            return error
        run_id, movie_id, _, choices, _ = loaded
        verdict = str(form.get("verdict", ""))
        if verdict not in choices:
            return _html(pages.message("Please choose one of the options."), 400)
        note = str(form.get("note", ""))[:MAX_NOTE_CHARS]
        source = "web" if request.url.path.startswith("/movie/") else "email"
        store.record_feedback(movie_id, verdict, note, run_id=run_id, source=source)
        query = urlencode({"sig": signature, "saved": verdict})
        return RedirectResponse(
            f"/movie/{quote(run_id, safe='')}/{quote(movie_id, safe='')}?{query}", status_code=303)

    async def home(_: Request) -> HTMLResponse:
        return _html(pages.layout("otteur", '<div class="message">Movie picks by email, chosen for your taste.</div>'))

    async def health(_: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    return Starlette(routes=[
        Route("/movie/{run_id}/{movie_id}", movie_view, methods=["GET"]),
        Route("/movie/{run_id}/{movie_id}", submit, methods=["POST"]),
        Route("/feedback/{run_id}/{movie_id}", feedback_view, methods=["GET"]),
        Route("/feedback/{run_id}/{movie_id}", submit, methods=["POST"]),
        Route("/", home),
        Route("/health", health),
        Mount("/static", StaticFiles(directory=STATIC_DIR), name="static"),
    ])
