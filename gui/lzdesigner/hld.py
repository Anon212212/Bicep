"""High-level design (HLD) import.

A design document becomes a landing zone design in three steps:

  read_document()   Markdown, Word or plain text (a PDF's text) → blocks:
                    headings, tables, bullets and paragraphs, in order.
  parse_blocks()    blocks laid out as the HLD template (docs/hld-template.md)
                    → RawHld: the rows, spokes, regions, rules and other
                    requirements the document states, each with its source.
                    hld_ai.extract() produces the same RawHld from a free-form
                    document with the Claude API.
  interpret()       RawHld → HldExtraction: values normalised to main.bicep
                    parameters (Decision), with conflicts, gaps and notes.

apply() turns an extraction into a LandingZoneConfig through the same code
that rebuilds a design from a deployment (brownfield.apply_parameters), so the
designer's validation, compliance baseline and change compare all apply to it.
trace() compares each decision with the current design: the traceability the
as-built document reports.

The HLD drives the existing templates. A requirement they can't build is a gap,
never generated code.
"""

from __future__ import annotations

import hashlib
import io
import ipaddress
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from .catalog import DC_IMAGES, ENVIRONMENTS, NVA_VENDORS, REGIONS, VM_SIZES
from .model import FRAMEWORKS, LandingZoneConfig

TEMPLATE_PATH = "docs/hld-template.md"


class ValueProblem(ValueError):
    """A value the HLD states that the landing zone can't use."""


# ---------------------------------------------------------------- value readers
def _text(v: str) -> str:
    return v.strip().strip("`").strip()


def _lower(v: str) -> str:
    return _text(v).lower()


TRUE = {"yes", "y", "true", "on", "enabled", "enable", "required", "1", "✓", "✔"}
FALSE = {"no", "n", "false", "off", "disabled", "disable", "not required", "none", "0", "✗", "-"}


def _bool(v: str) -> bool:
    s = _lower(v).rstrip(".")
    word = s.split()[0] if s else ""
    if s in TRUE or word in TRUE:
        return True
    if s in FALSE or word in FALSE:
        return False
    raise ValueProblem(f"'{v}' isn't yes or no")


def _int(v: str) -> int:
    m = re.search(r"-?\d[\d,]*", v)
    if not m:
        raise ValueProblem(f"'{v}' isn't a number")
    return int(m.group().replace(",", ""))


def _number(v: str) -> float:
    m = re.search(r"-?\d[\d,]*(\.\d+)?", v)
    if not m:
        raise ValueProblem(f"'{v}' isn't a number")
    n = float(m.group().replace(",", ""))
    return int(n) if n.is_integer() else n


def _list(v: str) -> list[str]:
    parts = re.split(r"[,;\n]|\s+and\s+", v)
    return [_text(p) for p in parts if _text(p) and _lower(p) not in {"none", "-", "n/a"}]


def _cidr(v: str) -> str:
    try:
        return str(ipaddress.IPv4Network(_text(v), strict=False))
    except ValueError:
        raise ValueProblem(f"'{v}' isn't an IPv4 address range (CIDR)") from None


def _cidrs(v: str) -> list[str]:
    out = []
    for item in _list(v):
        try:
            out.append(str(ipaddress.IPv4Network(item, strict=False)) if "/" in item else
                       str(ipaddress.IPv4Address(item)))
        except ValueError:
            raise ValueProblem(f"'{item}' isn't an IPv4 address or range") from None
    return out


def _region(v: str) -> str:
    s = re.sub(r"[^a-z0-9]", "", _lower(v))
    for name, r in REGIONS.items():
        if s in {name, re.sub(r"[^a-z0-9]", "", r.display.lower()), r.short}:
            return name
    raise ValueProblem(f"'{v}' isn't an Azure region with Availability Zones that the designer offers")


def _regions_in(v: str) -> str:
    """'Azure West Europe (Amsterdam)' → westeurope: the first region named in the text."""
    try:
        return _region(v)
    except ValueProblem:
        s = re.sub(r"[^a-z0-9]", "", _lower(v))
        for name, r in REGIONS.items():
            if re.sub(r"[^a-z0-9]", "", r.display.lower()) in s or name in s:
                return name
        raise


def _choice(options: dict[str, str], what: str) -> Callable[[str], str]:
    """Match a value against {alias: value}: exact first, then the longest alias the text contains."""
    def read(v: str) -> str:
        s = re.sub(r"\s*/\s*", "/", _lower(v))
        if s in options:
            return options[s]
        for alias in sorted(options, key=len, reverse=True):
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", s):
                return options[alias]
        raise ValueProblem(f"'{v}' isn't a {what} the landing zone supports")
    return read


ENVIRONMENT_ALIASES = {**{e: e for e in ENVIRONMENTS}, "production": "prod", "non-production": "nonprod",
                       "non-prod": "nonprod", "nonproduction": "nonprod", "acceptance": "uat",
                       "development": "dev", "testing": "test", "staging": "uat"}
VENDOR_ALIASES = {"linux": "linux", "built-in": "linux", "builtin": "linux", "ubuntu": "linux",
                  "linux router": "linux", "fortigate": "fortigate", "fortinet": "fortigate",
                  "palo alto": "paloalto", "paloalto": "paloalto", "vm-series": "paloalto", "pan-os": "paloalto",
                  "sonicwall": "sonicwall", "nsv": "sonicwall", "pfsense": "pfsense", "netgate": "pfsense"}
HA_ALIASES = {"active-active": "active-active", "active/active": "active-active", "active active": "active-active",
              "a/a": "active-active", "load balanced": "active-active",
              "active-standby": "active-standby", "active/standby": "active-standby",
              "active standby": "active-standby", "active/passive": "active-standby", "a/p": "active-standby",
              "failover": "active-standby", "single": "single", "standalone": "single", "one firewall": "single",
              "none": "single"}
LICENSE_ALIASES = {"byol": "byol", "bring your own": "byol", "payg": "payg", "pay as you go": "payg",
                   "pay-as-you-go": "payg", "marketplace": "payg", "bundle1": "bundle1", "bundle 1": "bundle1",
                   "bundle2": "bundle2", "bundle 2": "bundle2", "bundle3": "bundle3", "bundle 3": "bundle3"}
