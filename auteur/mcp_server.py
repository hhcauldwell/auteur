"""MCP server exposing auteur's data to the recommendation agent.

The agent never touches the database directly: everything it reads or writes
(candidates, movie details, feedback, its learned preference profile and its
final picks) goes through these tools. Run standalone with
``python -m auteur mcp`` (stdio transport).
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from auteur.candidates import available_options
from auteur.config import Config
from auteur.store import VERDICTS, Store

MAX_PROFILE_CHARS = 4000


class Pick(BaseModel):
    movie_id: str = Field(description="The id of a movie from get_candidates.")
    reason: str = Field(description="One or two sentences, addressed to the user, on why they'd enjoy it.")


def summarize(movie: dict[str, Any], config: Config, detailed: bool = False) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "id": movie["id"],
        "title": movie.get("title"),
        "year": movie.get("releaseYear"),
        "genres": [g.get("name") for g in movie.get("genres", [])],
        "rating": movie.get("rating"),
        "overview": movie.get("overview", ""),
    }
    if detailed:
        summary.update({
            "originalTitle": movie.get("originalTitle"),
            "runtimeMinutes": movie.get("runtime"),
            "directors": movie.get("directors", []),
            "cast": movie.get("cast", [])[:10],
            "whereToWatch": sorted({
                f"{o.get('service', {}).get('name', o.get('service', {}).get('id'))} ({o.get('type')})"
                for o in available_options(movie, config)
            }),
        })
    else:
        summary["overview"] = summary["overview"][:300]
    return summary


def build_server(store: Store, config: Config) -> MCPServer:
    server = MCPServer(
        "auteur",
        instructions="Tools for recommending movies to one user and learning their taste over time.",
    )

    @server.tool()
    def get_preferences() -> dict[str, Any]:
        """Get the user's taste profile you have written on previous runs (empty on the first run)."""
        return store.get_preferences()

    @server.tool()
    def update_preferences(profile: str) -> str:
        """Replace the user's taste profile. Write the complete profile: likes, dislikes,
        patterns and open questions, as concise markdown. It is your long-term memory,
        so carry forward everything still relevant from the previous version."""
        if not profile.strip():
            raise ToolError("Profile must not be empty.")
        if len(profile) > MAX_PROFILE_CHARS:
            raise ToolError(f"Profile is {len(profile)} characters; keep it under {MAX_PROFILE_CHARS}.")
        store.set_preferences(profile)
        return "Profile saved."

    @server.tool()
    def get_feedback(only_new: bool = True) -> list[dict[str, Any]]:
        """Get the user's feedback on past recommendations. With only_new (default), returns just
        feedback given since the profile was last updated: fold it into the profile."""
        since = store.get_preferences().get("updatedAt") if only_new else None
        feedback = store.list_feedback(since=since)
        movies = store.get_movies(f["movieId"] for f in feedback)
        return [
            {
                "movie": summarize(movies[f["movieId"]], config) if f["movieId"] in movies else {"id": f["movieId"]},
                "verdict": VERDICTS[f["verdict"]],
                "note": f["note"],
            }
            for f in feedback
        ]

    @server.tool()
    def get_candidates(run_id: str) -> list[dict[str, Any]]:
        """List the candidate movies to choose from for this run."""
        run = store.get_run(run_id)
        if not run:
            raise ToolError(f"Unknown run_id {run_id!r}.")
        movies = store.get_movies(run["candidateIds"])
        return [summarize(movies[i], config) for i in run["candidateIds"] if i in movies]

    @server.tool()
    def get_movie(movie_id: str) -> dict[str, Any]:
        """Get full details for one movie: cast, directors, runtime and where to watch."""
        movie = store.get_movie(movie_id)
        if not movie:
            raise ToolError(f"Unknown movie_id {movie_id!r}.")
        return summarize(movie, config, detailed=True)

    @server.tool()
    def submit_recommendations(run_id: str, picks: list[Pick]) -> str:
        """Submit your final picks for this run, best first. This ends your task."""
        run = store.get_run(run_id)
        if not run:
            raise ToolError(f"Unknown run_id {run_id!r}.")
        if run["status"] != "pending":
            raise ToolError("Recommendations for this run were already submitted.")
        wanted = min(config.num_recommendations, len(run["candidateIds"]))
        ids = [p.movie_id for p in picks]
        unknown = [i for i in ids if i not in run["candidateIds"]]
        if unknown:
            raise ToolError(f"Not in this run's candidates: {', '.join(unknown)}.")
        if len(set(ids)) != len(ids):
            raise ToolError("Each movie may be picked only once.")
        if len(ids) != wanted:
            raise ToolError(f"Pick exactly {wanted} movies; got {len(ids)}.")
        store.update_run(
            run_id,
            status="recommended",
            recommendations=[{"movieId": p.movie_id, "reason": p.reason.strip()} for p in picks],
        )
        return "Recommendations saved. You're done."

    return server


def main() -> None:
    config = Config.from_env()
    build_server(Store(config.db_path), config).run("stdio")
