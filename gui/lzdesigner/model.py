"""Configuration model.

`LandingZoneConfig` mirrors the parameters of main.bicep one-to-one, in
snake_case (`nva_ha_mode` → `nvaHaMode`; see lzdesigner/bicepparam.py), plus
a few designer-only helpers (`network_base`, `frameworks`, `resilience`) that
drive the simplified front end. The snake_case names keep project files
(landingzone.json) compatible with the Terraform edition of the designer.
"""

from __future__ import annotations

import ipaddress
import json
from dataclasses import asdict, dataclass, field, fields

from .catalog import NVA_VENDORS, REGIONS, RESILIENCE_PRESETS, vm_vcpus

FRAMEWORKS = ("WAF", "NIS2", "DORA")

# Where a spoke can live: the `subscription` of each entry in the spokes parameter.
SPOKE_SUBSCRIPTIONS = {
    "connectivity": "Connectivity",
    "shared": "Shared services",
    "prod": "Production",
    "avd": "Azure Virtual Desktop",
}

# Field holding each landing-zone subscription.
SPOKE_SUBSCRIPTION_FIELDS = {
    "shared": "shared_services_subscription_id",
    "prod": "production_subscription_id",
    "avd": "avd_subscription_id",
}


def next_month_start() -> str:
    """First day of next month (budgets must start on the 1st, not in the past)."""
    from datetime import date
    today = date.today()
    year, month = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
    return f"{year:04d}-{month:02d}-01"


@dataclass
class NsgRule:
    name: str
    priority: int
    source_address_prefixes: list[str]
    destination_port_ranges: list[str]
    direction: str = "Inbound"
    access: str = "Allow"
    protocol: str = "Tcp"


@dataclass
class Spoke:
    key: str
    address_space: str
    subnet_name: str = ""
    nsg_rules: list[NsgRule] = field(default_factory=list)
    description: str = ""          # designer only – shown in the diagram
    subscription: str = "connectivity"   # connectivity | shared | prod

    @property
    def effective_subnet_name(self) -> str:
        return self.subnet_name or f"snet-{self.key}"


def default_spokes() -> list[Spoke]:
    return [
        Spoke("shared", "10.145.1.0/24", "snet-shared-app", description="Shared services", subscription="shared"),
        Spoke("prod", "10.145.2.0/24", "snet-prod-app", description="Production", subscription="prod"),
        Spoke("avd", "10.145.3.0/24", "snet-avd-sessionhosts", description="Azure Virtual Desktop", subscription="avd"),
    ]


@dataclass
class DnsRule:
    """Conditional forwarding through the DNS Private Resolver."""
    name: str
    domain: str                      # ends in a dot: corp.example.com.
    targets: list[str] = field(default_factory=list)


# main.bicep's privateDnsZones default in Azure public cloud (the template builds the
# storage, SQL and ACR names from az.environment()). Left at this, the parameter file
# omits the parameter, so the template's cloud-aware default applies.
DEFAULT_PRIVATE_DNS_ZONES = [
    "privatelink.blob.core.windows.net",
    "privatelink.file.core.windows.net",
    "privatelink.queue.core.windows.net",
    "privatelink.table.core.windows.net",
    "privatelink.dfs.core.windows.net",
    "privatelink.vaultcore.azure.net",
    "privatelink.database.windows.net",
    "privatelink.azurewebsites.net",
    "privatelink.azurecr.io",
    "privatelink.monitor.azure.com",
    "privatelink.oms.opinsights.azure.com",
    "privatelink.ods.opinsights.azure.com",
    "privatelink.agentsvc.azure-automation.net",
]


@dataclass
class IdentityRegion:
    key: str
    location: str
    address_space: str
    dc_zones: list[str] = field(default_factory=lambda: ["1", "2"])


