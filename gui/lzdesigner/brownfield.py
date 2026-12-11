"""Brownfield: start from what is already in Azure.

Three read-only helpers, all driven by an ArmClient (or a fake tenant):

  find_deployments()       landing zone deployments recorded on the connectivity
                           subscription. Azure keeps the parameters of every
                           `az deployment sub create`, so a design can be rebuilt
                           exactly: config_from_parameters().
  compare()                what deploying the current design would change against
                           a deployment, with the changes Azure rejects or that
                           cause downtime marked as such.
  inventory()              the landing zone VNets Azure has, against the plan:
                           not deployed yet, different, or left behind by an
                           earlier design (deployments are incremental).
  suggest_network_base()   a /16 whose whole address plan avoids every VNet in
                           the tenant, for a new landing zone in a busy tenant.

Nothing is written to Azure.
"""

from __future__ import annotations

import copy
import ipaddress
import re
from dataclasses import dataclass, field
from typing import Any

from .bicepparam import SECTIONS, param_values
from .catalog import REGIONS
from .model import DEFAULT_PRIVATE_DNS_ZONES, DnsRule, IdentityRegion, LandingZoneConfig, NsgRule, Spoke, next_month_start

# Parameters every landing zone deployment of main.bicep has.
SIGNATURE = {"orgPrefix", "connectivitySubscriptionId", "identitySubscriptionId", "identityRegions", "nvaVendor"}

# Set by the pipeline on every run, never part of the design.
PIPELINE = {"useKeyVaultSecrets", "nvaVipNodeIndex"}

# main.bicep parameters the designer doesn't expose, with their template defaults
# (tests/test_brownfield.py checks these against main.bicep). A deployment that set
# one of them needs it added to the parameter file by hand, or it goes back to this.
UNMANAGED_DEFAULTS: dict[str, Any] = {
    "logAnalyticsSku": "PerGB2018",
    "networkWatcherName": "",
    "networkWatcherResourceGroup": "NetworkWatcherRG",
    "nvaFortigateLicenseTokensSecretName": "",
    "nvaFortigateInternalCidrs": ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"],
    "nvaPaloAltoBootstrap": None,
    "nvaPaloAltoBootstrapAccessKeySecretName": "",
    "nvaPaloAltoMgmtInterfaceSwap": False,
    "nvaCustomData": "",
    "nvaMarketplaceOffer": "",
    "nvaMarketplaceSku": "",
}

# What main.bicep uses when the designer leaves a parameter out (param_values → None).
OMITTED = {
    "nvaLicenseType": "",
    "nvaAcceptMarketplaceTerms": False,
    "budgetStartDate": "",
    "ddosProtectionPlanId": "",
    "sharedServicesSubscriptionId": "",
    "productionSubscriptionId": "",
    "avdSubscriptionId": "",
    "adDomainName": "",
    "dnsForwardingRules": {},
    "privateDnsZones": DEFAULT_PRIVATE_DNS_ZONES,   # main.bicep's default, evaluated for Azure public cloud
}

# Parameters added after the first release, with the value that matches how a deployment
# made before them behaves. A deployment without them is imported with these.
INTRODUCED_LATER = {
    "enableDnsResolver": False,
    "adDomainName": "",
    "dnsForwardingRules": {},
    "privateDnsZones": [],
}

FIELD_FOR = {param: fld for _, pairs in SECTIONS for fld, param in pairs}
LABEL_FOR = {param: title for title, pairs in SECTIONS for _, param in pairs}
INT_FIELDS = {"dc_data_disk_size_gb", "log_retention_days", "flow_log_retention_days", "nva_cpu_alert_threshold"}
NUMBER_FIELDS = {"log_daily_quota_gb", "monthly_budget_amount"}
LIST_FIELDS = {"zones", "nva_zones", "nva_mgmt_source_cidrs", "identity_admin_source_cidrs", "identity_dns_servers",
               "identity_key_vault_allowed_ips", "alert_email_addresses", "private_dns_zones"}
