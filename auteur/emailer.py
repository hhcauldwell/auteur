"""Build and deliver the recommendations email (the "poster cards" design).

Delivery sits behind the ``Mailer`` protocol:

- ``ResendMailer`` sends through Resend's API (used when RESEND_API_KEY is set).
- ``OutboxMailer`` writes the email to the outbox directory as an .eml file
  plus an .html file you can open in a browser.

The HTML follows email-client rules: table layout, inline styles, a 600px
column, and only a small media query for phones. The logo and icon travel
inside the email as inline images, so they need no web server; posters come
from Movie of the Night's CDN.
"""

from __future__ import annotations

import base64
import time
from email.message import EmailMessage
from html import escape
from pathlib import Path
from typing import Any, Protocol

import requests

from auteur.candidates import available_options
from auteur.config import Config
from auteur.feedback import feedback_url, movie_url

NAVY, GOLD, INK, PAPER, MUTED, LINE, RED = "#1E3548", "#E9B54B", "#2A1B12", "#FFF9EF", "#6B6B6B", "#E8E1D5", "#C0392B"
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
LEAVING_SOON_DAYS = 31
STATIC_DIR = Path(__file__).with_name("static")
# Inline images: content id -> file in auteur/static
INLINE_IMAGES = {"otteur-header": "otteur-header.png", "otteur-icon": "otteur-icon-64.png"}

# Feedback button groups under each new pick and each "Did you watch these?"
# entry: (caption, [(verdict, button text), ...], is the first button the main answer?)
PICK_ROWS = [
    ("Haven't seen it", [("interested", "👍 Sounds good"), ("not_interested", "👎 Not for me")], True),
    ("Already seen it", [("seen_loved", "😍 Loved"), ("seen_liked", "😀 Liked"),
                         ("seen_disliked", "😕 Didn't like")], False),
]
FOLLOW_UP_ROWS = [
    ("Watched it", [("watched_loved", "😍 Loved"), ("watched_liked", "😀 Liked"),
                    ("watched_disliked", "😕 Didn't like")], True),
    ("Not watched yet", [("not_yet", "⏳ Not yet"), ("no_longer_interested", "✋ Lost interest")], False),
]
NO_FOLLOW_UPS = "Nothing to follow up on yet. Mark a pick 👍 and I'll check back next time."
FOOTER = "Every tap teaches otteur a little more about your taste."


class MailerError(RuntimeError):
    """Raised when an email could not be delivered."""


class Mailer(Protocol):
    def send(self, message: EmailMessage) -> str:
        """Deliver the message and return a short description of where it went."""


def _inline_images(message: EmailMessage) -> list[tuple[str, str, bytes]]:
    """(content id, filename, bytes) for each inline image in the message."""
    return [
        (part["Content-ID"].strip("<>"), part.get_filename() or "image.png", part.get_content())
        for part in message.walk()
        if part["Content-ID"]
    ]


class OutboxMailer:
    def __init__(self, outbox_dir: Path):
        self.outbox_dir = Path(outbox_dir)

    def send(self, message: EmailMessage) -> str:
        self.outbox_dir.mkdir(parents=True, exist_ok=True)
        stem = self.outbox_dir / message["X-Auteur-Run"]
        stem.with_suffix(".eml").write_bytes(bytes(message))
        html = message.get_body(("html",))
        if html is not None:
            # For browser previews, point inline images at copies next to the .html file.
            content = html.get_content()
            for cid, filename, data in _inline_images(message):
                (self.outbox_dir / filename).write_bytes(data)
                content = content.replace(f"cid:{cid}", filename)
            stem.with_suffix(".html").write_text(content, encoding="utf-8")
        return str(stem.with_suffix(".html"))


