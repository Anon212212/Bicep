"""The workbench behind the MCP server: the designer's rules for an AI assistant."""

import asyncio
import shutil

import pytest

from conftest import ROOT, VALID_KEY
from lzdesigner import hld
from lzdesigner.demo import DemoRunner
from lzdesigner.workbench import Workbench, WorkbenchError
from test_hld_ai import answer_from

SUBSCRIPTIONS = {"subscription_id": "00000000-0000-0000-0000-000000000000",
                 "identity_subscription_id": "11111111-1111-1111-1111-111111111111",
                 "shared_services_subscription_id": "44444444-4444-4444-4444-444444444444",
                 "production_subscription_id": "55555555-5555-5555-5555-555555555555",
                 "avd_subscription_id": "66666666-6666-6666-6666-666666666666"}
COMPLETE = {**SUBSCRIPTIONS, "owner": "platform@contoso.com", "cost_center": "CC-1", "nva_admin_ssh_public_key": VALID_KEY}


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "environments").mkdir(parents=True)
    shutil.copytree(ROOT / "docs" / "examples", root / "docs" / "examples")
    return root


@pytest.fixture
def bench(repo):
    return Workbench(repo, runner=DemoRunner())


def test_describe_options_lists_every_setting_and_the_choices(bench):
    out = bench.describe_options()
    fields = {r["field"] for s in out["sections"] for r in s["settings"]} | {h["field"] for h in out["designer_helpers"]}
    assert {"org_prefix", "spokes", "nva_vendor", "frameworks", "network_base"} <= fields
    assert "hld" not in fields
    assert set(out["choices"]["nva_vendor"]) == {"linux", "fortigate", "sonicwall", "paloalto", "pfsense"}
    assert "northeurope" in out["choices"]["location"]


def test_update_design_reports_changes_side_effects_and_next_step(bench):
    out = bench.update_design({"org_prefix": "fabrikam", "nva_vendor": "fortigate"})
    assert out["changed"]["org_prefix"] == {"from": "contoso", "to": "fabrikam"}
    assert "nva_size" in out["also_changed"]                      # vendors need 4 vCPUs
    assert bench.cfg.nva_size == "Standard_D4s_v5"
    assert out["next_step"].startswith("Fix the input issues")
    assert {"owner", "nva_admin_ssh_public_key"} <= {i["field"] for i in out["input_issues"]}


def test_required_controls_cannot_be_switched_off(bench):
    bench.update_design({"frameworks": ["WAF", "NIS2"]})
    out = bench.update_design({"log_retention_days": 30})
    refused = {r["field"]: r for r in out["refused"]}
    assert refused["log_retention_days"]["kept"] == 365
    assert "NIS2" in refused["log_retention_days"]["reason"]
    assert bench.cfg.log_retention_days == 365


@pytest.mark.parametrize("changes, match", [
    ({"bogus": 1}, "Unknown setting"),
    ({"hld": {}}, "HLD trace"),
    ({"nva_vendor": "acme"}, "nva_vendor must be"),
    ({"location": "mars"}, "location must be"),
    ({"spokes": "not a list"}, "wrong shape"),
    ({}, "Send the changes"),
])
def test_bad_changes_are_refused_with_a_reason(bench, changes, match):
    before = bench.cfg.to_json()
    with pytest.raises(WorkbenchError, match=match):
        bench.update_design(changes)
    assert bench.cfg.to_json() == before


def test_parameter_file_needs_a_clean_design_and_consent_to_overwrite(bench, repo):
    with pytest.raises(WorkbenchError, match="fix the input issues"):
        bench.write_parameter_file()
    bench.update_design(COMPLETE)
    (repo / "environments" / "production.bicepparam").write_text("// another design\n")
    with pytest.raises(WorkbenchError, match="overwrite=true"):
        bench.write_parameter_file()
    out = bench.write_parameter_file(overwrite=True)
    assert out["written"] == ["environments/production.bicepparam", "environments/production.design.json"]
    assert bench.check()["written"]
    assert bench.write_parameter_file()                          # the same design again: no question


