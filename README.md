# auteur

A movie recommendation workflow that learns your taste.

```mermaid
flowchart LR
  A["1. Sync changes (Movie of the Night)"] --> DB[("TinyDB")]
  DB --> B["2. Select candidates"]
  B --> C["3. Agent picks (LLM via LiteLLM)"]
  C <-->|"MCP tools"| M["auteur MCP server"]
  M <--> DB
  C --> D["4. Email with feedback links"]
  D -.->|"clicks"| W["Feedback web app"]
  W --> DB
```

1. **Sync.** Each run loads catalog changes since the previous run from the
   [Movie of the Night](https://docs.movieofthenight.com/) `/changes` endpoint and
   upserts the affected movies into TinyDB. The API only looks back 31 days, so
   run at least monthly; a longer gap is logged as a warning.
2. **Select.** `auteur/candidates.py` draws a weighted random set of movies on
   your catalogs that you haven't seen, dismissed or been recommended: higher
   ratings are likelier (every 5 points doubles the chance), with small bonuses
   for new arrivals and movies leaving soon, and no genre over a third of the draw.
3. **Recommend.** An LLM agent (any model LiteLLM supports) works only through
   the auteur MCP server. It reads its taste profile and new feedback, rewrites
   the profile, which is its long-term memory, then submits its picks.
4. **Email.** Picks are emailed with signed feedback links, through Resend
   when `RESEND_API_KEY` is set. A copy of every email is kept in `data/outbox/`
   (`.eml` plus a browsable `.html`); without a key, that's all that happens.
   `auteur run --outbox` skips sending.
5. **Feedback.** Links open a small confirmation page served by `auteur serve`.
   Nothing is recorded until you submit, so link-scanning email filters can't
   log false feedback.

## Setup

Requires Python 3.10+.

```sh
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

## Configuration

All settings are environment variables. For convenience, auteur also reads a
`.env` file in the directory you run it from: copy `.env.example` to `.env`
and fill it in. Variables already set in the environment (your shell, cron,
systemd) take precedence over the file, unless they're empty. `.env` is git-ignored.

| Variable | Required | Default | Notes |
| --- | --- | --- | --- |
| `MOTN_API_KEY` | yes | | From developers.movieofthenight.com, or RapidAPI |
| `MOTN_API_PROVIDER` | | `direct` | `rapidapi` if your key is from RapidAPI |
| `AUTEUR_COUNTRY` | | `us` | ISO 3166-1 alpha-2 code |
| `AUTEUR_CATALOGS` | for backfill | all | Comma separated, e.g. `netflix,prime.subscription,prime.addon.acorn,hbo` |
| `AUTEUR_YEAR_MIN` | for backfill | | Only movies released in or after this year |
| `AUTEUR_RATING_MIN` | for backfill and `run` | | Movie of the Night rating 0-100; 62 is roughly IMDb 6.3-6.4 |
| `AUTEUR_QUOTA_RESERVE` | | `50` | Sync and backfill stop when this many API requests are left this month |
| `AUTEUR_MODEL` | | `anthropic/claude-sonnet-5-5` | Any [LiteLLM model](https://docs.litellm.ai/docs/providers); set that provider's key too, e.g. `ANTHROPIC_API_KEY` |
| `AUTEUR_PUBLIC_URL` | yes | | Public URL of the feedback app, e.g. `https://auteur.example.com` |
| `AUTEUR_FEEDBACK_SECRET` | yes | | Long random string that signs feedback links (`python -c "import secrets; print(secrets.token_urlsafe(32))"`) |
| `AUTEUR_NUM_CANDIDATES` | | `30` | |
| `AUTEUR_NUM_RECOMMENDATIONS` | | `5` | |
| `AUTEUR_EMAIL_TO` / `AUTEUR_EMAIL_FROM` | with Resend | | Recipient, and sender on your Resend-verified domain |
| `RESEND_API_KEY` | | | Send through Resend (a send-only key is enough); without it emails only go to the outbox |
| `AUTEUR_DB_PATH` | | `data/auteur.json` | |
| `AUTEUR_OUTBOX_DIR` | | `data/outbox` | |

## Commands

```sh
python -m auteur run     # full workflow (default)
python -m auteur sync    # only load catalog changes
python -m auteur backfill  # load every movie on your catalogs (once; resumable, --max-pages N)
python -m auteur serve   # feedback web app (--host, --port)
python -m auteur mcp     # MCP server on stdio; `run` starts this itself
python -m auteur sync --max-pages 1   # trial sync: 25 changes, no sync point saved
```

### Feedback and testing without email

```sh
auteur rate                              # rate movies you've seen, one at a time, to seed your taste
auteur feedback "Exhuma" loved --note "great folk horror"
auteur feedback tt1234567 not-interested # ids, IMDb ids or titles; unknown titles are looked up (1 API request)
auteur recommend --no-sync               # run the agent and print its picks instead of emailing them
auteur page "Room"                       # preview a movie's web page in your browser (no server needed)
auteur page "Room" --confirm interested  # ...as an email tap shows it (also --saved VERDICT, --follow-up)
```

`loved`, `liked` and `disliked` are recorded as "seen before" or, for a movie
otteur recommended, "watched after otteur's pick" (`--before` overrides).
Other answers: `interested`, `not-interested`, `not-yet`, `no-longer-interested`.
Every answer is kept; the latest one about a movie is its current status.

### Viewing the database

`python -m auteur db` (or `auteur-db`) is a read-only viewer. It opens the file
in read-only mode, so it can't change your data.

```sh
auteur db count [--by service|genre|year|decade]
auteur db list -n 10 --sort rating|title|year|recent
auteur db search "godfather"
auteur db show 3267            # by id, IMDb id or title
auteur db stats                # overview: movies, services, genres, sync point, runs, feedback
auteur db runs                 # past runs and the agent's picks with reasons
auteur db feedback             # feedback you've given
auteur db prefs                # the agent's learned taste profile
```

`count`, `list` and `search` accept `--genre`, `--service`, `--min-rating` and
`--year` filters; `list`, `search` and `show` accept `--json`. Every command
accepts `--db PATH`.

## Running on a server

[deploy/README.md](deploy/README.md) sets otteur up on a small GCP VM: the
feedback app behind a Cloudflare Tunnel, a weekly `run` timer and nightly
backups, all managed from your laptop with `deploy/otteur-vm.sh`.

Every process opens the TinyDB file under a file lock for
short transactions, so they can share it safely. The lock lives next to the
database as `auteur.json.lock`.
