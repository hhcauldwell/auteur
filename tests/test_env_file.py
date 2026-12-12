from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from auteur.config import SHARED_ENV_VARS, load_env_file

REPO = Path(__file__).resolve().parents[1]


def write_env(tmp_path, text):
    path = tmp_path / ".env"
    path.write_text(text)
    return path


def test_loads_values_without_overriding_real_environment(tmp_path):
    path = write_env(tmp_path, "AUTEUR_COUNTRY=gb\nAUTEUR_YEAR_MIN=2000\n# comment\nEMPTY=\n")
    environ = {"AUTEUR_COUNTRY": "us"}
    loaded = load_env_file(path, environ=environ)
    assert environ == {"AUTEUR_COUNTRY": "us", "AUTEUR_YEAR_MIN": "2000", "EMPTY": ""}
    assert sorted(loaded) == ["AUTEUR_YEAR_MIN", "EMPTY"]


def test_only_limits_which_names_load(tmp_path):
    path = write_env(tmp_path, "AUTEUR_DB_PATH=x.json\nANTHROPIC_API_KEY=secret\nMOTN_API_KEY=secret\n")
    environ: dict[str, str] = {}
    load_env_file(path, only=SHARED_ENV_VARS, environ=environ)
    assert environ == {"AUTEUR_DB_PATH": "x.json"}


def test_missing_file_is_fine(tmp_path):
    assert load_env_file(tmp_path / "nope.env", environ={}) == []


def test_cli_reads_dotenv_from_working_directory(tmp_path):
    """End to end: the viewer finds its database via AUTEUR_DB_PATH from ./.env."""
    from auteur.store import Store

    Store(tmp_path / "db.json").commit_sync([{"id": "1", "title": "A", "showType": "movie"}], synced_at=0)
    write_env(tmp_path, f"AUTEUR_DB_PATH={tmp_path / 'db.json'}\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AUTEUR_", "MOTN_"))}
    out = subprocess.run([sys.executable, "-m", "auteur", "db", "count"], cwd=tmp_path, env=env,
                         capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "1"


def test_example_file_lists_every_setting():
    example = (REPO / ".env.example").read_text()
    names = {line.split("=", 1)[0] for line in example.splitlines() if "=" in line and not line.startswith("#")}
    assert set(SHARED_ENV_VARS) | {"MOTN_API_KEY", "AUTEUR_FEEDBACK_SECRET"} <= names


def test_secrets_are_not_shared_with_the_mcp_server():
    assert not {"MOTN_API_KEY", "AUTEUR_FEEDBACK_SECRET", "ANTHROPIC_API_KEY"} & set(SHARED_ENV_VARS)


def test_empty_environment_variable_does_not_hide_file_value(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("ANTHROPIC_API_KEY=from-file\n")
    environ = {"ANTHROPIC_API_KEY": ""}
    assert load_env_file(env_file, environ=environ) == ["ANTHROPIC_API_KEY"]
    assert environ["ANTHROPIC_API_KEY"] == "from-file"