BASTION_ALIASES = {"basic": "Basic", "standard": "Standard", "premium": "Premium", "developer": "Developer"}
BACKUP_ALIASES = {"zone-redundant": "ZoneRedundant", "zone redundant": "ZoneRedundant", "zrs": "ZoneRedundant",
                  "zoneredundant": "ZoneRedundant", "geo-redundant": "GeoRedundant", "geo redundant": "GeoRedundant",
                  "grs": "GeoRedundant", "georedundant": "GeoRedundant", "cross region restore": "GeoRedundant"}
DC_IMAGE_ALIASES = {"2025": "2025-datacenter-azure-edition", "2022": "2022-datacenter-azure-edition",
                    **{v: v for v in DC_IMAGES.values()}}
SUBSCRIPTION_ALIASES = {"connectivity": "connectivity", "hub": "connectivity", "shared": "shared",
                        "shared services": "shared", "prod": "prod", "production": "prod", "avd": "avd",
                        "azure virtual desktop": "avd", "virtual desktop": "avd"}
TSHIRT = {"small": "Standard_D2s_v5", "medium": "Standard_D4s_v5", "large": "Standard_D8s_v5"}


def _vm_size(v: str) -> str:
    m = re.search(r"Standard_[A-Za-z0-9_]+", v, re.I)
    if m:
        rest = m.group().split("_", 1)[1].lower()           # Azure's casing: Standard_D8s_v5, Standard_E4ds_v5
        return "Standard_" + rest[0].upper() + rest[1:]
    for word, size in TSHIRT.items():
        if word in _lower(v):
            return size
    for label, size in VM_SIZES.items():
        if _lower(v) == label.lower():
            return size
    raise ValueProblem(f"'{v}' isn't an Azure VM size such as Standard_D4s_v5")


def _zones(v: str) -> list[str]:
    zones = re.findall(r"\b[123]\b", v)
    if not zones:
        raise ValueProblem(f"'{v}' names no Availability Zone (1, 2 or 3)")
    return sorted(set(zones), key=zones.index)


def _frameworks(v: str) -> list[str]:
    found = [f for f in FRAMEWORKS if re.search(rf"\b{f}\b", v, re.I) or
             (f == "WAF" and re.search(r"well.architected", v, re.I))]
    if not found and _lower(v) not in {"none", "-"}:
        raise ValueProblem(f"'{v}' names none of {', '.join(FRAMEWORKS)}")
    return ["WAF"] + [f for f in found if f != "WAF"]


def _tags(v: str) -> dict[str, str]:
    out = {}
    for item in _list(v):
        k, sep, val = item.partition("=") if "=" in item else item.partition(":")
        if not sep:
            raise ValueProblem(f"tag '{item}' needs name=value")
        out[_text(k)] = _text(val)
    return out


def _date(v: str) -> str:
    m = re.search(r"(\d{4})-(\d{2})(?:-(\d{2}))?", v)
    if not m:
        raise ValueProblem(f"'{v}' isn't a date (YYYY-MM-DD)")
    return f"{m.group(1)}-{m.group(2)}-01"


def _uuid(v: str) -> str:
    m = re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", v)
    if not m:
        raise ValueProblem(f"'{v}' isn't a subscription ID")
    return m.group().lower()


def _domain(v: str) -> str:
    s = _lower(v).rstrip(".")
    if s in {"", "none", "-", "n/a"}:
        return ""
    return s


# ---------------------------------------------------------------- the settings an HLD can state
@dataclass(frozen=True)
class Setting:
    key: str                      # main.bicep parameter, or a designer helper (networkBase, frameworks)
    label: str                    # row label in the HLD template
    section: str                  # template section
    read: Callable[[str], Any]
    example: str
    aliases: tuple[str, ...] = ()
    hint: str = ""


