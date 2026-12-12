"""Feedback web app: receives clicks on the links in recommendation emails.

Clicking a link opens a confirmation page and nothing is recorded until the
form is submitted. This is deliberate: email security scanners often fetch
every link in a message, and recording on GET would log feedback the user
never gave.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from auteur.config import Config
from auteur.feedback import verify
from auteur.store import FOLLOW_UP_VERDICTS, PICK_VERDICTS, VERDICTS, Store

MAX_NOTE_CHARS = 1000
# Images the emails load from AUTEUR_PUBLIC_URL/static/ (logo header, icon, favicon).
STATIC_DIR = Path(__file__).with_name("static")

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>otteur</title>
<link rel="icon" href="/static/favicon.ico"></head>
<body style="font-family: system-ui, sans-serif; max-width: 480px; margin: 40px auto; padding: 0 16px;">
{body}
</body></html>"""


def _page(body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(PAGE.format(body=body), status_code=status)


def create_app(store: Store, config: Config) -> Starlette:
    config.require("feedback_secret")

    def _load(request: Request, signature: str):
        run_id = request.path_params["run_id"]
        movie_id = request.path_params["movie_id"]
        if not verify(config.feedback_secret, run_id, movie_id, signature):
            return None, _page("<p>This feedback link isn't valid.</p>", 403)
        run = store.get_run(run_id)
        if run and movie_id in {r["movieId"] for r in run.get("recommendations", [])}:
            choices = PICK_VERDICTS
        elif run and movie_id in run.get("followUps", []):
            choices = FOLLOW_UP_VERDICTS
        else:
            return None, _page("<p>We couldn't find that recommendation.</p>", 404)
        return (run_id, movie_id, store.get_movie(movie_id) or {}, choices), None

    async def feedback_form(request: Request) -> HTMLResponse:
        signature = request.query_params.get("sig", "")
        loaded, error = _load(request, signature)
        if error:
            return error
        _, _, movie, choices = loaded
        chosen = request.query_params.get("v", "")
        options = "".join(
            f'<label style="display:block; margin: 8px 0;"><input type="radio" name="verdict" value="{v}"'
            f'{" checked" if v == chosen else ""} required> {escape(VERDICTS[v])}</label>'
            for v in choices
        )
        title = escape(movie.get("title", "this movie"))
        return _page(
            f"<h1 style=\"font-size: 1.3em;\">{title}</h1>"
            f'<form method="post"><input type="hidden" name="sig" value="{escape(signature)}">'
            f"{options}"
            f'<p><label>Anything else? (optional)<br><textarea name="note" rows="4" maxlength="{MAX_NOTE_CHARS}"'
            ' style="width: 100%;"></textarea></label></p>'
            '<button type="submit">Send feedback</button></form>'
        )

    async def feedback_submit(request: Request) -> HTMLResponse:
        form = await request.form()
        loaded, error = _load(request, str(form.get("sig", "")))
        if error:
            return error
        run_id, movie_id, movie, choices = loaded
        verdict = str(form.get("verdict", ""))
        if verdict not in choices:
            return _page("<p>Please choose one of the options.</p>", 400)
        note = str(form.get("note", ""))[:MAX_NOTE_CHARS]
        store.record_feedback(movie_id, verdict, note, run_id=run_id, source="email")
        return _page(
            f"<p>Thanks! Noted <strong>{escape(VERDICTS[verdict])}</strong> for "
            f"{escape(movie.get('title', 'this movie'))}.</p>"
        )

    async def home(_: Request) -> HTMLResponse:
        return _page(
            '<p style="text-align: center;"><img src="/static/otteur-header.png" width="300" height="120" '
            'alt="otteur" style="background: #1E3548; border-radius: 12px; padding: 16px;"></p>'
            '<p style="text-align: center;">Movie picks by email, chosen for your taste.</p>'
        )

    async def health(_: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    return Starlette(routes=[
        Route("/feedback/{run_id}/{movie_id}", feedback_form, methods=["GET"]),
        Route("/feedback/{run_id}/{movie_id}", feedback_submit, methods=["POST"]),
        Route("/", home),
        Route("/health", health),
        Mount("/static", StaticFiles(directory=STATIC_DIR), name="static"),
    ])
