"""The as-built document: what was designed, decided, planned and deployed.

build() assembles a document from the design, the HLD it came from (with the
traceability from hld.trace), the deployment journal, the plan (what-if), the
deployment operations and outputs. markdown() and docx() render it. Before a
deployment it is a design document (the low-level design); after one it
records what Azure did.

write_bundle() writes the document with its evidence into the run folder
(docs/deployments/<environment>/<stamp>/): as-built.md and .docx, the
architecture diagram (SVG and editable draw.io), the compliance report, the
parameter file and the project file.

    python -m lzdesigner.asbuilt --params environments/production.bicepparam \\
        [--design environments/production.design.json] [--what-if what-if.json] \\
        [--operations operations.json] [--outputs outputs.json] [--journal journal.jsonl] \\
        [--deployment-name lz-…] [--run-url …] --out as-built/

The pipeline runs it after every deployment (deploy.yml), so a deployment that
didn't come from the designer is documented the same way.
"""

from __future__ import annotations

import copy
import io
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__, bicepparam, compliance, diagram, hld, pricing
from .catalog import NVA_VENDORS, REGIONS
from .hld_ai import provider_label
from .deploy import Operation, WhatIf, flatten_outputs, parse_operations, parse_what_if, pretty_seconds
from .journal import Event
from .model import LandingZoneConfig


# ---------------------------------------------------------------- document model
@dataclass
class Table:
    headers: list[str]
    rows: list[list[str]]


@dataclass
class Section:
    title: str
    blocks: list[Any] = field(default_factory=list)     # str (paragraph) | Table | list[str] (bullets) | ("image", path)
    level: int = 2


@dataclass
class Document:
    title: str
    subtitle: str
    sections: list[Section] = field(default_factory=list)


# ---------------------------------------------------------------- helpers
def _v(value: Any) -> str:
    if value is None:
        return "–"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        return ", ".join(_v(x) for x in value) or "none"
    if isinstance(value, dict):
        return "; ".join(f"{k}: {_v(x)}" for k, x in value.items()) or "none"
    s = str(value)
    return s if s else "empty"


def _short(s: str, n: int = 160) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _mask(param: str, value: Any) -> Any:
    if param == "nvaAdminSshPublicKey" and isinstance(value, str) and len(value) > 40:
        return value[:24] + "…" + value[-12:]
    return value


def _region(loc: str) -> str:
    return REGIONS[loc].display if loc in REGIONS else loc