SETTINGS: list[Setting] = [
    Setting("orgPrefix", "Organisation prefix", "Organisation", _lower, "contoso",
            ("org prefix", "organization prefix", "company prefix", "naming prefix"), "2–15 lowercase letters/digits"),
    Setting("environment", "Environment", "Organisation", _choice(ENVIRONMENT_ALIASES, "environment"), "prod",
            hint="prod, nonprod, uat, test, dev or sandbox"),
    Setting("location", "Primary region", "Organisation", _regions_in, "North Europe",
            ("primary azure region", "region", "location")),
    Setting("owner", "Owner", "Organisation", _text, "platform-team@contoso.com", ("service owner", "technical owner")),
    Setting("costCenter", "Cost centre", "Organisation", _text, "CC-1234", ("cost center", "cost code")),
    Setting("tags", "Additional tags", "Organisation", _tags, "department=it, criticality=high", ("tags",)),
    Setting("frameworks", "Compliance frameworks", "Organisation", _frameworks, "WAF, NIS2, DORA",
            ("frameworks", "regulations", "compliance"), "WAF always applies; add NIS2 and/or DORA"),
    Setting("connectivitySubscriptionId", "Connectivity subscription", "Subscriptions", _uuid,
            "00000000-0000-0000-0000-000000000000", ("hub subscription",)),
    Setting("identitySubscriptionId", "Identity subscription", "Subscriptions", _uuid,
            "11111111-1111-1111-1111-111111111111", ("identity (tier-0) subscription", "tier-0 subscription")),
    Setting("sharedServicesSubscriptionId", "Shared services subscription", "Subscriptions", _uuid,
            "44444444-4444-4444-4444-444444444444"),
    Setting("productionSubscriptionId", "Production subscription", "Subscriptions", _uuid,
            "55555555-5555-5555-5555-555555555555"),
    Setting("avdSubscriptionId", "Azure Virtual Desktop subscription", "Subscriptions", _uuid,
            "66666666-6666-6666-6666-666666666666", ("avd subscription",)),
    Setting("networkBase", "Address range", "Network", _cidr, "10.145.0.0/16",
            ("address space", "ip range", "network range", "supernet"),
            "a /16: every address space is planned from it"),
    Setting("hubAddressSpace", "Hub address space", "Network", _cidr, "10.145.0.0/24", ("hub vnet",)),
    Setting("enableNatGateway", "NAT Gateway", "Network", _bool, "Yes", ("internet egress via nat gateway",)),
    Setting("nvaMgmtSourceCidrs", "Firewall management sources", "Network", _cidrs, "10.10.0.0/16",
            ("management source ranges",)),
    Setting("enableDnsResolver", "DNS Private Resolver", "DNS", _bool, "Yes", ("private resolver",)),
    Setting("adDomainName", "Active Directory domain", "DNS", _domain, "corp.contoso.com",
            ("ad domain", "ad ds domain", "domain name")),
    Setting("privateDnsZones", "Private DNS zones", "DNS", _list,
            "privatelink.vaultcore.azure.net, privatelink.blob.core.windows.net", ("private endpoint zones",)),
    Setting("nvaVendor", "Firewall vendor", "Firewall", _choice(VENDOR_ALIASES, "firewall vendor"), "Palo Alto VM-Series",
            ("firewall", "ngfw", "network virtual appliance"),
            "built-in Linux router, FortiGate, Palo Alto VM-Series, SonicWall NSv or pfSense Plus"),
    Setting("nvaHaMode", "Firewall high availability", "Firewall", _choice(HA_ALIASES, "high availability mode"),
            "Active/active", ("firewall ha", "ha mode"), "active/active, active/standby or single"),
    Setting("nvaLicenseType", "Firewall licence", "Firewall", _choice(LICENSE_ALIASES, "firewall licence"), "BYOL",
            ("firewall license", "licence", "license")),
    Setting("nvaSize", "Firewall VM size", "Firewall", _vm_size, "Standard_D4s_v5", ("firewall size",)),
    Setting("nvaZones", "Firewall zones", "Firewall", _zones, "1, 2", ("firewall availability zones",)),
    Setting("nvaAcceptMarketplaceTerms", "Accept Marketplace terms", "Firewall", _bool, "Yes"),
    Setting("nvaAdminUsername", "Firewall admin username", "Firewall", _text, "nvaadmin"),
    Setting("nvaCpuAlertThreshold", "Firewall CPU alert (%)", "Firewall", _int, "75", ("cpu alert threshold",)),
    Setting("dcSize", "Domain controller VM size", "Identity", _vm_size, "Standard_D2s_v5", ("dc size",)),
    Setting("dcImageSku", "Domain controller OS", "Identity", _choice(DC_IMAGE_ALIASES, "Windows Server version"),
            "Windows Server 2025", ("dc image", "dc os")),
    Setting("dcAdminUsername", "Domain controller admin username", "Identity", _text, "dcadmin"),
    Setting("dcDataDiskSizeGb", "Domain controller data disk (GB)", "Identity", _int, "64", ("ntds disk",)),
    Setting("dcHybridBenefit", "Azure Hybrid Benefit", "Identity", _bool, "No", ("hybrid benefit",)),
    Setting("identityBackupStorageMode", "Backup redundancy", "Identity", _choice(BACKUP_ALIASES, "backup redundancy"),
            "Geo-redundant", ("dc backup redundancy",), "zone-redundant or geo-redundant"),
    Setting("identityAdminSourceCidrs", "Tier-0 admin sources", "Identity", _cidrs, "10.10.50.0/24",
            ("paw ranges", "tier-0 admin source ranges")),
    Setting("identityAllowHubBastion", "Tier-0 access through the hub Bastion", "Identity", _bool, "Yes"),
    Setting("identityDnsServers", "Identity DNS servers", "Identity", _cidrs, "10.145.4.4, 10.145.4.5"),
    Setting("identityKeyVaultAllowedIps", "Tier-0 Key Vault allowed IPs", "Identity", _cidrs, "203.0.113.10"),
    Setting("bastionSku", "Bastion SKU", "Security", _choice(BASTION_ALIASES, "Bastion SKU"), "Standard", ("bastion",)),
    Setting("ddosProtectionPlanId", "DDoS protection plan", "Security", _text, "",
            ("ddos plan",), "resource ID of an existing plan, or empty"),
    Setting("nvaEncryptionAtHost", "Encryption at host", "Security", _bool, "No"),
    Setting("enableResourceLocks", "Delete locks", "Security", _bool, "Yes", ("resource locks",)),
    Setting("logRetentionDays", "Log retention (days)", "Operations", _int, "365", ("log retention",)),
    Setting("logDailyQuotaGb", "Log daily cap (GB)", "Operations", _number, "-1", ("daily cap",), "-1 = no cap"),
    Setting("enableFlowLogs", "VNet flow logs", "Operations", _bool, "Yes", ("flow logs",)),
    Setting("flowLogRetentionDays", "Flow log retention (days)", "Operations", _int, "30"),
    Setting("alertEmailAddresses", "Alert recipients", "Operations", _list, "noc@contoso.com",
            ("alert emails", "alert email addresses")),
    Setting("monthlyBudgetAmount", "Monthly budget", "Operations", _number, "10000", ("budget",), "0 = no budget"),
    Setting("budgetStartDate", "Budget start", "Operations", _date, "2027-01-01"),
]
BY_KEY = {s.key: s for s in SETTINGS}
HELPERS = {"networkBase", "frameworks"}       # designer helpers, not main.bicep parameters


def _norm_label(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower().replace("&", "and")).strip()


LABELS: dict[str, Setting] = {}
for _s in SETTINGS:
    for _l in (_s.label, *_s.aliases, _s.key):
        LABELS.setdefault(_norm_label(_l), _s)


def setting_for(label: str) -> Setting | None:
    n = _norm_label(label)
    if n in LABELS:
        return LABELS[n]
    n = re.sub(r"\s*\(.*?\)\s*", " ", label)        # "Firewall vendor (NGFW)" → "Firewall vendor"
    return LABELS.get(_norm_label(n))


