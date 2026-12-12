"""HTML for the otteur web app: a shared branded layout and the movie page.

Everything dynamic is HTML-escaped. Image URLs that end up inside CSS (the
blurred banner) must also pass ``_SAFE_URL``, which rules out quotes,
parentheses, backslashes and whitespace.
"""

from __future__ import annotations

import re
import time
from html import escape
from typing import Any

from auteur.candidates import available_options
from auteur.config import Config
from auteur.emailer import FOLLOW_UP_ROWS, GOLD, INK, LINE, MUTED, NAVY, PAPER, PICK_ROWS, RED
from auteur.store import VERDICTS

LEAVING_SOON_DAYS = 31
MAX_NOTE_CHARS = 1000
OPTION_TYPES = {"subscription": "Included with subscription", "addon": "Add-on", "free": "Free",
                "rent": "Rent", "buy": "Buy"}
_SAFE_URL = re.compile(r"^https://[A-Za-z0-9._~:/?#\[\]@!$&*+,;=%-]+$")
_IMDB_ID = re.compile(r"^tt\d+$")
_TMDB_ID = re.compile(r"^(movie|tv)/(\d+)$")
# Button text for each verdict, as in the email ("😍 Loved", "⏳ Not yet", ...).
BUTTON_TEXT = {v: text for rows in (PICK_ROWS, FOLLOW_UP_ROWS) for _, links, _ in rows for v, text in links}

CSS = f"""
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: #EDEAE4; color: {INK};
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; }}
.wrap {{ max-width: 680px; margin: 0 auto; background: #fff; min-height: 100vh; }}
.top {{ background: {NAVY}; padding: 10px 16px; }}
.top img {{ height: 40px; width: 100px; display: block; }}
.hero {{ display: flex; gap: 18px; padding: 22px 20px 16px; }}
.hero .poster {{ width: 140px; height: 210px; border-radius: 8px; flex: none; box-shadow: 0 4px 14px rgba(0,0,0,.18); }}
.banner {{ position: relative; overflow: hidden; background: #1a1a1a; }}
.banner .blur {{ position: absolute; inset: -30px; background-position: center; background-size: cover;
  filter: blur(22px) brightness(.45) saturate(1.2); }}
.banner .hero {{ position: relative; color: #fff; padding-bottom: 22px; }}
.banner .year, .banner .muted {{ color: #D5DCE3; }}
h1 {{ font-size: 24px; line-height: 1.2; margin: 0 0 4px; }}
.year {{ font-weight: 400; color: {MUTED}; }}
.muted {{ color: {MUTED}; }} .small {{ font-size: 13px; }}
.badge {{ display: inline-block; padding: 2px 8px; border-radius: 10px; background: #FDECEA; color: {RED};
  font-size: 12px; font-weight: 700; vertical-align: middle; }}
.cta {{ display: inline-block; margin-top: 14px; background: {GOLD}; color: {NAVY}; font-weight: 700;
  padding: 9px 16px; border-radius: 6px; text-decoration: none; font-size: 15px; }}
section {{ padding: 16px 20px; border-top: 1px solid {LINE}; }}
h2 {{ font-size: 12px; letter-spacing: .07em; text-transform: uppercase; color: {MUTED}; margin: 0 0 8px; }}
p {{ font-size: 15px; line-height: 1.55; margin: 0; }}
.box {{ border-radius: 8px; padding: 14px 16px; margin: 14px 20px 6px; }}
.why {{ background: {PAPER}; border-left: 4px solid {GOLD}; }}
.why h2 {{ color: #9A7420; }}
.saved {{ background: #E9F6EC; border-left: 4px solid #2E8B57; font-size: 15px; }}
.confirm {{ background: #EEF2F6; border-left: 4px solid {NAVY}; }}
.credits div {{ font-size: 15px; margin: 3px 0; }}
.credits b {{ font-weight: 600; }}
.where {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 0; }}
.where + .where {{ border-top: 1px dashed {LINE}; }}
.svc {{ font-weight: 700; font-size: 15px; }}
.watch {{ flex: none; border: 1px solid {NAVY}; color: {NAVY}; border-radius: 6px; padding: 6px 12px;
  font-weight: 700; font-size: 14px; text-decoration: none; }}
.caption {{ font-size: 11px; font-weight: 700; letter-spacing: .06em; text-transform: uppercase; color: {MUTED}; margin: 12px 0 6px; }}
.grid {{ display: grid; gap: 6px; }} .g2 {{ grid-template-columns: 1fr 1fr; }} .g3 {{ grid-template-columns: 1fr 1fr 1fr; }}
.fb {{ font: inherit; font-size: 14px; font-weight: 600; padding: 10px 4px; border-radius: 8px; border: 1px solid #D6CFC2;
  background: #fff; color: {NAVY}; cursor: pointer; }}
.fb.main {{ background: {NAVY}; border-color: {NAVY}; color: #fff; }}
.fb.current {{ box-shadow: 0 0 0 3px {GOLD}; }}
.go {{ font: inherit; font-weight: 700; background: {NAVY}; color: #fff; border: 0; border-radius: 8px;
  padding: 10px 18px; margin-top: 10px; cursor: pointer; }}
textarea {{ width: 100%; margin-top: 12px; border: 1px solid #D6CFC2; border-radius: 8px; padding: 10px; font: inherit; font-size: 14px; }}
.history {{ font-size: 13px; color: {MUTED}; margin-top: 10px; }}
.links a {{ color: {NAVY}; font-weight: 600; text-decoration: none; margin-right: 16px; font-size: 14px; }}
.notice {{ background: #FFF4CC; color: #6B5200; font-size: 13px; text-align: center; padding: 8px 12px; }}
.message {{ padding: 40px 20px; text-align: center; font-size: 16px; }}
footer {{ text-align: center; padding: 22px; font-size: 12px; color: {MUTED}; border-top: 1px solid {LINE}; }}
@media (max-width: 480px) {{ .hero .poster {{ width: 108px; height: 162px; }} h1 {{ font-size: 21px; }} }}
"""


