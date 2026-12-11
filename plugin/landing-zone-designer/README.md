# Landing Zone Designer plugin

Lets Claude design, check and document Azure landing zones with the same rules as the Landing Zone Designer app.
It works in Claude Cowork (desktop), Claude Code and other MCP clients.
Claude reads a high-level design, asks what's missing, checks it against the WAF, NIS2 and DORA guardrails,
writes the Bicep parameter file, plans it with a what-if, opens a pull request for the pipeline, and writes the
design document.

There's no deploy step, on purpose. Deployment stays with the pipeline and its approval gate.

## What's in it

| Part | What it does |
|---|---|
| MCP server `landing-zone-designer` | 17 tools over the designer's engine (`gui/lzdesigner/mcp_server.py`) |
| Skill `landing-zone-design` | How to do the job: read and review an HLD, change and check a design, deliver it |
| Command `/landing-zone-designer:from-hld` | HLD → reviewed design → parameter file → pull request |
| Command `/landing-zone-designer:review` | Compliance and cost review of an environment |

## Requirements

- A checkout of this repository. The server runs from it, because the templates and `environments/` live there.
- Python 3.10 or later with the designer's packages: `python -m pip install -r gui/requirements.txt` (a `.venv`
  in the checkout is used if there is one).
- For `plan`: the Azure CLI, signed in (`az login`). For `propose_pull_request`: git and the GitHub CLI, signed in.
- For opening a saved parameter file: the Bicep CLI (`az bicep install`).

The server runs on your computer with your own sign-ins, so it works in a Cowork session that runs on your
computer, not in a cloud session. On Windows, if `python3` isn't on PATH, edit `.mcp.json` to use `py` or `python`.

## Install

In Claude Cowork: **Customize → Plugins → Add → Upload plugin**, and choose this folder (or a zip of it). Or add
the repository as a marketplace (**Add → Add marketplace**, `OWNER/REPO`); a private repository needs the Claude
GitHub App.

In Claude Code, from the checkout: `claude --plugin-dir plugin/landing-zone-designer`. Or install it from this
repository's marketplace in one step:

```
/plugin install landing-zone-designer --marketplace Anon212212/Bicep
```

Then set **Landing zone repository** to your checkout. If you leave it empty, the server looks in the current
project folder and its parents, then in `LZ_REPO`.

## Try it

- "Here's docs/examples/hld-fabrikam.md. Turn it into a landing zone and tell me what it doesn't cover."
- "Review the production environment for NIS2."
- "Switch the firewall to FortiGate active/standby and tell me what that costs."