# ---------------------------------------------------------------- tables with one row per item
@dataclass(frozen=True)
class ItemTable:
    kind: str                     # spoke | nsg | region | dns
    title: str
    section: str
    columns: tuple[tuple[str, tuple[str, ...]], ...]   # (field, header aliases); first is the item key
    required: tuple[str, ...]
    example: tuple[tuple[str, ...], ...]


ITEM_TABLES = [
    ItemTable("spoke", "Workload spokes", "Network",
              (("key", ("spoke", "name", "spoke name")), ("purpose", ("purpose", "description", "workload")),
               ("subscription", ("subscription", "landing zone")), ("address_space", ("address space", "cidr", "range")),
               ("subnet", ("subnet", "subnet name"))),
              ("key",),
              (("shared", "Shared services", "Shared services", "10.145.1.0/24", "snet-shared-app"),
               ("prod", "Production", "Production", "10.145.2.0/24", "snet-prod-app"))),
    ItemTable("nsg", "Spoke inbound rules", "Network",
              (("spoke", ("spoke",)), ("name", ("rule", "name", "rule name")), ("priority", ("priority",)),
               ("sources", ("source", "sources", "from")), ("ports", ("ports", "port", "destination ports")),
               ("protocol", ("protocol",))),
              ("spoke", "name", "sources", "ports"),
              (("prod", "allow-https-from-shared", "300", "10.145.1.0/24", "443", "Tcp"),)),
    ItemTable("dns", "DNS forwarding rules", "DNS",
              (("name", ("rule", "name", "rule name")), ("domain", ("domain", "zone")),
               ("targets", ("dns servers", "targets", "forward to", "servers"))),
              ("name", "domain", "targets"),
              (("onprem", "corp.example.com", "192.168.10.4, 192.168.10.5"),)),
    ItemTable("region", "Identity regions", "Identity",
              (("key", ("region", "name", "key")), ("location", ("azure region", "location")),
               ("address_space", ("address space", "cidr", "range")), ("dc_zones", ("dc zones", "zones"))),
              ("key", "location"),
              (("primary", "North Europe", "10.145.4.0/24", "1, 2"),
               ("secondary", "West Europe", "10.146.4.0/24", "1, 2"))),
]


def _match_table(headers: list[str]) -> tuple[ItemTable, dict[str, int]] | None:
    norm = [_norm_label(h) for h in headers]
    best = None
    for t in ITEM_TABLES:
        cols = {}
        for fld, aliases in t.columns:
            for i, h in enumerate(norm):
                if i not in cols.values() and h in {_norm_label(a) for a in aliases}:
                    cols[fld] = i
                    break
        if all(r in cols for r in t.required) and len(cols) >= 2:
            # spoke tables and identity tables share "address space": prefer the most columns matched
            if t.kind == "region" and "location" not in cols:
                continue
            if t.kind == "spoke" and "location" in {_norm_label(h) for h in headers}:
                continue
            if best is None or len(cols) > len(best[1]):
                best = (t, cols)
    return best


# ---------------------------------------------------------------- documents → blocks
@dataclass
class Block:
    kind: str                     # heading | table | bullet | para
    text: str = ""
    level: int = 0
    rows: list[list[str]] = field(default_factory=list)


def markdown_blocks(text: str) -> list[Block]:
    blocks: list[Block] = []
    table: list[list[str]] = []

    def flush():
        if table:
            rows = [r for r in table if not all(re.fullmatch(r":?-{2,}:?", c.strip()) or not c.strip() for c in r)]
            blocks.append(Block("table", rows=rows))
            table.clear()

    for line in text.splitlines():
        s = line.strip()
        if s.startswith("|"):
            table.append([c.strip() for c in s.strip("|").split("|")])
            continue
        flush()
        if not s or s.startswith("<!--"):
            continue
        if m := re.match(r"^(#{1,6})\s+(.*)$", s):
            blocks.append(Block("heading", _strip_md(m.group(2)), len(m.group(1))))
        elif m := re.match(r"^([-*+]|\d+[.)])\s+(.*)$", s):
            blocks.append(Block("bullet", _strip_md(m.group(2))))
        else:
            blocks.append(Block("para", _strip_md(s)))
    flush()
    for b in blocks:
        b.rows = [[_strip_md(c) for c in r] for r in b.rows]
    return blocks


def _strip_md(s: str) -> str:
    s = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), s)
    s = re.sub(r"(?<!\w)[*_](.+?)[*_](?!\w)", r"\1", s)
    s = re.sub(r"\[(.+?)\]\((.+?)\)", r"\1", s)
    return s.replace("`", "").strip()


def docx_blocks(data: bytes) -> list[Block]:
    from docx import Document                       # python-docx (optional dependency)
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(io.BytesIO(data))
    blocks: list[Block] = []
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, doc)
            text = p.text.strip()
            if not text:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            if style.lower().startswith("heading") or style == "Title":
                level = int(re.sub(r"\D", "", style) or 1) if style != "Title" else 1
                blocks.append(Block("heading", text, level))
            elif "list" in style.lower() or child.find(".//{*}numPr") is not None:
                blocks.append(Block("bullet", text))
            else:
                blocks.append(Block("para", text))
        elif tag == "tbl":
            t = Table(child, doc)
            rows = []
            for r in t.rows:
                cells, last = [], None
                for c in r.cells:                    # merged cells repeat: keep one copy
                    if c._tc is last:
                        continue
                    last = c._tc
                    cells.append(c.text.strip())
                rows.append(cells)
            blocks.append(Block("table", rows=rows))
    return blocks


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader                      # optional dependency
    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


KV_LINE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 ()/&%.,'-]{2,60}?)\s*[:|]\s+(.+?)\s*$")


def text_blocks(text: str) -> list[Block]:
    """Plain text (a PDF's text): 'Label: value' lines become a two-column table."""
    blocks: list[Block] = []
    rows: list[list[str]] = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        m = KV_LINE.match(s)
        if m and setting_for(m.group(1)):
            rows.append([m.group(1), m.group(2)])
        elif re.match(r"^([-•*]|\d+[.)])\s+", s):
            blocks.append(Block("bullet", re.sub(r"^([-•*]|\d+[.)])\s+", "", s)))
        elif len(s) < 70 and not s.endswith(".") and re.match(r"^(\d+(\.\d+)*\.?\s+)?[A-Z]", s):
            blocks.append(Block("heading", re.sub(r"^\d+(\.\d+)*\.?\s+", "", s), 2))
        else:
            blocks.append(Block("para", s))
    if rows:
        blocks.append(Block("table", rows=[["Setting", "Value"], *rows]))
    return blocks


