"""The recommendation agent: an LLM tool-use loop over the auteur MCP server.

Models are called through LiteLLM, so any provider it supports works by
changing ``AUTEUR_MODEL`` (e.g. ``anthropic/claude-sonnet-5-5``,
``openai/gpt-5``, ``gemini/gemini-3-pro``, ``ollama/llama4``). Tools come from
the MCP server, so the agent has no direct access to the database.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from mcp import Client

from auteur.config import Config

log = logging.getLogger(__name__)

MAX_TURNS = 25

# (model, messages, tools) -> an OpenAI-style chat completion response.
CompletionFn = Callable[..., Awaitable[Any]]

SYSTEM_PROMPT = """\
You are auteur, a film recommender working for one person. Your job each run is
to pick the movies they are most likely to love from a list of candidates, and
to keep learning their taste from their feedback.

Work through these steps using your tools:
1. Call get_preferences to read the taste profile you wrote on earlier runs.
2. Call get_feedback to see feedback given since then. If there is any, call
   update_preferences with a revised, complete profile that folds it in.
   Weigh the signals in this order:
   - "Watched after otteur's pick": the strongest signal, and a direct verdict
     on your own recommendations. Note what worked and what didn't.
   - "Seen before": loved / liked / didn't like say a lot about their taste.
   - "Sounds good" / "Not for me" / "No longer interested": lighter signals
     about what appeals from a description alone.
   Keep the user's own notes; they are often the most telling detail.
3. Call get_candidates for this run. Use get_movie when you need more detail.
4. Call submit_recommendations with exactly {num} picks, best first. Each reason
   should be specific to this person's taste, not a generic blurb.

With little or no profile yet, choose a varied, high-quality set that will
teach you the most about their taste."""


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Replace local ``$ref``s with their ``$defs``, since not every provider
    accepts references in tool schemas. (Our tool schemas are not recursive.)"""
    defs = schema.get("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref", "")
            if ref.startswith("#/$defs/"):
                return resolve(defs[ref.removeprefix("#/$defs/")])
            return {k: resolve(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)


def mcp_tools_to_openai(tools: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": inline_refs(t.input_schema),
            },
        }
        for t in tools
    ]


def _tool_result_text(result: Any) -> str:
    text = "\n".join(c.text for c in result.content if getattr(c, "type", None) == "text")
    return f"ERROR: {text}" if result.is_error else text


async def _litellm_completion(**kwargs: Any) -> Any:
    import litellm  # imported lazily: it is slow to import

    return await litellm.acompletion(**kwargs)


async def run_agent(
    run_id: str,
    config: Config,
    server: Any,
    completion: CompletionFn = _litellm_completion,
    max_turns: int | None = None,
) -> None:
    """Drive the model until it submits recommendations for ``run_id``.

    ``server`` is anything ``mcp.Client`` accepts: a ``StdioServerParameters``
    in production, or an in-process ``MCPServer`` in tests.
    """
    max_turns = max_turns or MAX_TURNS
    async with Client(server) as mcp:
        tools = mcp_tools_to_openai((await mcp.list_tools()).tools)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT.format(num=config.num_recommendations)},
            {"role": "user", "content": f"Start run {run_id}."},
        ]

        for turn in range(max_turns):
            response = await completion(model=config.model, messages=messages, tools=tools)
            message = response.choices[0].message
            tool_calls = message.tool_calls or []
            messages.append({
                "role": "assistant",
                "content": message.content,
                **({"tool_calls": [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.function.name, "arguments": c.function.arguments}}
                    for c in tool_calls
                ]} if tool_calls else {}),
            })

            if not tool_calls:
                messages.append({
                    "role": "user",
                    "content": "You haven't submitted recommendations yet. Call submit_recommendations.",
                })
                continue

            for call in tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError as exc:
                    output, ok = f"ERROR: arguments were not valid JSON ({exc}).", False
                else:
                    log.info("agent -> %s", call.function.name)
                    result = await mcp.call_tool(call.function.name, args)
                    output, ok = _tool_result_text(result), not result.is_error
                messages.append({"role": "tool", "tool_call_id": call.id, "content": output})
                if ok and call.function.name == "submit_recommendations":
                    log.info("agent finished in %d turn(s)", turn + 1)
                    return

    raise RuntimeError(f"Agent did not submit recommendations within {max_turns} turns.")
