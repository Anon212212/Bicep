"""Monthly cost estimate for a LandingZoneConfig.

Two sources:

* BASELINE – bundled approximate pay-as-you-go list prices (EUR, typical
  European region). Good enough to compare options; not a quote.
* live     – `refresh_live_prices()` queries the public Azure Retail Prices
  API (https://prices.azure.com, no sign-in) for the VM sizes and regions
  in the design, in the chosen currency, and overrides the VM rates.

Usage-based charges (data processed, egress, peering traffic) depend on
traffic and are estimated from editable assumptions (`UsageAssumptions`).
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .model import LandingZoneConfig

HOURS = 730

BASELINE_CURRENCY = "EUR"
BASELINE_NOTE = ("Approximate pay-as-you-go list prices in EUR for a typical European region, bundled with the "
                 "designer. Use 'Refresh live prices' for current VM prices in your regions.")

# Hourly VM rates in EUR (Linux = compute only; Windows includes the licence).
BASELINE_VM_HOURLY = {
    "Standard_D2s_v5": {"linux": 0.099, "windows": 0.185},
    "Standard_D4s_v5": {"linux": 0.198, "windows": 0.370},
    "Standard_D8s_v5": {"linux": 0.396, "windows": 0.740},
}

# EUR
BASELINE = {
    "bastion_hourly": {"Basic": 0.18, "Standard": 0.27, "Premium": 0.42},
    "nat_gateway_hourly": 0.042,
    "nat_gateway_per_gb": 0.042,
    "public_ip_hourly": 0.0047,
    "lb_first5_rules_hourly": 0.024,
    "disk_standardssd_e4": 2.23,      # 32 GB, NVA OS disk
    "disk_premium_p10": 18.30,        # 128 GB, DC OS disk
    "disk_premium_per_gb": 0.126,     # NTDS data disk, approximated per GB
    "law_per_gb": 2.57,               # Analytics logs ingestion
    "law_retention_per_gb_month": 0.093,  # beyond the 31 included days
    "flow_logs_per_gb": 0.47,
    "traffic_analytics_per_gb": 2.14,
    "backup_instance_50_500gb": 9.30,  # protected instance fee per VM
    "backup_storage_per_gb": {"ZoneRedundant": 0.026, "GeoRedundant": 0.042},
    "ddos_plan_month": 2738.0,
    "key_vault_premium_month": 4.60,  # operations + HSM-backed keys, rough
    "monitor_alerts_month": 4.60,
    "storage_flowlogs_month": 9.30,
    "dns_resolver_endpoint_hourly": 0.228,   # per inbound or outbound endpoint (~€166 / month)
    "dns_forwarding_ruleset_month": 2.30,
    "private_dns_zone_month": 0.46,          # first 25 zones
}


@dataclass
class UsageAssumptions:
    platform_logs_gb_day: float = 2.0
    tier0_logs_gb_day: float = 1.0
    flow_logs_gb_day: float = 1.0
    nat_egress_gb_month: float = 100.0
    backup_gb_per_dc: float = 60.0


@dataclass
class Line:
    category: str
    item: str
    qty: str
    monthly: float
    usage_based: bool = False


@dataclass
class Estimate:
    currency: str
    lines: list[Line]
    source: str
    notes: list[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        return round(sum(line.monthly for line in self.lines), 2)

    @property
    def fixed(self) -> float:
        return round(sum(line.monthly for line in self.lines if not line.usage_based), 2)

    def by_category(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for line in self.lines:
            out[line.category] = round(out.get(line.category, 0) + line.monthly, 2)
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))


@dataclass
class PriceBook:
    """VM hourly rates keyed by (region, size, os). Falls back to BASELINE."""
    currency: str = BASELINE_CURRENCY
    vm: dict[tuple[str, str, str], float] = field(default_factory=dict)
    live: bool = False
    fx: float = 1.0  # multiplier from the EUR baseline into another currency

    def vm_hourly(self, region: str, size: str, os_: str) -> float:
        if (region, size, os_) in self.vm:
            return self.vm[(region, size, os_)]
        base = BASELINE_VM_HOURLY.get(size)
        if base:
            return base[os_] * self.fx
        vcpus = int("".join(ch for ch in size.split("_")[1] if ch.isdigit()) or 2)  # crude fallback
        return BASELINE_VM_HOURLY["Standard_D2s_v5"][os_] * vcpus / 2 * self.fx

    def price(self, key: str, sub: str | None = None) -> float:
        v = BASELINE[key]
        if isinstance(v, dict):
            v = v[sub]
        return v * self.fx


def estimate(cfg: LandingZoneConfig, book: PriceBook | None = None,
             usage: UsageAssumptions | None = None) -> Estimate:
    book = book or PriceBook()
    u = usage or UsageAssumptions()
    lines: list[Line] = []

    def add(cat, item, qty, monthly, usage_based=False):
        lines.append(Line(cat, item, qty, round(monthly, 2), usage_based))

    # --- connectivity -----------------------------------------------------
    n_nva = cfg.nva_count()
    vendor = cfg.vendor
    label = "Linux" if cfg.nva_vendor == "linux" else f"{vendor.product} compute"
    add("Compute", f"Firewall VMs ({cfg.nva_size.replace('Standard_', '')}, {label})", f"{n_nva} × {HOURS} h",
        n_nva * HOURS * book.vm_hourly(cfg.location, cfg.nva_size, "linux"))
    if cfg.nva_vendor != "linux":
        add("Security", "NVA admin Key Vault", "1", book.price("key_vault_premium_month") / 2)
    add("Storage", "NVA OS disks (StandardSSD E4)", f"{n_nva}", n_nva * book.price("disk_standardssd_e4"))
    if cfg.nva_ha_mode == "active-active":
        add("Networking", "Internal Load Balancer (Standard, HA Ports)", "1", HOURS * book.price("lb_first5_rules_hourly"))
    add("Networking", f"Azure Bastion ({cfg.bastion_sku})", "1",
        HOURS * book.price("bastion_hourly", cfg.bastion_sku) + HOURS * book.price("public_ip_hourly"))
    if cfg.enable_nat_gateway:
        add("Networking", "NAT Gateway + public IP", "1",
            HOURS * (book.price("nat_gateway_hourly") + book.price("public_ip_hourly")))
        add("Networking", "NAT Gateway data processed", f"{u.nat_egress_gb_month:.0f} GB",
            u.nat_egress_gb_month * book.price("nat_gateway_per_gb"), usage_based=True)
    if cfg.ddos_protection_plan_id:
        add("Security", "DDoS Network Protection plan", "1 (shared across the tenant)", book.price("ddos_plan_month"))
    if cfg.enable_dns_resolver:
        add("Networking", "DNS Private Resolver (inbound + outbound endpoint)", f"2 × {HOURS} h",
            2 * HOURS * book.price("dns_resolver_endpoint_hourly"))
        add("Networking", "DNS forwarding ruleset", "1", book.price("dns_forwarding_ruleset_month"))
    if cfg.private_dns_zones:
        add("Networking", "Private DNS zones", f"{len(cfg.private_dns_zones)}",
            len(cfg.private_dns_zones) * book.price("private_dns_zone_month"))

    # --- identity ---------------------------------------------------------
    os_ = "linux" if cfg.dc_hybrid_benefit else "windows"
    for r in cfg.identity_regions:
        n = len(r.dc_zones)
        label = "Hybrid Benefit" if cfg.dc_hybrid_benefit else "Windows licence incl."
        add("Compute", f"DC VMs {r.key} ({cfg.dc_size.replace('Standard_', '')}, {label})", f"{n} × {HOURS} h",
            n * HOURS * book.vm_hourly(r.location, cfg.dc_size, os_))
        add("Storage", f"DC disks {r.key} (P10 OS + {cfg.dc_data_disk_size_gb} GB NTDS)", f"{n}",
            n * (book.price("disk_premium_p10") + cfg.dc_data_disk_size_gb * book.price("disk_premium_per_gb")))
        add("Backup", f"Recovery Services vault {r.key} – protected instances", f"{n}",
            n * book.price("backup_instance_50_500gb"))
        add("Backup", f"Recovery Services vault {r.key} – {cfg.identity_backup_storage_mode} storage",
            f"{n * u.backup_gb_per_dc:.0f} GB",
            n * u.backup_gb_per_dc * book.price("backup_storage_per_gb", cfg.identity_backup_storage_mode),
            usage_based=True)
    add("Security", "Tier-0 Key Vault (premium)", "1", book.price("key_vault_premium_month"))

    # --- monitoring -------------------------------------------------------
    platform_gb = u.platform_logs_gb_day * 30
    tier0_gb = u.tier0_logs_gb_day * 30
    add("Monitoring", "Log Analytics ingestion – platform", f"{platform_gb:.0f} GB",
        platform_gb * book.price("law_per_gb"), usage_based=True)
    add("Monitoring", "Log Analytics ingestion – tier-0", f"{tier0_gb:.0f} GB",
        tier0_gb * book.price("law_per_gb"), usage_based=True)
    extra_platform_months = max(cfg.log_retention_days - 31, 0) / 30
    extra_tier0_months = max(max(cfg.log_retention_days, 365) - 31, 0) / 30
    add("Monitoring", f"Log retention beyond 31 days ({cfg.log_retention_days} d platform, "
                      f"{max(cfg.log_retention_days, 365)} d tier-0)", "steady state",
        (platform_gb * extra_platform_months + tier0_gb * extra_tier0_months) * book.price("law_retention_per_gb_month"),
        usage_based=True)
    if cfg.enable_flow_logs:
        fl_gb = u.flow_logs_gb_day * 30
        add("Monitoring", "VNet flow logs + Traffic Analytics", f"{fl_gb:.0f} GB",
            fl_gb * (book.price("flow_logs_per_gb") + book.price("traffic_analytics_per_gb")), usage_based=True)
        add("Storage", "Flow-log storage accounts", f"{1 + len(cfg.identity_regions)}",
            (1 + len(cfg.identity_regions)) * book.price("storage_flowlogs_month") / 2)
    add("Monitoring", "Alert rules", "~10", book.price("monitor_alerts_month"))

    notes = [BASELINE_NOTE if not book.live else
             f"VM prices are live from the Azure Retail Prices API ({book.currency}); other items use the bundled baseline."]
    notes.append("Excludes VNet peering and Internet egress traffic, workload VMs in the spokes, taxes and discounts "
                 "(reservations, savings plans, EA/CSP pricing).")
    if cfg.ddos_protection_plan_id:
        notes.append("A DDoS Network Protection plan is usually shared across many VNets in the tenant.")
    if cfg.nva_vendor != "linux":
        lic = cfg.effective_license or ""
        notes.append(f"{vendor.label}: compute only. "
                     + ("Your BYOL licence is billed by the vendor." if lic == "byol" else
                        "The Marketplace software fee (per vCPU-hour) is billed on top – check the offer's pricing tab."))
    return Estimate(book.currency, lines, "live" if book.live else "baseline", notes)


# ---------------------------------------------------------------- live prices
RETAIL_API = "https://prices.azure.com/api/retail/prices"


def _query(filter_: str, currency: str, opener=urllib.request.urlopen) -> list[dict]:
    items, url = [], f"{RETAIL_API}?currencyCode={currency}&$filter={urllib.parse.quote(filter_)}"
    while url:
        with opener(url, timeout=20) as resp:
            data = json.loads(resp.read())
        items += data.get("Items", [])
        url = data.get("NextPageLink")
    return items


def pick_vm_rate(items: list[dict], os_: str) -> float | None:
    """Choose the plain pay-as-you-go hourly rate for Linux or Windows."""
    candidates = []
    for it in items:
        name = f"{it.get('productName', '')} {it.get('skuName', '')} {it.get('meterName', '')}"
        if it.get("type") != "Consumption" or it.get("unitOfMeasure") != "1 Hour":
            continue
        if any(x in name for x in ("Spot", "Low Priority", "Cloud Services", "DevTest")):
            continue
        is_windows = "Windows" in it.get("productName", "")
        if (os_ == "windows") != is_windows:
            continue
        candidates.append(float(it["retailPrice"]))
    return min(candidates) if candidates else None


def refresh_live_prices(cfg: LandingZoneConfig, currency: str = BASELINE_CURRENCY,
                        opener=urllib.request.urlopen) -> PriceBook:
    """Fetch VM rates for the design's sizes/regions. Raises on network errors."""
    book = PriceBook(currency=currency, live=True)
    wanted = {(cfg.location, cfg.nva_size, "linux")}
    for r in cfg.identity_regions:
        wanted.add((r.location, cfg.dc_size, "linux" if cfg.dc_hybrid_benefit else "windows"))
    ratio = None
    for region, size, os_ in sorted(wanted):
        items = _query(f"serviceName eq 'Virtual Machines' and armRegionName eq '{region}' "
                       f"and armSkuName eq '{size}' and priceType eq 'Consumption'", currency, opener)
        rate = pick_vm_rate(items, os_)
        if rate is not None:
            book.vm[(region, size, os_)] = rate
            base = BASELINE_VM_HOURLY.get(size, {}).get(os_)
            if base and ratio is None:
                ratio = rate / base
    if currency != BASELINE_CURRENCY and ratio:
        book.fx = ratio   # scale the non-VM EUR baseline items roughly into the chosen currency
    return book