def read_document(name: str, data: bytes) -> list[Block]:
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if ext == "docx":
        return docx_blocks(data)
    if ext == "pdf":
        return text_blocks(pdf_text(data))
    text = data.decode("utf-8-sig", errors="replace")
    if ext in {"md", "markdown"} or re.search(r"^\s*(#{1,6} |\|)", text, re.M):
        return markdown_blocks(text)
    return text_blocks(text)


def blocks_markdown(blocks: list[Block]) -> str:
    """Blocks as Markdown: what hld_ai sends for a Word document."""
    out = []
    for b in blocks:
        if b.kind == "heading":
            out.append(f"{'#' * max(1, min(b.level, 6))} {b.text}")
        elif b.kind == "bullet":
            out.append(f"- {b.text}")
        elif b.kind == "para":
            out.append(b.text)
        elif b.rows:
            width = max(len(r) for r in b.rows)
            rows = [r + [""] * (width - len(r)) for r in b.rows]
            out.append("| " + " | ".join(rows[0]) + " |")
            out.append("|" + "---|" * width)
            out.extend("| " + " | ".join(c.replace("\n", " ") for c in r) + " |" for r in rows[1:])
        out.append("")
    return "\n".join(out).strip() + "\n"


# ---------------------------------------------------------------- what the document states
@dataclass
class Row:
    key: str                      # Setting.key
    value: str                    # as written
    source: str                   # the sentence or table row it comes from
    section: str
    confidence: str = "high"      # high | medium | low (AI extraction)


@dataclass
class Item:
    kind: str                     # spoke | nsg | region | dns
    values: dict[str, str]
    source: str
    section: str
    confidence: str = "high"


@dataclass
class Gap:
    requirement: str
    source: str
    section: str
    reason: str = "The landing zone templates don't build this. Plan it separately, or extend the templates."


@dataclass
class RawHld:
    title: str = ""
    version: str = ""
    author: str = ""
    date: str = ""
    rows: list[Row] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


DOC_CONTROL = {"title": "title", "document title": "title", "version": "version", "author": "author",
               "owner": None, "date": "date", "status": None, "document": "title", "name": "title"}
GAP_SECTIONS = re.compile(r"other requirement|additional requirement|not covered|out of scope|open item|"
                          r"further requirement", re.I)
CONTROL_SECTIONS = re.compile(r"document control|document information|revision|version history|approval", re.I)


def _row_text(cells: list[str]) -> str:
    return " | ".join(c for c in cells if c)


def parse_blocks(blocks: list[Block]) -> RawHld:
    """Read a document laid out as the HLD template."""
    raw = RawHld()
    section = ""
    for b in blocks:
        if b.kind == "heading":
            if b.level == 1 and not raw.title:
                raw.title = b.text
            section = b.text
            continue
        if b.kind == "bullet" and GAP_SECTIONS.search(section):
            if re.fullmatch(r"<[^>]*>", b.text.strip()):          # the template's placeholder
                continue
            raw.gaps.append(Gap(b.text, b.text, section))
            continue
        if b.kind != "table" or not b.rows:
            continue
        header = b.rows[0]
        matched = _match_table(header)
        if matched and len(header) > 2:
            table, cols = matched
            for r in b.rows[1:]:
                if not any(c.strip() for c in r):
                    continue
                values = {fld: (r[i] if i < len(r) else "").strip() for fld, i in cols.items()}
                raw.items.append(Item(table.kind, values, _row_text(r), section))
            continue
        control = bool(CONTROL_SECTIONS.search(section))
        start = 1 if (header and _norm_label(header[0]) in {"setting", "decision", "item", "parameter", "field",
                                                              "property", "key", "requirement", "attribute"}) else 0
        for r in b.rows[start:]:
            if len(r) < 2 or not r[0].strip():
                continue
            label, value = r[0].strip(), r[1].strip()
            if control or (not raw.title and _norm_label(label) in DOC_CONTROL):
                fld = DOC_CONTROL.get(_norm_label(label))
                if fld and value and not getattr(raw, fld):
                    setattr(raw, fld, value)
                if control:
                    continue
            s = setting_for(label)
            if s is None:
                if _norm_label(label) not in DOC_CONTROL:
                    raw.notes.append(f"'{label}' ({section or 'no section'}) isn't a setting the designer knows: "
                                     "it's ignored.")
                continue
            if not value or _lower(value) in {"tbc", "tbd", "?"}:
                raw.notes.append(f"{s.label} is left open in the HLD ('{value or 'empty'}'): the designer's default "
                                 "is used.")
                continue
            raw.rows.append(Row(s.key, value, _row_text(r), section))
    return raw


# ---------------------------------------------------------------- interpretation
@dataclass
class Decision:
    param: str                    # parameter, helper, or spokes.<key> / identityRegions.<key> / dnsForwardingRules.<name>
    label: str
    value: Any                    # normalised: what main.bicep takes
    source: str
    section: str
    confidence: str = "high"

    @property
    def display(self) -> str:
        return display_value(self.value)


@dataclass
class Conflict:
    param: str
    label: str
    values: list[dict]            # {"value", "source", "section"}


@dataclass
class HldExtraction:
    document: dict                # name, sha256, method, title, version, author, date, extracted_at, model
    decisions: list[Decision] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return json.loads(json.dumps(asdict(self), default=str))

    @classmethod
    def from_dict(cls, d: dict) -> "HldExtraction":
        return cls(document=dict(d.get("document") or {}),
                   decisions=[Decision(**x) for x in d.get("decisions") or []],
                   gaps=[Gap(**x) for x in d.get("gaps") or []],
                   conflicts=[Conflict(**x) for x in d.get("conflicts") or []],
                   notes=list(d.get("notes") or []))

    def decision(self, param: str) -> Decision | None:
        return next((d for d in self.decisions if d.param == param), None)


