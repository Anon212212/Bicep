"""The as-built document: content, traceability, rendering, and the pipeline's command line."""

import json
import subprocess
import sys

import pytest

from conftest import ROOT, VALID_KEY, needs_bicep
from lzdesigner import asbuilt, bicepparam, hld
from lzdesigner.deploy import design_sidecar, parse_operations, parse_what_if
from lzdesigner.journal import Journal

SAMPLE = ROOT / "docs/examples/hld-fabrikam.md"


def from_sample(**kw):
    cfg, _ = hld.apply(hld.import_document(SAMPLE.name, SAMPLE.read_bytes()), **kw)
    cfg.nva_admin_ssh_public_key = VALID_KEY
    return cfg


def titles(doc):
    return [s.title for s in doc.sections]


def section(doc, title):
    return next(s for s in doc.sections if s.title == title)


def test_design_document_before_deployment(cfg):
    doc = asbuilt.build(cfg)
    assert doc.title.endswith("– design")
    assert "Traceability to the HLD" not in titles(doc)          # no HLD imported
    assert {"Document control", "Summary", "Architecture", "Address plan", "Configuration", "Compliance",
            "Estimated monthly cost", "Operating notes"} <= set(titles(doc))
    assert "Change plan (what-if)" not in titles(doc) and "Outputs" not in titles(doc)


def test_traceability_and_deviations():
    cfg = from_sample(skip={"bastionSku"})
    cfg.nva_size = "Standard_D16s_v5"
    doc = asbuilt.build(cfg)
    md = asbuilt.markdown(doc)
    assert "Fabrikam Azure Landing Zone – High-level design – version 1.2" in md
    devs = {r[0]: r[3] for r in section(doc, "Deviations from the HLD").blocks[0].rows}
    assert devs == {"Bastion SKU": "Rejected in the HLD review",
                    "Firewall VM size": "Changed in the designer after the HLD import"}
    trace = section(doc, "Traceability to the HLD").blocks[1]
    spoke = next(r for r in trace.rows if r[2] == "Spoke data")
    assert spoke[5] == hld.AS_DESIGNED and "vnet-fabrikam-data-prod-weu" in spoke[6]
    gaps = section(doc, "Open HLD requirements").blocks[1].rows
    assert len(gaps) == 5 and any("ExpressRoute" in r[0] for r in gaps)


def test_compliance_override_is_named_as_the_reason():
    ext = hld.import_document("x.md", b"| Setting | Value |\n|---|---|\n| Compliance frameworks | DORA |\n"
                                      b"| Log retention (days) | 30 |\n")
    cfg, _ = hld.apply(ext)
    devs = {r[0]: r[3] for r in section(asbuilt.build(cfg), "Deviations from the HLD").blocks[0].rows}
    assert devs["Log retention (days)"].startswith("Compliance baseline")


def test_compliant_change_is_not_blamed_on_compliance():
    cfg = from_sample()
    cfg.log_retention_days = 400
    devs = {r[0]: r[3] for r in section(asbuilt.build(cfg), "Deviations from the HLD").blocks[0].rows}
    assert devs["Log retention (days)"] == "Changed in the designer after the HLD import"


def test_as_built_after_deployment(cfg, tmp_path):
    journal = Journal(tmp_path / "run")
    journal.record("plan", "Resource changes: 1 to create.", "success")
    journal.record("deploy", "Succeeded: Microsoft.Network/virtualNetworks vnet-a", resource="vnet-a")
    journal.record("deploy", "Deployment lz-prod-1 succeeded", "success")
    wi = parse_what_if({"status": "Succeeded", "changes": [
        {"changeType": "Create", "resourceId": "/subscriptions/s/resourceGroups/rg/providers/Microsoft.Network/"
                                               "virtualNetworks/vnet-a"}]})
    ops = parse_operations([{"properties": {"provisioningState": "Succeeded", "duration": "PT2M",
                                            "targetResource": {"resourceName": "vnet-a",
                                                               "resourceType": "Microsoft.Network/virtualNetworks"}}}])
    doc = asbuilt.build(cfg, events=journal.events, what_if=wi, operations=ops,
                        outputs={"dnsResolverInboundIp": "10.145.0.164"},
                        deployment={"name": "lz-prod-1", "route": "local", "state": "Succeeded"})
    assert doc.title.endswith("– as-built")
    md = asbuilt.markdown(doc)
    assert "Resource changes: 1 to create, 0 to modify, 0 to delete." in md
    assert "| vnet-a | Microsoft.Network/virtualNetworks | Succeeded | 2 min 00 s |" in md
    assert "| dnsResolverInboundIp | 10.145.0.164 |" in md
    record = section(doc, "Deployment record").blocks[1]
    assert [r[3] for r in record.rows] == ["Resource changes: 1 to create.", "Deployment lz-prod-1 succeeded"]


def test_ssh_key_is_shortened(cfg):
    md = asbuilt.markdown(asbuilt.build(cfg))
    assert VALID_KEY not in md and VALID_KEY[:24] in md


def test_markdown_tables_escape_pipes(cfg):
    doc = asbuilt.Document("t", "s", [asbuilt.Section("x", [asbuilt.Table(["a"], [["one | two"]])])])
    assert "| one \\| two |" in asbuilt.markdown(doc)


def test_bundle(tmp_path):
    pytest.importorskip("docx")
    cfg = from_sample()
    paths = asbuilt.write_bundle(tmp_path, cfg)
    names = sorted(p.name for p in paths)
    assert names == sorted(["architecture.svg", "architecture.drawio.svg", "compliance-report.md",
                            "parameters.bicepparam", "landingzone.json", "as-built.md", "as-built.docx"])
    from docx import Document
    word = Document(str(tmp_path / "as-built.docx"))
    text = "\n".join(p.text for p in word.paragraphs)
    assert "Traceability to the HLD" in text and len(word.tables) > 10
    assert (tmp_path / "parameters.bicepparam").read_text() == bicepparam.render(cfg)


@needs_bicep
def test_pipeline_cli_rebuilds_the_design_from_the_parameter_file(param_file, tmp_path):
    cfg = from_sample()
    path = param_file(bicepparam.render(cfg))
    side = path.with_suffix("").with_suffix(".design.json")
    side.write_text(json.dumps(design_sidecar(cfg)))
    try:
        wi = tmp_path / "what-if.json"
        wi.write_text(json.dumps({"status": "Succeeded", "changes": []}))
        out = tmp_path / "as-built"
        proc = subprocess.run([sys.executable, "-m", "lzdesigner.asbuilt", "--params", str(path),
                               "--what-if", str(wi), "--outputs", str(tmp_path / "missing.json"),
                               "--deployment-name", "lz-abc", "--state", "Succeeded",
                               "--run-url", "https://github.com/o/r/actions/runs/1", "--out", str(out)],
                              capture_output=True, text=True, cwd=ROOT / "gui", timeout=300)
        assert proc.returncode == 0, proc.stderr
        md = (out / "as-built.md").read_text()
        assert "– as-built" in md and "https://github.com/o/r/actions/runs/1" in md
        assert "Fabrikam Azure Landing Zone" in md            # HLD trace came through .design.json
        rebuilt = json.loads((out / "landingzone.json").read_text())
        assert rebuilt["frameworks"] == ["WAF", "NIS2", "DORA"]
        assert [s["description"] for s in rebuilt["spokes"]][-1] == "Reporting databases"
        statuses = [r.status for r in hld.trace(type(cfg).from_json((out / "landingzone.json").read_text()))]
        assert statuses and all(s == hld.AS_DESIGNED for s in statuses), statuses
    finally:
        side.unlink(missing_ok=True)