class ResendMailer:
    """Send through https://resend.com. Also keeps a copy in the outbox."""

    API_URL = "https://api.resend.com/emails"

    def __init__(self, api_key: str, outbox_dir: Path | None = None, session: Any = None):
        self.api_key = api_key
        self.outbox = OutboxMailer(outbox_dir) if outbox_dir else None
        self.session = session or requests.Session()

    def send(self, message: EmailMessage) -> str:
        if self.outbox:
            self.outbox.send(message)
        payload = {
            "from": message["From"],
            "to": [a.strip() for a in message["To"].split(",")],
            "subject": message["Subject"],
            "text": message.get_body(("plain",)).get_content(),
            "html": message.get_body(("html",)).get_content(),
            "headers": {"X-Auteur-Run": message["X-Auteur-Run"]},
            "attachments": [
                {"filename": name, "content": base64.b64encode(data).decode(), "content_id": cid}
                for cid, name, data in _inline_images(message)
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            # A retried send for the same run is not delivered twice.
            "Idempotency-Key": f"auteur-{message['X-Auteur-Run']}",
        }
        try:
            resp = self.session.post(self.API_URL, json=payload, headers=headers, timeout=30)
        except requests.RequestException as exc:
            raise MailerError(f"Could not reach Resend: {exc}") from exc
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("message") or resp.text
            except ValueError:
                detail = resp.text
            raise MailerError(f"Resend rejected the email ({resp.status_code}): {detail}")
        return f"{', '.join(payload['to'])} via Resend (id {resp.json().get('id', '?')})"


def default_mailer(config: Config) -> Mailer:
    """Resend when RESEND_API_KEY is set, otherwise the local outbox."""
    if config.resend_api_key:
        config.require("email_from", "email_to")
        return ResendMailer(config.resend_api_key, config.outbox_dir)
    return OutboxMailer(config.outbox_dir)


# Movie details


def _details(movie: dict[str, Any], config: Config, now: int) -> dict[str, Any]:
    options = available_options(movie, config)
    option = options[0] if options else {}
    service = option.get("service") or {}
    service_name = service.get("name") or service.get("id") or ""
    meta = [g.get("name", "") for g in movie.get("genres", [])[:2]]
    runtime = movie.get("runtime")
    if runtime:
        hours, mins = divmod(runtime, 60)
        meta.append(f"{hours}h {mins:02d}m" if hours else f"{mins}m")
    if movie.get("rating"):
        meta.append(f"Rated {movie['rating']}")
    # "Leaving" only when every way to watch it ends soon.
    ends = [o.get("expiresOn") for o in options]
    leaving = None
    if ends and all(ends):
        last = max(ends)
        if now <= last <= now + LEAVING_SOON_DAYS * 86400:
            t = time.gmtime(last)
            leaving = f"Leaving {service_name} {time.strftime('%b', t)} {t.tm_mday}"
    year = movie.get("releaseYear")
    return {
        "id": movie.get("id", ""),
        "title": movie.get("title", "Unknown movie"),
        "year": f" ({year})" if year else "",
        "meta": " · ".join(m for m in meta if m),
        "service": service_name,
        "link": option.get("link", ""),
        "leaving": leaving,
        "poster": ((movie.get("imageSet") or {}).get("verticalPoster") or {}).get("w240", ""),
    }


# HTML pieces

BUTTON_BORDER = "#D6CFC2"


def _button(text: str, url: str, main: bool) -> str:
    border, bg, color = (NAVY, NAVY, "#ffffff") if main else (BUTTON_BORDER, "#ffffff", NAVY)
    return (f'<a href="{escape(url)}" style="display:block;padding:9px 2px;border:1px solid {border};'
            f'border-radius:8px;background:{bg};color:{color};text-align:center;font-size:13px;'
            f'font-weight:600;line-height:18px;text-decoration:none;white-space:nowrap;">{escape(text)}</a>')


def _rows_html(config: Config, run_id: str, movie_id: str, rows) -> str:
    """Each group: a small caption, then a row of equal-width buttons."""
    out = []
    for caption, links, first_is_main in rows:
        width = 100 // len(links)
        cells = "".join(
            f'<td width="{width}%" valign="top" style="padding-left:{0 if i == 0 else 6}px;">'
            f'{_button(text, feedback_url(config, run_id, movie_id, v), first_is_main and i == 0)}</td>'
            for i, (v, text) in enumerate(links)
        )
        out.append(
            f'<div style="margin:12px 0 6px;font-size:11px;font-weight:700;letter-spacing:0.06em;'
            f'text-transform:uppercase;color:{MUTED};">{escape(caption)}</div>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>{cells}</tr></table>'
        )
    return "".join(out)


def _rows_text(config: Config, run_id: str, movie_id: str, rows) -> list[str]:
    lines = []
    for row_label, links, _ in rows:
        if row_label:
            lines.append(f"   {row_label}")
        lines.extend(f"   {text}: {feedback_url(config, run_id, movie_id, v)}" for v, text in links)
    return lines


def _img(src: str, width: int, height: int, radius: int = 0, alt: str = "") -> str:
    return (f'<img src="{escape(src)}" width="{width}" height="{height}" alt="{escape(alt)}" '
            f'style="display:block;border:0;border-radius:{radius}px;">')


def _pick_card(config: Config, run_id: str, d: dict[str, Any], reason: str, first: bool) -> str:
    page = escape(movie_url(config, run_id, d["id"]))
    poster = (f'<td class="poster" width="100" valign="top" style="padding-right:14px;"><a href="{page}">'
              f'{_img(d["poster"], 100, 150, 6, d["title"])}</a></td>') if d["poster"] else ""
    leaving = (f'<div style="display:inline-block;margin:6px 0 2px;padding:2px 8px;border-radius:10px;'
               f'background:#FDECEA;color:{RED};font-size:12px;font-weight:700;">⏰ {escape(d["leaving"])}</div>'
               if d["leaving"] else "")
    watch = (f'<a href="{escape(d["link"])}" style="display:inline-block;background:{GOLD};color:{NAVY};'
             f'font-size:14px;font-weight:700;text-decoration:none;padding:8px 14px;border-radius:6px;'
             f'white-space:nowrap;">▶ Watch on {escape(d["service"])}</a>' if d["link"] else "")
    border = "0" if first else f"1px solid {LINE}"
    return (
        f'<tr><td class="pad" style="padding:20px 28px;border-top:{border};">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
        f'{poster}<td valign="top">'
        f'<div style="font-size:18px;font-weight:700;line-height:23px;">'
        f'<a href="{page}" style="color:{INK};text-decoration:none;">{escape(d["title"])}'
        f'<span style="font-weight:400;color:{MUTED};">{escape(d["year"])}</span></a></div>'
        f'<div style="font-size:13px;color:{MUTED};margin-top:2px;">{escape(d["meta"])}</div>{leaving}'
        f'<div style="font-size:15px;line-height:22px;margin:8px 0 12px;">{escape(reason)}</div>'
        f'{watch}</td></tr>'
        f'<tr><td colspan="2" style="padding-top:4px;">{_rows_html(config, run_id, d["id"], PICK_ROWS)}</td></tr>'
        "</table></td></tr>"
    )


def _follow_up_section(config: Config, run_id: str, follow_ups: list[dict[str, Any]]) -> str:
    rows = []
    for d in follow_ups:
        page = escape(movie_url(config, run_id, d["id"]))
        thumb = (f'<td width="44" valign="middle" style="padding-right:12px;"><a href="{page}">'
                 f'{_img(d["poster"], 44, 66, 4)}</a></td>' if d["poster"] else "")
        rows.append(
            f'<tr><td style="padding-bottom:18px;">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>{thumb}'
            f'<td valign="middle"><div style="font-size:15px;font-weight:700;">'
            f'<a href="{page}" style="color:{INK};text-decoration:none;">{escape(d["title"])}'
            f'<span style="font-weight:400;color:{MUTED};">{escape(d["year"])}</span></a></div></td></tr></table>'
            f'{_rows_html(config, run_id, d["id"], FOLLOW_UP_ROWS)}</td></tr>'
        )
    if rows:
        subtitle = "You said these sounded good. How did it go?"
        body = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(rows)}</table>'
    else:
        subtitle, body = NO_FOLLOW_UPS, ""
    return (
        f'<tr><td class="pad" style="padding:8px 28px 12px;"><div style="background:{PAPER};border-radius:10px;'
        f'padding:16px 18px {"4px" if rows else "16px"};">'
        '<div style="font-size:17px;font-weight:700;margin-bottom:4px;">Did you watch these?</div>'
        f'<div style="font-size:13px;color:{MUTED};margin-bottom:{"12px" if rows else "0"};">{escape(subtitle)}</div>'
        f"{body}</div></td></tr>"
    )


