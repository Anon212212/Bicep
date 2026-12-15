"""MCP server: the Landing Zone Designer's engine as tools for AI assistants.

Claude (Cowork, Claude Code, the desktop app), GitHub Copilot in VS Code, or any
MCP client can design, check, write, plan and document a landing zone through
these tools, under the same rules as the designer (see workbench.py). There is
no deploy tool: deployment goes through the pipeline and its approval gate.

Run (stdio; the plugin in plugin/ starts it for you):

    python -m lzdesigner.mcp_server            # from gui/, with `pip install mcp`

LZDESIGNER_DEMO=1 uses the fictional tenant and a simulated az / git / gh.
"""

from __future__ import annotations

import functools
import inspect
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):                         # python gui/lzdesigner/mcp_server.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "lzdesigner"

from mcp.server import MCPServer                       # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp_types import ToolAnnotations                  # noqa: E402

from .workbench import Workbench, WorkbenchError      # noqa: E402

INSTRUCTIONS = """\
Designs Azure hub-and-spoke landing zones for the Bicep templates in this repository, under the WAF, NIS2 and \
DORA guardrails, and writes environments/<env>.bicepparam, plans it, opens a pull request for the pipeline and \
writes the design / as-built document.

Work on one design at a time: new_design, open_design or an HLD (read_hld or hld_reading_guide + \
record_hld_reading, then apply_hld_reading). Change it with update_design and follow next_step in every answer. \
The designer's rules decide: required controls can't be switched off, a parameter file is only written for a \
design with no issues, and requirements the templates don't build are reported as open, never generated. \
There is no deploy tool: deployment goes through the pull request, deploy.yml and its approval gate."""

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
EDIT = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
FILES = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)
AZURE = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
GITHUB = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True)


