"""Signed feedback links, so only links auteur emailed can record feedback."""

from __future__ import annotations

import hashlib
import hmac
from urllib.parse import quote, urlencode

from auteur.config import Config


def sign(secret: str, run_id: str, movie_id: str) -> str:
    msg = f"{run_id}:{movie_id}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()[:32]


def verify(secret: str, run_id: str, movie_id: str, signature: str) -> bool:
    return hmac.compare_digest(sign(secret, run_id, movie_id), signature)


def feedback_url(config: Config, run_id: str, movie_id: str, verdict: str) -> str:
    query = urlencode({"sig": sign(config.feedback_secret, run_id, movie_id), "v": verdict})
    return f"{config.public_url}/feedback/{quote(run_id, safe='')}/{quote(movie_id, safe='')}?{query}"


def movie_url(config: Config, run_id: str, movie_id: str) -> str:
    """The movie's detail page for this run (signed like the feedback links)."""
    query = urlencode({"sig": sign(config.feedback_secret, run_id, movie_id)})
    return f"{config.public_url}/movie/{quote(run_id, safe='')}/{quote(movie_id, safe='')}?{query}"