SPOKE_LABELS = {"shared": "Shared services", "prod": "Production", "avd": "Azure Virtual Desktop"}
BASTION_ORDER = ["Developer", "Basic", "Standard", "Premium"]

# Risk levels for a change
INFO, WARN, HIGH = "info", "warn", "high"


# ---------------------------------------------------------------- deployments
@dataclass
class Deployment:
    name: str
    subscription_id: str
    timestamp: str
    state: str
    parameters: dict[str, Any]          # plain values: {"orgPrefix": "contoso", ...}

    @property
    def summary(self) -> str:
        p = self.parameters
        spokes = p.get("spokes") or {}
        return (f"{p.get('orgPrefix', '?')} · {p.get('environment', '?')} · {p.get('location', '?')} · "
                f"{p.get('nvaVendor', '?')} {p.get('nvaHaMode', '')} · {len(spokes)} spoke{'s' if len(spokes) != 1 else ''}")


def plain_parameters(raw: dict) -> dict[str, Any]:
    """{"x": {"type": "String", "value": 1}} → {"x": 1}. Secure parameters have no value and are left out."""
    return {k: v["value"] for k, v in (raw or {}).items() if isinstance(v, dict) and "value" in v}


def find_deployments(client, subscription_id: str) -> list[Deployment]:
    """Landing zone deployments on a subscription, newest first."""
    found = []
    for d in client.deployments(subscription_id):
        props = d.get("properties", {})
        params = plain_parameters(props.get("parameters"))
        if not SIGNATURE <= params.keys():
            continue
        found.append(Deployment(d.get("name", ""), subscription_id, props.get("timestamp", ""),
                                props.get("provisioningState", ""), params))
    return sorted(found, key=lambda x: x.timestamp, reverse=True)


# ---------------------------------------------------------------- deployment → design
def _rules(items) -> list[NsgRule]:
    return [NsgRule(name=r.get("name", ""), priority=int(r.get("priority", 300)),
                    source_address_prefixes=list(r.get("sourceAddressPrefixes") or []),
                    destination_port_ranges=[str(x) for x in r.get("destinationPortRanges") or []],
                    direction=r.get("direction") or "Inbound", access=r.get("access") or "Allow",
                    protocol=r.get("protocol") or "Tcp") for r in items or []]


def apply_parameters(cfg: LandingZoneConfig, params: dict[str, Any], labels: dict[str, str],
                     notes: list[str]) -> None:
    """Set the design fields for main.bicep parameter values (shared with the HLD import)."""
    for param, value in params.items():
        if param in PIPELINE:
            continue
        if param in UNMANAGED_DEFAULTS:
            if value != UNMANAGED_DEFAULTS[param]:
                notes.append(f"{param} was deployed with a value the designer doesn't manage. Add it to the "
                             "parameter file by hand, or the next deployment sets it back to the default.")
            continue
        fld = FIELD_FOR.get(param)
        if fld is None:
            notes.append(f"{param} isn't a parameter this version of the designer knows. It's ignored.")
            continue
        if fld == "spokes":
            cfg.spokes = [Spoke(key, item.get("addressSpace", ""), item.get("subnetName") or "",
                                _rules(item.get("nsgRules")),
                                description=labels.get(key) or SPOKE_LABELS.get(key, ""),
                                subscription=item.get("subscription") or "connectivity")
                          for key, item in (value or {}).items()]
        elif fld == "identity_regions":
            cfg.identity_regions = [IdentityRegion(key, item.get("location", ""), item.get("addressSpace", ""),
                                                   list(item.get("dcZones") or ["1", "2"]))
                                    for key, item in (value or {}).items()]
            for key, item in (value or {}).items():
                if item.get("nextHopIp"):
                    notes.append(f"Identity region {key} has a custom nextHopIp, which the designer doesn't manage. "
                                 "Add it to the parameter file by hand.")
        elif fld == "dns_forwarding_rules":
            cfg.dns_forwarding_rules = [DnsRule(name, item.get("domain", ""), [str(t) for t in item.get("targets") or []])
                                        for name, item in (value or {}).items()]
        elif fld in INT_FIELDS:
            setattr(cfg, fld, int(value))
        elif fld in NUMBER_FIELDS:
            setattr(cfg, fld, value)
        elif fld in LIST_FIELDS:
            setattr(cfg, fld, [str(x) for x in value or []])
        elif fld == "tags":
            setattr(cfg, fld, dict(value or {}))
        elif fld == "budget_start_date":
            cfg.budget_start_date = value or next_month_start()
        else:
            setattr(cfg, fld, value if value is not None else "")