def refusals(fn):
    """A workbench refusal reaches the assistant as the tool's error message (not a crash)."""
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def run_async(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except WorkbenchError as err:
                raise ToolError(str(err)) from err
        return run_async

    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except WorkbenchError as err:
            raise ToolError(str(err)) from err
    return run


def build(bench: Workbench | None = None) -> MCPServer:
    bench = bench or Workbench()
    server = MCPServer("landing-zone-designer", title="Landing Zone Designer", instructions=INSTRUCTIONS)

    def tool(**kw):
        return lambda fn: server.tool(**kw)(refusals(fn))

    # ---------------------------------------------------------------- reference and the working design
    @tool(title="Describe the settings", annotations=READ)
    def describe_options() -> dict[str, Any]:
        """Every setting of the landing zone, grouped as in the parameter file, with its current value, type
        and allowed values (regions, firewall vendors and their HA modes, sizes, presets, frameworks)."""
        return bench.describe_options()

    @tool(title="List environments", annotations=READ)
    def list_environments() -> dict[str, Any]:
        """The parameter files in environments/ and the documented runs under docs/deployments/."""
        return bench.environments()

    @tool(title="Start a new design", annotations=EDIT)
    def new_design(org_prefix: str = "", environment: str = "", location: str = "") -> dict[str, Any]:
        """Start from the default design (WAF baseline), optionally with an org prefix (2-15 lowercase
        characters), an environment (prod, nonprod, uat, test, dev, sandbox) and a primary region."""
        return bench.new_design(org_prefix, environment, location)

    @tool(title="Open a saved design", annotations=EDIT)
    def open_design(name: str) -> dict[str, Any]:
        """Open environments/<name>.bicepparam (give the environment name or the path; needs the Bicep CLI)
        or a project file such as landingzone.json."""
        return bench.open_design(name)

    @tool(title="Show the design", annotations=READ)
    def get_design() -> dict[str, Any]:
        """The working design: every setting, plus a summary of the HLD it was traced to."""
        return bench.get_design()

    @tool(title="Change the design", annotations=EDIT)
    def update_design(changes: dict[str, Any]) -> dict[str, Any]:
        """Change settings: {field: value} with the field names from describe_options. Lists (spokes, DNS
        rules, identity regions) are replaced whole. Returns what changed, anything the compliance baseline
        refused or enforced and why, and the checks."""
        return bench.update_design(changes)

    @tool(title="Check the design", annotations=READ)
    def check_design() -> dict[str, Any]:
        """Input issues, compliance scores and required controls not met, the monthly cost estimate, whether
        the parameter file is written, and the next step."""
        return bench.check()

    @tool(title="Compliance report", annotations=READ)
    def compliance_report() -> str:
        """The WAF / NIS2 / DORA compliance report for the design, as Markdown."""
        return bench.compliance_report()

    @tool(title="Cost estimate", annotations=READ)
    def cost_estimate() -> dict[str, Any]:
        """The monthly cost estimate line by line, with the usage assumptions (bundled EUR prices)."""
        return bench.cost_estimate()

    # ---------------------------------------------------------------- high-level design
    @tool(title="Read an HLD (template layout)", annotations=READ)
    def read_hld(path: str) -> dict[str, Any]:
        """Read a high-level design in the designer's template layout (docs/hld-template.md; Word, PDF or
        Markdown) from a path in the repository. Returns each decision with its quote and confidence,
        conflicts and open requirements, for the user to review before apply_hld_reading."""
        return bench.read_hld(path)

    @tool(title="How to read a free-form HLD", annotations=READ)
    def hld_reading_guide() -> dict[str, Any]:
        """For an HLD in any other layout: the rules to read it by and the JSON schema of the answer.
        Read the document yourself, then call record_hld_reading."""
        return bench.hld_reading_guide()

    @tool(title="Record an HLD reading", annotations=EDIT)
    def record_hld_reading(path: str, answer: dict[str, Any], reader: str = "") -> dict[str, Any]:
        """Record your reading of the HLD at `path` (answer: the JSON from hld_reading_guide's schema;
        reader: who read it, e.g. "Claude in Cowork"). It's checked like the designer's own reading and
        returned for the user's review."""
        return bench.record_hld_reading(path, answer, reader)

    @tool(title="Apply the HLD", annotations=EDIT)
    def apply_hld_reading(reject: list[str] | None = None) -> dict[str, Any]:
        """Build the design from the HLD reading, leaving out the decisions the user rejected (their param).
        Records the import in the deployment journal for traceability."""
        return bench.apply_hld_reading(reject)

    # ---------------------------------------------------------------- write, plan, propose, document
    @tool(title="Write the parameter file", annotations=FILES)
    def write_parameter_file(overwrite: bool = False) -> dict[str, Any]:
        """Write environments/<env>.bicepparam and its .design.json. Refused while there are input issues
        or required controls not met. Set overwrite only after the user agreed to replace a different design."""
        return bench.write_parameter_file(overwrite)

    @tool(title="Plan (what-if)", annotations=AZURE)
    async def plan() -> dict[str, Any]:
        """Run scripts/pre-deploy.sh --read-only and an Azure what-if of the written parameter file, with the
        user's az login. Changes nothing in Azure. Takes a few minutes."""
        return await bench.plan()

    @tool(title="Open a pull request", annotations=GITHUB)
    async def propose_pull_request(repository: str = "") -> dict[str, Any]:
        """Commit the parameter file to a new branch, push it and open a pull request (repository: OWNER/REPO,
        if not set yet), with the user's git and gh sign-in. The pipeline runs the what-if on it; deployment
        waits for approval after merge."""
        return await bench.propose_pull_request(repository)

    @tool(title="Write the design document", annotations=FILES)
    def write_document() -> dict[str, Any]:
        """Write the design document (the as-built document after a deployment) in Markdown and Word, with
        the diagram, compliance report, HLD traceability and journal, under docs/deployments/<env>/<run>/."""
        return bench.write_document()

    return server


def main() -> None:
    build().run()


if __name__ == "__main__":
    main()
