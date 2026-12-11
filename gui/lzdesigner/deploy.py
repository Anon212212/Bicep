"""Plan and deploy a design, from the designer or the pipeline, recording every step.

Two routes, both writing to the deployment journal (lzdesigner.journal):

  Local     write the parameter file → plan: pre-deploy.sh --read-only and a
            what-if → deploy: pre-deploy.sh, `az deployment sub create`, then
            follow the deployment operations (nested modules included) until
            it finishes, and keep the outputs. Uses your `az login`.
  Pipeline  propose: commit the parameter file to a new branch with git
            plumbing (your working tree and branch are untouched), push it and
            open a pull request, where deploy.yml runs the what-if. After
            merge: dispatch deploy.yml on main and follow the run. The approval
            gate on the GitHub environment stays in charge.

Every command goes through a Runner, so the tests drive the whole flow with a
scripted fake and nothing here needs Azure to be tested.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import bicepparam
from .journal import Journal, now
from .model import LandingZoneConfig

OnLine = Callable[[str], None]
FINAL_STATES = {"Succeeded", "Failed", "Canceled"}


class DeployError(RuntimeError):
    pass


# ---------------------------------------------------------------- commands
@dataclass
class Result:
    rc: int
    out: str
    err: str = ""


class Runner:
    """Runs a command, streaming stderr lines (progress) to on_line. Returns stdout whole."""

    async def __call__(self, cmd: list[str], *, cwd: Path, env: dict | None = None,
                       on_line: OnLine | None = None) -> Result:
        proc = await asyncio.create_subprocess_exec(*cmd, cwd=str(cwd), env={**os.environ, **(env or {})},
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        err_lines: list[str] = []

        async def pump():
            assert proc.stderr
            async for raw in proc.stderr:
                line = raw.decode(errors="replace").rstrip()
                err_lines.append(line)
                if on_line and line:
                    on_line(line)
        out, _ = await asyncio.gather(proc.stdout.read(), pump())  # type: ignore[union-attr]
        rc = await proc.wait()
        return Result(rc, out.decode(errors="replace"), "\n".join(err_lines))


Sleep = Callable[[float], Awaitable[None]]


# ---------------------------------------------------------------- what-if
CHANGE_ORDER = ["Create", "Modify", "Delete", "Deploy", "NoChange", "Ignore", "Unsupported"]
CHANGE_WORDS = {"Create": "to create", "Modify": "to modify", "Delete": "to delete", "Deploy": "to deploy",
                "NoChange": "no change", "Ignore": "to ignore", "Unsupported": "unsupported"}


@dataclass
class Change:
    change_type: str
    resource_id: str

    @property
    def name(self) -> str:
        return self.resource_id.rstrip("/").rsplit("/", 1)[-1]

    @property
    def type_name(self) -> str:
        m = re.search(r"/providers/(.+)$", self.resource_id)
        if not m:
            return "Microsoft.Resources/resourceGroups" if "/resourceGroups/" in self.resource_id else ""
        segs = m.group(1).split("/")
        return "/".join([segs[0]] + segs[1::2])

    @property
    def resource_group(self) -> str:
        m = re.search(r"/resourceGroups/([^/]+)", self.resource_id, re.I)
        return m.group(1) if m else ""


@dataclass
class WhatIf:
    status: str
    changes: list[Change] = field(default_factory=list)
    error: str = ""

    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        for ch in self.changes:
            c[ch.change_type] = c.get(ch.change_type, 0) + 1
        return {k: c[k] for k in CHANGE_ORDER if k in c} | {k: v for k, v in c.items() if k not in CHANGE_ORDER}

    def summary(self) -> str:
        counts = self.counts()
        if self.error:
            return f"What-if failed: {self.error}"
        parts = [f"{counts.get(k, 0)} {CHANGE_WORDS[k]}" for k in ("Create", "Modify", "Delete")]
        rest = [f"{v} {CHANGE_WORDS.get(k, k)}" for k, v in counts.items() if k not in {"Create", "Modify", "Delete"}]
        return "Resource changes: " + ", ".join(parts + rest) + "."

    def to_dict(self) -> dict:
        return {"status": self.status, "error": self.error,
                "changes": [{"changeType": c.change_type, "resourceId": c.resource_id} for c in self.changes]}


def parse_what_if(data: str | dict) -> WhatIf:
    d = json.loads(data) if isinstance(data, str) else data
    err = d.get("error") or {}
    msg = err.get("message", "") if isinstance(err, dict) else str(err)
    if isinstance(err, dict) and err.get("details"):
        msg += " " + "; ".join(x.get("message", "") for x in err["details"] if isinstance(x, dict))
    changes = [Change(c.get("changeType", ""), c.get("resourceId", "")) for c in d.get("changes") or []]
    return WhatIf(d.get("status", ""), changes, msg.strip())


# ---------------------------------------------------------------- deployment operations
@dataclass
class Operation:
    resource_name: str
    resource_type: str
    state: str
    timestamp: str
    duration: str
    operation: str = ""
    message: str = ""
    depth: int = 0
    resource_id: str = ""

    @property
    def seconds(self) -> float:
        return iso_seconds(self.duration)

    def key(self) -> tuple:
        return (self.resource_id or self.resource_name, self.operation)


def iso_seconds(d: str) -> float:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?", d or "")
    if not m:
        return 0.0
    days, h, mi, s = (float(x) if x else 0.0 for x in m.groups())
    return days * 86400 + h * 3600 + mi * 60 + s


def pretty_seconds(s: float) -> str:
    s = int(round(s))
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


def parse_operations(items: list[dict], depth: int = 0) -> list[Operation]:
    ops = []
    for it in items or []:
        p = it.get("properties") or {}
        target = p.get("targetResource") or {}
        status = p.get("statusMessage") or {}
        msg = ""
        if isinstance(status, dict):
            e = status.get("error") or (status.get("status") if isinstance(status.get("status"), dict) else None)
            if isinstance(e, dict):
                msg = e.get("message", "")
                if e.get("details"):
                    msg += " " + "; ".join(x.get("message", "") for x in e["details"] if isinstance(x, dict))
        if not target and p.get("provisioningOperation") == "EvaluateDeploymentOutput":
            continue
        ops.append(Operation(target.get("resourceName", ""), target.get("resourceType", ""),
                             p.get("provisioningState", ""), p.get("timestamp", ""), p.get("duration", ""),
                             p.get("provisioningOperation", ""), msg.strip(), depth, target.get("id", "")))
    return ops


def nested_scope(resource_id: str) -> tuple[str, str, str] | None:
    """(subscription, resource group or "", deployment name) of a nested deployment."""
    m = re.match(r"/subscriptions/([^/]+)(?:/resourceGroups/([^/]+))?/providers/Microsoft\.Resources/deployments/"
                 r"([^/]+)$", resource_id or "", re.I)
    return (m.group(1), m.group(2) or "", m.group(3)) if m else None


def flatten_outputs(outputs: dict | None) -> dict[str, Any]:
    return {k: (v.get("value") if isinstance(v, dict) and "value" in v else v) for k, v in (outputs or {}).items()}


# ---------------------------------------------------------------- the deployer
def file_sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if Path(path).exists() else ""


def exports(text: str) -> dict[str, str]:
    """`export NAME=value` lines printed by pre-deploy.sh (meant for eval)."""
    env = {}
    for line in text.splitlines():
        m = re.match(r"^\s*export\s+([A-Z_][A-Z0-9_]*)=(.*)$", line)
        if m:
            value = shlex.split(m.group(2))[0] if m.group(2).strip() else ""
            env[m.group(1)] = value
    return env


def design_sidecar(cfg: LandingZoneConfig) -> dict:
    """What the parameter file can't hold, for the as-built document in the pipeline."""
    return {"frameworks": list(cfg.frameworks), "spokeLabels": {s.key: s.description for s in cfg.spokes},
            "githubEnvironment": cfg.github_environment, "hld": cfg.hld or {}}