def settle_addressing(cfg: LandingZoneConfig, notes: list[str], source: str = "deployed") -> None:
    """Set the designer helpers: the /16 the hub sits in, and whether the automatic plan reproduces the design's."""
    try:
        hub = ipaddress.IPv4Network(cfg.hub_address_space, strict=False)
        a, b = str(hub.network_address).split(".")[:2]
        cfg.network_base = f"{a}.{b}.0.0/16"
        trial = copy.deepcopy(cfg)
        trial.derive_addresses()
        cfg.auto_addressing = trial.all_address_spaces() == cfg.all_address_spaces()
    except ValueError:
        cfg.auto_addressing = False
    if not cfg.auto_addressing:
        notes.append(f"The {source} address plan doesn't follow the automatic layout, so manual addressing is on "
                     f"(Network tab) to keep every address space as {source}.")


def config_from_parameters(params: dict[str, Any],
                           base: LandingZoneConfig | None = None) -> tuple[LandingZoneConfig, list[str]]:
    """Rebuild a design from deployed main.bicep parameters.

    Designer-only settings Azure doesn't know (frameworks, GitHub repo and
    environment, spoke labels) come from `base` when given. Returns the design
    and notes on anything the designer can't carry over.
    """
    cfg = LandingZoneConfig()
    notes: list[str] = []
    if base is not None:
        cfg.frameworks = list(base.frameworks)
        cfg.github_repo, cfg.github_environment = base.github_repo, base.github_environment
    labels = {sp.key: sp.description for sp in (base.spokes if base else [])}

    apply_parameters(cfg, params, labels, notes)

    if "enableDnsResolver" not in params:
        cfg.enable_dns_resolver, cfg.private_dns_zones = False, []
        notes.append("This deployment predates the DNS Private Resolver, so it's off in the imported design. Switch it "
                     "on (Network tab) to see what it would change.")
    missing = [p for p in FIELD_FOR if p not in params and p not in OMITTED and p not in INTRODUCED_LATER]
    if missing:
        notes.append(f"Not recorded in the deployment, so the designer's defaults are used: {', '.join(missing)}.")

    settle_addressing(cfg, notes)
    cfg.resilience = cfg.matching_preset()
    if base is None:
        notes.append("Compliance frameworks aren't stored in Azure: switch NIS2 or DORA on again on the "
                     "Compliance tab if this landing zone uses them.")
    return cfg, notes


# ---------------------------------------------------------------- compare
@dataclass
class Change:
    area: str          # section of the parameter file, or "Spoke web" / "Identity region primary"
    what: str          # parameter or property
    deployed: Any
    designed: Any
    risk: str          # info | warn | high
    note: str = ""


def _norm(param: str, value: Any) -> Any:
    if param.endswith("SubscriptionId") and isinstance(value, str):
        return value.lower()
    return value


def _show(value: Any) -> str:
    if value is None or value == "":
        return "(none)"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) if value else "(none)"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def format_value(value: Any) -> str:
    return _show(value)


RENAMES = ("Every resource name changes: Azure deploys a second landing zone next to this one, and this one stays "
           "(deployments are incremental).")
VM_IMAGE = ("The firewall VMs keep their names but need a different image or plan, which Azure rejects for an "
            "existing VM. Delete the firewall VMs first and plan the downtime.")

