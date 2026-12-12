"""The end-to-end recommendation workflow.

1. Sync catalog changes from Movie of the Night into TinyDB.
2. Select a subset of movies for the agent to consider.
3. The agent (LLM via LiteLLM, tools via MCP) updates its preference profile
   from new feedback and picks recommendations.
4. Email the picks with signed feedback links.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import sys
import time
from dataclasses import dataclass, field
from typing import Any

from mcp import StdioServerParameters

from auteur.agent import CompletionFn, run_agent
from auteur.candidates import select_candidates
from auteur.config import SHARED_ENV_VARS, Config
from auteur.emailer import Mailer, build_message, default_mailer
from auteur.motn import MotnClient
from auteur.store import Store
from auteur.sync import SyncResult, sync_changes

log = logging.getLogger(__name__)


@dataclass
class WorkflowResult:
    sync: SyncResult | None = None
    run_id: str | None = None
    num_candidates: int = 0
    follow_up_ids: list[str] = field(default_factory=list)
    delivered_to: str | None = None


def stdio_server_params(config: Config) -> StdioServerParameters:
    """Launch this package's MCP server as a subprocess sharing our settings."""
    env = {k: v for k, v in os.environ.items() if k in SHARED_ENV_VARS}
    env["AUTEUR_DB_PATH"] = str(config.db_path.resolve())
    return StdioServerParameters(command=sys.executable, args=["-m", "auteur", "mcp"], env=env)


def run_workflow(
    config: Config,
    *,
    motn: MotnClient | None = None,
    mcp_server: Any = None,
    completion: CompletionFn | None = None,
    mailer: Mailer | None = None,
    sync: bool = True,
    deliver: bool = True,
    seed: int | None = None,
) -> WorkflowResult:
    """Run the workflow. With ``deliver=False`` the picks are stored but not
    emailed (``auteur recommend``); with ``sync=False`` no API requests are made."""
    # Fail on missing settings before spending API quota or LLM tokens.
    required = ["rating_min"]
    if sync:
        required.append("motn_api_key")
    if deliver:
        required += ["public_url", "feedback_secret"]
    config.require(*required)
    if deliver and mailer is None:
        mailer = default_mailer(config)  # checks the email settings up front too
    store = Store(config.db_path)
    result = WorkflowResult()

    # 1. Sync
    if sync:
        result.sync = sync_changes(motn or MotnClient(config), store, config)
        log.info("Synced %d movie(s) from %d change(s).", result.sync.movies_upserted, result.sync.changes)

    # 2. Candidates: a fresh random draw, minus anything recommended, seen or dismissed.
    seed = secrets.randbits(32) if seed is None else seed
    exclude = store.previously_recommended_ids() | store.feedback_movie_ids()
    candidates = select_candidates(store.all_movies(), config, exclude_ids=exclude, seed=seed)
    result.num_candidates = len(candidates)
    if not candidates:
        log.warning("No new candidate movies available; skipping recommendations this run.")
        return result
    result.follow_up_ids = store.follow_up_ids()
    run_id = store.create_run([m["id"] for m in candidates], follow_up_ids=result.follow_up_ids, seed=seed)
    result.run_id = run_id
    log.info("Run %s: %d candidate(s), seed %d.", run_id, len(candidates), seed)

    # 3. Agent
    try:
        kwargs = {"completion": completion} if completion else {}
        asyncio.run(run_agent(run_id, config, mcp_server or stdio_server_params(config), **kwargs))
    except BaseException:
        store.update_run(run_id, status="failed")
        raise

    # 4. Email
    if deliver:
        run = store.get_run(run_id)
        ids = [r["movieId"] for r in run["recommendations"]] + run.get("followUps", [])
        message = build_message(config, run, store.get_movies(ids))
        result.delivered_to = mailer.send(message)
        store.update_run(run_id, status="emailed", emailedAt=int(time.time()))
    return result
