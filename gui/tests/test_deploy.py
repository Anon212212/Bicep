"""Plan, deploy and pipeline routes, driven by a scripted runner (no Azure, no GitHub)."""

import asyncio
import json

import pytest

from lzdesigner import bicepparam, deploy
from lzdesigner.deploy import DeployError, Deployer, Result
from lzdesigner.journal import Journal, load

SUB = "00000000-0000-0000-0000-000000000000"


def op(name, rtype, state, duration="PT10S", rid="", message=""):
    p = {"provisioningState": state, "timestamp": "2026-12-11T10:00:00Z", "duration": duration,
         "provisioningOperation": "Create", "targetResource": {"resourceName": name, "resourceType": rtype, "id": rid}}
    if message:
        p["statusMessage"] = {"error": {"code": "X", "message": message}}
    return {"properties": p}


class FakeRunner:
    """Answers commands by their first words; records every call."""

    def __init__(self, script):
        self.script = script          # list of (prefix tuple, Result | callable(cmd) -> Result)
        self.calls = []

    async def __call__(self, cmd, *, cwd, env=None, on_line=None):
        self.calls.append((cmd, dict(env or {})))
        for prefix, answer in self.script:
            head = cmd[:len(prefix)]
            if len(head) == len(prefix) and all(c == q or (i == len(prefix) - 1 and c.startswith(q))
                                                for i, (c, q) in enumerate(zip(head, prefix))):
                res = answer(cmd) if callable(answer) else answer
                if on_line and res.err:
                    for line in res.err.splitlines():
                        on_line(line)
                return res
        raise AssertionError(f"unexpected command: {cmd}")

    def ran(self, *prefix):
        return [c for c, _ in self.calls if tuple(c[:len(prefix)]) == prefix]


async def no_sleep(_):
    return None


WHAT_IF = json.dumps({"status": "Succeeded", "changes": [
    {"changeType": "Create", "resourceId": f"/subscriptions/{SUB}/resourceGroups/rg-contoso-connectivity-prod-neu"},
    {"changeType": "Create", "resourceId": f"/subscriptions/{SUB}/resourceGroups/rg-contoso-connectivity-prod-neu/"
                                           "providers/Microsoft.Network/virtualNetworks/vnet-contoso-hub-prod-neu"},
    {"changeType": "NoChange", "resourceId": f"/subscriptions/{SUB}/resourceGroups/NetworkWatcherRG"}]})


def script(states=("Running", "Succeeded"), what_if=WHAT_IF, fail_module=False):
    shows = iter(states)
    hub = op("hub", "Microsoft.Resources/deployments", "Failed" if fail_module else "Succeeded",
             rid=f"/subscriptions/{SUB}/resourceGroups/rg-hub/providers/Microsoft.Resources/deployments/hub")
    inner = op("vnet-contoso-hub-prod-neu", "Microsoft.Network/virtualNetworks",
               "Failed" if fail_module else "Succeeded", message="Quota exceeded" if fail_module else "")

    def show(_cmd):
        state = next(shows, states[-1])
        props = {"provisioningState": state}
        if state == "Succeeded":
            props["outputs"] = {"hubVnetId": {"type": "String", "value": "/subscriptions/x/vnet"}}
        return Result(0, json.dumps({"properties": props}))
    return [
        (("bash", "scripts/pre-deploy.sh"), Result(0, "export NVA_VIP_NODE_INDEX=1\n", "== Key Vault kv-x\n   exists")),
        (("az", "deployment", "sub", "what-if"), Result(0, what_if)),
        (("az", "deployment", "sub", "create"), Result(0, "")),
        (("az", "deployment", "sub", "show"), show),
        (("az", "deployment", "operation", "sub", "list"), Result(0, json.dumps([hub]))),
        (("az", "deployment", "operation", "group", "list"), Result(0, json.dumps([inner]))),
    ]


@pytest.fixture
def setup(cfg, tmp_path):
    (tmp_path / "environments").mkdir()
    journal = Journal(tmp_path / "docs/deployments/production/run1")

    def make(runner):
        return Deployer(tmp_path, cfg, journal, runner=runner, sleep=no_sleep, poll_seconds=1)
    return make, journal, tmp_path


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- parsing
def test_what_if_parsing_and_summary():
    wi = deploy.parse_what_if(WHAT_IF)
    assert wi.counts() == {"Create": 2, "NoChange": 1}
    assert wi.summary() == "Resource changes: 2 to create, 0 to modify, 0 to delete, 1 no change."
    vnet = wi.changes[1]
    assert (vnet.type_name, vnet.name, vnet.resource_group) == \
        ("Microsoft.Network/virtualNetworks", "vnet-contoso-hub-prod-neu", "rg-contoso-connectivity-prod-neu")
    assert wi.changes[0].type_name == "Microsoft.Resources/resourceGroups"


