"""Render a LandingZoneConfig as a Bicep parameter file for main.bicep.

The file is written to environments/<github environment>.bicepparam, which is
what .github/workflows/deploy.yml deploys. Subscription IDs and the SSH key
read pipeline variables first (readEnvironmentVariable) and fall back to the
values chosen in the designer, so the same file works locally and in CI.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from . import __version__
from .model import DEFAULT_PRIVATE_DNS_ZONES, LandingZoneConfig

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Designer field → main.bicep parameter, grouped as in the generated file.
SECTIONS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Organisation", [("org_prefix", "orgPrefix"), ("environment", "environment"), ("location", "location"),
                      ("owner", "owner"), ("cost_center", "costCenter"), ("tags", "tags")]),
    ("Subscriptions", [("subscription_id", "connectivitySubscriptionId"),
                       ("identity_subscription_id", "identitySubscriptionId"),
                       ("shared_services_subscription_id", "sharedServicesSubscriptionId"),
                       ("production_subscription_id", "productionSubscriptionId"),
                       ("avd_subscription_id", "avdSubscriptionId")]),
    ("Network", [("hub_address_space", "hubAddressSpace"), ("enable_nat_gateway", "enableNatGateway"),
                 ("nva_mgmt_source_cidrs", "nvaMgmtSourceCidrs")]),
    ("Spokes", [("spokes", "spokes")]),
    ("DNS", [("enable_dns_resolver", "enableDnsResolver"), ("ad_domain_name", "adDomainName"),
             ("dns_forwarding_rules", "dnsForwardingRules"), ("private_dns_zones", "privateDnsZones")]),
    ("Resilience", [("zones", "zones"), ("nva_zones", "nvaZones"), ("enable_resource_locks", "enableResourceLocks")]),
    ("Firewall appliance", [("nva_vendor", "nvaVendor"), ("nva_ha_mode", "nvaHaMode"),
                            ("nva_license_type", "nvaLicenseType"),
                            ("nva_accept_marketplace_terms", "nvaAcceptMarketplaceTerms")]),
    ("Firewall VMs", [("nva_admin_username", "nvaAdminUsername"), ("nva_admin_ssh_public_key", "nvaAdminSshPublicKey"),
                      ("nva_size", "nvaSize"), ("nva_cpu_alert_threshold", "nvaCpuAlertThreshold"),
                      ("nva_encryption_at_host", "nvaEncryptionAtHost")]),
    ("Security", [("ddos_protection_plan_id", "ddosProtectionPlanId"), ("bastion_sku", "bastionSku")]),
    ("Identity (tier-0)", [("identity_regions", "identityRegions"), ("dc_size", "dcSize"),
                           ("dc_admin_username", "dcAdminUsername"), ("dc_image_sku", "dcImageSku"),
                           ("dc_data_disk_size_gb", "dcDataDiskSizeGb"), ("dc_hybrid_benefit", "dcHybridBenefit"),
                           ("identity_admin_source_cidrs", "identityAdminSourceCidrs"),
                           ("identity_allow_hub_bastion", "identityAllowHubBastion"),
                           ("identity_dns_servers", "identityDnsServers"),
                           ("identity_key_vault_allowed_ips", "identityKeyVaultAllowedIps"),
                           ("identity_backup_storage_mode", "identityBackupStorageMode")]),
    ("Operations & cost", [("log_retention_days", "logRetentionDays"), ("log_daily_quota_gb", "logDailyQuotaGb"),
                           ("enable_flow_logs", "enableFlowLogs"), ("flow_log_retention_days", "flowLogRetentionDays"),
                           ("alert_email_addresses", "alertEmailAddresses"),
                           ("monthly_budget_amount", "monthlyBudgetAmount"), ("budget_start_date", "budgetStartDate")]),
]

# Values the pipeline supplies: (parameter, environment variable).
FROM_ENVIRONMENT = {
    "connectivitySubscriptionId": "AZURE_CONNECTIVITY_SUBSCRIPTION_ID",
    "identitySubscriptionId": "AZURE_IDENTITY_SUBSCRIPTION_ID",
    "sharedServicesSubscriptionId": "AZURE_SHARED_SUBSCRIPTION_ID",
    "productionSubscriptionId": "AZURE_PROD_SUBSCRIPTION_ID",
    "avdSubscriptionId": "AZURE_AVD_SUBSCRIPTION_ID",
    "nvaAdminSshPublicKey": "NVA_ADMIN_SSH_PUBLIC_KEY",
}

# Always present: pull-request what-if turns Key Vault reads off, and
# scripts/pre-deploy.sh exports the live owner of the active-standby VIP.
PIPELINE_PARAMS = [
    "// false only for pull-request what-if: the read-only identity can't read Key Vault secrets.",
    "param useKeyVaultSecrets = bool(readEnvironmentVariable('USE_KEY_VAULT_SECRETS', 'true'))",
    "// active-standby: the firewall that holds the floating VIP (exported by scripts/pre-deploy.sh).",
    "param nvaVipNodeIndex = int(readEnvironmentVariable('NVA_VIP_NODE_INDEX', '0'))",
]


def literal(value, indent: int = 0) -> str:
    """A Bicep literal for a Python value."""
    pad = "  " * indent
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else str(value)
    if value is None:
        return "null"
    if isinstance(value, str):
        escaped = (value.replace("\\", "\\\\").replace("'", "\\'").replace("${", "\\${")
                   .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"))
        return f"'{escaped}'"
    if isinstance(value, (list, tuple)):
        if not value:
            return "[]"
        if all(not isinstance(v, (dict, list, tuple)) for v in value):
            return "[" + ", ".join(literal(v) for v in value) + "]"
        inner = "\n".join(f"{pad}  {literal(v, indent + 1)}" for v in value)
        return "[\n" + inner + f"\n{pad}]"
    if isinstance(value, dict):
        if not value:
            return "{}"
        inner = "\n".join(f"{pad}  {_key(k)}: {literal(v, indent + 1)}" for k, v in value.items())
        return "{\n" + inner + f"\n{pad}}}"
    raise TypeError(f"unsupported value {value!r}")


def _key(k: str) -> str:
    return k if IDENTIFIER.match(k) else literal(k)


def param_values(cfg: LandingZoneConfig) -> dict:
    """main.bicep parameter → value. None = left at the template default (omitted)."""
    values = {}
    for _, pairs in SECTIONS:
        for field, param in pairs:
            v = getattr(cfg, field)
            if field == "identity_regions":
                v = {r.key: {"location": r.location, "addressSpace": r.address_space, "dcZones": list(r.dc_zones)}
                     for r in cfg.identity_regions}
            elif field == "spokes":
                v = {}
                for sp in cfg.spokes:
                    item = {"addressSpace": sp.address_space, "subscription": sp.subscription}
                    if sp.subnet_name:
                        item["subnetName"] = sp.subnet_name
                    if sp.nsg_rules:
                        item["nsgRules"] = [{
                            "name": r.name, "priority": int(r.priority), "direction": r.direction,
                            "access": r.access, "protocol": r.protocol,
                            "sourceAddressPrefixes": list(r.source_address_prefixes),
                            "destinationPortRanges": list(r.destination_port_ranges)} for r in sp.nsg_rules]
                    v[sp.key] = item
            elif field == "dns_forwarding_rules":
                v = {r.name: {"domain": r.domain, "targets": list(r.targets)} for r in cfg.dns_forwarding_rules} or None
            elif field == "ad_domain_name":
                v = cfg.ad_domain_name or None
            elif field == "private_dns_zones":
                v = None if list(v) == DEFAULT_PRIVATE_DNS_ZONES else list(v)
            elif field in ("log_daily_quota_gb", "monthly_budget_amount", "dc_data_disk_size_gb",
                           "log_retention_days", "flow_log_retention_days", "nva_cpu_alert_threshold"):
                v = int(v)
            elif field == "nva_license_type":
                v = cfg.nva_license_type or None
            elif field == "nva_accept_marketplace_terms" and cfg.nva_vendor == "linux":
                v = None
            elif field == "budget_start_date" and not cfg.monthly_budget_amount:
                v = None
            elif field in ("ddos_protection_plan_id", "shared_services_subscription_id",
                           "production_subscription_id", "avd_subscription_id") and not v:
                v = None
            values[param] = v
    return values


def _without_stamp(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.startswith("// Generated by Landing Zone Designer"))


def matches(text: str | None, cfg: LandingZoneConfig) -> bool:
    """Whether a parameter file's text is this design. The header's generation time doesn't count, or a file
    written at 12:00:59 would no longer be "this design" at 12:01."""
    return text is not None and _without_stamp(text) == _without_stamp(render(cfg))


def render(cfg: LandingZoneConfig, frameworks_note: str = "") -> str:
    values = param_values(cfg)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out = [
        "// ---------------------------------------------------------------------------",
        f"// Generated by Landing Zone Designer {__version__} on {stamp}",
        f"// Frameworks: {', '.join(cfg.frameworks)}{(' – ' + frameworks_note) if frameworks_note else ''}",
        "// Edit in the designer (gui/) rather than by hand to keep the guardrails.",
        "// Before deploying: scripts/pre-deploy.sh <this file> (Key Vaults, passwords, Marketplace terms).",
        "// ---------------------------------------------------------------------------",
        "",
        "using '../main.bicep'",
    ]
    for title, pairs in SECTIONS:
        out.append("")
        out.append(f"// --- {title} " + "-" * max(3, 70 - len(title)))
        for _, param in pairs:
            v = values[param]
            if v is None:
                continue
            if param in FROM_ENVIRONMENT:
                out.append(f"param {param} = readEnvironmentVariable('{FROM_ENVIRONMENT[param]}', {literal(v)})")
            else:
                out.append(f"param {param} = {literal(v)}")
    out.append("")
    out.append("// --- Pipeline " + "-" * 61)
    out.extend(PIPELINE_PARAMS)
    return "\n".join(out) + "\n"
