"""Read a free-form HLD with GitHub Copilot, through the Copilot SDK.

Same instructions, schema and checks as the Claude path (hld_ai): the document
goes to Copilot as text (Word as Markdown, PDF text extracted here), Copilot
answers in the JSON schema (structured output), and the answer goes through
hld.interpret() and the reviewer like any other import.

The session is locked down. Copilot is an agent that can normally run shell
commands, edit files and call MCP servers; here it gets no tools at all, no
sub-agents, no repository instructions or MCP configuration, an empty temporary
working directory, and no permission handler (so anything that needs approval
is refused). It can only read the prompt and answer. The runtime keeps its state
in the designer's own cache directory, not ~/.copilot, and the session (which
holds the document) is deleted when the answer is in.

Optional:
- pip install microsoft-copilot-sdk (it fetches the Copilot runtime from GitHub
  Releases on first use and verifies its checksum),
- a GitHub account with a Copilot licence: the token comes from
  COPILOT_GITHUB_TOKEN, GH_TOKEN or GITHUB_TOKEN, or else from the GitHub CLI
  (`gh auth login`),
- LZDESIGNER_COPILOT_MODEL to pin a model; by default Copilot's default model
  under your organisation's Copilot policy is used.
Each import is one Copilot request, counted against your Copilot plan.
"""

from __future__ import annotations

import asyncio
import json
import importlib.metadata
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import hld, hld_ai

DISTRIBUTION = "microsoft-copilot-sdk"
MIN_MAJOR = 2
TOKEN_VARIABLES = ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN")
TIMEOUT_SECONDS = 900.0                      # a long HLD at a reasoning model's pace


def _sdk_version() -> str | None:
    try:
        return importlib.metadata.version(DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return None


def github_token() -> str | None:
    """The GitHub token Copilot is called with: the environment first, then the GitHub CLI's sign-in."""
    for var in TOKEN_VARIABLES:
        if os.environ.get(var):
            return os.environ[var]
    if shutil.which("gh"):
        try:
            res = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    return None


def state_directory() -> Path:
    """Where the Copilot runtime keeps its cache and session state for the designer."""
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "lzdesigner" / "copilot"


def available() -> tuple[bool, str]:
    """Whether Copilot extraction can run here, and if not, why (shown in the import dialog)."""
    if hld_ai.turned_off():
        return False, "AI extraction is turned off (LZDESIGNER_AI=0)."
    version = _sdk_version()
    if version is None:
        return False, f"Install the Copilot SDK to read free-form documents with Copilot: pip install {DISTRIBUTION}."
    if int(version.split(".")[0] or 0) < MIN_MAJOR:
        return False, f"Update the Copilot SDK: pip install -U {DISTRIBUTION} (found {version})."
    if not github_token():
        return False, ("Sign in to GitHub first (`gh auth login`, or set COPILOT_GITHUB_TOKEN). "
                       "The account needs a Copilot licence.")
    return True, ""


def model() -> str | None:
    return os.environ.get("LZDESIGNER_COPILOT_MODEL") or None


def session_options(working_directory: str) -> dict:
    """create_session() arguments: Copilot can read the prompt and answer, nothing else."""
    opts: dict = {
        "system_message": {"mode": "append", "content": hld_ai.SYSTEM},
        "working_directory": working_directory,
        "enable_config_discovery": False,                  # no repository instructions, skills or MCP config
        "tools": {"available_tools": []},                  # no shell, files, web or MCP tools
        "agents": {"included_builtin_agents": []},         # no sub-agents
        "state": {"enable_cross_session_store": False},    # nothing carried into other sessions
    }
    if model():
        opts["model"] = model()
    return opts


async def _ask(client, prompt: str) -> tuple[str, str]:
    """One locked-down session, one structured answer. Returns (JSON text, model)."""
    await client.start()
    try:
        with tempfile.TemporaryDirectory(prefix="lz-hld-") as wd:
            session = await client.create_session(**session_options(wd))
            try:
                event = await session.send_and_wait(prompt, response_schema=hld_ai.schema(),
                                                    timeout=TIMEOUT_SECONDS)
            finally:
                await session.disconnect()
                try:
                    await client.delete_session(session.session_id)   # the session holds the document
                except Exception:                                       # noqa: BLE001 – best effort
                    pass
    finally:
        await client.stop()
    if event is None or not getattr(event.data, "content", None):
        raise hld_ai.AiFailed("GitHub Copilot returned no answer. Try again, or import the HLD as a template.")
    return event.data.content, getattr(event.data, "model", None) or model() or "copilot"


def _client(token: str):
    from copilot import CopilotClient, RuntimeConnection
    state = state_directory()
    state.mkdir(parents=True, exist_ok=True)
    return CopilotClient(mode="empty", runtime=RuntimeConnection.for_default(base_directory=str(state)),
                         github={"token": token, "use_logged_in_user": False})


def extract(name: str, data: bytes, client=None) -> hld.HldExtraction:
    """Read an HLD with GitHub Copilot. Raises AiUnavailable / AiFailed with a message for the user."""
    if client is None:
        ok, why = available()
        if not ok:
            raise hld_ai.AiUnavailable(why)
        client = _client(github_token() or "")
    prompt = f"{hld_ai.document_text(name, data)}\n\n{hld_ai.INSTRUCTION}"
    try:
        text, used = asyncio.run(_ask(client, prompt))
    except hld_ai.AiFailed:
        raise
    except TimeoutError as err:
        raise hld_ai.AiFailed(f"GitHub Copilot didn't answer within {TIMEOUT_SECONDS / 60:.0f} minutes.") from err
    except Exception as err:                   # noqa: BLE001 – SDK and runtime errors are shown as they are
        if "authentication failed" in str(err).lower():
            raise hld_ai.AiFailed("GitHub Copilot didn't accept the sign-in. Check that the GitHub account has a "
                                  f"Copilot licence and the token is current. ({err})") from err
        raise hld_ai.AiFailed(f"The GitHub Copilot request failed: {err}") from err
    try:
        answer = json.loads(text)
    except ValueError as err:
        raise hld_ai.AiFailed(f"GitHub Copilot's answer wasn't valid JSON: {err}") from err
    if not isinstance(answer, dict):
        raise hld_ai.AiFailed("GitHub Copilot's answer wasn't a JSON object.")
    return hld_ai.finish(answer, name, data, provider="copilot", model=used)