def test_what_if_error_is_reported():
    wi = deploy.parse_what_if({"status": "Failed", "error": {"message": "Validation failed",
                                                           "details": [{"message": "Quota"}]}})
    assert wi.summary() == "What-if failed: Validation failed Quota"


def test_operations_and_durations():
    ops = deploy.parse_operations([op("a", "T", "Succeeded", "PT1M2.6S"),
                                   {"properties": {"provisioningOperation": "EvaluateDeploymentOutput"}}])
    assert len(ops) == 1 and ops[0].seconds == pytest.approx(62.6)
    assert deploy.pretty_seconds(62.6) == "1 min 03 s" and deploy.pretty_seconds(9) == "9 s"
    assert deploy.nested_scope(f"/subscriptions/{SUB}/resourceGroups/rg/providers/Microsoft.Resources/deployments/d") \
        == (SUB, "rg", "d")
    assert deploy.nested_scope(f"/subscriptions/{SUB}/providers/Microsoft.Resources/deployments/d") == (SUB, "", "d")


def test_exports_from_pre_deploy():
    assert deploy.exports("noise\nexport NVA_VIP_NODE_INDEX=1\nexport X='a b'\n") == \
        {"NVA_VIP_NODE_INDEX": "1", "X": "a b"}


# ---------------------------------------------------------------- local route
def test_plan_needs_the_parameter_file(setup):
    make, _, _ = setup
    with pytest.raises(DeployError, match="Write environments/production.bicepparam first"):
        run(make(FakeRunner(script())).plan(lambda _l: None))


def test_plan_then_deploy(setup):
    make, journal, root = setup
    runner = FakeRunner(script())
    d = make(runner)
    d.write_parameters()
    assert (root / "environments/production.bicepparam").read_text() == bicepparam.render(d.cfg)
    side = json.loads((root / "environments/production.design.json").read_text())
    assert side["frameworks"] == ["WAF"] and side["spokeLabels"]["prod"] == "Production"

    lines = []
    wi = run(d.plan(lines.append))
    assert wi.counts()["Create"] == 2
    pre, what_if = runner.ran("bash"), runner.ran("az", "deployment", "sub", "what-if")
    assert pre[0][-1] == "--read-only"
    env = runner.calls[1][1]
    assert env["USE_KEY_VAULT_SECRETS"] == "false" and env["NVA_VIP_NODE_INDEX"] == "1"
    assert "--no-pretty-print" in what_if[0]
    assert any("Key Vault kv-x" in x for x in lines)
    assert d.can_deploy() == (True, "")

    result = run(d.deploy(lines.append))
    assert result["state"] == "Succeeded"
    create = runner.ran("az", "deployment", "sub", "create")[0]
    assert "--no-wait" in create and create[create.index("--name") + 1] == "lz-prod-run1"
    assert runner.ran("bash")[1] == ["bash", "scripts/pre-deploy.sh", "environments/production.bicepparam"]
    assert d.outputs == {"hubVnetId": "/subscriptions/x/vnet"}
    assert [(o.resource_name, o.depth) for o in d.operations] == [("hub", 0), ("vnet-contoso-hub-prod-neu", 1)]

    events = load(journal.path)
    stages = [(e.stage, e.kind) for e in events]
    assert ("design", "success") in stages and ("plan", "success") in stages and ("deploy", "success") in stages
    assert any(e.data.get("resource") == "vnet-contoso-hub-prod-neu" for e in events)
    for name in ("what-if.json", "operations.json", "outputs.json"):
        assert (journal.directory / name).exists()


def test_design_change_after_plan_blocks_deploy(setup):
    make, _, _ = setup
    d = make(FakeRunner(script()))
    d.write_parameters()
    run(d.plan(lambda _l: None))
    d.cfg.bastion_sku = "Premium"
    ok, why = d.can_deploy()
    assert not ok and "plan again" in why
    with pytest.raises(DeployError, match="plan again"):
        run(d.deploy(lambda _l: None))


def test_failed_what_if(setup):
    make, journal, _ = setup
    d = make(FakeRunner(script(what_if=json.dumps({"status": "Failed", "error": {"message": "InvalidTemplate"}}))))
    d.write_parameters()
    with pytest.raises(DeployError, match="InvalidTemplate"):
        run(d.plan(lambda _l: None))
    assert d.can_deploy()[0] is False
    assert journal.last("plan").kind == "error"


def test_failed_deployment_is_recorded_with_the_reason(setup):
    make, journal, _ = setup
    d = make(FakeRunner(script(states=("Running", "Failed"), fail_module=True)))
    d.write_parameters()
    run(d.plan(lambda _l: None))
    with pytest.raises(DeployError, match="Quota exceeded"):
        run(d.deploy(lambda _l: None))
    assert d.deployment["state"] == "Failed"
    assert journal.last("deploy").kind == "error"
    assert (journal.directory / "operations.json").exists()


