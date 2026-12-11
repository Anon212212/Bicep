"""Input validation – mirrors lib/validation.bicep (the rules main.bicep
enforces with fail()) and adds checks Bicep can't make offline (SSH key
format, e-mail addresses, region capabilities). Fixing everything here means
the deployment won't fail on its parameters; tests/test_bicep_integration.py
keeps the two rule sets in step."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from itertools import combinations

from .catalog import ENVIRONMENTS, REGIONS
from .model import LandingZoneConfig

GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
PREFIX = re.compile(r"^[a-z][a-z0-9-]{1,14}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SSH_KEY = re.compile(r"^(ssh-(rsa|ed25519)|ecdsa-sha2-nistp(256|384|521)) [A-Za-z0-9+/]+={0,3}( .*)?$")
PORTS = re.compile(r"^(\*|\d{1,5}(-\d{1,5})?)$")
SERVICE_TAGS = {"VirtualNetwork", "AzureLoadBalancer", "Internet", "*", "Any"}
RESERVED_USERS = {"administrator", "admin", "user", "guest", "root"}
DNS_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
RULE_NAME = re.compile(r"^[a-z][a-z0-9-]{0,79}$")


def is_dns_name(name: str) -> bool:
    """Dot-separated lowercase labels without a trailing dot (lib/validation.bicep isDnsName)."""
    return 1 <= len(name or "") <= 253 and all(DNS_LABEL.match(label) for label in name.split("."))


def is_ipv4(value: str) -> bool:
    try:
        return isinstance(ipaddress.ip_address(value), ipaddress.IPv4Address) and value.count(".") == 3
    except ValueError:
        return False


@dataclass(frozen=True)
class Issue:
    field: str
    message: str
    section: str


def valid_ssh_public_key(text: str) -> bool:
    """OpenSSH public key whose base64 blob decodes and declares the same key type
    (the same check azurerm performs)."""
    import base64
    import struct
    text = (text or "").strip()
    if not SSH_KEY.match(text):
        return False
    kind, blob = text.split()[:2]
    try:
        raw = base64.b64decode(blob, validate=True)
        (n,) = struct.unpack(">I", raw[:4])
        return raw[4:4 + n].decode() == kind and len(raw) > 4 + n
    except (ValueError, struct.error, UnicodeDecodeError):
        return False


def _cidr(value: str) -> ipaddress.IPv4Network | None:
    try:
        return ipaddress.IPv4Network(value, strict=False)
    except (ValueError, TypeError):
        return None


def validate(cfg: LandingZoneConfig) -> list[Issue]:
    issues: list[Issue] = []

    def add(fld: str, msg: str, section: str) -> None:
        issues.append(Issue(fld, msg, section))

    # Organisation
    if not PREFIX.match(cfg.org_prefix or ""):
        add("org_prefix", "2–15 lowercase letters, digits or hyphens, starting with a letter.", "Basics")
    if cfg.environment not in ENVIRONMENTS:
        add("environment", "Choose an environment from the list.", "Basics")
    if not cfg.owner.strip():
        add("owner", "Owner is a mandatory tag (team or email).", "Basics")
    if not cfg.cost_center.strip():
        add("cost_center", "Cost centre is a mandatory tag.", "Basics")
    if cfg.location not in REGIONS:
        add("location", "Choose a region that supports Availability Zones.", "Basics")

    # Subscriptions / access
    if not GUID.match(cfg.subscription_id or ""):
        add("subscription_id", "Connectivity subscription ID must be a GUID.", "Basics")
    if not GUID.match(cfg.identity_subscription_id or ""):
        add("identity_subscription_id", "Identity subscription ID must be a GUID.", "Identity")
    elif cfg.subscription_id and cfg.subscription_id.lower() == cfg.identity_subscription_id.lower():
        add("identity_subscription_id", "Tier-0 identity must use its own subscription.", "Identity")
    if not valid_ssh_public_key(cfg.nva_admin_ssh_public_key):
        add("nva_admin_ssh_public_key", "Paste an OpenSSH public key (ssh-ed25519 / ssh-rsa …).", "Security")

    # Landing-zone subscriptions for spokes
    from .model import SPOKE_SUBSCRIPTION_FIELDS, SPOKE_SUBSCRIPTIONS
    labels = {"subscription_id": "Connectivity", "identity_subscription_id": "Identity",
              **{SPOKE_SUBSCRIPTION_FIELDS[t]: SPOKE_SUBSCRIPTIONS[t] for t in SPOKE_SUBSCRIPTION_FIELDS}}
    used = cfg.used_spoke_subscriptions()
    for target in used:
        fld = SPOKE_SUBSCRIPTION_FIELDS[target]
        if not GUID.match(getattr(cfg, fld) or ""):
            users = ", ".join(s.key for s in cfg.spokes if s.subscription == target)
            add(fld, f"{labels[fld]} subscription ID must be a GUID (used by spoke {users}).", "Basics")
    for sp in cfg.spokes:
        if sp.subscription not in SPOKE_SUBSCRIPTIONS:
            add("spokes", f"Spoke '{sp.key}': choose connectivity, shared services or production.", "Network")
    used_fields = {SPOKE_SUBSCRIPTION_FIELDS[t] for t in used}
    chosen = {f: getattr(cfg, f).lower() for f in labels if GUID.match(getattr(cfg, f) or "")
              and (f in ("subscription_id", "identity_subscription_id") or f in used_fields)}
    seen: dict[str, str] = {}
    for f, sid in chosen.items():
        if sid in seen and f != "identity_subscription_id":
            add(f, f"{labels[f]} and {labels[seen[sid]]} must be different subscriptions.", "Basics")
        seen.setdefault(sid, f)

    # Network
    named = cfg.all_address_spaces()
    nets: dict[str, ipaddress.IPv4Network] = {}
    for name, value in named.items():
        n = _cidr(value)
        if n is None:
            add(f"cidr:{name}", f"{name}: '{value}' is not a valid CIDR.", "Network")
        else:
            nets[name] = n
    hub = nets.get("hub")
    if hub is not None and hub.prefixlen > 24:
        add("hub_address_space", "Hub must be /24 or larger.", "Network")
    for (a, na), (b, nb) in combinations(nets.items(), 2):
        if na.overlaps(nb):
            add(f"cidr:{b}", f"{a} ({na}) overlaps {b} ({nb}).", "Network")
    for c in cfg.nva_mgmt_source_cidrs:
        if _cidr(c) is None:
            add("nva_mgmt_source_cidrs", f"'{c}' is not a valid CIDR.", "Security")
        elif _cidr(c).prefixlen == 0:
            add("nva_mgmt_source_cidrs", "SSH must never be open to 0.0.0.0/0.", "Security")

    # DNS
    rules = cfg.dns_forwarding_rules
    if not cfg.enable_dns_resolver and (cfg.ad_domain_name or rules):
        add("enable_dns_resolver", "The AD domain and forwarding rules need the DNS Private Resolver.", "Network")
    if cfg.ad_domain_name and not (is_dns_name(cfg.ad_domain_name) and "." in cfg.ad_domain_name):
        add("ad_domain_name", "AD domain must be a DNS domain such as corp.contoso.com (lowercase, no trailing dot).",
            "Network")
    names = [r.name for r in rules]
    for r in rules:
        where = f"Forwarding rule '{r.name}'"
        if not RULE_NAME.match(r.name or ""):
            add("dns_forwarding_rules", f"{where}: name must be lowercase letters, digits or hyphens, starting with a "
                                        "letter.", "Network")
        if r.name == "ad-domain" and cfg.ad_domain_name:
            add("dns_forwarding_rules", f"{where}: the name ad-domain is reserved for the AD domain.", "Network")
        if not (r.domain.endswith(".") and is_dns_name(r.domain[:-1])):
            add("dns_forwarding_rules", f"{where}: domain must end in a dot, e.g. corp.example.com.", "Network")
        if not 1 <= len(r.targets) <= 6 or not all(is_ipv4(t) for t in r.targets):
            add("dns_forwarding_rules", f"{where}: needs 1–6 IPv4 DNS servers.", "Network")
    if len(set(names)) != len(names):
        add("dns_forwarding_rules", "Forwarding rule names must be unique.", "Network")
    domains = [r.domain for r in rules] + ([cfg.ad_domain_name + "."] if cfg.ad_domain_name else [])
    if len(set(domains)) != len(domains):
        add("dns_forwarding_rules", "Each domain can have only one forwarding rule (the AD domain has its own).",
            "Network")
    zones = cfg.private_dns_zones
    if not all(is_dns_name(z) for z in zones) or len(set(zones)) != len(zones):
        add("private_dns_zones", "Private DNS zones must be unique DNS names such as privatelink.vaultcore.azure.net.",
            "Network")

    # Spokes
    keys = [sp.key for sp in cfg.spokes]
    if len(set(keys)) != len(keys):
        add("spokes", "Spoke names must be unique.", "Network")
    for sp in cfg.spokes:
        if not re.match(r"^[a-z][a-z0-9]{1,15}$", sp.key or ""):
            add("spokes", f"Spoke '{sp.key}': 2–16 lowercase letters/digits, starting with a letter.", "Network")
        seen = set()
        for r in sp.nsg_rules:
            where = f"Spoke '{sp.key}' rule '{r.name}'"
            if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$", r.name or ""):
                add("spokes", f"{where}: name must be letters, digits, '-', '_' or '.'.", "Network")
            if not 300 <= int(r.priority or 0) <= 3900:
                add("spokes", f"{where}: priority must be 300–3900 (baseline rules use the rest).", "Network")
            if (r.direction, r.priority) in seen:
                add("spokes", f"{where}: duplicate priority {r.priority}.", "Network")
            seen.add((r.direction, r.priority))
            if r.direction not in ("Inbound", "Outbound") or r.access not in ("Allow", "Deny") \
                    or r.protocol not in ("Tcp", "Udp", "Icmp", "*"):
                add("spokes", f"{where}: invalid direction, access or protocol.", "Network")
            if not r.source_address_prefixes or not r.destination_port_ranges:
                add("spokes", f"{where}: needs at least one source and one port.", "Network")
            for src in r.source_address_prefixes:
                if src not in SERVICE_TAGS and _cidr(src) is None:
                    add("spokes", f"{where}: '{src}' is not a CIDR or allowed service tag.", "Network")
            for port in r.destination_port_ranges:
                if not PORTS.match(port):
                    add("spokes", f"{where}: '{port}' is not a port, range or '*'.", "Network")
            if r.direction == "Inbound" and r.access == "Allow" and any(
                    x in ("*", "0.0.0.0/0", "Internet", "Any") for x in r.source_address_prefixes):
                add("spokes", f"{where}: inbound from the Internet is not allowed.", "Network")

    # Firewall appliance
    from .catalog import NVA_HA_MODES, NVA_VENDORS, vm_vcpus
    v = NVA_VENDORS.get(cfg.nva_vendor)
    if v is None:
        add("nva_vendor", "Choose a firewall appliance.", "Firewall")
    else:
        if cfg.nva_ha_mode not in v.ha_modes:
            allowed = ", ".join(NVA_HA_MODES[m].split(" –")[0] for m in v.ha_modes)
            add("nva_ha_mode", f"{v.label} supports: {allowed}.", "Firewall")
        if cfg.nva_license_type and cfg.nva_license_type not in v.licenses:
            add("nva_license_type", f"{v.label} licence must be one of {', '.join(v.licenses)}.", "Firewall")
        if cfg.nva_vendor != "linux" and vm_vcpus(cfg.nva_size) < 4:
            add("nva_size", f"{v.label} needs at least 4 vCPUs for accelerated networking.", "Firewall")
    if (cfg.nva_admin_username or "").lower() in RESERVED_USERS or not cfg.nva_admin_username:
        add("nva_admin_username", "Choose a non-reserved NVA admin username.", "Security")

    # Resilience
    if len(set(cfg.nva_zones)) < 2:
        add("nva_zones", "At least two NVAs in distinct zones are required.", "Resilience")

    # Identity
    if len(cfg.identity_regions) < 2:
        add("identity_regions", "Identity needs at least two regions.", "Identity")
    locations = [r.location for r in cfg.identity_regions]
    if len(set(locations)) != len(locations):
        add("identity_regions", "Each identity region must be a different Azure region.", "Identity")
    keys = [r.key for r in cfg.identity_regions]
    if len(set(keys)) != len(keys):
        add("identity_regions", "Identity region names must be unique.", "Identity")
    for r in cfg.identity_regions:
        if r.location not in REGIONS:
            add("identity_regions", f"{r.key}: choose a zone-capable region.", "Identity")
        if len(set(r.dc_zones)) < 2:
            add("identity_regions", f"{r.key}: at least two DCs in distinct zones.", "Identity")
        if not re.match(r"^[a-z][a-z0-9]{1,15}$", r.key):
            add("identity_regions", f"'{r.key}': region names are lowercase letters/digits.", "Identity")
    if (cfg.dc_admin_username or "").lower() in RESERVED_USERS or not cfg.dc_admin_username:
        add("dc_admin_username", "Choose a non-reserved admin username.", "Identity")
    for c in cfg.identity_admin_source_cidrs + cfg.identity_key_vault_allowed_ips + cfg.identity_dns_servers:
        if _cidr(c) is None:
            add("identity", f"'{c}' is not a valid IP/CIDR.", "Identity")

    # Operations
    if not 30 <= cfg.log_retention_days <= 730:
        add("log_retention_days", "Log retention must be 30–730 days.", "Operations")
    if cfg.flow_log_retention_days < 1:
        add("flow_log_retention_days", "Flow-log retention must be at least 1 day.", "Operations")
    for e in cfg.alert_email_addresses:
        if not EMAIL.match(e):
            add("alert_email_addresses", f"'{e}' is not a valid email address.", "Operations")
    if cfg.monthly_budget_amount < 0:
        add("monthly_budget_amount", "Budget cannot be negative.", "Operations")
    if cfg.monthly_budget_amount > 0 and not cfg.alert_email_addresses:
        add("monthly_budget_amount", "A budget needs at least one alert email.", "Operations")
    if cfg.monthly_budget_amount > 0 and not re.match(r"^\d{4}-(0[1-9]|1[0-2])-01$", cfg.budget_start_date or ""):
        add("budget_start_date", "Budget start must be the first day of a month (YYYY-MM-01).", "Operations")
    if not 1 <= cfg.nva_cpu_alert_threshold <= 100:
        add("nva_cpu_alert_threshold", "CPU threshold must be 1–100 %.", "Operations")

    # Pipeline (optional – only validated when filled in)
    if cfg.github_repo and not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", cfg.github_repo):
        add("github_repo", "GitHub repository must be OWNER/REPO.", "Export")
    if not re.match(r"^[A-Za-z0-9_.-]{1,64}$", cfg.github_environment or ""):
        add("github_environment", "GitHub environment: letters, digits, '-', '_' or '.'.", "Export")

    return issues