def _page(intro: str, cards: str, follow_up: str) -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light"><title>Your otteur picks</title>
<style>@media (max-width: 480px) {{ .poster {{ width: 76px !important; }} .poster img {{ width: 76px !important; height: 114px !important; }} .pad {{ padding-left: 18px !important; padding-right: 18px !important; }} }}</style></head>
<body style="margin:0;padding:0;background:#EDEAE4;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#EDEAE4;"><tr><td align="center" style="padding:24px 8px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;background:#ffffff;border-radius:12px;overflow:hidden;font-family:{FONT};color:{INK};">
<tr><td align="center" style="background:{NAVY};padding:20px 24px 12px;">{_img("cid:otteur-header", 260, 104, alt="otteur")}</td></tr>
<tr><td style="background:{NAVY};padding:0 28px 24px;color:#ffffff;text-align:center;">
<div style="font-size:22px;font-weight:700;">Your picks for this week</div>
<div style="font-size:14px;color:#C9D3DC;margin-top:4px;">{escape(intro)}</div></td></tr>
{cards}{follow_up}
<tr><td style="padding:20px 28px 28px;border-top:1px solid {LINE};text-align:center;font-size:12px;line-height:18px;color:{MUTED};">
<div style="margin:0 auto 8px;width:32px;">{_img("cid:otteur-icon", 32, 32)}</div>
{escape(FOOTER)}</td></tr>
</table></td></tr></table></body></html>"""


_COUNTS = ["", "One movie", "Two movies", "Three movies", "Four movies", "Five movies",
           "Six movies", "Seven movies", "Eight movies", "Nine movies", "Ten movies"]


def build_message(
    config: Config, run: dict[str, Any], movies: dict[str, dict[str, Any]], now: int | None = None
) -> EmailMessage:
    """``movies`` must include the run's recommendations and follow-ups."""
    config.require("public_url", "feedback_secret")
    now = int(time.time()) if now is None else now
    run_id = run["runId"]
    picks = [(_details(movies.get(r["movieId"], {"id": r["movieId"]}), config, now), r["reason"])
             for r in run["recommendations"]]
    follow_ups = [_details(movies.get(i, {"id": i}), config, now) for i in run.get("followUps", [])]
    count = _COUNTS[len(picks)] if len(picks) < len(_COUNTS) else f"{len(picks)} movies"
    intro = f"{count} chosen for you, all streaming on your services now."

    cards = "".join(_pick_card(config, run_id, d, reason, i == 0) for i, (d, reason) in enumerate(picks))
    html = _page(intro, cards, _follow_up_section(config, run_id, follow_ups))

    text = ["YOUR OTTEUR PICKS FOR THIS WEEK", intro, ""]
    for i, (d, reason) in enumerate(picks, 1):
        text.append(f"{i}. {d['title']}{d['year']}")
        text += [f"   {line}" for line in (d["meta"], d["leaving"]) if line]
        text.append(f"   {reason}")
        text.append(f"   Details: {movie_url(config, run_id, d['id'])}")
        if d["link"]:
            text.append(f"   Watch on {d['service']}: {d['link']}")
        text += _rows_text(config, run_id, d["id"], PICK_ROWS) + [""]
    text.append("DID YOU WATCH THESE?")
    if not follow_ups:
        text.append(NO_FOLLOW_UPS)
    for d in follow_ups:
        text.append(f"- {d['title']}{d['year']}: {movie_url(config, run_id, d['id'])}")
        text += _rows_text(config, run_id, d["id"], FOLLOW_UP_ROWS)
    text += ["", FOOTER]

    message = EmailMessage()
    message["Subject"] = "Your movie picks from otteur"
    message["From"] = config.email_from or "otteur@localhost"
    message["To"] = config.email_to or "you@localhost"
    message["X-Auteur-Run"] = run_id
    message.set_content("\n".join(text))
    message.add_alternative(html, subtype="html")
    html_part = message.get_body(("html",))
    for cid, filename in INLINE_IMAGES.items():
        html_part.add_related((STATIC_DIR / filename).read_bytes(), "image", "png", cid=f"<{cid}>",
                              filename=filename, disposition="inline")
    return message