RISKS: dict[str, tuple[str, str]] = {
    "orgPrefix": (HIGH, RENAMES),
    "environment": (HIGH, RENAMES),
    "location": (HIGH, RENAMES),
    "connectivitySubscriptionId": (HIGH, "The platform is deployed into another subscription; the current resources "
                                         "stay where they are."),
    "identitySubscriptionId": (HIGH, "Tier-0 identity is deployed into another subscription; the current DCs and "
                                     "vaults stay where they are."),
    "sharedServicesSubscriptionId": (HIGH, "Spokes in this subscription are created again in the new one; the old "
                                           "VNets stay."),
    "productionSubscriptionId": (HIGH, "Spokes in this subscription are created again in the new one; the old VNets "
                                       "stay."),
    "avdSubscriptionId": (HIGH, "Spokes in this subscription are created again in the new one; the old VNets stay."),
    "hubAddressSpace": (HIGH, "Every hub subnet moves. Azure refuses to change a subnet's range while NICs use it."),
    "zones": (HIGH, "Zonal public IPs, the load balancer and Bastion can't change zones in place: Azure rejects the "
                    "update."),
    "nvaVendor": (HIGH, VM_IMAGE),
    "nvaLicenseType": (HIGH, VM_IMAGE),
    "nvaHaMode": (HIGH, "The firewall topology changes (load balancer, floating VIP or a single firewall). Plan the "
                        "downtime."),
    "nvaAdminUsername": (HIGH, "Azure can't change the admin username of an existing VM: the deployment fails."),
    "dcAdminUsername": (HIGH, "Azure can't change the admin username of an existing VM: the deployment fails."),
    "nvaAdminSshPublicKey": (HIGH, "Azure can't change the SSH keys of an existing VM through its profile: the "
                                   "deployment fails. Rotate keys on the VMs instead (az vm user update)."),
    "dcImageSku": (HIGH, "Azure can't change the image of an existing VM: the deployment fails for the current DCs."),
    "identityBackupStorageMode": (HIGH, "A Recovery Services vault's storage redundancy can't change once items are "
                                        "protected."),
    "nvaSize": (WARN, "Each firewall is resized, which restarts it."),
    "dcSize": (WARN, "Each DC is resized, which restarts it."),
    "nvaEncryptionAtHost": (WARN, "The firewall VMs must be stopped (deallocated) to change encryption at host."),
    "enableNatGateway": (WARN, "The public egress IP changes."),
    "identityAllowHubBastion": (WARN, "Changes how admins reach the DCs."),
    "adDomainName": (INFO, "The ad-domain forwarding rule is updated in place."),
    "dnsForwardingRules": (INFO, "The forwarding rules are updated in place."),
}


def _scalar_change(param: str, deployed: Any, designed: Any) -> Change:
    risk, note = RISKS.get(param, (INFO, ""))
    if param == "dcDataDiskSizeGb" and isinstance(deployed, (int, float)) and isinstance(designed, (int, float)):
        risk, note = (HIGH, "Azure can't shrink a managed disk.") if designed < deployed else (INFO, "The disks grow.")
    if param == "enableDnsResolver":
        risk, note = ((WARN, "Spokes go back to Azure DNS: private endpoints, the AD domain and forwarded domains stop "
                             "resolving from them. The resolver itself stays in Azure (deployments are incremental).")
                      if deployed else
                      (INFO, "Spokes switch to the resolver. VMs pick up the new DNS server when they renew their "
                             "DHCP lease or restart."))
    if param == "bastionSku" and deployed in BASTION_ORDER and designed in BASTION_ORDER:
        if BASTION_ORDER.index(designed) < BASTION_ORDER.index(deployed):
            risk, note = HIGH, "Azure Bastion can't be downgraded to a lower SKU."
    return Change(LABEL_FOR.get(param, "Other"), param, deployed, designed, risk, note)


def _nva_zones_change(old: LandingZoneConfig, new: LandingZoneConfig) -> Change:
    before, after = old.nva_instance_zones(), new.nva_instance_zones()
    moved = [i + 1 for i in range(min(len(before), len(after))) if before[i] != after[i]]
    if moved:
        risk, note = HIGH, (f"Firewall {', '.join(map(str, moved))} would move zone. A VM can't change zone: "
                            "the deployment fails.")
    elif len(after) > len(before):
        risk, note = INFO, f"Adds {len(after) - len(before)} firewall(s)."
    elif len(after) < len(before):
        risk, note = WARN, "Fewer firewalls: the extra VMs aren't deleted (deployments are incremental)."
    else:
        risk, note = INFO, ""
    return Change("Resilience", "nvaZones", old.nva_zones, new.nva_zones, risk, note)