class Deployer:
    def __init__(self, repo_root: Path, cfg: LandingZoneConfig, journal: Journal, runner: Runner | None = None,
                 sleep: Sleep | None = None, poll_seconds: float = 15.0) -> None:
        self.root = Path(repo_root)
        self.cfg = cfg
        self.journal = journal
        self.run = runner or Runner()
        self.sleep = sleep or asyncio.sleep
        self.poll = poll_seconds
        self.env: dict[str, str] = {}
        self.what_if: WhatIf | None = None
        self.planned_sha = ""
        self.operations: list[Operation] = []
        self.outputs: dict[str, Any] = {}
        self.deployment: dict[str, Any] = {}

    # -- files ---------------------------------------------------------------
    @property
    def param_path(self) -> Path:
        return self.root / self.cfg.param_file

    @property
    def sidecar_path(self) -> Path:
        return self.param_path.with_suffix("").with_suffix(".design.json")

    def write_parameters(self) -> Path:
        """Write environments/<env>.bicepparam and its .design.json; journal the file's hash."""
        self.param_path.parent.mkdir(exist_ok=True)
        self.param_path.write_text(bicepparam.render(self.cfg))
        self.sidecar_path.write_text(json.dumps(design_sidecar(self.cfg), indent=2) + "\n")
        self.journal.record("design", f"Wrote {self.cfg.param_file}", "success",
                            file=self.cfg.param_file, sha256=file_sha(self.param_path),
                            sidecar=str(self.sidecar_path.relative_to(self.root)))
        return self.param_path

    def parameters_current(self) -> bool:
        return self.param_path.exists() and self.param_path.read_text() == bicepparam.render(self.cfg)

    def _save(self, name: str, data: Any) -> None:
        if self.journal.directory:
            self.journal.directory.mkdir(parents=True, exist_ok=True)
            (self.journal.directory / name).write_text(json.dumps(data, indent=2, default=str) + "\n")

    async def _cmd(self, cmd: list[str], on_line: OnLine, what: str, env: dict | None = None) -> Result:
        on_line(f"$ {' '.join(shlex.quote(c) for c in cmd)}")
        res = await self.run(cmd, cwd=self.root, env={**self.env, **(env or {})}, on_line=on_line)
        if res.rc != 0:
            tail = (res.err or res.out).strip().splitlines()[-5:]
            raise DeployError(f"{what} failed (exit {res.rc}): {' '.join(tail)}")
        return res

    def _az(self, *args: str) -> list[str]:
        return ["az", *args, "--only-show-errors"]

    # -- plan ----------------------------------------------------------------
    async def plan(self, on_line: OnLine = print) -> WhatIf:
        if not self.parameters_current():
            raise DeployError(f"Write {self.cfg.param_file} first: the file on disk isn't this design.")
        rel = self.cfg.param_file
        sha = file_sha(self.param_path)
        self.journal.record("plan", "Plan started", file=rel, sha256=sha)
        try:
            res = await self._cmd(["bash", "scripts/pre-deploy.sh", rel, "--read-only"], on_line, "pre-deploy.sh --read-only")
            self.env.update(exports(res.out))
            name = f"lz-plan-{self.cfg.environment}-{sha[:8]}"
            res = await self._cmd(self._az("deployment", "sub", "what-if", "--name", name, "--location", self.cfg.location,
                                           "--template-file", "main.bicep", "--parameters", rel,
                                           "--no-pretty-print", "--output", "json"),
                                  on_line, "What-if", env={"USE_KEY_VAULT_SECRETS": "false"})
            wi = parse_what_if(res.out)
        except DeployError as err:
            self.journal.record("plan", str(err), "error")
            raise
        self.what_if, self.planned_sha = wi, sha
        self._save("what-if.json", wi.to_dict())
        kind = "error" if wi.error else ("warning" if wi.counts().get("Delete") else "success")
        self.journal.record("plan", wi.summary(), kind, counts=wi.counts(), sha256=sha)
        if wi.error:
            raise DeployError(wi.summary())
        return wi

    def can_deploy(self) -> tuple[bool, str]:
        if not self.what_if:
            return False, "Run the plan first."
        if self.what_if.error:
            return False, "The last plan failed."
        if file_sha(self.param_path) != self.planned_sha or not self.parameters_current():
            return False, "The design changed since the plan: plan again."
        return True, ""

    # -- deploy --------------------------------------------------------------
    async def deploy(self, on_line: OnLine = print, timeout_seconds: float = 4 * 3600) -> dict:
        ok, why = self.can_deploy()
        if not ok:
            raise DeployError(why)
        rel = self.cfg.param_file
        name = f"lz-{self.cfg.environment}-{self.journal.directory.name if self.journal.directory else now()}"
        name = re.sub(r"[^A-Za-z0-9_.()-]", "-", name)[:64]
        self.deployment = {"name": name, "route": "local", "started": now(), "state": "Running",
                           "subscription": self.cfg.subscription_id, "location": self.cfg.location, "file": rel,
                           "sha256": self.planned_sha}
        self.journal.record("deploy", f"Deployment {name} started", **self.deployment)
        try:
            res = await self._cmd(["bash", "scripts/pre-deploy.sh", rel], on_line, "pre-deploy.sh")
            self.env.update(exports(res.out))
            await self._cmd(self._az("deployment", "sub", "create", "--name", name, "--location", self.cfg.location,
                                     "--template-file", "main.bicep", "--parameters", rel, "--no-wait"),
                            on_line, "Starting the deployment")
            state = await self.follow(name, on_line, timeout_seconds)
        except DeployError as err:
            self.deployment.update(state="Failed", finished=now(), error=str(err))
            self.journal.record("deploy", str(err), "error", **self.deployment)
            self._save("operations.json", [o.__dict__ for o in self.operations])
            raise
        self.deployment.update(state=state, finished=now())
        self._save("operations.json", [o.__dict__ for o in self.operations])
        self._save("outputs.json", self.outputs)
        failed = [o for o in self.operations if o.state == "Failed" and o.message]
        if state != "Succeeded":
            detail = "; ".join(f"{o.resource_name}: {o.message}" for o in failed[:5])
            self.deployment["error"] = detail
            self.journal.record("deploy", f"Deployment {name} {state.lower()}" + (f": {detail}" if detail else ""),
                                "error", **self.deployment)
            raise DeployError(f"Deployment {name} {state.lower()}. {detail}".strip())
        self.journal.record("deploy", f"Deployment {name} succeeded", "success", outputs=self.outputs,
                            **self.deployment)
        return self.deployment

    async def follow(self, name: str, on_line: OnLine, timeout_seconds: float) -> str:
        waited, seen = 0.0, {}
        state = "Running"
        while True:
            res = await self._cmd(self._az("deployment", "sub", "show", "--name", name, "--output", "json"),
                                  lambda _l: None, "Reading the deployment")
            props = (json.loads(res.out or "{}").get("properties") or {})
            state = props.get("provisioningState", state)
            self.operations = await self.list_operations(name)
            for op in self.operations:
                if seen.get(op.key()) != op.state and op.resource_name:
                    seen[op.key()] = op.state
                    on_line(f"{'  ' * op.depth}{op.state:<10} {op.resource_type} {op.resource_name}")
                    if op.state in FINAL_STATES:
                        self.journal.record("deploy", f"{op.state}: {op.resource_type} {op.resource_name}",
                                            "error" if op.state == "Failed" else "info",
                                            resource=op.resource_name, type=op.resource_type, duration=op.duration,
                                            depth=op.depth, detail=op.message)
            if state in FINAL_STATES:
                self.outputs = flatten_outputs(props.get("outputs"))
                return state
            if waited >= timeout_seconds:
                raise DeployError(f"Gave up waiting after {pretty_seconds(waited)}; the deployment is still "
                                  f"{state.lower()} in Azure (az deployment sub show --name {name}).")
            await self.sleep(self.poll)
            waited += self.poll

    async def list_operations(self, name: str, subscription: str = "", group: str = "",
                              depth: int = 0) -> list[Operation]:
        if group:
            cmd = self._az("deployment", "operation", "group", "list", "--resource-group", group, "--name", name,
                           "--subscription", subscription, "--output", "json")
        else:
            cmd = self._az("deployment", "operation", "sub", "list", "--name", name, "--output", "json",
                           *(["--subscription", subscription] if subscription else []))
        res = await self.run(cmd, cwd=self.root, env=self.env)
        if res.rc != 0:
            return []
        ops = parse_operations(json.loads(res.out or "[]"), depth)
        out: list[Operation] = []
        for op in ops:
            out.append(op)
            scope = nested_scope(op.resource_id) if op.resource_type == "Microsoft.Resources/deployments" else None
            if scope and depth < 3:
                out += await self.list_operations(scope[2], scope[0], scope[1], depth + 1)
        return out

    # -- pipeline ------------------------------------------------------------
    async def _git(self, args: list[str], on_line: OnLine, what: str, env: dict | None = None) -> str:
        return (await self._cmd(["git", *args], on_line, what, env)).out.strip()

    async def main_has_design(self, on_line: OnLine = print) -> bool:
        """Whether origin/main holds this design's parameter file (so dispatching deploys it)."""
        await self._git(["fetch", "--quiet", "origin", "main"], on_line, "git fetch")
        res = await self.run(["git", "show", f"origin/main:{self.cfg.param_file}"], cwd=self.root, env=self.env)
        return res.rc == 0 and res.out == bicepparam.render(self.cfg)

    async def propose(self, on_line: OnLine = print) -> dict:
        """Commit the parameter file (and .design.json) to a new branch off origin/main and open a pull request."""
        if not self.cfg.github_repo:
            raise DeployError("Set the GitHub repository (Export tab) first.")
        if not self.parameters_current():
            raise DeployError(f"Write {self.cfg.param_file} first.")
        branch = f"lz/{self.cfg.github_environment}-{self.journal.directory.name if self.journal.directory else 'design'}"
        await self._git(["fetch", "--quiet", "origin", "main"], on_line, "git fetch")
        index = self.root / ".git" / f"lz-designer-index-{os.getpid()}"
        env = {"GIT_INDEX_FILE": str(index)}
        try:
            await self._git(["read-tree", "origin/main"], on_line, "git read-tree", env)
            for path in (self.param_path, self.sidecar_path):
                blob = await self._git(["hash-object", "-w", str(path)], on_line, "git hash-object")
                rel = str(path.relative_to(self.root))
                await self._git(["update-index", "--add", "--cacheinfo", f"100644,{blob},{rel}"], on_line,
                                "git update-index", env)
            tree = await self._git(["write-tree"], on_line, "git write-tree", env)
            message = (f"Landing zone {self.cfg.org_prefix}-{self.cfg.environment}: update {self.cfg.param_file}\n\n"
                       "Written by the Landing Zone Designer" +
                       (f" from {self.cfg.hld.get('document', {}).get('name')}." if self.cfg.hld else "."))
            commit = await self._git(["commit-tree", tree, "-p", "origin/main", "-m", message], on_line,
                                     "git commit-tree")
        finally:
            index.unlink(missing_ok=True)
        await self._git(["push", "origin", f"{commit}:refs/heads/{branch}"], on_line, "git push")
        body = (f"Parameter file for the `{self.cfg.github_environment}` landing zone, written by the Landing Zone "
                "Designer. The what-if runs on this pull request; after merge, the deployment waits for approval "
                "on the GitHub environment.")
        if self.cfg.hld:
            doc = self.cfg.hld.get("document", {})
            body += f"\n\nSource HLD: {doc.get('title') or doc.get('name')} (version {doc.get('version') or '–'})."
        res = await self._cmd(["gh", "api", "-X", "POST", f"repos/{self.cfg.github_repo}/pulls",
                               "-f", f"title=Landing zone {self.cfg.org_prefix}-{self.cfg.environment}: "
                                     f"{self.cfg.param_file}",
                               "-f", f"head={branch}", "-f", "base=main", "-f", f"body={body}"],
                              on_line, "Opening the pull request")
        pr = json.loads(res.out or "{}")
        info = {"branch": branch, "commit": commit, "url": pr.get("html_url", ""), "number": pr.get("number")}
        self.journal.record("pipeline", f"Pull request opened: {info['url']}", "success", **info)
        return info

    async def dispatch(self, on_line: OnLine = print, timeout_seconds: float = 6 * 3600) -> dict:
        """Run deploy.yml on main and follow it until it finishes (approval waits included)."""
        repo = self.cfg.github_repo
        if not repo:
            raise DeployError("Set the GitHub repository (Export tab) first.")
        if not await self.main_has_design(on_line):
            raise DeployError(f"main doesn't hold this design's {self.cfg.param_file} yet: open a pull request "
                              "(Propose) and merge it first.")
        started = now()
        await self._cmd(["gh", "api", "-X", "POST", f"repos/{repo}/actions/workflows/deploy.yml/dispatches",
                         "-f", "ref=main"], on_line, "Starting deploy.yml")
        self.journal.record("pipeline", "deploy.yml dispatched on main", repo=repo)
        run: dict = {}
        waited = 0.0
        while waited < timeout_seconds:
            await self.sleep(self.poll)
            waited += self.poll
            res = await self.run(["gh", "api", f"repos/{repo}/actions/workflows/deploy.yml/runs"
                                  "?event=workflow_dispatch&branch=main&per_page=5"], cwd=self.root, env=self.env)
            if res.rc != 0:
                continue
            runs = [r for r in json.loads(res.out or "{}").get("workflow_runs", []) if r.get("created_at", "") >= started[:19]]
            if not runs:
                continue
            latest = runs[0]
            if latest.get("status") != run.get("status"):
                on_line(f"deploy.yml run {latest.get('id')}: {latest.get('status')}")
                self.journal.record("pipeline", f"Run {latest.get('id')} {latest.get('status')}",
                                    url=latest.get("html_url", ""), status=latest.get("status"))
            run = latest
            if run.get("status") == "completed":
                ok = run.get("conclusion") == "success"
                self.journal.record("pipeline", f"Run {run.get('id')} {run.get('conclusion')}",
                                    "success" if ok else "error", url=run.get("html_url", ""),
                                    conclusion=run.get("conclusion"))
                self.deployment = {"name": f"lz-{str(run.get('head_sha', ''))[:12]}", "route": "pipeline",
                                   "state": "Succeeded" if ok else "Failed", "url": run.get("html_url", ""),
                                   "started": started, "finished": now()}
                if not ok:
                    raise DeployError(f"deploy.yml {run.get('conclusion')}: {run.get('html_url', '')}")
                return run
        raise DeployError("Gave up waiting for deploy.yml; it's still running on GitHub.")