def display_value(v: Any) -> str:
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, list):
        return ", ".join(str(x) for x in v) or "none"
    if isinstance(v, dict):
        return json.dumps(v, separators=(", ", ": "))
    return "empty" if v in ("", None) else str(v)


def _key(name: str) -> str:
    """'Shared services' → shared-services: a key the spokes / regions parameters accept."""
    k = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")
    return k[:20] or "spoke"


def _spoke_subscription(v: str) -> str:
    if not v.strip():
        return "connectivity"
    return _choice(SUBSCRIPTION_ALIASES, "spoke subscription (connectivity, shared, prod or avd)")(v)


def _ports(v: str) -> list[str]:
    ports = [p.replace(" ", "") for p in _list(v)]
    for p in ports:
        if not re.fullmatch(r"\*|\d{1,5}(-\d{1,5})?", p):
            raise ValueProblem(f"'{p}' isn't a port or port range")
    return ports


PROTOCOLS = {"": "Tcp", "tcp": "Tcp", "udp": "Udp", "any": "*", "*": "*", "icmp": "Icmp"}


def _protocol(v: str) -> str:
    try:
        return PROTOCOLS[_lower(v)]
    except KeyError:
        raise ValueProblem(f"'{v}' isn't TCP, UDP, ICMP or any") from None


def _sources(v: str) -> list[str]:
    out = []
    for item in _list(v):
        if re.fullmatch(r"[A-Za-z][A-Za-z.]*", item):          # service tags: VirtualNetwork, AzureLoadBalancer
            out.append(item)
        else:
            out.extend(_cidrs(item))
    return out


def _dns_domain(v: str) -> str:
    d = _lower(v)
    if not d:
        raise ValueProblem("the rule needs a domain")
    return d if d.endswith(".") else d + "."