def _spoke_changes(old: dict, new: dict) -> list[Change]:
    out = []
    for key in sorted(old.keys() - new.keys()):
        out.append(Change(f"Spoke {key}", "removed", old[key].get("addressSpace"), None, WARN,
                          "Not deleted in Azure (deployments are incremental). Delete its resource group yourself, "
                          "delete locks first."))
    for key in sorted(new.keys() - old.keys()):
        out.append(Change(f"Spoke {key}", "added", None, new[key].get("addressSpace"), INFO, "Created."))
    for key in sorted(old.keys() & new.keys()):
        a, b = old[key], new[key]
        if a.get("addressSpace") != b.get("addressSpace"):
            out.append(Change(f"Spoke {key}", "addressSpace", a.get("addressSpace"), b.get("addressSpace"), HIGH,
                              "Azure refuses to change a subnet's range while NICs use it."))
        if (a.get("subscription") or "connectivity") != (b.get("subscription") or "connectivity"):
            out.append(Change(f"Spoke {key}", "subscription", a.get("subscription") or "connectivity",
                              b.get("subscription") or "connectivity", HIGH,
                              "A new spoke is created in the other subscription; the current one stays."))
        if (a.get("subnetName") or f"snet-{key}") != (b.get("subnetName") or f"snet-{key}"):
            out.append(Change(f"Spoke {key}", "subnetName", a.get("subnetName") or f"snet-{key}",
                              b.get("subnetName") or f"snet-{key}", HIGH,
                              "The old subnet is removed from the VNet, which fails while resources use it."))
        if _rule_set(a.get("nsgRules")) != _rule_set(b.get("nsgRules")):
            out.append(Change(f"Spoke {key}", "nsgRules", f"{len(a.get('nsgRules') or [])} rule(s)",
                              f"{len(b.get('nsgRules') or [])} rule(s)", INFO, "Updated in place."))
    return out


def _rule_set(rules) -> list:
    return sorted((r.get("name"), int(r.get("priority", 0)), r.get("direction") or "Inbound",
                   r.get("access") or "Allow", r.get("protocol") or "Tcp",
                   tuple(r.get("sourceAddressPrefixes") or []), tuple(str(p) for p in r.get("destinationPortRanges") or []))
                  for r in rules or [])


def _region_changes(old: dict, new: dict) -> list[Change]:
    out = []
    for key in sorted(old.keys() - new.keys()):
        out.append(Change(f"Identity region {key}", "removed", old[key].get("location"), None, WARN,
                          "Its DCs and vault aren't deleted (deployments are incremental). Demote the DCs first."))
    for key in sorted(new.keys() - old.keys()):
        out.append(Change(f"Identity region {key}", "added", None, new[key].get("location"), INFO,
                          "New DCs: promote them into the domain after the deployment."))
    for key in sorted(old.keys() & new.keys()):
        a, b = old[key], new[key]
        if a.get("location") != b.get("location"):
            out.append(Change(f"Identity region {key}", "location", a.get("location"), b.get("location"), HIGH,
                              "A new identity region is deployed; the current DCs stay where they are."))
        if a.get("addressSpace") != b.get("addressSpace"):
            out.append(Change(f"Identity region {key}", "addressSpace", a.get("addressSpace"), b.get("addressSpace"),
                              HIGH, "The DCs' subnet would move: Azure refuses while their NICs use it, and DC IPs "
                                    "are DNS servers for the domain."))
        za, zb = list(a.get("dcZones") or ["1", "2"]), list(b.get("dcZones") or ["1", "2"])
        if za != zb:
            moved = [i + 1 for i in range(min(len(za), len(zb))) if za[i] != zb[i]]
            if moved:
                risk, note = HIGH, f"DC {', '.join(map(str, moved))} would move zone. A VM can't change zone."
            elif len(zb) > len(za):
                risk, note = INFO, "Adds DCs: promote them after the deployment."
            else:
                risk, note = WARN, "Fewer DCs: the extra VMs aren't deleted. Demote them first, then delete them."
            out.append(Change(f"Identity region {key}", "dcZones", za, zb, risk, note))
    return out