def test_command_failure_stops_the_plan(setup):
    make, journal, _ = setup
    d = make(FakeRunner([(("bash",), Result(1, "", "pre-deploy: secret missing"))]))
    d.write_parameters()
    with pytest.raises(DeployError, match="secret missing"):
        run(d.plan(lambda _l: None))
    assert journal.last("plan").kind == "error"


def test_timeout_leaves_the_deployment_running(setup):
    make, _, _ = setup
    d = make(FakeRunner(script(states=("Running",))))
    d.write_parameters()
    run(d.plan(lambda _l: None))
    with pytest.raises(DeployError, match="still running"):
        run(d.deploy(lambda _l: None, timeout_seconds=3))


# ---------------------------------------------------------------- pipeline route
def git_script(main_text=""):
    return [
        (("git", "fetch"), Result(0, "")),
        (("git", "show"), Result(0 if main_text else 128, main_text)),
        (("git", "read-tree"), Result(0, "")),
        (("git", "hash-object"), Result(0, "abc123\n")),
        (("git", "update-index"), Result(0, "")),
        (("git", "write-tree"), Result(0, "tree1\n")),
        (("git", "commit-tree"), Result(0, "commit1\n")),
        (("git", "push"), Result(0, "")),
        (("gh", "api", "-X", "POST"), lambda cmd: Result(0, json.dumps(
            {"html_url": "https://github.com/o/r/pull/7", "number": 7} if cmd[4].endswith("/pulls") else {}))),
    ]


def test_propose_commits_without_touching_the_working_tree(setup):
    make, journal, _ = setup
    runner = FakeRunner(git_script())
    d = make(runner)
    d.cfg.github_repo = "o/r"
    d.write_parameters()
    info = run(d.propose(lambda _l: None))
    assert info["url"] == "https://github.com/o/r/pull/7" and info["branch"] == "lz/production-run1"
    cmds = [c[1] for c, _ in runner.calls if c[0] == "git"]
    assert "checkout" not in cmds and "switch" not in cmds and "commit" not in cmds
    idx_env = [e for c, e in runner.calls if c[:2] == ["git", "update-index"]]
    assert all("GIT_INDEX_FILE" in e for e in idx_env) and len(idx_env) == 2
    push = runner.ran("git", "push")[0]
    assert push[-1] == "commit1:refs/heads/lz/production-run1"
    pr = runner.ran("gh", "api", "-X", "POST")[0]
    assert "base=main" in pr and "head=lz/production-run1" in pr
    assert journal.last("pipeline").data["number"] == 7


def test_propose_needs_a_repository(setup):
    make, _, _ = setup
    d = make(FakeRunner([]))
    d.write_parameters()
    with pytest.raises(DeployError, match="GitHub repository"):
        run(d.propose(lambda _l: None))


def test_dispatch_requires_the_design_on_main(setup):
    make, _, _ = setup
    d = make(FakeRunner(git_script(main_text="something else")))
    d.cfg.github_repo = "o/r"
    d.write_parameters()
    with pytest.raises(DeployError, match="open a pull request"):
        run(d.dispatch(lambda _l: None))


def test_dispatch_follows_the_run(setup):
    make, journal, _ = setup
    runs = iter([{"workflow_runs": []},
                 {"workflow_runs": [{"id": 9, "status": "waiting", "created_at": "2999-01-01T00:00:00Z"}]},
                 {"workflow_runs": [{"id": 9, "status": "completed", "conclusion": "success", "head_sha": "abcdef123456789",
                                     "html_url": "https://github.com/o/r/actions/runs/9",
                                     "created_at": "2999-01-01T00:00:00Z"}]}])
    d = make(None)
    text = bicepparam.render(d.cfg)
    runner = FakeRunner(git_script(main_text=text) +
                        [(("gh", "api", "repos/o/r/actions/workflows/deploy.yml/runs"),
                          lambda _c: Result(0, json.dumps(next(runs))))])
    d.run = runner
    d.cfg.github_repo = "o/r"
    d.write_parameters()
    result = run(d.dispatch(lambda _l: None))
    assert result["conclusion"] == "success"
    dispatch = runner.ran("gh", "api", "-X", "POST")[0]
    assert dispatch[4] == "repos/o/r/actions/workflows/deploy.yml/dispatches" and "ref=main" in dispatch
    assert d.deployment["url"].endswith("/runs/9") and d.deployment["state"] == "Succeeded"
    assert [e.data.get("status") for e in journal.events if e.stage == "pipeline" and "status" in e.data] == \
        ["waiting", "completed"]


# ---------------------------------------------------------------- command line
def test_summary_cli(tmp_path, capsys):
    f = tmp_path / "w.json"
    f.write_text(WHAT_IF)
    assert deploy.main(["summary", str(f), "--title", "Deploying"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("### Deploying") and "| Create | Microsoft.Network/virtualNetworks |" in out
    assert "NetworkWatcherRG" not in out