def interpret(raw: RawHld, *, name: str = "", data: bytes = b"", method: str = "template",
              model: str = "") -> HldExtraction:
    ext = HldExtraction(document={
        "name": name, "sha256": hashlib.sha256(data).hexdigest() if data else "", "method": method,
        "model": model, "title": raw.title, "version": raw.version, "author": raw.author, "date": raw.date,
        "extracted_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat()})
    ext.gaps = list(raw.gaps)
    ext.notes = list(raw.notes)
    seen: dict[str, Decision] = {}

    def add(param: str, label: str, value: Any, src: str, section: str, confidence: str) -> None:
        if param in seen:
            prev = seen[param]
            if prev.value != value:
                conflict = next((c for c in ext.conflicts if c.param == param), None)
                if conflict is None:
                    conflict = Conflict(param, label, [{"value": prev.display, "source": prev.source,
                                                        "section": prev.section}])
                    ext.conflicts.append(conflict)
                conflict.values.append({"value": display_value(value), "source": src, "section": section})
            return
        d = Decision(param, label, value, src, section, confidence)
        seen[param] = d
        ext.decisions.append(d)

    def problem(label: str, err: Exception, row_source: str, section: str) -> None:
        ext.gaps.append(Gap(f"{label}: {row_source}", row_source, section, f"{err}. Change it in the designer, or "
                            "plan it outside the landing zone."))

    for r in raw.rows:
        s = BY_KEY.get(r.key)
        if s is None:
            ext.notes.append(f"Unknown setting {r.key} ignored.")
            continue
        try:
            add(s.key, s.label, s.read(r.value), r.source, r.section, r.confidence)
        except ValueProblem as err:
            problem(s.label, err, r.value, r.section)

    spokes: dict[str, Decision] = {}
    for it in [i for i in raw.items if i.kind == "spoke"]:
        v = it.values
        try:
            key = _key(v.get("key", ""))
            value = {"subscription": _spoke_subscription(v.get("subscription", ""))}
            if v.get("address_space"):
                value["addressSpace"] = _cidr(v["address_space"])
            if v.get("subnet"):
                value["subnetName"] = _text(v["subnet"])
            value["purpose"] = _text(v.get("purpose", ""))
            add(f"spokes.{key}", f"Spoke {key}", value, it.source, it.section, it.confidence)
            spokes.setdefault(key, seen[f"spokes.{key}"])
        except ValueProblem as err:
            problem("Spoke", err, it.source, it.section)
    for it in [i for i in raw.items if i.kind == "nsg"]:
        v = it.values
        key = _key(v.get("spoke", ""))
        target = spokes.get(key)
        if target is None:
            ext.gaps.append(Gap(f"Inbound rule {v.get('name', '')} for spoke {key}", it.source, it.section,
                                f"No spoke {key} in the HLD's spoke table."))
            continue
        try:
            rule = {"name": _key(v.get("name", "")) or "rule", "priority": _int(v.get("priority") or "300"),
                    "sourceAddressPrefixes": _sources(v.get("sources", "")),
                    "destinationPortRanges": _ports(v.get("ports", "")), "protocol": _protocol(v.get("protocol", "")),
                    "direction": "Inbound", "access": "Allow"}
            target.value.setdefault("nsgRules", []).append(rule)
            target.source += f"\n{it.source}"
        except ValueProblem as err:
            problem(f"Inbound rule for spoke {key}", err, it.source, it.section)
    for it in [i for i in raw.items if i.kind == "region"]:
        v = it.values
        try:
            key = _key(v.get("key", ""))
            value = {"location": _regions_in(v.get("location", ""))}
            if v.get("address_space"):
                value["addressSpace"] = _cidr(v["address_space"])
            if v.get("dc_zones"):
                value["dcZones"] = _zones(v["dc_zones"])
            add(f"identityRegions.{key}", f"Identity region {key}", value, it.source, it.section, it.confidence)
        except ValueProblem as err:
            problem("Identity region", err, it.source, it.section)
    for it in [i for i in raw.items if i.kind == "dns"]:
        v = it.values
        try:
            name_ = _key(v.get("name", ""))
            value = {"domain": _dns_domain(v.get("domain", "")), "targets": _cidrs(v.get("targets", ""))}
            add(f"dnsForwardingRules.{name_}", f"DNS forwarding rule {name_}", value, it.source, it.section,
                it.confidence)
        except ValueProblem as err:
            problem("DNS forwarding rule", err, it.source, it.section)

    # cross-checks the template can't express
    vendor = seen.get("nvaVendor")
    lic = seen.get("nvaLicenseType")
    if vendor and lic and lic.value not in NVA_VENDORS[vendor.value].licenses:
        ext.gaps.append(Gap(f"Firewall licence {lic.display}", lic.source, lic.section,
                            f"{NVA_VENDORS[vendor.value].label} doesn't offer a {lic.display} licence: the vendor "
                            "default is used."))
        ext.decisions.remove(lic)
    ha = seen.get("nvaHaMode")
    if vendor and ha and ha.value not in NVA_VENDORS[vendor.value].ha_modes:
        ext.gaps.append(Gap(f"Firewall high availability {ha.display}", ha.source, ha.section,
                            f"{NVA_VENDORS[vendor.value].label} supports {', '.join(NVA_VENDORS[vendor.value].ha_modes)} "
                            f"here: the designer picks {NVA_VENDORS[vendor.value].ha_modes[0]}."))
        ext.decisions.remove(ha)
    return ext


# ---------------------------------------------------------------- extraction → design
def parameters(decisions: list[Decision]) -> dict[str, Any]:
    """main.bicep parameter values for a set of decisions (helpers left out)."""
    params: dict[str, Any] = {}
    for d in decisions:
        if d.param in HELPERS:
            continue
        if "." in d.param:
            group, key = d.param.split(".", 1)
            value = {k: v for k, v in d.value.items() if k != "purpose"}
            params.setdefault(group, {})[key] = value
        else:
            params[d.param] = d.value
    return params


def apply(ext: HldExtraction, base: LandingZoneConfig | None = None,
          skip: set[str] | None = None) -> tuple[LandingZoneConfig, list[str]]:
    """Build a design from an extraction. `skip`: decisions the reviewer rejected (by param)."""
    from . import brownfield, compliance                     # brownfield imports bicepparam, which imports model
    skip = skip or set()
    decisions = [d for d in ext.decisions if d.param not in skip]
    cfg = LandingZoneConfig()
    if base is not None:
        cfg.github_repo, cfg.github_environment = base.github_repo, base.github_environment
    notes: list[str] = []
    by = {d.param: d for d in decisions}

    if "frameworks" in by:
        cfg.frameworks = list(by["frameworks"].value)
    if "networkBase" in by:
        cfg.network_base = by["networkBase"].value
    elif "hubAddressSpace" in by:
        a, b = by["hubAddressSpace"].value.split(".")[:2]
        cfg.network_base = f"{a}.{b}.0.0/16"
    if "location" in by:
        cfg.set_primary_location(by["location"].value)
    cfg.derive_addresses()

    params = parameters(decisions)
    labels = {d.param.split(".", 1)[1]: d.value.get("purpose", "") for d in decisions if d.param.startswith("spokes.")}
    brownfield.apply_parameters(cfg, params, labels, notes)
    if "nvaVendor" in params:                                 # coerce HA mode / licence / size the HLD left out
        stated = {k: getattr(cfg, k) for k in ("nva_ha_mode", "nva_license_type", "nva_size")}
        cfg.set_nva_vendor(cfg.nva_vendor)
        for k, before in stated.items():
            if getattr(cfg, k) != before:
                notes.append(f"{k} changed from {before or 'default'} to {getattr(cfg, k)} to suit "
                             f"{cfg.vendor.label}.")

    explicit = {"hub": "hubAddressSpace" in params}
    explicit.update({f"spoke-{k}": "addressSpace" in v for k, v in (params.get("spokes") or {}).items()})
    explicit.update({f"identity-{k}": "addressSpace" in v for k, v in (params.get("identityRegions") or {}).items()})
    if all(explicit.values()):
        brownfield.settle_addressing(cfg, notes, source="HLD's")
    else:
        stated = {k: v for k, v in cfg.all_address_spaces().items() if explicit.get(k)}
        cfg.auto_addressing = True
        cfg.derive_addresses()
        planned = [k for k, on in explicit.items() if not on]
        if planned:
            notes.append(f"The HLD gives no address space for {', '.join(planned)}: planned from {cfg.network_base}.")
        moved = [f"{k} {v} → {cfg.all_address_spaces()[k]}" for k, v in stated.items()
                 if cfg.all_address_spaces().get(k) != v]
        if moved:
            notes.append("To keep one consistent plan, the designer re-planned addresses the HLD states: "
                         f"{'; '.join(moved)}. Switch to manual addressing to set them as written.")

    cfg.resilience = cfg.matching_preset()
    for msg in compliance.enforce(cfg):
        notes.append(f"Compliance baseline: {msg}")
    cfg.hld = ext.to_dict()
    cfg.hld["skipped"] = sorted(skip)
    return cfg, notes


# ---------------------------------------------------------------- traceability
AS_DESIGNED, CHANGED, NOT_APPLIED = "as designed", "changed", "not applied"


@dataclass
class TraceRow:
    decision: Decision
    current: Any
    status: str                   # as designed | changed | not applied


def current_value(cfg: LandingZoneConfig, param: str) -> Any:
    from .bicepparam import param_values
    from .brownfield import OMITTED
    if param == "frameworks":
        return list(cfg.frameworks)
    if param == "networkBase":
        return cfg.network_base
    values = param_values(cfg)
    if "." in param:
        group, key = param.split(".", 1)
        return (values.get(group) or {}).get(key)
    v = values.get(param)
    return OMITTED.get(param, v) if v is None else v


def _same(stated: Any, current: Any) -> bool:
    if isinstance(stated, dict):
        if not isinstance(current, dict):
            return False
        for k, v in stated.items():
            if k == "purpose":
                continue
            c = current.get(k)
            if k == "nsgRules":
                key = lambda r: (r.get("name"), r.get("priority"))  # noqa: E731
                if sorted(map(key, v)) != sorted(map(key, c or [])):
                    return False
            elif not _same(v, c):
                return False
        return True
    if isinstance(stated, list) and isinstance(current, list):
        return [str(x) for x in stated] == [str(x) for x in current]
    if isinstance(stated, (int, float)) and isinstance(current, (int, float)) and not isinstance(stated, bool):
        return float(stated) == float(current)
    return stated == current


def trace(cfg: LandingZoneConfig, ext: HldExtraction | None = None) -> list[TraceRow]:
    ext = ext or (HldExtraction.from_dict(cfg.hld) if getattr(cfg, "hld", None) else None)
    if ext is None:
        return []
    skipped = set((getattr(cfg, "hld", None) or {}).get("skipped") or [])
    rows = []
    for d in ext.decisions:
        cur = current_value(cfg, d.param)
        if d.param in skipped or cur is None:
            status = NOT_APPLIED
        else:
            status = AS_DESIGNED if _same(d.value, cur) else CHANGED
        rows.append(TraceRow(d, cur, status))
    return rows


# ---------------------------------------------------------------- the template
def template_markdown() -> str:
    """docs/hld-template.md: the layout parse_blocks() reads. Generated from SETTINGS and ITEM_TABLES."""
    out = ["# <Landing zone name> – High-level design", "",
           "<!-- Fill in the Value column. Leave a row empty (or TBC) to use the designer's default. Rows you don't "
           "need can be deleted. Don't rename the labels in the first column: the Landing Zone Designer reads them "
           "(Import HLD). Free-form documents work too, with AI extraction. -->", "",
           "## Document control", "", "| Item | Value |", "|---|---|",
           "| Title | <Landing zone name> high-level design |", "| Version | 0.1 |", "| Author | <name> |",
           "| Date | <YYYY-MM-DD> |", "| Status | Draft |", ""]
    sections = list(dict.fromkeys(s.section for s in SETTINGS))
    intro = {
        "Organisation": "Who owns the landing zone and where it runs. Compliance frameworks switch on the designer's "
                        "NIS2 and DORA baselines.",
        "Subscriptions": "One subscription per landing zone. Connectivity and identity must differ.",
        "Network": "Give one /16 Address range and the designer plans every address space, or state each one.",
        "DNS": "The DNS Private Resolver answers every spoke and forwards the AD domain to the domain controllers.",
        "Firewall": "The hub firewall every spoke routes through.",
        "Identity": "Tier-0 domain controllers in their own subscription, in two or more regions.",
        "Security": "",
        "Operations": "",
    }
    n = 1
    for sec in sections:
        out += [f"## {n}. {sec}", ""]
        if intro.get(sec):
            out += [intro[sec], ""]
        out += ["| Setting | Value | Notes |", "|---|---|---|"]
        out += [f"| {s.label} | {s.example} | {s.hint} |" for s in SETTINGS if s.section == sec]
        out.append("")
        for t in ITEM_TABLES:
            if t.section == sec:
                out += [f"### {t.title}", "", "| " + " | ".join(c[1][0].capitalize() for c in t.columns) + " |",
                        "|" + "---|" * len(t.columns)]
                out += ["| " + " | ".join(r) + " |" for r in t.example]
                out.append("")
        n += 1
    out += [f"## {n}. Other requirements", "",
            "List anything else the landing zone must provide, one bullet each. The designer reports these as gaps "
            "to plan separately (for example hybrid connectivity, Azure Policy, Defender for Cloud).", "",
            "- <requirement>", ""]
    return "\n".join(out)


def blocks_docx(blocks: list[Block]) -> bytes:
    """Write blocks as a Word document (the template and the sample HLD in .docx)."""
    from docx import Document
    doc = Document()
    for b in blocks:
        if b.kind == "heading":
            doc.add_heading(b.text, level=min(max(b.level, 1), 4) if b.level > 1 else 0)
        elif b.kind == "bullet":
            doc.add_paragraph(b.text, style="List Bullet")
        elif b.kind == "para":
            doc.add_paragraph(b.text)
        elif b.rows:
            width = max(len(r) for r in b.rows)
            t = doc.add_table(rows=0, cols=width)
            t.style = "Table Grid"
            for i, r in enumerate(b.rows):
                cells = t.add_row().cells
                for j in range(width):
                    cells[j].text = r[j] if j < len(r) else ""
                    if i == 0:
                        for run in cells[j].paragraphs[0].runs:
                            run.bold = True
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def import_document(name: str, data: bytes) -> HldExtraction:
    """Template import end to end (no AI)."""
    return interpret(parse_blocks(read_document(name, data)), name=name, data=data, method="template")


def write_templates(repo_root) -> list[str]:
    """Regenerate docs/hld-template.md and .docx (python -m lzdesigner.hld --write-templates)."""
    from pathlib import Path
    root = Path(repo_root)
    md = template_markdown()
    (root / TEMPLATE_PATH).write_text(md)
    (root / TEMPLATE_PATH.replace(".md", ".docx")).write_bytes(blocks_docx(markdown_blocks(md)))
    return [TEMPLATE_PATH, TEMPLATE_PATH.replace(".md", ".docx")]


if __name__ == "__main__":
    import argparse
    import sys
    from pathlib import Path
    ap = argparse.ArgumentParser(description="HLD import: write the template, or read a document")
    ap.add_argument("--write-templates", action="store_true", help="regenerate docs/hld-template.md and .docx")
    ap.add_argument("--docx", nargs=2, metavar=("MARKDOWN", "DOCX"), help="convert a Markdown HLD to Word")
    ap.add_argument("document", nargs="?", help="print what an HLD in the template layout states")
    a = ap.parse_args()
    root = Path(__file__).resolve().parents[2]
    if a.write_templates:
        print("\n".join(write_templates(root)))
    if a.docx:
        Path(a.docx[1]).write_bytes(blocks_docx(markdown_blocks(Path(a.docx[0]).read_text())))
    if a.document:
        path = Path(a.document)
        ext = import_document(path.name, path.read_bytes())
        json.dump(ext.to_dict(), sys.stdout, indent=2)
        print()
