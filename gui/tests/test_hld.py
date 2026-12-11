"""HLD import: documents → decisions → a design main.bicep accepts, with traceability."""

import subprocess
import sys

import pytest

from conftest import ROOT, VALID_KEY, needs_bicep
from lzdesigner import bicepparam, hld
from lzdesigner.model import LandingZoneConfig
from lzdesigner.validation import validate

SAMPLE = ROOT / "docs/examples/hld-fabrikam.md"
TEMPLATE = ROOT / hld.TEMPLATE_PATH


def sample():
    return hld.import_document(SAMPLE.name, SAMPLE.read_bytes())


def md(text: str):
    return hld.import_document("hld.md", text.encode())


# ---------------------------------------------------------------- template
def test_template_in_repo_matches_the_parser():
    """docs/hld-template.md is generated from hld.SETTINGS: regenerate it with
    `python -m lzdesigner.hld --write-templates` after changing a setting."""
    assert TEMPLATE.read_text() == hld.template_markdown()


def test_template_examples_make_a_valid_design():
    ext = hld.import_document(TEMPLATE.name, TEMPLATE.read_bytes())
    assert not ext.conflicts and not ext.gaps
    cfg, notes = hld.apply(ext)
    cfg.nva_admin_ssh_public_key = VALID_KEY
    assert validate(cfg) == []
    assert not [n for n in notes if n.startswith("Compliance baseline")], notes


def test_every_setting_has_a_unique_label_and_reads_its_example():
    labels = [hld._norm_label(s.label) for s in hld.SETTINGS]
    assert len(labels) == len(set(labels))
    for s in hld.SETTINGS:
        if s.example:
            s.read(s.example)


def test_every_setting_is_a_main_bicep_parameter_or_a_helper():
    params = {p for _, pairs in bicepparam.SECTIONS for _, p in pairs}
    for s in hld.SETTINGS:
        assert s.key in params or s.key in hld.HELPERS, s.key


# ---------------------------------------------------------------- the sample HLD
def test_sample_hld_decisions():
    ext = sample()
    by = {d.param: d.value for d in ext.decisions}
    assert ext.document["title"] == "Fabrikam Azure Landing Zone – High-level design"
    assert ext.document["version"] == "1.2" and ext.document["method"] == "template"
    assert by["orgPrefix"] == "fabrikam" and by["environment"] == "prod" and by["location"] == "westeurope"
    assert by["frameworks"] == ["WAF", "NIS2", "DORA"]
    assert by["nvaVendor"] == "paloalto" and by["nvaHaMode"] == "active-active" and by["nvaLicenseType"] == "byol"
    assert by["monthlyBudgetAmount"] == 25000 and by["logRetentionDays"] == 365
    assert by["identityBackupStorageMode"] == "GeoRedundant" and by["identityAllowHubBastion"] is False
    assert by["spokes.data"]["subscription"] == "prod"
    assert by["spokes.data"]["nsgRules"][0]["destinationPortRanges"] == ["1433"]
    assert by["identityRegions.secondary"] == {"location": "northeurope", "dcZones": ["1", "2", "3"]}
    assert by["dnsForwardingRules.legacy"] == {"domain": "fabrikam.local.", "targets": ["10.10.0.10", "10.10.0.11"]}
    assert not ext.conflicts
    assert len(ext.gaps) == 5 and any("ExpressRoute" in g.requirement for g in ext.gaps)


def test_sample_hld_applies_to_a_valid_design_traced_as_designed():
    cfg, notes = hld.apply(sample())
    cfg.nva_admin_ssh_public_key = VALID_KEY
    assert validate(cfg) == []
    assert cfg.hub_address_space == "10.60.0.0/24"
    assert [s.key for s in cfg.spokes] == ["shared", "prod", "avd", "data"]
    assert cfg.spokes[3].address_space == "10.60.5.0/24" and cfg.spokes[3].description == "Reporting databases"
    assert cfg.identity_regions[1].address_space == "10.61.4.0/24"
    assert cfg.frameworks == ["WAF", "NIS2", "DORA"]
    assert any("planned from 10.60.0.0/16" in n for n in notes)
    rows = hld.trace(cfg)
    assert rows and all(r.status == hld.AS_DESIGNED for r in rows), \
        [(r.decision.param, r.decision.value, r.current) for r in rows if r.status != hld.AS_DESIGNED]