def implemented_by(cfg: LandingZoneConfig, param: str) -> str:
    """Which part of the landing zone a setting shapes (the deployed resources are in the operations table)."""
    from .brownfield import planned_vnets
    vnets = {n.split("-")[2] if n.count("-") >= 3 else n: n for n, _, _ in planned_vnets(cfg)}
    s = REGIONS[cfg.location].short if cfg.location in REGIONS else cfg.location
    if param.startswith("spokes."):
        key = param.split(".", 1)[1]
        return f"Spoke VNet vnet-{cfg.org_prefix}-{key}-{cfg.environment}-{s}, its NSG and route table"
    if param.startswith("identityRegions."):
        key = param.split(".", 1)[1]
        r = next((x for x in cfg.identity_regions if x.key == key), None)
        rs = REGIONS[r.location].short if r and r.location in REGIONS else ""
        return f"Identity VNet vnet-{cfg.org_prefix}-identity-{cfg.environment}-{rs}, domain controllers, backup vault"
    if param.startswith("dnsForwardingRules."):
        return "DNS forwarding ruleset in the hub"
    groups = [
        (("orgPrefix", "environment", "location"), "Every resource name and the primary region"),
        (("owner", "costCenter", "tags"), "Tags on every resource group"),
        (("connectivitySubscriptionId", "identitySubscriptionId", "sharedServicesSubscriptionId",
          "productionSubscriptionId", "avdSubscriptionId"), "Deployment scopes"),
        (("networkBase", "hubAddressSpace"), f"Address plan; hub VNet {vnets.get('hub', '')}".rstrip("; ")),
        (("enableNatGateway",), "NAT Gateway and its public IP in the hub"),
        (("nvaMgmtSourceCidrs", "nvaVendor", "nvaHaMode", "nvaLicenseType", "nvaSize", "nvaZones",
          "nvaAcceptMarketplaceTerms", "nvaAdminUsername", "nvaCpuAlertThreshold", "nvaEncryptionAtHost",
          "nvaAdminSshPublicKey"), "Hub firewall VMs, NICs and load balancer"),
        (("enableDnsResolver", "adDomainName"), "DNS Private Resolver and forwarding ruleset in the hub"),
        (("privateDnsZones",), "Private DNS zones linked to the hub"),
        (("dcSize", "dcImageSku", "dcAdminUsername", "dcDataDiskSizeGb", "dcHybridBenefit"), "Domain controllers"),
        (("identityBackupStorageMode",), "Recovery Services vaults (identity)"),
        (("identityAdminSourceCidrs", "identityAllowHubBastion", "identityDnsServers"), "Identity NSGs and VNets"),
        (("identityKeyVaultAllowedIps",), "Tier-0 Key Vault firewall"),
        (("bastionSku",), "Azure Bastion"),
        (("ddosProtectionPlanId",), "Every VNet (DDoS plan link)"),
        (("enableResourceLocks",), "Delete locks"),
        (("logRetentionDays", "logDailyQuotaGb"), "Log Analytics workspace"),
        (("enableFlowLogs", "flowLogRetentionDays"), "VNet flow logs and Traffic Analytics"),
        (("alertEmailAddresses",), "Action group and alerts"),
        (("monthlyBudgetAmount", "budgetStartDate"), "Budget"),
        (("frameworks",), "Compliance baseline in the designer"),
    ]
    return next((text for params, text in groups if param in params), "")


def _deviation_reason(cfg: LandingZoneConfig, row: hld.TraceRow) -> str:
    from .brownfield import FIELD_FOR, apply_parameters
    if row.status == hld.NOT_APPLIED:
        return "Rejected in the HLD review" if row.decision.param in set((cfg.hld or {}).get("skipped") or []) \
            else "Not in the design"
    fld = FIELD_FOR.get(row.decision.param, "")
    if fld and "." not in row.decision.param:
        # Would the compliance baseline have overridden the HLD's value? Try it on a copy.
        trial = copy.deepcopy(cfg)
        apply_parameters(trial, {row.decision.param: row.decision.value}, {}, [])
        compliance.enforce(trial)
        if not hld._same(row.decision.value, hld.current_value(trial, row.decision.param)):
            reason = compliance.locked_fields(cfg).get(fld, "")
            return f"Compliance baseline: {reason}" if reason else "Compliance baseline"
    return "Changed in the designer after the HLD import"