@dataclass
class LandingZoneConfig:
    # --- organisation ----------------------------------------------------
    org_prefix: str = "contoso"
    environment: str = "prod"
    location: str = "northeurope"
    owner: str = ""
    cost_center: str = ""
    tags: dict[str, str] = field(default_factory=dict)

    # --- subscriptions / access -----------------------------------------
    subscription_id: str = ""
    identity_subscription_id: str = ""
    shared_services_subscription_id: str = ""
    production_subscription_id: str = ""
    avd_subscription_id: str = ""
    nva_admin_username: str = "nvaadmin"
    nva_admin_ssh_public_key: str = ""

    # --- network ---------------------------------------------------------
    network_base: str = "10.145.0.0/16"    # designer helper
    auto_addressing: bool = True             # derive every CIDR from network_base
    hub_address_space: str = "10.145.0.0/24"
    spokes: list[Spoke] = field(default_factory=default_spokes)
    enable_nat_gateway: bool = True
    nva_mgmt_source_cidrs: list[str] = field(default_factory=list)

    # --- DNS -----------------------------------------------------------------
    enable_dns_resolver: bool = True
    ad_domain_name: str = ""                 # forwarded to every DC (rule ad-domain)
    dns_forwarding_rules: list[DnsRule] = field(default_factory=list)
    private_dns_zones: list[str] = field(default_factory=lambda: list(DEFAULT_PRIVATE_DNS_ZONES))

    # --- resilience --------------------------------------------------------
    resilience: str = "standard"             # designer helper (preset key or "custom")
    zones: list[str] = field(default_factory=lambda: ["1", "2", "3"])
    nva_zones: list[str] = field(default_factory=lambda: ["1", "2"])
    enable_resource_locks: bool = True

    # --- firewall appliance ---------------------------------------------------
    nva_vendor: str = "linux"                # linux | fortigate | sonicwall | paloalto | pfsense
    nva_ha_mode: str = "active-active"       # single | active-standby | active-active
    nva_license_type: str = ""               # "" = vendor default
    nva_accept_marketplace_terms: bool = False

    # --- compute -----------------------------------------------------------
    nva_size: str = "Standard_D2s_v5"
    nva_cpu_alert_threshold: int = 75
    nva_encryption_at_host: bool = False

    # --- security ----------------------------------------------------------
    ddos_protection_plan_id: str = ""
    bastion_sku: str = "Standard"

    # --- identity (tier-0) ------------------------------------------------
    identity_regions: list[IdentityRegion] = field(default_factory=lambda: [
        IdentityRegion("primary", "northeurope", "10.145.4.0/24"),
        IdentityRegion("secondary", "westeurope", "10.146.4.0/24"),
    ])
    dc_size: str = "Standard_D2s_v5"
    dc_admin_username: str = "dcadmin"
    dc_image_sku: str = "2025-datacenter-azure-edition"
    dc_data_disk_size_gb: int = 64
    dc_hybrid_benefit: bool = False
    identity_admin_source_cidrs: list[str] = field(default_factory=list)
    identity_allow_hub_bastion: bool = True
    identity_dns_servers: list[str] = field(default_factory=list)
    identity_key_vault_allowed_ips: list[str] = field(default_factory=list)
    identity_backup_storage_mode: str = "ZoneRedundant"

    # --- operations / cost --------------------------------------------------
    log_retention_days: int = 90
    log_daily_quota_gb: float = -1
    enable_flow_logs: bool = True
    flow_log_retention_days: int = 30
    alert_email_addresses: list[str] = field(default_factory=list)
    monthly_budget_amount: float = 0
    budget_start_date: str = field(default_factory=lambda: next_month_start())

    # --- compliance (designer helper) ---------------------------------------
    frameworks: list[str] = field(default_factory=lambda: ["WAF"])

    # --- deployment pipeline (designer helper) ------------------------------
    github_repo: str = ""                    # OWNER/REPO
    github_environment: str = "production"   # protected GitHub environment = parameter file name

    # --- high-level design (designer helper) ----------------------------------
    hld: dict = field(default_factory=dict)  # hld.HldExtraction.to_dict() of the imported HLD, for traceability

    # ------------------------------------------------------------------ helpers
    @property
    def region(self):
        return REGIONS.get(self.location)

    def derive_addresses(self) -> None:
        """Lay out every address space from `network_base` (a /16).

        hub .0/24 · spokes .1, .2, .3, .5, .6 … /24 · primary identity .4/24,
        and each additional identity region takes .4/24 of the next /16.
        """
        try:
            base = ipaddress.IPv4Network(self.network_base, strict=False)
        except ValueError:
            return
        if base.prefixlen > 16:
            return
        base = ipaddress.IPv4Network((int(base.network_address), 16))
        o = str(base.network_address).split(".")

        def net(third: int, b=base) -> str:
            p = str(b.network_address).split(".")
            return f"{p[0]}.{p[1]}.{third}.0/24"

        self.hub_address_space = net(0)
        octets = (o for o in range(1, 256) if o != 4)
        for spoke in self.spokes:
            spoke.address_space = net(next(octets))
        for i, r in enumerate(self.identity_regions):
            region_base = ipaddress.IPv4Network((int(base.network_address) + i * 65536, 16))
            r.address_space = net(4, region_base)
        self.network_base = f"{o[0]}.{o[1]}.0.0/16"

    def apply_resilience(self, preset_key: str) -> None:
        preset = RESILIENCE_PRESETS.get(preset_key)
        if not preset:
            self.resilience = "custom"
            return
        self.resilience = preset_key
        self.nva_zones = list(preset.nva_zones)
        for r in self.identity_regions:
            r.dc_zones = list(preset.dc_zones)
        self.identity_backup_storage_mode = preset.backup_mode

    # ------------------------------------------------------------------ firewall
    @property
    def vendor(self):
        return NVA_VENDORS.get(self.nva_vendor)

    def set_nva_vendor(self, vendor: str) -> None:
        """Switch vendor and coerce HA mode, licence and size to valid values."""
        self.nva_vendor = vendor
        v = NVA_VENDORS[vendor]
        if self.nva_ha_mode not in v.ha_modes:
            self.nva_ha_mode = v.ha_modes[0]
        if self.nva_license_type not in v.licenses:
            self.nva_license_type = ""
        if vendor != "linux" and vm_vcpus(self.nva_size) < 4:
            self.nva_size = "Standard_D4s_v5"

    @property
    def effective_license(self) -> str | None:
        v = self.vendor
        if not v or not v.licenses:
            return None
        return self.nva_license_type or v.default_license

    def nva_count(self) -> int:
        return {"single": 1, "active-standby": 2}.get(self.nva_ha_mode, len(self.nva_zones))

    def nva_instance_zones(self) -> list[str]:
        zones = self.nva_zones or ["1"]
        return [zones[i % len(zones)] for i in range(self.nva_count())]

    def nva_next_hop(self) -> str | None:
        """ILB (active-active), floating trust VIP (active-standby) or the single firewall."""
        try:
            hub = ipaddress.IPv4Network(self.hub_address_space, strict=False)
            internal = list(hub.subnets(new_prefix=hub.prefixlen + 3))[1]
            return str(internal.network_address + (5 if self.nva_ha_mode == "single" else 4))
        except (ValueError, IndexError):
            return None

    def matching_preset(self) -> str:
        """The preset whose settings the config currently matches, else 'custom'."""
        for key, p in RESILIENCE_PRESETS.items():
            if (sorted(self.nva_zones) == sorted(p.nva_zones)
                    and all(sorted(r.dc_zones) == sorted(p.dc_zones) for r in self.identity_regions)
                    and self.identity_backup_storage_mode == p.backup_mode):
                return key
        return "custom"

    def set_primary_location(self, location: str) -> None:
        """Change the primary region and keep identity regions sensible."""
        self.location = location
        if self.identity_regions:
            self.identity_regions[0].location = location
        if len(self.identity_regions) > 1 and self.identity_regions[1].location == location:
            self.identity_regions[1].location = REGIONS[location].secondary

    def add_identity_region(self) -> None:
        used = {r.location for r in self.identity_regions}
        candidates = [n for n in REGIONS if n not in used]
        if not candidates:
            return
        preferred = REGIONS[self.location].secondary
        loc = preferred if preferred in candidates else candidates[0]
        key = f"region{len(self.identity_regions) + 1}"
        self.identity_regions.append(IdentityRegion(key, loc, "", list(self.identity_regions[0].dc_zones)))
        if self.auto_addressing:
            self.derive_addresses()

    def remove_identity_region(self, key: str) -> None:
        if len(self.identity_regions) > 2:
            self.identity_regions = [r for r in self.identity_regions if r.key != key]
            if self.auto_addressing:
                self.derive_addresses()

    def add_spoke(self, key: str | None = None) -> Spoke:
        used = {s.key for s in self.spokes}
        n = len(self.spokes) + 1
        while not key or key in used:
            key, n = f"spoke{n}", n + 1
        spoke = Spoke(key, "")
        self.spokes.append(spoke)
        if self.auto_addressing:
            self.derive_addresses()
        return spoke

    def remove_spoke(self, key: str) -> None:
        self.spokes = [s for s in self.spokes if s.key != key]
        if self.auto_addressing:
            self.derive_addresses()

    def all_address_spaces(self) -> dict[str, str]:
        spaces = {"hub": self.hub_address_space}
        for s in self.spokes:
            spaces[f"spoke-{s.key}"] = s.address_space
        for r in self.identity_regions:
            spaces[f"identity-{r.key}"] = r.address_space
        return spaces

    # ------------------------------------------------------------------ derived values
    def ilb_ip(self) -> str | None:
        try:
            hub = ipaddress.IPv4Network(self.hub_address_space, strict=False)
            internal = list(hub.subnets(new_prefix=hub.prefixlen + 3))[1]
            return str(internal.network_address + 4)
        except (ValueError, IndexError):
            return None

    def nva_ips(self) -> list[tuple[str, str]]:
        """(untrust, trust) per firewall. Linux: untrust .4+, vendors: .5+ (.4 = floating untrust VIP)."""
        try:
            hub = ipaddress.IPv4Network(self.hub_address_space, strict=False)
            subs = list(hub.subnets(new_prefix=hub.prefixlen + 3))
            first = 4 if self.nva_vendor == "linux" else 5
            return [(str(subs[0].network_address + first + i), str(subs[1].network_address + 5 + i))
                    for i in range(self.nva_count())]
        except (ValueError, IndexError):
            return []

    def hub_subnets(self) -> dict[str, str]:
        try:
            hub = ipaddress.IPv4Network(self.hub_address_space, strict=False)
            s = list(hub.subnets(new_prefix=hub.prefixlen + 3))
            return {"nva_external": str(s[0]), "nva_internal": str(s[1]), "mgmt": str(s[2]), "bastion": str(s[3]),
                    "dns_inbound": str(s[5]), "dns_outbound": str(s[6])}
        except (ValueError, IndexError):
            return {}

    def dns_resolver_ip(self) -> str | None:
        """Inbound endpoint: host 4 of the inbound subnet (lib/network.bicep dnsResolverInboundIp)."""
        sn = self.hub_subnets().get("dns_inbound")
        return str(ipaddress.IPv4Network(sn).network_address + 4) if sn else None

    def all_dc_ips(self) -> list[str]:
        return [ip for r in self.identity_regions for ip in self.dc_ips(r)]

    @staticmethod
    def dc_subnet(address_space: str) -> str | None:
        try:
            n = ipaddress.IPv4Network(address_space, strict=False)
            return str(next(n.subnets(new_prefix=n.prefixlen + 3)))
        except (ValueError, StopIteration):
            return None

    def dc_ips(self, region: IdentityRegion) -> list[str]:
        sn = self.dc_subnet(region.address_space)
        if not sn:
            return []
        base = ipaddress.IPv4Network(sn).network_address
        return [str(base + 4 + i) for i in range(len(region.dc_zones))]

    def subscription_for(self, target: str) -> str:
        if target == "connectivity":
            return self.subscription_id
        fld = SPOKE_SUBSCRIPTION_FIELDS.get(target)
        return getattr(self, fld) if fld else ""

    def used_spoke_subscriptions(self) -> list[str]:
        return [t for t in SPOKE_SUBSCRIPTIONS if t != "connectivity" and any(s.subscription == t for s in self.spokes)]

    # ------------------------------------------------------------------ pipeline
    @property
    def param_file(self) -> str:
        """Parameter file the deploy workflow uses for this GitHub environment."""
        return f"environments/{self.github_environment or 'production'}.bicepparam"

    def bootstrap_command(self) -> str:
        """scripts/bootstrap.sh for this design: OIDC identities on every subscription it uses."""
        subs = "".join(f"  --{flag} {self.subscription_for(t) or '<' + t + '-sub>'} \\\n"
                       for t, flag in (("shared", "shared-sub"), ("prod", "prod-sub"), ("avd", "avd-sub"))
                       if t in self.used_spoke_subscriptions())
        return (f"./scripts/bootstrap.sh \\\n"
                f"  --connectivity-sub {self.subscription_id or '<connectivity-sub>'} \\\n"
                f"  --identity-sub {self.identity_subscription_id or '<identity-sub>'} \\\n"
                + subs +
                f"  --github-repo {self.github_repo or '<owner/repo>'} \\\n"
                f"  --environment {self.github_environment} \\\n"
                f"  --location {self.location} \\\n"
                f"  --name-prefix {self.org_prefix}-lz-{self.environment}")

    def repository_variables(self) -> dict[str, str]:
        """GitHub repository variables .github/workflows/deploy.yml reads (bootstrap.sh prints the client IDs)."""
        return {
            "AZURE_CONNECTIVITY_SUBSCRIPTION_ID": self.subscription_id,
            "AZURE_IDENTITY_SUBSCRIPTION_ID": self.identity_subscription_id,
            "AZURE_SHARED_SUBSCRIPTION_ID": self.shared_services_subscription_id,
            "AZURE_PROD_SUBSCRIPTION_ID": self.production_subscription_id,
            "AZURE_AVD_SUBSCRIPTION_ID": self.avd_subscription_id,
            "NVA_ADMIN_SSH_PUBLIC_KEY": self.nva_admin_ssh_public_key,
            "LZ_ENVIRONMENT": self.github_environment,
            "LZ_LOCATION": self.location,
        }

    # ------------------------------------------------------------------ persistence
    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, text: str) -> "LandingZoneConfig":
        data = json.loads(text)
        known = {f.name for f in fields(cls)}
        data = {k: v for k, v in data.items() if k in known}
        regions = [IdentityRegion(**r) for r in data.pop("identity_regions", [])]
        spokes = data.pop("spokes", None)
        rules = [DnsRule(**r) for r in data.pop("dns_forwarding_rules", [])]
        cfg = cls(**data)
        cfg.dns_forwarding_rules = rules
        if regions:
            cfg.identity_regions = regions
        if spokes is not None:
            cfg.spokes = [Spoke(**{**sp, "nsg_rules": [NsgRule(**r) for r in sp.get("nsg_rules", [])]}) for sp in spokes]
        return cfg