def layout(title: str, body: str, static: str = "/static", notice: str = "") -> str:
    """``static``: where the logo and icon live (a file:// URL for previews).
    ``notice``: an optional strip above the page, e.g. for previews."""
    static = escape(static)
    bar = f'<div class="notice">{escape(notice)}</div>' if notice else ""
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>{escape(title)}</title><link rel="icon" href="{static}/favicon.ico"><style>{CSS}</style></head>
<body><div class="wrap">{bar}<div class="top"><img src="{static}/otteur-header.png" alt="otteur"></div>
{body}
<footer><img src="{static}/otteur-icon-64.png" width="32" height="32" alt=""><br>
Every tap teaches otteur a little more about your taste.</footer></div></body></html>"""


def message(text: str) -> str:
    return layout("otteur", f'<div class="message">{escape(text)}</div>')


def fmt_date(ts: int) -> str:
    t = time.gmtime(ts)
    return f"{time.strftime('%b', t)} {t.tm_mday}, {t.tm_year}"


def _short_date(ts: int) -> str:
    t = time.gmtime(ts)
    return f"{time.strftime('%b', t)} {t.tm_mday}"


def meta_line(movie: dict[str, Any]) -> str:
    parts = [g.get("name", "") for g in movie.get("genres", [])]
    runtime = movie.get("runtime")
    if runtime:
        hours, mins = divmod(runtime, 60)
        parts.append(f"{hours}h {mins:02d}m" if hours else f"{mins}m")
    if movie.get("rating"):
        parts.append(f"Rated {movie['rating']}")
    return " · ".join(p for p in parts if p)


def where_to_watch(movie: dict[str, Any], config: Config, now: int) -> list[dict[str, Any]]:
    """One entry per service, merging versions (e.g. theatrical and extended)."""
    by_service: dict[str, list[dict[str, Any]]] = {}
    for option in available_options(movie, config):
        service = option.get("service") or {}
        by_service.setdefault(service.get("name") or service.get("id") or "Unknown", []).append(option)
    entries = []
    for name, options in by_service.items():
        first = options[0]
        ends = [o.get("expiresOn") for o in options]
        last = max(ends) if all(ends) else None
        since = min((o["availableSince"] for o in options if o.get("availableSince")), default=None)
        audio = {a.get("language") for o in options for a in o.get("audios", [])}
        subs = {(s.get("locale") or {}).get("language") for o in options for s in o.get("subtitles", [])}
        kind = OPTION_TYPES.get(first.get("type", ""), first.get("type", "").title())
        if first.get("addon"):
            kind = f"{first['addon'].get('name', 'Add-on')} add-on"
        leaving_soon = bool(last and last - now <= LEAVING_SOON_DAYS * 86400)
        details = [kind]
        if len(options) > 1:
            details.append(f"{len(options)} versions")
        if since:
            details.append(f"Added {fmt_date(since)}")
        if last and not leaving_soon:
            details.append(f"Available until {fmt_date(last)}")
        if "eng" in audio and "eng" in subs:
            details.append("English audio and subtitles")
        elif "eng" in audio:
            details.append("English audio")
        elif "eng" in subs:
            details.append("English subtitles")
        if len(subs - {None}) > 1:
            details.append(f"{len(subs - {None})} subtitle languages")
        entries.append({"name": name, "link": first.get("link", ""), "details": " · ".join(details),
                        "leaving": f"Leaving {fmt_date(last)}" if leaving_soon else None})
    return entries


def _hero(movie: dict[str, Any], services: list[dict[str, Any]]) -> str:
    poster = ((movie.get("imageSet") or {}).get("verticalPoster") or {}).get("w240", "")
    poster_ok = bool(poster and _SAFE_URL.match(poster))
    leaving = next((s for s in services if s["leaving"]), None)
    year = movie.get("releaseYear")
    body = (
        (f'<img class="poster" src="{escape(poster)}" alt="">' if poster_ok else "")
        + f'<div><h1>{escape(movie.get("title", "Unknown movie"))}'
        + (f' <span class="year">({escape(str(year))})</span>' if year else "")
        + f'</h1><div class="muted small">{escape(meta_line(movie))}</div>'
        + (f'<div style="margin-top:8px;"><span class="badge">⏰ {escape(leaving["name"])} · '
           f'{escape(leaving["leaving"])}</span></div>' if leaving else "")
        + (f'<a class="cta" href="{escape(services[0]["link"])}">▶ Watch on {escape(services[0]["name"])}</a>'
           if services and services[0]["link"] else "")
        + "</div>"
    )
    if not poster_ok:
        return f'<div class="hero">{body}</div>'
    return (f'<div class="banner"><div class="blur" style="background-image:url(\'{escape(poster)}\')"></div>'
            f'<div class="hero">{body}</div></div>')


def _verdict_form(action: str, sig: str, rows, latest: dict[str, Any] | None) -> str:
    current = (latest or {}).get("verdict")
    groups = []
    for caption, links, first_is_main in rows:
        buttons = "".join(
            f'<button class="fb{" main" if first_is_main and i == 0 else ""}{" current" if v == current else ""}" '
            f'type="submit" name="verdict" value="{v}">{escape(text)}</button>'
            for i, (v, text) in enumerate(links))
        groups.append(f'<div class="caption">{escape(caption)}</div><div class="grid g{len(links)}">{buttons}</div>')
    history = ""
    if latest:
        label = BUTTON_TEXT.get(latest["verdict"], VERDICTS.get(latest["verdict"], latest["verdict"]))
        history = (f'<div class="history">You said <b>{escape(label)}</b> on {_short_date(latest["createdAt"])}'
                   + (f' ("{escape(latest["note"])}")' if latest.get("note") else "")
                   + ". Tap another answer to change it.</div>")
    return (f'<form method="post" action="{escape(action)}"><input type="hidden" name="sig" value="{escape(sig)}">'
            + "".join(groups)
            + f'<textarea name="note" rows="2" maxlength="{MAX_NOTE_CHARS}" placeholder="Anything else? (optional)"></textarea>'
            + f"{history}</form>")


def movie_page(
    *,
    config: Config,
    movie: dict[str, Any],
    reason: str | None,
    follow_up: bool,
    action: str,
    sig: str,
    now: int,
    latest: dict[str, Any] | None = None,
    saved: str | None = None,
    confirm: str | None = None,
    static: str = "/static",
    notice: str = "",
) -> str:
    """``confirm``: a verdict tapped in the email, waiting for confirmation.
    ``saved``: a verdict just recorded."""
    services = where_to_watch(movie, config, now)
    rows = FOLLOW_UP_ROWS if follow_up else PICK_ROWS
    parts = [_hero(movie, services)]
    if saved:
        parts.append(f'<div class="box saved">✓ Saved: <b>{escape(BUTTON_TEXT.get(saved, saved))}</b>. Thanks!</div>')
    if confirm:
        parts.append(
            f'<form class="box confirm" method="post" action="{escape(action)}">'
            f'<input type="hidden" name="sig" value="{escape(sig)}">'
            f'<input type="hidden" name="verdict" value="{confirm}">'
            f'<p>You tapped <b>{escape(BUTTON_TEXT.get(confirm, confirm))}</b> in your email.</p>'
            f'<textarea name="note" rows="2" maxlength="{MAX_NOTE_CHARS}" placeholder="Anything else? (optional)"></textarea>'
            '<button class="go" type="submit">Confirm</button></form>')
    if reason:
        parts.append(f'<div class="box why"><h2>Why otteur picked it</h2><p>{escape(reason)}</p></div>')
    if movie.get("overview"):
        parts.append(f'<section><h2>Synopsis</h2><p>{escape(movie["overview"])}</p></section>')
    credits = []
    if movie.get("directors"):
        credits.append(f'<div><b>Directed by</b> {escape(", ".join(movie["directors"]))}</div>')
    if movie.get("cast"):
        credits.append(f'<div><b>Starring</b> {escape(", ".join(movie["cast"]))}</div>')
    if credits:
        parts.append(f'<section class="credits"><h2>Cast &amp; crew</h2>{"".join(credits)}</section>')
    if services:
        rows_html = "".join(
            f'<div class="where"><div><div class="svc">{escape(s["name"])}'
            + (f' <span class="badge">⏰ {escape(s["leaving"])}</span>' if s["leaving"] else "")
            + f'</div><div class="muted small">{escape(s["details"])}</div></div>'
            + (f'<a class="watch" href="{escape(s["link"])}">▶ Watch</a>' if s["link"] else "")
            + "</div>"
            for s in services)
        parts.append(f"<section><h2>Where to watch</h2>{rows_html}</section>")
    heading = "How was it?" if follow_up else "Your verdict"
    parts.append(f"<section><h2>{heading}</h2>{_verdict_form(action, sig, rows, latest)}</section>")
    links = []
    if _IMDB_ID.match(str(movie.get("imdbId", ""))):
        links.append(f'<a href="https://www.imdb.com/title/{movie["imdbId"]}/">IMDb ↗</a>')
    tmdb = _TMDB_ID.match(str(movie.get("tmdbId", "")))
    if tmdb:
        links.append(f'<a href="https://www.themoviedb.org/{tmdb[1]}/{tmdb[2]}">TMDB ↗</a>')
        if tmdb[1] == "movie":
            links.append(f'<a href="https://letterboxd.com/tmdb/{tmdb[2]}">Letterboxd ↗</a>')
    if links:
        parts.append(f'<section class="links"><h2>More about it</h2>{"".join(links)}</section>')
    return layout(f"{movie.get('title', 'Movie')} · otteur", "".join(parts), static=static, notice=notice)