def compare(deployed: dict[str, Any], cfg: LandingZoneConfig) -> list[Change]:
    """What deploying `cfg` would change against `deployed` parameters, highest risk first."""
    designed = {p: (OMITTED.get(p) if v is None else v) for p, v in param_values(cfg).items()}
    old_cfg, _ = config_from_parameters(deployed)
    changes: list[Change] = []
    for param in designed:
        if param not in deployed and param not in OMITTED and param not in INTRODUCED_LATER:
            continue
        before = _norm(param, deployed[param] if param in deployed else INTRODUCED_LATER.get(param, OMITTED.get(param)))
        after = _norm(param, designed[param])
        if param == "spokes":
            changes += _spoke_changes(before or {}, after or {})
        elif param == "identityRegions":
            changes += _region_changes(before or {}, after or {})
        elif param == "privateDnsZones":
            gone = [z for z in before or [] if z not in (after or [])]
            new = [z for z in after or [] if z not in (before or [])]
            if gone:
                changes.append(Change("DNS", "privateDnsZones removed", gone, None, WARN,
                                      "The zones aren't deleted (deployments are incremental). Delete them yourself once "
                                      "no private endpoint uses them."))
            if new:
                changes.append(Change("DNS", "privateDnsZones added", None, new, INFO, "Created and linked to the hub."))
        elif param == "nvaZones":
            if list(before or []) != list(after or []):
                changes.append(_nva_zones_change(old_cfg, cfg))
        elif before != after:
            changes.append(_scalar_change(param, before, after))
    for param, default in UNMANAGED_DEFAULTS.items():
        if param in deployed and deployed[param] != default:
            changes.append(Change("Not managed by the designer", param, deployed[param], default, WARN,
                                  "Goes back to the template default unless you add it to the parameter file by hand."))
    order = {HIGH: 0, WARN: 1, INFO: 2}
    return sorted(changes, key=lambda c: order[c.risk])


# ---------------------------------------------------------------- inventory
@dataclass
class Finding:
    status: str        # ok | missing | different | orphan
    name: str
    detail: str


@dataclass
class Vnet:
    name: str
    subscription_id: str
    resource_group: str = ""
    location: str = ""
    address_prefixes: list[str] = field(default_factory=list)


VNET_QUERY = ("resources | where type =~ 'microsoft.network/virtualnetworks' "
              "| project name, subscriptionId, resourceGroup, location, "
              "addressPrefixes = properties.addressSpace.addressPrefixes")


def vnet_inventory(client) -> list[Vnet]:
    """Every VNet the signed-in account can read: one Azure Resource Graph query, or per subscription as a fallback."""
    try:
        rows = client.resource_graph(VNET_QUERY)
        return [Vnet(r.get("name", ""), (r.get("subscriptionId") or "").lower(), r.get("resourceGroup", ""),
                     r.get("location", ""), list(r.get("addressPrefixes") or [])) for r in rows]
    except Exception:  # noqa: BLE001 – Resource Graph not reachable: list VNets subscription by subscription
        out = []
        for s in client.subscriptions():
            if s.get("state") != "Enabled":
                continue
            sid = s["subscriptionId"].lower()
            for v in client.vnets(sid):
                out.append(Vnet(v.get("name", ""), sid, "", v.get("location", ""),
                                list(v.get("properties", {}).get("addressSpace", {}).get("addressPrefixes", []))))
        return out