# ---------------------------------------------------------------- build
def build(cfg: LandingZoneConfig, *, events: list[Event] | None = None, what_if: WhatIf | None = None,
          operations: list[Operation] | None = None, outputs: dict | None = None,
          deployment: dict | None = None) -> Document:
    events = events or []
    deployment = deployment or {}
    deployed = deployment.get("state") == "Succeeded" or bool(outputs)
    vendor = NVA_VENDORS.get(cfg.nva_vendor)
    doc = Document(
        title=f"{cfg.org_prefix} · {cfg.environment} landing zone – {'as-built' if deployed else 'design'}",
        subtitle=("Record of the deployed landing zone: design, decisions, plan, deployment and outputs."
                  if deployed else "Design document generated before deployment: the low-level design "
                                   "of the landing zone and its trace to the HLD."))

    # 1. Document control
    hdoc = (cfg.hld or {}).get("document") or {}
    rows = [["Generated", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")],
            ["Generator", f"Landing Zone Designer {__version__}"],
            ["Environment", f"{cfg.environment} (parameter file {cfg.param_file})"]]
    if deployment:
        rows += [["Deployment", deployment.get("name", "–")], ["Route", deployment.get("route", "–")],
                 ["State", deployment.get("state", "–")],
                 ["Started / finished", f"{deployment.get('started', '–')} / {deployment.get('finished', '–')}"]]
        if deployment.get("url"):
            rows.append(["Pipeline run", deployment["url"]])
        if deployment.get("sha256"):
            rows.append(["Parameter file SHA-256", deployment["sha256"]])
    if hdoc:
        rows += [["Source HLD", f"{hdoc.get('title') or hdoc.get('name')} – version {hdoc.get('version') or '–'}"],
                 ["HLD file", f"{hdoc.get('name', '')} (SHA-256 {str(hdoc.get('sha256', ''))[:16]}…)"],
                 ["HLD read by", f"{provider_label(hdoc.get('provider'))} ({hdoc.get('model', '')})"
                  if hdoc.get("method") == "ai" else "template import"]]
    doc.sections.append(Section("Document control", [Table(["Item", "Value"], rows)]))

    # 2. Summary
    est = pricing.estimate(cfg)
    summary = [
        ["Primary region", _region(cfg.location)],
        ["Subscriptions", f"connectivity {cfg.subscription_id or '–'}, identity {cfg.identity_subscription_id or '–'}"],
        ["Hub firewall", f"{vendor.label if vendor else cfg.nva_vendor}, {cfg.nva_ha_mode}, {cfg.nva_count()} × "
                         f"{cfg.nva_size} in zones {', '.join(cfg.nva_instance_zones())}"],
        ["Workload spokes", ", ".join(f"{s.key} ({s.address_space})" for s in cfg.spokes) or "none"],
        ["Identity", ", ".join(f"{_region(r.location)}: {len(r.dc_zones)} DCs" for r in cfg.identity_regions)],
        ["DNS", (f"DNS Private Resolver {cfg.dns_resolver_ip()}" + (f", AD domain {cfg.ad_domain_name}"
                                                                     if cfg.ad_domain_name else "")
                 + f", {len(cfg.private_dns_zones)} private DNS zones") if cfg.enable_dns_resolver
         else "Azure-provided DNS"],
        ["Compliance frameworks", ", ".join(cfg.frameworks)],
        ["Estimated monthly cost", f"≈ {est.currency} {est.total:,.0f} ({est.source})"],
    ]
    doc.sections.append(Section("Summary", [Table(["", ""], summary)]))

    # 3. Traceability and deviations
    trace = hld.trace(cfg)
    if trace:
        counts = {s: sum(r.status == s for r in trace) for s in (hld.AS_DESIGNED, hld.CHANGED, hld.NOT_APPLIED)}
        blocks: list[Any] = [
            f"Every design decision read from the HLD, the quote it came from, and the value built. "
            f"{counts[hld.AS_DESIGNED]} as designed, {counts[hld.CHANGED]} changed, {counts[hld.NOT_APPLIED]} "
            "not applied.",
            Table(["HLD section", "HLD statement", "Setting", "HLD value", "Built", "Status", "Implemented by"],
                  [[r.decision.section or "–", _short(r.decision.source, 140), r.decision.label,
                    _short(_v(r.decision.value), 80), _short(_v(_mask(r.decision.param, r.current)), 80), r.status,
                    implemented_by(cfg, r.decision.param)] for r in trace])]
        doc.sections.append(Section("Traceability to the HLD", blocks))
        devs = [r for r in trace if r.status != hld.AS_DESIGNED]
        doc.sections.append(Section("Deviations from the HLD", [
            Table(["Setting", "HLD", "Built", "Reason"],
                  [[r.decision.label, _short(_v(r.decision.value), 80), _short(_v(r.current), 80),
                    _deviation_reason(cfg, r)] for r in devs])] if devs else
            ["None: the landing zone is built as the HLD states."]))
        ext = hld.HldExtraction.from_dict(cfg.hld)
        actions: list[Any] = []
        if ext.gaps:
            actions += ["Requirements in the HLD that the landing zone templates don't build. Each needs its own "
                        "plan or a template extension.",
                        Table(["Requirement", "HLD section", "Why"],
                              [[_short(g.requirement, 140), g.section or "–", g.reason] for g in ext.gaps])]
        if ext.conflicts:
            actions += ["Settings the HLD states more than once with different values (the first was used):",
                        [f"{c.label}: " + " vs ".join(f"{v['value']} ({v['section'] or '–'})" for v in c.values)
                         for c in ext.conflicts]]
        if actions:
            doc.sections.append(Section("Open HLD requirements", actions))

    # 4. Architecture and addresses
    doc.sections.append(Section("Architecture", [("image", "architecture.svg"),
                                                 "Editable diagram: architecture.drawio.svg (open in draw.io)."]))
    plan_rows = []
    from .brownfield import planned_vnets
    for name, sub, space in planned_vnets(cfg):
        plan_rows.append([name, space, sub or "–"])
    ips = [["Firewall next hop (spoke UDRs)", cfg.nva_next_hop() or "–"]]
    if cfg.enable_dns_resolver:
        ips.append(["DNS Private Resolver inbound endpoint", cfg.dns_resolver_ip() or "–"])
    for r in cfg.identity_regions:
        ips.append([f"Domain controllers ({_region(r.location)})", ", ".join(cfg.dc_ips(r))])
    hs = cfg.hub_subnets()
    doc.sections.append(Section("Address plan", [
        Table(["VNet", "Address space", "Subscription"], plan_rows),
        Table(["Hub subnet", "Range"], [[k.replace("_", " "), v] for k, v in hs.items()]),
        Table(["Address", "Value"], ips)]))

    # 5. Configuration
    values = bicepparam.param_values(cfg)
    conf: list[Any] = ["Every parameter of main.bicep as deployed (left out = the template default)."]
    for title, pairs in bicepparam.SECTIONS:
        rows_ = [[param, _short(_v(_mask(param, values.get(param))), 200)] for _, param in pairs
                 if values.get(param) is not None]
        if rows_:
            conf += [Table([title, "Value"], rows_)]
    doc.sections.append(Section("Configuration", conf))

    # 6. Compliance
    results = compliance.evaluate(cfg)
    sc = compliance.scores(results, cfg.frameworks)
    unmet = [r for r in results if r.status in (compliance.FAIL, compliance.WARN)]
    comp: list[Any] = [Table(["Framework", "Controls", "Met", "Recommended, not met", "Required, not met"],
                             [[f, str(s["total"]), f"{s['ok']} ({s['percent']} %)", str(s["warn"]), str(s["fail"])]
                              for f, s in sc.items()])]
    if unmet:
        comp += ["Controls not met:", Table(["ID", "Control", "Status", "Action"],
                                            [[r.control.id, r.control.title, r.status, r.control.hint] for r in unmet])]
    comp.append("Full report: compliance-report.md. " + compliance.DISCLAIMER)
    doc.sections.append(Section("Compliance", comp))

    # 7. Cost
    cats: dict[str, float] = {}
    for line in est.lines:
        cats[line.category] = cats.get(line.category, 0) + line.monthly
    doc.sections.append(Section("Estimated monthly cost", [
        Table(["Category", f"{est.currency} / month"], [[k, f"{v:,.0f}"] for k, v in cats.items()] +
              [["Total", f"{est.total:,.0f}"]]), f"Prices: {est.source}. Usage-based charges are estimates."]))

    # 8. Plan
    if what_if:
        changes = [c for c in what_if.changes if c.change_type not in ("NoChange", "Ignore")]
        blk: list[Any] = [what_if.summary()]
        if changes:
            blk.append(Table(["Change", "Resource type", "Name", "Resource group"],
                             [[c.change_type, c.type_name, c.name, c.resource_group or "–"] for c in changes[:300]]))
            if len(changes) > 300:
                blk.append(f"… and {len(changes) - 300} more (what-if.json).")
        doc.sections.append(Section("Change plan (what-if)", blk))

    # 9. Deployment record
    rec: list[Any] = []
    if events:
        rec += ["Journal (journal.jsonl):",
                Table(["Time (UTC)", "Stage", "", "Event"],
                      [[e.ts.replace("T", " ")[:19], e.stage, e.kind, _short(e.message, 200)] for e in events
                       if not (e.stage == "deploy" and e.kind == "info" and e.data.get("resource"))])]
    if operations:
        done = [o for o in operations if o.resource_name]
        total = sum(o.seconds for o in done if o.depth == 0)
        rec += [f"{len(done)} resource operations"
                + (f", {pretty_seconds(total)} in top-level modules." if total else "."),
                Table(["Resource", "Type", "State", "Duration", "Message"],
                      [[("· " * o.depth) + o.resource_name, o.resource_type, o.state,
                        pretty_seconds(o.seconds) if o.duration else "–", _short(o.message, 120) or ""]
                       for o in done[:500]])]
    if rec:
        doc.sections.append(Section("Deployment record", rec))

    # 10. Outputs
    if outputs:
        doc.sections.append(Section("Outputs", [Table(["Output", "Value"],
                                                      [[k, _short(_v(v), 300)] for k, v in outputs.items()])]))

    # 11. Operating notes
    notes = [
        "Promote the domain controllers and cut DNS over as in docs/identity.md; set identityDnsServers afterwards.",
        "Deployments are incremental: removing a spoke or identity region from the design doesn't delete it in "
        "Azure. Delete it yourself, delete locks first.",
        "Admin passwords are in the Key Vaults pre-deploy.sh created. Rotate the DC build admin after promotion.",
    ]
    if cfg.nva_vendor != "linux":
        notes.append(f"Configure {vendor.label if vendor else cfg.nva_vendor} security policy: the deployment "
                     "applies routing and day-0 settings only.")
    doc.sections.append(Section("Operating notes", [notes]))
    return doc


# ---------------------------------------------------------------- render
def _md_cell(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def markdown(doc: Document) -> str:
    out = [f"# {doc.title}", "", f"_{doc.subtitle}_", ""]
    for n, sec in enumerate(doc.sections, 1):
        out += [f"{'#' * sec.level} {n}. {sec.title}", ""]
        for b in sec.blocks:
            if isinstance(b, Table):
                head = b.headers if any(b.headers) else ["", ""]
                out.append("| " + " | ".join(_md_cell(h) or " " for h in head) + " |")
                out.append("|" + "---|" * len(head))
                out += ["| " + " | ".join(_md_cell(c) for c in r) + " |" for r in b.rows]
            elif isinstance(b, tuple) and b[0] == "image":
                out.append(f"![Architecture]({b[1]})")
            elif isinstance(b, list):
                out += [f"- {x}" for x in b]
            else:
                out.append(str(b))
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def docx(doc: Document, directory: Path | None = None) -> bytes:
    """Word version (python-docx). The SVG diagram is referenced, not embedded: Word needs a PNG."""
    from docx import Document as Word
    from docx.enum.section import WD_ORIENT
    from docx.shared import Pt

    w = Word()
    sect = w.sections[0]
    sect.orientation = WD_ORIENT.LANDSCAPE
    sect.page_width, sect.page_height = sect.page_height, sect.page_width
    w.styles["Normal"].font.size = Pt(9.5)
    w.add_heading(doc.title, 0)
    w.add_paragraph(doc.subtitle).italic = True
    for n, sec in enumerate(doc.sections, 1):
        w.add_heading(f"{n}. {sec.title}", 1)
        for b in sec.blocks:
            if isinstance(b, Table):
                t = w.add_table(rows=1, cols=len(b.headers))
                t.style = "Light Grid Accent 1"
                for i, h in enumerate(b.headers):
                    t.rows[0].cells[i].text = h
                for r in b.rows:
                    cells = t.add_row().cells
                    for i, c in enumerate(r[: len(b.headers)]):
                        cells[i].text = str(c)
                w.add_paragraph()
            elif isinstance(b, tuple) and b[0] == "image":
                png = directory / "architecture.png" if directory else None
                if png and png.exists():
                    w.add_picture(str(png), width=sect.page_width - sect.left_margin - sect.right_margin)
                else:
                    w.add_paragraph(f"Architecture diagram: {b[1]} (in the same folder).")
            elif isinstance(b, list):
                for x in b:
                    w.add_paragraph(str(x), style="List Bullet")
            else:
                w.add_paragraph(str(b))
    buf = io.BytesIO()
    w.save(buf)
    return buf.getvalue()


def write_bundle(directory: Path, cfg: LandingZoneConfig, **kwargs: Any) -> list[Path]:
    """Write the as-built document and its evidence into `directory`."""
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    doc = build(cfg, **kwargs)
    written = []

    def put(name: str, data: str | bytes) -> None:
        p = d / name
        p.write_bytes(data) if isinstance(data, bytes) else p.write_text(data, encoding="utf-8")
        written.append(p)

    put("architecture.svg", diagram.render_svg(cfg))
    put("architecture.drawio.svg", diagram.render_drawio_svg(cfg))
    put("compliance-report.md", compliance.report_markdown(cfg))
    put("parameters.bicepparam", bicepparam.render(cfg))
    put("landingzone.json", cfg.to_json())
    put("as-built.md", markdown(doc))
    try:
        put("as-built.docx", docx(doc, d))
    except ImportError:
        pass                                   # python-docx not installed: Markdown only
    return written


# ---------------------------------------------------------------- the pipeline's entry point
def config_from_files(params_file: Path, design_file: Path | None = None) -> tuple[LandingZoneConfig, list[str]]:
    """Rebuild the design from a parameter file (bicep build-params) and its .design.json."""
    import sys
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "scripts"))
    import lz_plan                                     # noqa: E402 – scripts/ isn't a package
    from .brownfield import config_from_parameters
    params = {k: v for k, v in lz_plan.resolve_params(str(params_file)).items() if v is not None}
    base = None
    side: dict = {}
    if design_file and Path(design_file).exists():
        side = json.loads(Path(design_file).read_text())
        base = LandingZoneConfig(frameworks=side.get("frameworks") or ["WAF"],
                                 github_environment=side.get("githubEnvironment") or "production")
        base.spokes = []
    cfg, notes = config_from_parameters(params, base)
    for s in cfg.spokes:
        s.description = (side.get("spokeLabels") or {}).get(s.key) or s.description
    cfg.hld = side.get("hld") or {}
    cfg.github_environment = side.get("githubEnvironment") or Path(params_file).stem
    return cfg, notes