def test_template_hld_to_document_in_one_run(bench, repo):
    read = bench.read_hld("docs/examples/hld-fabrikam.md")
    assert len(read["decisions"]) > 30 and all(d["quote"] for d in read["decisions"])
    assert any("ExpressRoute" in g["requirement"] for g in read["open_requirements"])
    applied = bench.apply_hld_reading(reject=["bastionSku"])
    assert any("ExpressRoute" in g for g in applied["open_requirements"])
    bench.update_design({"nva_admin_ssh_public_key": VALID_KEY})
    assert bench.check()["next_step"].startswith("Write")
    bench.write_parameter_file()
    plan = asyncio.run(bench.plan())
    assert plan["counts"] == {"Create": 5, "Modify": 1}
    pr = asyncio.run(bench.propose_pull_request("contoso/landing-zone"))
    assert pr["url"].endswith("/pull/42")
    assert bench.check()["next_step"].startswith("Write the design document")
    doc = bench.write_document()
    run = bench.deployer.journal.directory
    assert all(f.startswith(str(run.relative_to(repo))) for f in doc["files"])
    stages = [e.stage for e in bench.deployer.journal.events]
    assert stages.index("hld") < stages.index("design") < stages.index("plan") < stages.index("pipeline") \
        < stages.index("document")
    md = (run / "as-built.md").read_text()
    assert "ExpressRoute" in md and "Rejected in the HLD review" in md


def test_assistant_reading_goes_through_the_same_checks(bench):
    guide = bench.hld_reading_guide()
    assert "settings" in guide["answer_schema"]["properties"]
    sample = ROOT / "docs/examples/hld-fabrikam.md"
    answer = answer_from(hld.parse_blocks(hld.read_document(sample.name, sample.read_bytes())))
    out = bench.record_hld_reading("docs/examples/hld-fabrikam-prose.md", answer, reader="Claude in Cowork")
    assert out["document"]["provider"] == "assistant" and out["document"]["model"] == "Claude in Cowork"
    template = bench.read_hld("docs/examples/hld-fabrikam.md")
    assert {d["param"] for d in out["decisions"]} == {d["param"] for d in template["decisions"]}
    with pytest.raises(WorkbenchError, match="settings must be a list"):
        bench.record_hld_reading("docs/examples/hld-fabrikam-prose.md", {"settings": "nope"})
    with pytest.raises(WorkbenchError, match=r"settings\[0\].source is missing"):
        bench.record_hld_reading("docs/examples/hld-fabrikam-prose.md", {"settings": [{"key": "location", "value": "x"}]})
    minimal = {"settings": [dict(answer["settings"][0])]}           # empty lists left out
    assert len(bench.record_hld_reading("docs/examples/hld-fabrikam-prose.md", minimal)["decisions"]) == 1


def test_renaming_the_environment_starts_a_run_and_keeps_the_hld(bench, repo):
    bench.read_hld("docs/examples/hld-fabrikam.md")
    bench.apply_hld_reading()
    first = bench.deployer.journal.directory
    bench.update_design({"nva_admin_ssh_public_key": VALID_KEY, "github_environment": "staging"})
    bench.write_parameter_file()
    assert bench.deployer.journal.directory.parent.name == "staging" != first.parent.name
    assert [e.stage for e in bench.deployer.journal.events][:2] == ["hld", "design"]


def test_files_outside_the_repository_are_refused(bench, tmp_path):
    outside = tmp_path / "secret.md"
    outside.write_text("x")
    with pytest.raises(WorkbenchError, match="outside the repository"):
        bench.read_hld(str(outside))
    with pytest.raises(WorkbenchError, match="outside the repository"):
        bench.read_hld("../secret.md")


def test_apply_needs_a_reading_and_known_rejections(bench):
    with pytest.raises(WorkbenchError, match="Read an HLD first"):
        bench.apply_hld_reading()
    bench.read_hld("docs/examples/hld-fabrikam.md")
    with pytest.raises(WorkbenchError, match="No such decision"):
        bench.apply_hld_reading(reject=["nope"])


def test_no_deploy_step(bench):
    assert not any(hasattr(bench, n) for n in ("deploy", "dispatch", "run_pipeline"))