# ---------------------------------------------------------------- command line (used by deploy.yml)
def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="Deployment helpers for the pipeline.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("summary", help="Markdown summary of a what-if JSON file (for $GITHUB_STEP_SUMMARY)")
    s.add_argument("what_if")
    s.add_argument("--title", default="What-if")
    o = sub.add_parser("operations", help="every operation of a subscription deployment, nested modules included")
    o.add_argument("--name", required=True)
    o.add_argument("--subscription", default="")
    a = ap.parse_args(argv)
    if a.cmd == "summary":
        wi = parse_what_if(Path(a.what_if).read_text())
        lines = [f"### {a.title}", "", wi.summary(), ""]
        changes = [c for c in wi.changes if c.change_type not in ("NoChange", "Ignore")]
        if changes:
            lines += ["<details><summary>Changes</summary>", "", "| Change | Type | Name | Resource group |",
                      "|---|---|---|---|"]
            lines += [f"| {c.change_type} | {c.type_name} | {c.name} | {c.resource_group or '–'} |" for c in changes]
            lines += ["", "</details>"]
        print("\n".join(lines))
        return 1 if wi.error else 0
    root = Path(__file__).resolve().parents[2]
    d = Deployer(root, LandingZoneConfig(), Journal())
    ops = asyncio.run(d.list_operations(a.name, a.subscription))
    json.dump([op.__dict__ for op in ops], sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