def _load(path: str | None) -> Any:
    if not path or not Path(path).exists():
        return None
    text = Path(path).read_text()
    return json.loads(text) if text.strip() else None


def main(argv: list[str] | None = None) -> int:
    import argparse
    from .journal import load
    ap = argparse.ArgumentParser(description="Write the as-built document for a landing zone deployment.")
    ap.add_argument("--params", required=True, help="environments/<env>.bicepparam")
    ap.add_argument("--design", help="environments/<env>.design.json (frameworks, spoke labels, HLD trace)")
    ap.add_argument("--what-if", help="az deployment sub what-if --no-pretty-print -o json")
    ap.add_argument("--operations", help="operations JSON (az deployment operation sub list, or the designer's)")
    ap.add_argument("--outputs", help="properties.outputs JSON")
    ap.add_argument("--journal", help="journal.jsonl")
    ap.add_argument("--deployment-name", default="")
    ap.add_argument("--state", default="", help="Succeeded / Failed (default: Succeeded when outputs are given)")
    ap.add_argument("--run-url", default="")
    ap.add_argument("--route", default="pipeline")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    design = a.design or str(Path(a.params).with_suffix("").with_suffix(".design.json"))
    cfg, _ = config_from_files(Path(a.params), Path(design))
    wi = _load(a.what_if)
    ops = _load(a.operations)
    outputs = _load(a.outputs)
    operations = None
    if isinstance(ops, list):
        operations = [Operation(**o) if "resource_name" in o else None for o in ops]
        if any(o is None for o in operations):
            operations = parse_operations(ops)
    deployment = {"name": a.deployment_name, "route": a.route, "url": a.run_url,
                  "state": a.state or ("Succeeded" if outputs else "")} if (a.deployment_name or a.run_url) else None
    paths = write_bundle(Path(a.out), cfg, events=load(Path(a.journal)) if a.journal else None,
                         what_if=parse_what_if(wi) if wi else None, operations=operations,
                         outputs=flatten_outputs(outputs) if outputs else None, deployment=deployment)
    print("\n".join(str(p) for p in paths))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