def planned_vnets(cfg: LandingZoneConfig) -> list[tuple[str, str, str]]:
    """(VNet name, subscription, address space) for every VNet the design deploys."""
    def short(loc: str) -> str:
        return REGIONS[loc].short if loc in REGIONS else loc
    s = short(cfg.location)
    out = [(f"vnet-{cfg.org_prefix}-hub-{cfg.environment}-{s}", cfg.subscription_id, cfg.hub_address_space)]
    out += [(f"vnet-{cfg.org_prefix}-{sp.key}-{cfg.environment}-{s}", cfg.subscription_for(sp.subscription),
             sp.address_space) for sp in cfg.spokes]
    out += [(f"vnet-{cfg.org_prefix}-identity-{cfg.environment}-{short(r.location)}", cfg.identity_subscription_id,
             r.address_space) for r in cfg.identity_regions]
    return [(n, sub.lower(), a) for n, sub, a in out]


def inventory(cfg: LandingZoneConfig, vnets: list[Vnet]) -> list[Finding]:
    """The design's VNets against Azure, plus VNets an earlier design left behind."""
    findings: list[Finding] = []
    by_name: dict[str, list[Vnet]] = {}
    for v in vnets:
        by_name.setdefault(v.name.lower(), []).append(v)
    planned = planned_vnets(cfg)
    planned_names = {n.lower() for n, _, _ in planned}
    for name, sub, space in planned:
        found = by_name.get(name.lower(), [])
        here = [v for v in found if v.subscription_id == sub]
        if here:
            v = here[0]
            if space in v.address_prefixes:
                findings.append(Finding("ok", name, f"{space} · {v.resource_group or v.location}"))
            else:
                findings.append(Finding("different", name,
                                        f"deployed with {', '.join(v.address_prefixes) or 'no address space'}, "
                                        f"designed {space}"))
        elif found:
            findings.append(Finding("different", name, f"exists in subscription {found[0].subscription_id}, "
                                                       f"designed for {sub or '(not set)'}"))
        else:
            findings.append(Finding("missing", name, f"{space} · not deployed yet: the next deployment creates it"))

    ours = re.compile(rf"^vnet-{re.escape(cfg.org_prefix)}-(.+)-{re.escape(cfg.environment)}-[a-z0-9]+$", re.I)
    subs = {sub for _, sub, _ in planned if sub}
    for v in vnets:
        if v.subscription_id in subs and ours.match(v.name) and v.name.lower() not in planned_names:
            findings.append(Finding("orphan", v.name,
                                    f"{', '.join(v.address_prefixes)} · not in this design. Deployments are "
                                    "incremental, so it stays until you delete it (delete locks first)."))
    order = {"different": 0, "orphan": 1, "missing": 2, "ok": 3}
    return sorted(findings, key=lambda f: order[f.status])


# ---------------------------------------------------------------- free address space
def _networks(prefixes) -> list[ipaddress.IPv4Network]:
    out = []
    for p in prefixes:
        try:
            n = ipaddress.ip_network(p, strict=False)
        except ValueError:
            continue
        if n.version == 4:
            out.append(n)
    return out


def suggest_network_base(cfg: LandingZoneConfig, vnets: list[Vnet]) -> str | None:
    """The first /16 (from the current one, then 10.x and 172.16-31.x) whose whole plan overlaps no existing VNet.

    The design's own VNets are ignored, so re-planning a deployed landing zone
    doesn't avoid itself.
    """
    own = {n.lower() for n, _, _ in planned_vnets(cfg)}
    taken = _networks(p for v in vnets if v.name.lower() not in own for p in v.address_prefixes)
    extra = max(len(cfg.identity_regions) - 1, 0)      # identity regions after the first use the next /16s
    try:
        start = int(ipaddress.IPv4Network(cfg.network_base, strict=False).network_address) >> 16
    except ValueError:
        start = (10 << 8) + 145
    ten = [(10 << 8) + n for n in range(256 - extra)]
    private = [(172 << 8) + n for n in range(16, 32 - extra)]
    candidates = ([start] if start in ten or start in private else []) + \
        [c for c in ten if c > start] + [c for c in ten if c < start] + private
    trial = copy.deepcopy(cfg)
    for c in dict.fromkeys(candidates):
        trial.network_base = f"{c >> 8}.{c & 255}.0.0/16"
        trial.derive_addresses()
        plan = _networks(trial.all_address_spaces().values())
        if not any(p.overlaps(t) for p in plan for t in taken):
            return trial.network_base
    return None