def test_word_and_markdown_read_the_same():
    a = sample()
    b = hld.import_document("hld.docx", (ROOT / "docs/examples/hld-fabrikam.docx").read_bytes())
    assert [(d.param, d.value) for d in a.decisions] == [(d.param, d.value) for d in b.decisions]
    assert [g.requirement for g in a.gaps] == [g.requirement for g in b.gaps]
    assert b.document["version"] == "1.2"


def test_round_trip_through_blocks_docx():
    blocks = hld.markdown_blocks(SAMPLE.read_text())
    again = hld.docx_blocks(hld.blocks_docx(blocks))
    assert hld.parse_blocks(again).rows == hld.parse_blocks(blocks).rows


def test_plain_text_label_value_lines():
    text = "Fabrikam design\n\nFirewall vendor: Fortinet FortiGate\nFirewall high availability: active/standby\n" \
           "Primary region: Sweden Central\nSome sentence that is not a setting.\n"
    ext = hld.import_document("hld.txt", text.encode())
    by = {d.param: d.value for d in ext.decisions}
    assert by == {"nvaVendor": "fortigate", "nvaHaMode": "active-standby", "location": "swedencentral"}


def test_pdf_text_is_read(tmp_path):
    pytest.importorskip("pypdf")
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(200, 200)
    buf = tmp_path / "x.pdf"
    with open(buf, "wb") as f:
        w.write(f)
    assert hld.read_document("x.pdf", buf.read_bytes()) == []


# ---------------------------------------------------------------- values
@pytest.mark.parametrize("label,value,expected", [
    ("Firewall vendor", "Netgate pfSense Plus", "pfsense"),
    ("Firewall vendor", "Palo Alto Networks VM-Series", "paloalto"),
    ("Firewall vendor", "Built-in Linux router", "linux"),
    ("Firewall high availability", "Active / Passive", "active-standby"),
    ("Environment", "Non-production", "nonprod"),
    ("Primary region", "UK South", "uksouth"),
    ("Primary region", "germanywestcentral", "germanywestcentral"),
    ("Backup redundancy", "ZRS", "ZoneRedundant"),
    ("Bastion SKU", "Premium (session recording)", "Premium"),
    ("Firewall VM size", "Medium", "Standard_D4s_v5"),
    ("Firewall VM size", "standard_d8s_v5", "Standard_D8s_v5"),
    ("Monthly budget", "€ 12,500 per month", 12500),
    ("NAT Gateway", "Enabled", True),
    ("Delete locks", "No", False),
    ("Compliance frameworks", "DORA only", ["WAF", "DORA"]),
    ("Firewall zones", "Zones 1, 2 and 3", ["1", "2", "3"]),
    ("Budget start", "2027-03", "2027-03-01"),
    ("Active Directory domain", "Corp.Fabrikam.Example.", "corp.fabrikam.example"),
])
def test_values_are_normalised(label, value, expected):
    ext = md(f"| Setting | Value |\n|---|---|\n| {label} | {value} |\n")
    assert [d.value for d in ext.decisions] == [expected]


@pytest.mark.parametrize("label,value", [
    ("Firewall vendor", "Cisco ASA"),
    ("Primary region", "Mars Central"),
    ("Hub address space", "10.0.0.0/33"),
    ("NAT Gateway", "maybe"),
])
def test_unsupported_values_become_gaps(label, value):
    ext = md(f"| Setting | Value |\n|---|---|\n| {label} | {value} |\n")
    assert not ext.decisions
    assert len(ext.gaps) == 1 and label in ext.gaps[0].requirement


def test_licence_and_ha_mode_the_vendor_lacks_are_gaps():
    ext = md("| Setting | Value |\n|---|---|\n| Firewall vendor | pfSense |\n"
             "| Firewall high availability | Active/standby |\n| Firewall licence | Bundle 2 |\n")
    assert [d.param for d in ext.decisions] == ["nvaVendor"]
    assert len(ext.gaps) == 2


def test_conflicting_statements_keep_the_first_and_report_both():
    ext = md("## Network\n\n| Setting | Value |\n|---|---|\n| Hub address space | 10.1.0.0/24 |\n\n"
             "## Appendix\n\n| Setting | Value |\n|---|---|\n| Hub address space | 10.2.0.0/24 |\n")
    assert ext.decision("hubAddressSpace").value == "10.1.0.0/24"
    assert len(ext.conflicts) == 1
    assert [v["value"] for v in ext.conflicts[0].values] == ["10.1.0.0/24", "10.2.0.0/24"]


def test_open_and_unknown_rows_are_noted():
    ext = md("| Setting | Value |\n|---|---|\n| Owner | TBC |\n| Favourite colour | blue |\n")
    assert not ext.decisions
    assert any("left open" in n for n in ext.notes) and any("Favourite colour" in n for n in ext.notes)


def test_rule_for_unknown_spoke_is_a_gap():
    ext = md("| Spoke | Rule | Priority | Source | Ports | Protocol |\n|---|---|---|---|---|---|\n"
             "| web | allow-https | 300 | 10.0.0.0/24 | 443 | TCP |\n")
    assert len(ext.gaps) == 1 and "No spoke web" in ext.gaps[0].reason


# ---------------------------------------------------------------- apply and trace
def test_explicit_addresses_off_the_automatic_plan_switch_to_manual():
    ext = md("| Setting | Value |\n|---|---|\n| Hub address space | 10.9.0.0/24 |\n\n"
             "| Spoke | Purpose | Subscription | Address space |\n|---|---|---|---|\n"
             "| web | Web | Production | 10.9.20.0/24 |\n\n"
             "| Region | Azure region | Address space | DC zones |\n|---|---|---|---|\n"
             "| primary | North Europe | 10.9.4.0/24 | 1, 2 |\n| secondary | West Europe | 10.10.4.0/24 | 1, 2 |\n")
    cfg, notes = hld.apply(ext)
    assert cfg.auto_addressing is False and cfg.spokes[0].address_space == "10.9.20.0/24"
    assert any("manual addressing" in n for n in notes)


def test_skipped_decisions_are_not_applied():
    ext = sample()
    cfg, _ = hld.apply(ext, skip={"nvaVendor", "bastionSku"})
    assert cfg.nva_vendor == "linux" and cfg.bastion_sku == "Standard"
    status = {r.decision.param: r.status for r in hld.trace(cfg)}
    assert status["nvaVendor"] == hld.NOT_APPLIED and status["orgPrefix"] == hld.AS_DESIGNED


def test_trace_shows_later_changes():
    cfg, _ = hld.apply(sample())
    cfg.bastion_sku = "Standard"
    cfg.spokes[0].nsg_rules = []
    status = {r.decision.param: r.status for r in hld.trace(cfg)}
    assert status["bastionSku"] == hld.CHANGED
    assert status["spokes.shared"] == hld.AS_DESIGNED          # the HLD stated no rules for shared
    cfg.spokes[1].nsg_rules = []
    assert {r.decision.param: r.status for r in hld.trace(cfg)}["spokes.prod"] == hld.CHANGED


def test_compliance_baseline_overrides_are_noted():
    ext = md("| Setting | Value |\n|---|---|\n| Compliance frameworks | DORA |\n| Log retention (days) | 30 |\n")
    cfg, notes = hld.apply(ext)
    assert cfg.log_retention_days == 365
    assert any("log_retention_days" in n for n in notes)
    assert {r.decision.param: r.status for r in hld.trace(cfg)}["logRetentionDays"] == hld.CHANGED


def test_extraction_round_trips_through_the_project_file():
    cfg, _ = hld.apply(sample())
    again = LandingZoneConfig.from_json(cfg.to_json())
    assert again.hld == cfg.hld
    assert hld.HldExtraction.from_dict(again.hld).to_dict() == hld.HldExtraction.from_dict(cfg.hld).to_dict()
    assert [r.status for r in hld.trace(again)] == [r.status for r in hld.trace(cfg)]


def test_parameter_file_ignores_the_hld_record():
    cfg, _ = hld.apply(sample())
    assert "hld" not in bicepparam.render(cfg).lower().replace("hld-", "")


def test_cli_prints_the_extraction():
    proc = subprocess.run([sys.executable, "-m", "lzdesigner.hld", str(SAMPLE)], capture_output=True, text=True,
                          cwd=ROOT / "gui", timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert '"nvaVendor"' in proc.stdout


@needs_bicep
def test_sample_hld_builds_and_passes_bicep_validation(param_file):
    sys.path.insert(0, str(ROOT / "scripts"))
    import lz_plan
    cfg, _ = hld.apply(sample())
    cfg.nva_admin_ssh_public_key = VALID_KEY
    path = param_file(bicepparam.render(cfg))
    proc = subprocess.run(["bicep", "build-params", str(path), "--stdout"], capture_output=True, text=True,
                          timeout=180)
    assert proc.returncode == 0, proc.stderr
    assert lz_plan.landing_zone_errors(str(path)) == []
