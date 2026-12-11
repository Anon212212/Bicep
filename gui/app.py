"""Landing Zone Designer – a simple front end for the Bicep landing zone.

Run:  python gui/app.py            (opens http://localhost:8080)
      python gui/app.py --native   (desktop window, needs `pip install pywebview`)

Users pick options from dropdowns, switches and presets – or import a high-level
design document – and the app keeps a live architecture diagram, validates inputs,
enforces the WAF / NIS2 / DORA baseline, writes environments/<env>.bicepparam for
main.bicep, plans and deploys it (locally or through the pipeline), and documents
the deployment as it goes (docs/deployments/<env>/<run>/).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from nicegui import app, events, run, ui

sys.path.insert(0, str(Path(__file__).parent))

from lzdesigner import (asbuilt, azure, bicepparam, brownfield, compliance, demo, diagram, hld, hld_ai,  # noqa: E402
                        journeys, pricing)
from lzdesigner.deploy import DeployError, Deployer, Runner, pretty_seconds  # noqa: E402
from lzdesigner.journal import Journal  # noqa: E402
from lzdesigner.catalog import (BACKUP_MODES, BASTION_SKUS, DC_IMAGES, ENVIRONMENTS,  # noqa: E402
                                NVA_HA_MODES, NVA_VENDOR_SIZES, NVA_VENDORS, REGIONS, RESILIENCE_PRESETS,
                                VM_SIZES)
from lzdesigner.model import DEFAULT_PRIVATE_DNS_ZONES, SPOKE_SUBSCRIPTIONS, DnsRule, LandingZoneConfig  # noqa: E402
from lzdesigner.validation import validate  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
ALL_NVA_SIZES = {**{v: k for k, v in VM_SIZES.items()}, **{v: k for k, v in NVA_VENDOR_SIZES.items()}}
SUBSCRIPTION_FIELDS = [
    ("subscription_id", "Connectivity subscription"),
    ("identity_subscription_id", "Identity (tier-0) subscription"),
    ("shared_services_subscription_id", "Shared services subscription"),
    ("production_subscription_id", "Production subscription"),
    ("avd_subscription_id", "Azure Virtual Desktop subscription"),
]
ZONES = ["1", "2", "3"]
RISK_ICON = {brownfield.HIGH: ("dangerous", "negative"), brownfield.WARN: ("warning", "warning"),
             brownfield.INFO: ("info", "grey")}
FINDING_ICON = {"ok": ("check_circle", "positive"), "missing": ("add_circle_outline", "grey"),
                "different": ("cancel", "negative"), "orphan": ("warning", "warning")}
CONFIDENCE_COLOR = {"high": "positive", "medium": "warning", "low": "negative"}
TRACE_ICON = {hld.AS_DESIGNED: ("check_circle", "positive"), hld.CHANGED: ("change_circle", "warning"),
              hld.NOT_APPLIED: ("remove_circle_outline", "grey")}
EVENT_ICON = {"success": ("check_circle", "positive"), "error": ("cancel", "negative"),
              "warning": ("warning", "warning"), "info": ("radio_button_unchecked", "grey")}
DEMO = bool(os.environ.get("LZDESIGNER_DEMO"))
REGION_OPTIONS = {k: f"{r.display}  ·  {k}" for k, r in REGIONS.items()}
STATUS_ICON = {
    compliance.PASS: ("check_circle", "positive"),
    compliance.BUILTIN: ("verified", "positive"),
    compliance.WARN: ("error_outline", "warning"),
    compliance.FAIL: ("cancel", "negative"),
}

CSS = """
body { background: #F5F6F8; }
.lz-card { border-radius: 14px; box-shadow: 0 1px 2px rgba(0,0,0,.06), 0 2px 8px rgba(0,0,0,.04); }
.lz-diagram svg { width: 100%; height: auto; display: block; }
.lz-section { font-size: 12px; letter-spacing: .06em; text-transform: uppercase; color: #605E5C; font-weight: 600; margin-top: 8px; }
.lz-hint { font-size: 12px; color: #605E5C; }
.lz-lock { font-size: 12px; color: #8764B8; }
.q-tab__label { font-weight: 600; font-size: 11.5px; }
.lz-tabs .q-tab { padding: 0 5px; min-width: 0; }
.lz-task:hover { border-color: #0F6CBD; box-shadow: 0 2px 10px rgba(15,108,189,.15); }
"""


def parse_list(text: str) -> list[str]:
    return [x.strip() for x in (text or "").replace("\n", ",").split(",") if x.strip()]


def join_list(values: list[str]) -> str:
    return ", ".join(values or [])


class Designer:
    def __init__(self, task: str | None = None) -> None:
        self.task = task                 # ?task=<journey> skips the start wizard; ?task=none shows everything
        self.journey: journeys.Journey | None = None
        self.journey_sig: tuple = ()
        self.visited: set[str] = set()
        self.loaded = False
        self.cfg = LandingZoneConfig()
        self.cfg.derive_addresses()
        self.locks: dict[str, ui.label] = {}
        self.lockable: dict[str, ui.element] = {}
        # Azure (optional)
        self.arm = None  # azure.ArmClient (or the demo tenant)
        self.account: dict | None = None
        self.subscriptions: list[dict] = []
        self.preflight: list[azure.Check] | None = None
        self.preflight_stale = False
        self.preflight_running = False
        self.device_message = ""
        # Brownfield: the deployment the design was imported from, and the tenant's VNets
        self.baseline: brownfield.Deployment | None = None
        self.vnets: list[brownfield.Vnet] | None = None
        self.vnets_loading = False
        # Pricing
        self.price_book = pricing.PriceBook()
        # Deployment: one journal (docs/deployments/<env>/<run>/) per run of write → plan → deploy
        self.deployer: Deployer | None = None
        self.deploy_route = "local"
        self.deploy_busy = ""
        self.deploy_log: ui.log | None = None

    # ------------------------------------------------------------------ helpers
    def changed(self, *_):
        """Re-derive, enforce the compliance baseline, refresh the views."""
        cfg = self.cfg
        if cfg.auto_addressing:
            cfg.derive_addresses()
        compliance.enforce(cfg)
        preset = cfg.matching_preset()
        if preset != cfg.resilience:
            cfg.resilience = preset
            self.resilience_cards.refresh()
        locks = compliance.locked_fields(cfg)
        for fld, el in self.lockable.items():
            reason = locks.get(fld)
            el.set_enabled(reason is None)
            lbl = self.locks.get(fld)
            if lbl:
                lbl.set_text(f"🔒 {reason}" if reason else "")
                lbl.set_visibility(reason is not None)
        self.address_table.refresh()
        self.cost_view.refresh()
        if self.preflight is not None and not self.preflight_stale:
            self.preflight_stale = True
            self.azure_view.refresh()
        self.diagram_view.refresh()
        self.status_view.refresh()
        self.export_view.refresh()
        self.deploy_view.refresh()
        self.hld_view.refresh()
        self.compliance_view.refresh()

    def lock(self, fld: str, element: ui.element) -> ui.element:
        self.lockable[fld] = element
        self.locks[fld] = ui.label("").classes("lz-lock").style("margin-top:-6px")
        self.locks[fld].set_visibility(False)
        return element

    @staticmethod
    def section(title: str) -> None:
        ui.label(title).classes("lz-section")

    # ------------------------------------------------------------------ layout
    def build(self) -> None:
        self.client = ui.context.client
        ui.add_css(CSS)
        ui.colors(primary="#0F6CBD", secondary="#5C2D91", accent="#038387", positive="#107C10",
                  negative="#C50F1F", warning="#BC4B09")

        with ui.header().classes("items-center bg-white text-black q-px-lg").style("border-bottom:1px solid #E1DFDD"):
            ui.icon("hub", size="28px").classes("text-primary")
            with ui.column().classes("gap-0"):
                ui.label("Landing Zone Designer").classes("text-lg font-semibold")
                ui.label("Azure hub & spoke · firewall NVAs · tier-0 identity — governed by WAF, NIS2 & DORA guardrails"
                         ).classes("text-xs text-grey-7")
            ui.space()
            self.account_view()
            ui.button("Tasks", icon="checklist", on_click=self.open_start).props("flat no-caps")
            ui.button("Import HLD", icon="article", on_click=self.open_hld).props("flat no-caps")
            ui.button("Load project", icon="upload_file", on_click=self.open_upload).props("flat no-caps")
            ui.button("Export", icon="download", on_click=lambda: self.tabs.set_value("Export")).props("unelevated no-caps")

        with ui.element("div").classes("w-full").style("margin: -16px -16px 0; width: calc(100% + 32px)"):
            self.journey_bar()
        with ui.row().classes("w-full no-wrap q-pa-md gap-4 items-start"):
            with ui.card().classes("lz-card").style("width: 560px; min-width: 520px"):
                self.build_tabs()
            with ui.column().classes("grow gap-4").style("min-width: 0"):
                with ui.card().classes("lz-card w-full"):
                    self.status_view()
                with ui.row().classes("w-full no-wrap gap-4 items-stretch"):
                    with ui.card().classes("lz-card").style("flex: 1 1 0; min-width: 0"):
                        self.cost_view()
                    with ui.card().classes("lz-card").style("flex: 1 1 0; min-width: 0"):
                        self.azure_view()
                with ui.card().classes("lz-card w-full q-pa-sm"):
                    self.diagram_view()

        self.changed()
        self.tabs.on_value_change(lambda e: (self.visited.add(e.value), self.watch_journey()))
        ui.timer(1.5, self.watch_journey)
        if self.task in journeys.BY_KEY:
            self.choose_journey(self.task)
        elif self.task != "none":
            self.open_start()

    def build_tabs(self) -> None:
        names = [("Basics", "badge"), ("Network", "lan"), ("Firewall", "local_fire_department"), ("Resilience", "shield"),
                 ("Identity", "admin_panel_settings"),
                 ("Security", "lock"), ("Operations", "monitor_heart"), ("Compliance", "gavel"), ("Export", "ios_share")]
        with ui.tabs().props("dense no-caps").classes("w-full lz-tabs") as self.tabs:
            for n, icon in names:
                ui.tab(n, icon=icon)
        with ui.tab_panels(self.tabs, value="Basics").classes("w-full").style("max-height: calc(100vh - 150px); overflow:auto"):
            with ui.tab_panel("Basics"):
                self.tab_basics()
            with ui.tab_panel("Network"):
                self.tab_network()
            with ui.tab_panel("Firewall"):
                self.firewall_view()
            with ui.tab_panel("Resilience"):
                self.tab_resilience()
            with ui.tab_panel("Identity"):
                self.tab_identity()
            with ui.tab_panel("Security"):
                self.tab_security()
            with ui.tab_panel("Operations"):
                self.tab_operations()
            with ui.tab_panel("Compliance"):
                self.compliance_view()
            with ui.tab_panel("Export"):
                self.hld_view()
                self.deploy_panel()
                self.export_view()

    # ------------------------------------------------------------------ tabs
    def tab_basics(self) -> None:
        c = self.cfg
        self.section("Organisation")
        with ui.row().classes("w-full no-wrap"):
            ui.input("Org prefix", placeholder="contoso").bind_value(c, "org_prefix").on_value_change(self.changed) \
                .props("outlined dense hint='2–15 lowercase chars'").classes("grow")
            ui.select(ENVIRONMENTS, label="Environment").bind_value(c, "environment").on_value_change(self.changed) \
                .props("outlined dense").classes("w-40")
        with ui.row().classes("w-full no-wrap"):
            ui.input("Owner (team or email)").bind_value(c, "owner").on_value_change(self.changed).props("outlined dense").classes("grow")
            ui.input("Cost centre").bind_value(c, "cost_center").on_value_change(self.changed).props("outlined dense").classes("w-40")
        self.section("Region")
        ui.select(REGION_OPTIONS, label="Primary region", value=c.location,
                  on_change=lambda e: (c.set_primary_location(e.value), self.identity_regions_view.refresh(), self.changed())) \
            .props("outlined dense").classes("w-full")
        ui.label("Only regions with Availability Zones are offered.").classes("lz-hint")
        self.section("Subscriptions")
        self.subscription_fields()
        self.section("Extra tags")
        ui.input("key=value, key=value", value=", ".join(f"{k}={v}" for k, v in c.tags.items()),
                 on_change=lambda e: (setattr(c, "tags", {p.split("=", 1)[0].strip(): p.split("=", 1)[1].strip()
                                                           for p in parse_list(e.value) if "=" in p}), self.changed())) \
            .props("outlined dense").classes("w-full")
        ui.label("environment, owner, cost-center, workload and managed-by are always added.").classes("lz-hint")

    def tab_network(self) -> None:
        c = self.cfg
        self.section("Address plan")
        ui.switch("Plan addresses automatically from one /16").bind_value(c, "auto_addressing").on_value_change(
            lambda: (self.manual_addresses.refresh(), self.spokes_view.refresh(), self.changed()))
        ui.input("Base network (/16)", placeholder="10.145.0.0/16").bind_value(c, "network_base") \
            .bind_enabled_from(c, "auto_addressing").on_value_change(self.changed).props("outlined dense").classes("w-full")
        self.free_space_view()
        self.manual_addresses()
        self.section("Workload spokes")
        ui.label("Each spoke gets its own VNet, NSG (baseline + your rules), route to the NVAs and hub peering.") \
            .classes("lz-hint")
        self.spokes_view()
        self.address_table()
        self.section("Egress")
        self.lock("enable_nat_gateway", ui.switch("NAT Gateway for Internet egress").bind_value(c, "enable_nat_gateway")
                  .on_value_change(self.changed))
        ui.label("Gives the NVAs a fixed public egress IP. Azure default outbound access is retired.").classes("lz-hint")
        self.section("DNS")
        self.dns_view()

    @ui.refreshable
    def dns_view(self) -> None:
        c = self.cfg
        ui.switch("DNS Private Resolver in the hub",
                  value=c.enable_dns_resolver,
                  on_change=lambda e: (setattr(c, "enable_dns_resolver", e.value), self.dns_view.refresh(),
                                       self.changed()))
        if not c.enable_dns_resolver:
            ui.label("Spokes use Azure-provided DNS: they can't resolve the AD domain, on-premises names or the "
                     "private DNS zones below unless you add DNS servers yourself.").classes("lz-hint")
        else:
            ui.label(f"Spokes use the inbound endpoint {c.dns_resolver_ip() or '?'} as their DNS server. Queries "
                     "for the private DNS zones are answered in the hub; the domains below are forwarded. Point "
                     "on-premises conditional forwarders, and the DCs' forwarders for privatelink zones, at the "
                     "same address.").classes("lz-hint")
            ui.input("Active Directory domain (forwarded to every DC)", placeholder="corp.contoso.com") \
                .bind_value(c, "ad_domain_name", forward=lambda v: (v or "").strip().lower()) \
                .on_value_change(self.changed).props("outlined dense").classes("w-full")
            ui.label("Set it once the forest exists: the resolver then sends the domain to "
                     f"{', '.join(c.all_dc_ips()[:6]) or 'the DCs'}.").classes("lz-hint")
            for r in c.dns_forwarding_rules:
                with ui.row().classes("w-full no-wrap items-center gap-2"):
                    ui.input("Rule").bind_value(r, "name", forward=lambda v: (v or "").strip().lower()) \
                        .on_value_change(self.changed).props("outlined dense").classes("w-28")
                    ui.input("Domain (ends in .)", placeholder="corp.example.com.") \
                        .bind_value(r, "domain", forward=lambda v: (v or "").strip().lower()) \
                        .on_value_change(self.changed).props("outlined dense").classes("grow")
                    ui.input("DNS servers", placeholder="192.168.10.4, 192.168.10.5") \
                        .bind_value(r, "targets", forward=parse_list, backward=join_list) \
                        .on_value_change(self.changed).props("outlined dense").classes("w-44")
                    ui.button(icon="delete", on_click=lambda r_=r: (c.dns_forwarding_rules.remove(r_),
                                                                     self.dns_view.refresh(), self.changed())) \
                        .props("flat dense round")
            ui.button("Add forwarding rule", icon="add",
                      on_click=lambda: (c.dns_forwarding_rules.append(
                          DnsRule(f"rule{len(c.dns_forwarding_rules) + 1}", "", [])), self.dns_view.refresh(),
                          self.changed())).props("flat dense no-caps")
            ui.label("For on-premises or partner domains. Their DNS servers need a route from the hub (VPN or "
                     "ExpressRoute).").classes("lz-hint")
        options = list(dict.fromkeys(DEFAULT_PRIVATE_DNS_ZONES + c.private_dns_zones))
        ui.select(options, multiple=True, label="Private DNS zones (linked to the hub)",
                  value=list(c.private_dns_zones), new_value_mode="add-unique",
                  on_change=lambda e: (setattr(c, "private_dns_zones", [z.strip().lower() for z in e.value or []]),
                                       self.changed())) \
            .props("outlined dense use-chips use-input").classes("w-full")
        ui.label("Private endpoints anywhere in the landing zone register in these zones (rg-"
                 f"{c.org_prefix}-dns). Type to add another privatelink zone.").classes("lz-hint")

    @ui.refreshable
    def free_space_view(self) -> None:
        if not self.arm:
            return
        with ui.row().classes("items-center gap-2"):
            ui.button("Find free address space", icon="travel_explore", on_click=self.find_free_space) \
                .props("flat dense no-caps").bind_enabled_from(self.cfg, "auto_addressing")
            ui.label("A /16 whose whole plan overlaps no VNet in your tenant.").classes("lz-hint")

    async def find_free_space(self) -> None:
        vnets = await self.load_vnets()
        if vnets is None:
            return
        base = brownfield.suggest_network_base(self.cfg, vnets)
        if not base:
            ui.notify("No free /16 in 10.0.0.0/8 or 172.16.0.0/12 – plan the addresses manually.", type="warning")
            return
        if base == self.cfg.network_base:
            ui.notify(f"{base} is already free of overlaps with the {len(vnets)} VNets in your tenant.", type="positive")
            return
        self.cfg.network_base = base
        self.changed()
        ui.notify(f"Base network set to {base}: no overlap with the {len(vnets)} VNets in your tenant.", type="positive")

    async def load_vnets(self, refresh: bool = False) -> list[brownfield.Vnet] | None:
        """The tenant's VNets (Azure Resource Graph), cached until refreshed or signed out."""
        if not self.arm:
            return None
        if self.vnets is None or refresh:
            self.vnets_loading = True
            self.export_view.refresh()
            try:
                self.vnets = await run.io_bound(brownfield.vnet_inventory, self.arm)
            except Exception as e:  # noqa: BLE001 – show API problems to the user
                ui.notify(f"Could not list VNets: {e}", type="negative")
            finally:
                self.vnets_loading = False
            self.export_view.refresh()
        return self.vnets

    @ui.refreshable
    def manual_addresses(self) -> None:
        c = self.cfg
        if c.auto_addressing:
            return
        ui.input("Hub (/24 or larger)").bind_value(c, "hub_address_space").on_value_change(self.changed) \
            .props("outlined dense").classes("w-full")
        ui.label("Spoke address spaces are set on each spoke below; identity ones per region on the Identity tab.") \
            .classes("lz-hint")

    @ui.refreshable
    def spokes_view(self) -> None:
        c = self.cfg
        for sp in c.spokes:
            with ui.card().tight().classes("w-full q-pa-sm").style("border:1px solid #E1DFDD; border-radius:10px"):
                with ui.row().classes("w-full no-wrap items-center"):
                    ui.input("Name").bind_value(sp, "key", forward=lambda v: (v or "").strip().lower()) \
                        .on_value_change(self.changed).props("outlined dense").classes("w-32")
                    ui.input("Label (diagram)").bind_value(sp, "description").on_value_change(self.changed) \
                        .props("outlined dense").classes("grow")
                    ui.button(icon="delete", on_click=lambda s_=sp: (c.remove_spoke(s_.key), self.spokes_view.refresh(),
                                                                        self.changed())).props("flat dense round") \
                        .tooltip("Remove spoke")
                ui.select(SPOKE_SUBSCRIPTIONS, label="Subscription").bind_value(sp, "subscription") \
                    .on_value_change(lambda: (self.subscription_fields.refresh(), self.changed())) \
                    .props("outlined dense").classes("w-full")
                with ui.row().classes("w-full no-wrap items-center"):
                    if c.auto_addressing:
                        ui.label().bind_text_from(sp, "key", backward=lambda _, s_=sp: f"{s_.address_space} · {s_.effective_subnet_name}") \
                            .classes("lz-hint grow")
                    else:
                        ui.input("Address space").bind_value(sp, "address_space").on_value_change(self.changed) \
                            .props("outlined dense").classes("grow")
                    n = len(sp.nsg_rules)
                    ui.button(f"NSG rules ({n})", icon="rule", on_click=lambda s_=sp: self.edit_rules(s_)) \
                        .props("flat dense no-caps")
        ui.button("Add spoke", icon="add", on_click=lambda: (c.add_spoke(), self.spokes_view.refresh(), self.changed())) \
            .props("flat no-caps")

    def edit_rules(self, spoke) -> None:
        from lzdesigner.model import NsgRule

        @ui.refreshable
        def rows():
            if not spoke.nsg_rules:
                ui.label("No custom rules – the baseline allows Bastion (SSH/RDP) and VNet traffic in, "
                         "and denies everything else.").classes("lz-hint")
            for r in spoke.nsg_rules:
                with ui.row().classes("w-full no-wrap items-center gap-2"):
                    ui.input("Name").bind_value(r, "name").on_value_change(self.changed).props("outlined dense").classes("w-40")
                    ui.number("Priority", min=300, max=3900, step=10).bind_value(r, "priority", forward=lambda v: int(v or 300)) \
                        .on_value_change(self.changed).props("outlined dense").classes("w-24")
                    ui.select(["Inbound", "Outbound"], label="Direction").bind_value(r, "direction") \
                        .on_value_change(self.changed).props("outlined dense").classes("w-28")
                    ui.select(["Allow", "Deny"], label="Access").bind_value(r, "access") \
                        .on_value_change(self.changed).props("outlined dense").classes("w-24")
                    ui.select(["Tcp", "Udp", "Icmp", "*"], label="Protocol").bind_value(r, "protocol") \
                        .on_value_change(self.changed).props("outlined dense").classes("w-24")
                    ui.input("Sources (CIDR / tag)").bind_value(r, "source_address_prefixes", forward=parse_list,
                                                               backward=join_list) \
                        .on_value_change(self.changed).props("outlined dense").classes("grow")
                    ui.input("Ports").bind_value(r, "destination_port_ranges", forward=parse_list, backward=join_list) \
                        .on_value_change(self.changed).props("outlined dense").classes("w-28")
                    ui.button(icon="delete", on_click=lambda r_=r: (spoke.nsg_rules.remove(r_), rows.refresh(),
                                                                    self.changed())).props("flat dense round")

        def add_rule():
            used = {r.priority for r in spoke.nsg_rules}
            prio = next(p for p in range(300, 3901, 10) if p not in used)
            spoke.nsg_rules.append(NsgRule(f"Allow-{prio}", prio, [self.cfg.hub_address_space], ["443"]))
            rows.refresh()
            self.changed()

        with ui.dialog() as dlg, ui.card().style("min-width: 1000px"):
            ui.label(f"NSG rules – spoke '{spoke.key}'").classes("text-lg font-semibold")
            ui.label("Priorities 300–3900 sit between the baseline allows (100, 200) and the deny-all (4096). "
                     "Inbound rules from the Internet are rejected.").classes("lz-hint")
            rows()
            with ui.row():
                ui.button("Add rule", icon="add", on_click=add_rule).props("flat no-caps")
                ui.space()
                ui.button("Done", on_click=lambda: (dlg.close(), self.spokes_view.refresh())).props("unelevated")
        dlg.open()

    @ui.refreshable
    def address_table(self) -> None:
        c = self.cfg
        rows = [{"name": k, "cidr": v} for k, v in c.all_address_spaces().items()]
        hs = c.hub_subnets()
        rows += [{"name": f"hub · {k}", "cidr": v} for k, v in hs.items()]
        rows.append({"name": "ILB frontend (next hop)", "cidr": c.ilb_ip() or "?"})
        ui.table(columns=[{"name": "name", "label": "Network", "field": "name", "align": "left"},
                          {"name": "cidr", "label": "Address", "field": "cidr", "align": "left"}],
                 rows=rows, row_key="name").props("dense flat bordered").classes("w-full q-mt-sm")

    def tab_resilience(self) -> None:
        c = self.cfg
        self.section("Resilience level")
        with ui.column().classes("w-full gap-2"):
            self.resilience_cards()
        self.section("Fine-tune")
        ui.select(ZONES, multiple=True, label="NVA zones (one NVA per zone)").bind_value(c, "nva_zones") \
            .on_value_change(self.changed) \
            .props("outlined dense use-chips").classes("w-full")
        ui.select(ZONES, multiple=True, label="Zones for ILB, Bastion and public IPs").bind_value(c, "zones") \
            .on_value_change(self.changed).props("outlined dense use-chips").classes("w-full")
        ui.select(ALL_NVA_SIZES, label="Firewall / NVA size").bind_value(c, "nva_size") \
            .on_value_change(self.changed).props("outlined dense").classes("w-full")
        self.lock("enable_resource_locks", ui.switch("Delete locks on critical resources")
                  .bind_value(c, "enable_resource_locks").on_value_change(self.changed))

    @ui.refreshable
    def firewall_view(self) -> None:
        c = self.cfg
        v = c.vendor
        ui.label("Choose the firewall that inspects all spoke, east-west and Internet traffic in the hub. "
                 "The rest of the landing zone (subnets, routing, NSGs, NAT Gateway) adapts automatically.") \
            .classes("lz-hint")
        self.section("Appliance")
        ui.select({k: x.label for k, x in NVA_VENDORS.items()}, label="Firewall vendor", value=c.nva_vendor,
                  on_change=lambda e: (c.set_nva_vendor(e.value), self.firewall_view.refresh(), self.changed())) \
            .props("outlined dense").classes("w-full")
        ui.select({m: NVA_HA_MODES[m] for m in v.ha_modes}, label="High availability", value=c.nva_ha_mode,
                  on_change=lambda e: (setattr(c, "nva_ha_mode", e.value), self.firewall_view.refresh(), self.changed())) \
            .props("outlined dense").classes("w-full").set_enabled(len(v.ha_modes) > 1)
        if v.licenses:
            lic_opts = {"": f"Vendor default ({v.licenses[v.default_license]})", **v.licenses}
            ui.select(lic_opts, label="Licence", value=c.nva_license_type,
                      on_change=lambda e: (setattr(c, "nva_license_type", e.value or ""), self.firewall_view.refresh(),
                                           self.changed())).props("outlined dense").classes("w-full")
            sizes = {val: lbl for lbl, val in NVA_VENDOR_SIZES.items()}
            if c.nva_size not in sizes:
                sizes[c.nva_size] = c.nva_size
            ui.select(sizes, label="VM size (>= 4 vCPUs for accelerated networking)", value=c.nva_size,
                      on_change=lambda e: (setattr(c, "nva_size", e.value), self.changed())) \
                .props("outlined dense").classes("w-full")
            ui.switch("Accept Marketplace terms in the connectivity subscription (scripts/pre-deploy.sh)",
                      value=c.nva_accept_marketplace_terms,
                      on_change=lambda e: (setattr(c, "nva_accept_marketplace_terms", e.value), self.changed()))
        self.section("What you get")
        mode_text = {
            "active-active": f"{c.nva_count()} firewalls (one per NVA zone) behind the internal load balancer. "
                             f"Spokes route 0.0.0.0/0 to the ILB frontend {c.ilb_ip()}.",
            "active-standby": "2 firewalls across zones, no load balancer. Spokes route to the floating trust VIP "
                              f"{c.nva_next_hop()}; on failover the firewalls move it via the Azure API "
                              "(managed identity with a least-privilege role). Adds an HA sync subnet.",
            "single": f"1 firewall, no high availability. Spokes route to its trust IP {c.nva_next_hop()}.",
        }[c.nva_ha_mode]
        nic = v.nic_layout.get(c.nva_ha_mode, v.nic_layout.get("*", ""))
        with ui.card().tight().classes("w-full q-pa-md").style("border:1px solid #E1DFDD; border-radius:10px"):
            for icon, title, text in [
                ("dns", "Appliance", f"{v.product}" + (f" · {v.publisher}/{v.offer}" if v.publisher else "")),
                ("alt_route", "Routing", mode_text),
                ("settings_ethernet", "NICs", nic),
                ("admin_panel_settings", "Management", f"{v.management} · LB probe port {v.probe_port}"),
                ("key", "Admin password",
                 "SSH key (Security tab)" if c.nva_vendor == "linux" else
                 "Generated once into a Key Vault by scripts/pre-deploy.sh and read with getSecret() – "
                 "never in a parameter file or pipeline variable"),
                ("receipt_long", "Licence",
                 "–" if not v.licenses else v.licenses[c.effective_license]),
                ("info", "Notes", v.notes),
            ]:
                with ui.row().classes("w-full no-wrap items-start gap-3 q-py-xs"):
                    ui.icon(icon, color="primary", size="20px")
                    with ui.column().classes("gap-0"):
                        ui.label(title).classes("text-sm font-semibold")
                        ui.label(text).classes("lz-hint")

    @ui.refreshable
    def resilience_cards(self) -> None:
        c = self.cfg
        for key, p in RESILIENCE_PRESETS.items():
            selected = c.resilience == key
            with ui.card().tight().classes("w-full cursor-pointer q-pa-md").style(
                    f"border: 2px solid {'#0F6CBD' if selected else '#E1DFDD'}; border-radius: 12px;"
                    f"background: {'#F2F8FD' if selected else 'white'}") \
                    .on("click", lambda k=key: (c.apply_resilience(k), self.resilience_cards.refresh(),
                                                 self.identity_regions_view.refresh(), self.changed())):
                with ui.row().classes("items-center no-wrap"):
                    ui.icon("radio_button_checked" if selected else "radio_button_unchecked", color="primary")
                    with ui.column().classes("gap-0"):
                        ui.label(p.label).classes("font-semibold")
                        ui.label(p.description).classes("lz-hint")
        if c.resilience == "custom":
            ui.label("Custom – you've adjusted individual settings.").classes("lz-hint")

    def tab_identity(self) -> None:
        c = self.cfg
        ui.label("Domain controllers are tier-0 and live in their own subscription. Each region gets its own VNet, "
                 "one DC per zone and its own Recovery Services vault.").classes("lz-hint")
        self.section("Regions")
        self.identity_regions_view()
        self.section("Domain controllers")
        with ui.row().classes("w-full no-wrap"):
            ui.select({v: k for k, v in VM_SIZES.items()}, label="DC size").bind_value(c, "dc_size") \
                .on_value_change(self.changed).props("outlined dense").classes("grow")
            ui.number("NTDS disk (GB)", min=32, max=1024, step=32).bind_value(c, "dc_data_disk_size_gb",
                                                                              forward=lambda v: int(v or 64)) \
                .on_value_change(self.changed).props("outlined dense").classes("w-36")
        ui.select({v: k for k, v in DC_IMAGES.items()}, label="Windows Server image").bind_value(c, "dc_image_sku") \
            .on_value_change(self.changed).props("outlined dense").classes("w-full")
        ui.switch("Azure Hybrid Benefit (I own Windows Server licences)").bind_value(c, "dc_hybrid_benefit") \
            .on_value_change(self.changed)
        self.section("Backup")
        self.lock("identity_backup_storage_mode",
                  ui.select({v: k for k, v in BACKUP_MODES.items()}, label="Vault redundancy")
                  .bind_value(c, "identity_backup_storage_mode")
                  .on_value_change(self.changed)
                  .props("outlined dense").classes("w-full"))
        self.section("Tier-0 access")
        ui.switch("Allow RDP to DCs via the shared hub Bastion").bind_value(c, "identity_allow_hub_bastion") \
            .on_value_change(self.changed)
        ui.input("Extra admin networks (PAW CIDRs)").bind_value(c, "identity_admin_source_cidrs", forward=parse_list,
                                                               backward=join_list) \
            .on_value_change(self.changed).props("outlined dense").classes("w-full")
        ui.input("Key Vault allowed IPs (deployment agent)").bind_value(c, "identity_key_vault_allowed_ips",
                                                                       forward=parse_list, backward=join_list) \
            .on_value_change(self.changed).props("outlined dense").classes("w-full")
        self.section("DNS (after promotion)")
        with ui.row().classes("w-full no-wrap items-center"):
            ui.input("Identity VNet DNS servers").bind_value(c, "identity_dns_servers", forward=parse_list,
                                                             backward=join_list) \
                .on_value_change(self.changed).props("outlined dense").classes("grow")
            ui.button("Use DC IPs", on_click=lambda: (setattr(c, "identity_dns_servers",
                                                               [ip for r in c.identity_regions for ip in c.dc_ips(r)]),
                                                       self.changed())).props("flat no-caps")
        ui.label("Leave empty for the build, then switch to the DC IPs once the forest is promoted.").classes("lz-hint")

    @ui.refreshable
    def identity_regions_view(self) -> None:
        c = self.cfg
        for i, r in enumerate(c.identity_regions):
            role = "Primary" if i == 0 else ("Secondary" if i == 1 else "Additional")
            with ui.card().tight().classes("w-full q-pa-sm").style("border:1px solid #E1DFDD; border-radius:10px"):
                with ui.row().classes("w-full items-center no-wrap"):
                    ui.badge(role, color="secondary" if i else "primary")
                    ui.label(r.key).classes("text-grey-7 text-xs")
                    ui.space()
                    if i >= 2:
                        ui.button(icon="delete", on_click=lambda k=r.key: (c.remove_identity_region(k),
                                                                           self.identity_regions_view.refresh(),
                                                                           self.changed())).props("flat dense round")
                with ui.row().classes("w-full no-wrap"):
                    sel = ui.select(REGION_OPTIONS, label="Region").bind_value(r, "location") \
                        .on_value_change(self.changed).props("outlined dense").classes("grow")
                    if i == 0:
                        sel.disable()
                        sel.tooltip("Follows the primary region (Basics)")
                    ui.select(ZONES, multiple=True, label="DC zones").bind_value(r, "dc_zones") \
                        .on_value_change(self.changed).props("outlined dense use-chips").classes("w-40")
                if not c.auto_addressing:
                    ui.input("Address space").bind_value(r, "address_space").on_value_change(self.changed) \
                        .props("outlined dense").classes("w-full")
                else:
                    ui.label(f"Address space {r.address_space} · DCs {', '.join(c.dc_ips(r))}").classes("lz-hint")
        ui.button("Add region", icon="add", on_click=lambda: (c.add_identity_region(), self.identity_regions_view.refresh(),
                                                              self.changed())).props("flat no-caps")

    def tab_security(self) -> None:
        c = self.cfg
        self.section("NVA access")
        ui.input("NVA admin username").bind_value(c, "nva_admin_username").on_value_change(self.changed) \
            .props("outlined dense").classes("w-full")
        ui.textarea("NVA SSH public key", placeholder="ssh-ed25519 AAAA… you@example").bind_value(
            c, "nva_admin_ssh_public_key").on_value_change(self.changed).props("outlined dense autogrow").classes("w-full")
        ui.input("Extra SSH source CIDRs (Bastion + mgmt always allowed)").bind_value(
            c, "nva_mgmt_source_cidrs", forward=parse_list, backward=join_list).on_value_change(self.changed) \
            .props("outlined dense").classes("w-full")
        self.section("Bastion")
        ui.select({v: k for k, v in BASTION_SKUS.items()}, label="Bastion SKU").bind_value(c, "bastion_sku") \
            .on_value_change(self.changed).props("outlined dense").classes("w-full")
        self.section("Protection")
        self.eah_switch = ui.switch("Encryption at host (NVAs and DCs)").bind_value(c, "nva_encryption_at_host") \
            .on_value_change(self.changed)
        ui.label("Register the Microsoft.Compute/EncryptionAtHost feature on both subscriptions first.").classes("lz-hint")
        ui.input("DDoS Network Protection plan ID (optional)").bind_value(c, "ddos_protection_plan_id") \
            .on_value_change(self.changed).props("outlined dense").classes("w-full")

    def tab_operations(self) -> None:
        c = self.cfg
        self.section("Alerting")
        ui.input("Alert & budget recipients (comma separated)").bind_value(
            c, "alert_email_addresses", forward=parse_list, backward=join_list).on_value_change(self.changed) \
            .props("outlined dense").classes("w-full")
        self.section("Logging")
        ui.label().bind_text_from(c, "log_retention_days", lambda v: f"Log retention: {v} days").classes("text-sm")
        self.lock("log_retention_days", ui.slider(min=30, max=730, step=1).bind_value(c, "log_retention_days")
                  .on_value_change(self.changed))
        self.lock("enable_flow_logs", ui.switch("VNet flow logs + Traffic Analytics").bind_value(c, "enable_flow_logs")
                  .on_value_change(self.changed))
        with ui.row().classes("w-full no-wrap"):
            ui.number("Flow-log retention (days)", min=1, max=365).bind_value(c, "flow_log_retention_days",
                                                                              forward=lambda v: int(v or 30)) \
                .on_value_change(self.changed).props("outlined dense").classes("grow")
            ui.number("Daily ingestion cap (GB, -1 = none)", min=-1).bind_value(c, "log_daily_quota_gb",
                                                                               forward=lambda v: v if v is not None else -1) \
                .on_value_change(self.changed).props("outlined dense").classes("grow")
        self.section("Cost")
        with ui.row().classes("w-full no-wrap"):
            ui.number("Monthly budget in € (0 = none)", min=0, step=100).bind_value(c, "monthly_budget_amount",
                                                                               forward=lambda v: v or 0) \
                .on_value_change(self.changed).props("outlined dense").classes("grow")
            ui.input("Budget starts (YYYY-MM-01)").bind_value(c, "budget_start_date") \
                .on_value_change(self.changed).props("outlined dense").classes("w-48")
        self.section("Scaling signal")
        ui.label().bind_text_from(c, "nva_cpu_alert_threshold", lambda v: f"Alert when NVA CPU > {v} %").classes("text-sm")
        self.lock("nva_cpu_alert_threshold", ui.slider(min=50, max=95).bind_value(c, "nva_cpu_alert_threshold")
                  .on_value_change(self.changed))

    # ------------------------------------------------------------------ Azure
    @ui.refreshable
    def subscription_fields(self) -> None:
        c = self.cfg
        if self.subscriptions:
            opts = {s["subscriptionId"]: f"{s['displayName']}  ·  {s['subscriptionId']}" for s in self.subscriptions
                    if s.get("state") == "Enabled"}
            for fld, label in SUBSCRIPTION_FIELDS:
                value = getattr(c, fld) if getattr(c, fld) in opts else None
                ui.select(opts, label=label, value=value, with_input=True,
                          on_change=lambda e, f=fld: (setattr(c, f, e.value or ""), self.changed())) \
                    .props("outlined dense").classes("w-full")
            ui.label(f"{len(opts)} subscriptions in tenant {self.account.get('tenant_id', '')}.").classes("lz-hint")
        else:
            for fld, label in SUBSCRIPTION_FIELDS:
                ui.input(f"{label} ID", placeholder="00000000-0000-0000-0000-000000000000") \
                    .bind_value(c, fld).on_value_change(self.changed).props("outlined dense").classes("w-full")
            ui.label("Sign in to Azure (top right) to pick subscriptions from your tenant.").classes("lz-hint")
        used = {t: ", ".join(sp.key for sp in c.spokes if sp.subscription == t) for t in ("shared", "prod", "avd")}
        ui.label("Landing-zone subscriptions host workload spokes: "
                 f"shared services → {used['shared'] or 'no spokes yet'}; production → {used['prod'] or 'no spokes yet'}; "
                 f"AVD → {used['avd'] or 'no spokes yet'}. Choose each spoke's subscription on the Network tab.") \
            .classes("lz-hint")

    @ui.refreshable
    def account_view(self) -> None:
        if self.account:
            with ui.button(icon="account_circle").props("flat no-caps").classes("text-primary"):
                ui.label(self.account.get("name") or "Signed in").classes("q-ml-xs")
                with ui.menu():
                    ui.menu_item(f"Tenant {self.account.get('tenant_id', '')}").props("disable")
                    ui.menu_item("Sign out", on_click=self.sign_out)
        else:
            ui.button("Sign in to Azure", icon="login", on_click=self.open_sign_in).props("flat no-caps")

    def open_sign_in(self) -> None:
        method = {"value": "cli"}
        tenant = {"value": ""}

        async def go():
            btn.disable()
            status.set_text("Signing in…")
            self.device_message = ""
            try:
                if method["value"] == "demo":
                    from lzdesigner.demo import DemoTenant
                    client = DemoTenant()
                else:
                    cred = await run.io_bound(azure.sign_in, method["value"], tenant["value"] or None,
                                              lambda m: setattr(self, "device_message", m))
                    client = azure.ArmClient(cred)
                self.account = await run.io_bound(client.principal)
                self.subscriptions = await run.io_bound(client.subscriptions)
                self.arm = client
            except Exception as e:  # noqa: BLE001 – show sign-in problems to the user
                status.set_text(f"Sign-in failed: {e}")
                btn.enable()
                return
            dlg.close()
            ui.notify(f"Signed in as {self.account.get('name')} – {len(self.subscriptions)} subscriptions", type="positive")
            self.account_view.refresh()
            self.subscription_fields.refresh()
            self.azure_view.refresh()
            self.free_space_view.refresh()
            self.export_view.refresh()

        with ui.dialog() as dlg, ui.card().style("min-width: 520px"):
            ui.label("Sign in to Azure").classes("text-lg font-semibold")
            ui.label("Read-only: lists subscriptions, imports deployed designs and runs pre-flight checks. "
                     "The designer stores no tokens.") \
                .classes("lz-hint")
            options = {"cli": "Use my Azure CLI session (az login)",
                       "browser": "Sign in with a browser",
                       "device": "Device code (no browser on this machine)"}
            if os.environ.get("LZDESIGNER_DEMO"):
                options["demo"] = "Demo tenant (no Azure access – for demos and screenshots)"
            ui.radio(options, value="cli", on_change=lambda e: method.update(value=e.value))
            ui.input("Tenant ID or domain (optional)", on_change=lambda e: tenant.update(value=e.value)) \
                .props("outlined dense").classes("w-full")
            status = ui.label("").classes("text-sm")
            code = ui.label("").classes("text-sm font-semibold text-primary")
            ui.timer(0.5, lambda: code.set_text(self.device_message))
            with ui.row():
                ui.button("Cancel", on_click=dlg.close).props("flat")
                btn = ui.button("Sign in", on_click=go).props("unelevated")
        dlg.open()

    def sign_out(self) -> None:
        self.arm, self.account, self.subscriptions, self.preflight, self.vnets = None, None, [], None, None
        self.account_view.refresh()
        self.subscription_fields.refresh()
        self.azure_view.refresh()
        self.free_space_view.refresh()
        self.export_view.refresh()
        ui.notify("Signed out – the designer kept no tokens.")

    async def run_preflight(self) -> None:
        if not self.arm:
            return
        self.preflight_running = True
        self.azure_view.refresh()
        try:
            self.preflight = await run.io_bound(azure.run_preflight, self.cfg, self.arm)
        except Exception as e:  # noqa: BLE001
            ui.notify(f"Pre-flight failed: {e}", type="negative")
        self.preflight_running = False
        self.preflight_stale = False
        eah = next((c for c in self.preflight or [] if c.id == "EAH"), None)
        if eah and "NotRegistered" in eah.detail and not self.cfg.nva_encryption_at_host:
            self.eah_switch.disable()
            # props, not ui.tooltip(): the button that started this was inside a refreshed view
            self.eah_switch.props('title="EncryptionAtHost is not registered on the subscriptions – see pre-flight."')
        self.azure_view.refresh()

    @ui.refreshable
    def azure_view(self) -> None:
        with ui.row().classes("w-full items-center"):
            ui.label("Pre-flight checks").classes("lz-section").style("margin:0")
            ui.space()
            if self.arm:
                ui.button("Import from Azure", icon="cloud_download", on_click=self.open_import) \
                    .props("flat dense no-caps")
                ui.button("Run checks", icon="play_arrow", on_click=self.run_preflight) \
                    .props("flat dense no-caps").set_enabled(not self.preflight_running)
        if not self.arm:
            ui.label("Sign in to check this design against your tenant: existing VNet overlap, Network Watchers, "
                     "EncryptionAtHost, VM size/zone availability, vCPU quota and your deploy permissions – or to "
                     "import a landing zone that is already deployed.") \
                .classes("lz-hint")
            ui.button("Sign in to Azure", icon="login", on_click=self.open_sign_in).props("outline no-caps dense")
            return
        if self.preflight_running:
            with ui.row().classes("items-center"):
                ui.spinner(size="sm")
                ui.label("Checking your tenant…").classes("text-sm")
            return
        if self.preflight is None:
            ui.label("Signed in. Run the checks once the subscriptions are selected.").classes("lz-hint")
            return
        sm = azure.summary(self.preflight)
        with ui.row().classes("items-center gap-2"):
            for st, color in ((azure.FAIL, "negative"), (azure.WARN, "warning"), (azure.PASS, "positive")):
                if sm[st]:
                    ui.badge(f"{sm[st]} {st}", color=color)
            if self.preflight_stale:
                ui.label("design changed – re-run").classes("lz-hint")
        order = {azure.FAIL: 0, azure.WARN: 1, azure.INFO: 2, azure.PASS: 3}
        icons = {azure.FAIL: ("cancel", "negative"), azure.WARN: ("error_outline", "warning"),
                 azure.INFO: ("info", "grey"), azure.PASS: ("check_circle", "positive")}
        with ui.column().classes("w-full gap-1").style("max-height: 260px; overflow:auto"):
            for chk in sorted(self.preflight, key=lambda c: order[c.status]):
                icon, color = icons[chk.status]
                with ui.row().classes("w-full no-wrap items-start gap-2 cursor-pointer") \
                        .on("click", lambda s_=chk.section: self.tabs.set_value(s_)):
                    ui.icon(icon, color=color, size="18px")
                    with ui.column().classes("gap-0"):
                        ui.label(chk.title).classes("text-sm font-medium")
                        ui.label(chk.detail).classes("lz-hint")

    # ------------------------------------------------------------------ cost
    @ui.refreshable
    def cost_view(self) -> None:
        est = pricing.estimate(self.cfg, self.price_book)
        sym = {"USD": "$", "EUR": "€", "GBP": "£"}.get(est.currency, est.currency + " ")
        with ui.row().classes("w-full items-center"):
            ui.label("Estimated monthly cost").classes("lz-section").style("margin:0")
            ui.space()
            ui.select(["EUR", "USD", "GBP"], value=self.price_book.currency,
                      on_change=lambda e: self.refresh_prices(e.value)).props("dense borderless").classes("w-20")
            ui.button(icon="sync", on_click=lambda: self.refresh_prices(self.price_book.currency)) \
                .props("flat dense round").tooltip("Refresh live prices from the Azure Retail Prices API")
        with ui.row().classes("items-baseline gap-2"):
            ui.label(f"≈ {sym}{est.total:,.0f}").classes("text-2xl font-semibold")
            ui.label(f"/ month · {sym}{est.fixed:,.0f} fixed + {sym}{est.total - est.fixed:,.0f} usage-based").classes("lz-hint")
        cats = est.by_category()
        top = max(cats.values()) if cats else 1
        for cat, amount in cats.items():
            with ui.row().classes("w-full no-wrap items-center gap-2"):
                ui.label(cat).classes("text-xs").style("width: 90px")
                ui.linear_progress(amount / top, show_value=False, size="8px").classes("grow")
                ui.label(f"{sym}{amount:,.0f}").classes("text-xs text-right").style("width: 70px")
        with ui.expansion("Line items & assumptions").classes("w-full").props("dense"):
            for line in est.lines:
                with ui.row().classes("w-full no-wrap"):
                    ui.label(line.item + (" *" if line.usage_based else "")).classes("text-xs grow")
                    ui.label(line.qty).classes("text-xs text-grey-7").style("width: 120px")
                    ui.label(f"{sym}{line.monthly:,.2f}").classes("text-xs text-right").style("width: 80px")
            ui.label("* usage-based, from default assumptions (2 GB/day platform logs, 1 GB/day tier-0 logs, "
                     "1 GB/day flow logs, 100 GB/month NAT egress, 60 GB backup per DC).").classes("lz-hint")
            for note in est.notes:
                ui.label(note).classes("lz-hint")

    async def refresh_prices(self, currency: str) -> None:
        ui.notify("Fetching live prices…")
        try:
            self.price_book = await run.io_bound(pricing.refresh_live_prices, self.cfg, currency)
            ui.notify(f"Live {currency} prices loaded", type="positive")
        except Exception as e:  # noqa: BLE001 – offline or blocked: keep the baseline
            self.price_book = pricing.PriceBook()
            ui.notify(f"Couldn't reach prices.azure.com ({e.__class__.__name__}) – showing the bundled EUR baseline.",
                      type="warning")
        self.cost_view.refresh()

    # ------------------------------------------------------------------ live views
    @ui.refreshable
    def diagram_view(self) -> None:
        with ui.row().classes("w-full items-center q-px-sm"):
            ui.label("Live architecture").classes("lz-section").style("margin:0")
            ui.space()
            ui.button("Full size", icon="open_in_full", on_click=self.open_full_diagram).props("flat dense no-caps")
        with ui.element("div").classes("lz-diagram w-full"):
            ui.html(diagram.render_svg(self.cfg), sanitize=False)

    def open_full_diagram(self) -> None:
        with ui.dialog().props("maximized") as dlg, ui.card().classes("w-full"):
            with ui.row().classes("w-full items-center"):
                ui.label("Live architecture").classes("text-lg font-semibold")
                ui.space()
                ui.button("Download draw.io", icon="schema",
                          on_click=lambda: ui.download.content(diagram.render_drawio_svg(self.cfg), "architecture.drawio.svg")) \
                    .props("flat no-caps")
                ui.button(icon="close", on_click=dlg.close).props("flat round")
            with ui.element("div").classes("lz-diagram w-full").style("overflow:auto"):
                ui.html(diagram.render_svg(self.cfg), sanitize=False)
        dlg.open()

    @ui.refreshable
    def status_view(self) -> None:
        c = self.cfg
        issues = validate(c)
        results = compliance.evaluate(c)
        sc = compliance.scores(results, c.frameworks)
        fails = sum(r.status == compliance.FAIL for r in results)
        with ui.row().classes("w-full items-center gap-6"):
            for fw, s in sc.items():
                color = "positive" if s["fail"] == 0 else "negative"
                with ui.row().classes("items-center gap-2 no-wrap"):
                    ui.circular_progress(s["percent"], max=100, show_value=True, size="44px", color=color).props("thickness=0.18")
                    with ui.column().classes("gap-0"):
                        ui.label(fw).classes("font-semibold")
                        ui.label(f"{s['ok']}/{s['total']} met · {s['warn']} advisory").classes("lz-hint")
            ui.space()
            if not issues and not fails:
                ui.chip("Ready to export", icon="task_alt", color="positive").props("text-color=white")
            else:
                ui.chip(f"{len(issues)} input issue{'s' if len(issues) != 1 else ''} · {fails} required control{'s' if fails != 1 else ''}",
                        icon="report", color="negative").props("text-color=white")
        if issues or fails:
            with ui.expansion("What needs attention", icon="checklist").classes("w-full").props("dense"):
                for i in issues:
                    with ui.row().classes("items-center no-wrap gap-2 cursor-pointer") \
                            .on("click", lambda s=i.section: self.tabs.set_value(s)):
                        ui.icon("edit", color="negative", size="18px")
                        ui.label(f"{i.section}: {i.message}").classes("text-sm")
                for r in results:
                    if r.status == compliance.FAIL:  # required by at least one enabled framework
                        with ui.row().classes("items-center no-wrap gap-2"):
                            ui.icon("gavel", color="negative", size="18px")
                            ui.label(f"{r.control.id} {r.control.title} – {r.control.hint}").classes("text-sm")

    @ui.refreshable
    def compliance_view(self) -> None:
        c = self.cfg
        ui.label(compliance.DISCLAIMER).classes("lz-hint")
        self.section("Frameworks")
        for fw, desc in compliance.FRAMEWORK_INFO.items():
            sw = ui.switch(f"{fw} – {desc.split('–')[0].strip()}", value=fw in c.frameworks,
                           on_change=lambda e, f=fw: self.toggle_framework(f, e.value))
            if fw == "WAF":
                sw.disable()
        ui.label("Switching on NIS2 or DORA applies and locks the settings they require (marked 🔒 on each tab).") \
            .classes("lz-hint")
        self.section("Controls")
        results = compliance.evaluate(c)
        for pillar in ["Security", "Reliability", "Operational Excellence", "Cost Optimization", "Performance Efficiency"]:
            rows = [r for r in results if r.control.pillar == pillar]
            if not rows:
                continue
            with ui.expansion(f"{pillar} ({sum(r.status in ('pass', 'built-in') for r in rows)}/{len(rows)})",
                              value=any(r.status in ("fail", "warn") for r in rows)).classes("w-full").props("dense"):
                for r in rows:
                    icon, color = STATUS_ICON[r.status]
                    with ui.row().classes("w-full no-wrap items-start gap-2 q-py-xs"):
                        ui.icon(icon, color=color, size="20px")
                        with ui.column().classes("gap-0 grow"):
                            ui.label(f"{r.control.title}").classes("text-sm font-medium")
                            refs = " · ".join(f"{f} {r.control.refs[f]}" for f in r.frameworks)
                            extra = r.control.evidence if r.control.builtin else (r.control.hint if r.status != "pass" else "")
                            ui.label(f"{r.control.id} · {refs}{(' · ' + extra) if extra else ''}").classes("lz-hint")

    def toggle_framework(self, fw: str, on: bool) -> None:
        fws = set(self.cfg.frameworks)
        fws.add(fw) if on else fws.discard(fw)
        self.cfg.frameworks = [f for f in compliance.FRAMEWORK_INFO if f in fws]
        self.changed()
        self.resilience_cards.refresh()
        if on:
            ui.notify(f"{fw} baseline applied", type="positive")

    @ui.refreshable
    def export_view(self) -> None:
        c = self.cfg
        issues = validate(c)
        text = bicepparam.render(c)
        param_file = c.param_file
        if issues:
            ui.label(f"Fix {len(issues)} input issue(s) before writing {param_file} – see the panel on the right.") \
                .classes("text-negative text-sm")
        self.changes_view()
        with ui.row().classes("w-full no-wrap"):
            ui.input("GitHub environment (= parameter file name)").bind_value(c, "github_environment") \
                .on("blur", self.changed).props("outlined dense").classes("w-72")
        with ui.row().classes("gap-2"):
            ui.button(".bicepparam", icon="download",
                      on_click=lambda: ui.download.content(text, f"{c.github_environment or 'production'}.bicepparam")) \
                .props("outline no-caps")
            ui.button("Diagram (draw.io)", icon="schema",
                      on_click=lambda: ui.download.content(diagram.render_drawio_svg(c), "architecture.drawio.svg")) \
                .props("outline no-caps")
            ui.button("Compliance report", icon="description",
                      on_click=lambda: ui.download.content(compliance.report_markdown(c), "compliance-report.md")) \
                .props("outline no-caps")
            ui.button("Project file", icon="data_object",
                      on_click=lambda: ui.download.content(c.to_json(), "landingzone.json")).props("outline no-caps")

        self.section("Deploy by hand from a workstation")
        ui.label("Prepare the subscriptions (Key Vaults and generated passwords, Marketplace terms, Network Watcher, "
                 "active-standby VIP owner), preview, then deploy – signed in with az login:").classes("text-sm")
        ui.code(f'eval "$(scripts/pre-deploy.sh {param_file})"\n'
                f"az deployment sub what-if --location {c.location} \\\n"
                f"  --template-file main.bicep --parameters {param_file}\n"
                f"az deployment sub create --location {c.location} \\\n"
                f"  --template-file main.bicep --parameters {param_file}", language="bash").classes("w-full text-xs")

        self.section("Deployment pipeline")
        ui.label("What-if on pull requests with a read-only identity, deploy on main after an approval – passwordless "
                 "(OIDC) GitHub Actions. See .github/workflows/deploy.yml.").classes("lz-hint")
        ui.input("GitHub repository (OWNER/REPO)").bind_value(c, "github_repo") \
            .on("blur", self.export_view.refresh).props("outlined dense").classes("w-full")
        ui.label("1 · Run once (az login as an admin) to create the two pipeline identities:") \
            .classes("text-sm q-mt-sm")
        ui.code(c.bootstrap_command(), language="bash").classes("w-full text-xs")
        ui.label("2 · Set these repository variables, plus the AZURE_TENANT_ID, AZURE_PLAN_CLIENT_ID and "
                 "AZURE_APPLY_CLIENT_ID that bootstrap.sh prints:").classes("text-sm")
        ui.code("\n".join(f"{k}={v or '<unused>'}" for k, v in c.repository_variables().items()),
                language="bash").classes("w-full text-xs")
        ui.label(f"3 · Add required reviewers to the '{c.github_environment}' environment.  4 · Commit {param_file} "
                 "in a pull request: the what-if runs, and the deployment waits for approval after merge.") \
            .classes("text-sm")
        ui.label("Deployments are incremental: removing a spoke or identity region here doesn't delete it in Azure. "
                 "Delete it yourself (delete locks first).").classes("lz-hint")

        self.section(f"{param_file} preview")
        ui.code(text, language="bicep").classes("w-full text-xs")

    # ------------------------------------------------------------------ actions
    def after_load(self) -> None:
        """Rebuild the views built from values or object lists, which don't follow bindings."""
        for view in (self.identity_regions_view, self.resilience_cards, self.manual_addresses,
                     self.spokes_view, self.firewall_view, self.subscription_fields, self.dns_view):
            view.refresh()
        self.changed()

    def open_import(self) -> None:
        """Find landing zone deployments on a subscription and load one as the design."""
        state: dict = {"sub": self.cfg.subscription_id or None, "found": None}
        opts = {s["subscriptionId"]: f"{s['displayName']}  ·  {s['subscriptionId']}" for s in self.subscriptions
                if s.get("state") == "Enabled"}
        if state["sub"] not in opts:
            state["sub"] = None

        async def search():
            if not state["sub"]:
                return
            state["found"] = "loading"
            results.refresh()
            try:
                state["found"] = await run.io_bound(brownfield.find_deployments, self.arm, state["sub"])
            except Exception as e:  # noqa: BLE001 – show API problems to the user
                state["found"] = str(e)
            results.refresh()

        async def load(dep: brownfield.Deployment):
            cfg, notes = brownfield.config_from_parameters(dep.parameters, base=self.cfg)
            self.cfg.__dict__.update(cfg.__dict__)
            self.baseline = dep
            dlg.close()
            self.after_load()
            ui.notify(f"Imported {dep.name}: the Export tab shows what the next deployment would change.",
                      type="positive")
            if notes:
                with ui.dialog() as nd, ui.card().style("max-width: 640px"):
                    ui.label(f"Imported {dep.name}").classes("text-lg font-semibold")
                    for n in notes:
                        with ui.row().classes("no-wrap items-start gap-2"):
                            ui.icon("info", color="primary", size="18px")
                            ui.label(n).classes("text-sm")
                    ui.button("OK", on_click=nd.close).props("unelevated")
                nd.open()
            await self.load_vnets(refresh=True)

        @ui.refreshable
        def results():
            found = state["found"]
            if found is None:
                return
            if found == "loading":
                with ui.row().classes("items-center"):
                    ui.spinner(size="sm")
                    ui.label("Reading the deployment history…").classes("text-sm")
                return
            if isinstance(found, str):
                ui.label(f"Could not read deployments: {found}").classes("text-negative text-sm")
                return
            if not found:
                ui.label("No landing zone deployments on this subscription. Deploy main.bicep to it first, or "
                         "choose the connectivity subscription.").classes("lz-hint")
                return
            for i, dep in enumerate(found):
                with ui.row().classes("w-full no-wrap items-center gap-3"):
                    ui.icon("check_circle" if dep.state == "Succeeded" else "error_outline",
                            color="positive" if dep.state == "Succeeded" else "warning", size="20px")
                    with ui.column().classes("gap-0 grow"):
                        ui.label(f"{dep.name}{'  ·  latest' if i == 0 else ''}").classes("text-sm font-medium")
                        ui.label(f"{dep.timestamp[:16].replace('T', ' ')} UTC · {dep.state} · {dep.summary}") \
                            .classes("lz-hint")
                    ui.button("Load", on_click=lambda d=dep: load(d)).props("outline dense no-caps")

        with ui.dialog() as dlg, ui.card().style("min-width: 640px"):
            ui.label("Import a deployed landing zone").classes("text-lg font-semibold")
            ui.label("Azure keeps the parameters of every deployment of main.bicep. Pick the connectivity "
                     "subscription to rebuild the design from one, then compare your changes against it before "
                     "deploying. Read-only.").classes("lz-hint")
            with ui.row().classes("w-full no-wrap items-center"):
                ui.select(opts, label="Connectivity subscription", value=state["sub"], with_input=True,
                          on_change=lambda e: (state.update(sub=e.value), search())[1]) \
                    .props("outlined dense").classes("grow")
                ui.button(icon="refresh", on_click=search).props("flat dense")
            results()
            if self.baseline:
                ui.label(f"Comparing against {self.baseline.name} now.").classes("lz-hint")
            with ui.row():
                ui.button("Close", on_click=dlg.close).props("flat")
        dlg.open()
        if state["sub"]:
            ui.timer(0.1, search, once=True)

    def stop_comparing(self) -> None:
        self.baseline = None
        self.export_view.refresh()

    def changes_view(self) -> None:
        """Export tab: what deploying the design would change against the imported deployment."""
        dep = self.baseline
        if not dep:
            if self.arm:
                ui.label("Import the deployed landing zone (Import from Azure, right) to see what this design "
                         "would change before you deploy it.").classes("lz-hint")
            return
        changes = brownfield.compare(dep.parameters, self.cfg)
        with ui.card().props("flat bordered").classes("w-full q-pa-sm"):
            with ui.row().classes("w-full items-center no-wrap"):
                ui.label("Changes against Azure").classes("lz-section").style("margin:0")
                ui.space()
                ui.button(icon="close", on_click=self.stop_comparing).props("flat dense round size=sm") \
                    .props('title="Stop comparing"')
            ui.label(f"Compared with {dep.name} ({dep.timestamp[:10]}) on {dep.subscription_id}.").classes("lz-hint")
            high = sum(c.risk == brownfield.HIGH for c in changes)
            if not changes:
                with ui.row().classes("items-center gap-2"):
                    ui.icon("check_circle", color="positive", size="18px")
                    ui.label("No changes: deploying this design keeps the landing zone as it is.").classes("text-sm")
            else:
                with ui.row().classes("items-center gap-2"):
                    for risk, color, word in ((brownfield.HIGH, "negative", "need care"),
                                              (brownfield.WARN, "warning", "to check"),
                                              (brownfield.INFO, "grey", "in place")):
                        n = sum(c.risk == risk for c in changes)
                        if n:
                            ui.badge(f"{n} {word}", color=color)
                if high:
                    ui.label("Changes marked red are rejected by Azure or replace running resources. Plan them, "
                             "or undo them here.").classes("text-negative text-xs")
                with ui.column().classes("w-full gap-1").style("max-height: 320px; overflow:auto"):
                    for ch in changes:
                        icon, color = RISK_ICON[ch.risk]
                        with ui.row().classes("w-full no-wrap items-start gap-2"):
                            ui.icon(icon, color=color, size="18px")
                            with ui.column().classes("gap-0"):
                                ui.label(f"{ch.area} · {ch.what}: {brownfield.format_value(ch.deployed)} → "
                                         f"{brownfield.format_value(ch.designed)}").classes("text-sm font-medium")
                                if ch.note:
                                    ui.label(ch.note).classes("lz-hint")
            self.inventory_view()

    def inventory_view(self) -> None:
        with ui.row().classes("w-full items-center q-mt-sm"):
            ui.label("Networks in Azure").classes("text-sm font-semibold")
            ui.space()
            if self.arm:
                ui.button("Refresh", icon="refresh", on_click=lambda: self.load_vnets(refresh=True)) \
                    .props("flat dense no-caps").set_enabled(not self.vnets_loading)
        if self.vnets_loading:
            with ui.row().classes("items-center"):
                ui.spinner(size="sm")
                ui.label("Reading VNets (Azure Resource Graph)…").classes("text-sm")
            return
        if self.vnets is None:
            ui.label("Sign in to compare the design's VNets with Azure." if not self.arm else
                     "Press Refresh to compare the design's VNets with Azure.").classes("lz-hint")
            return
        findings = brownfield.inventory(self.cfg, self.vnets)
        with ui.column().classes("w-full gap-1").style("max-height: 260px; overflow:auto"):
            for f in findings:
                icon, color = FINDING_ICON[f.status]
                with ui.row().classes("w-full no-wrap items-start gap-2"):
                    ui.icon(icon, color=color, size="18px")
                    with ui.column().classes("gap-0"):
                        ui.label(f.name).classes("text-sm font-medium")
                        ui.label(f.detail).classes("lz-hint")

    # ------------------------------------------------------------------ HLD import
    def open_hld(self) -> None:
        """Read a high-level design document, review what it says, and apply it as the design."""
        # Template reader always; each AI provider (Claude, GitHub Copilot) when it's installed and signed in.
        ready = {}
        not_ready = []
        for prov in hld_ai.providers():
            ok, why = prov.available()
            if ok:
                ready[prov.key] = prov
            else:
                not_ready.append((prov, why))
        ai_ok = bool(ready)
        st: dict = {"name": "", "data": b"", "method": "template", "ext": None, "skip": set(), "busy": False,
                    "error": ""}

        async def upload(e: events.UploadEventArguments):
            st.update(name=e.file.name, data=await e.file.read(), ext=None, error="", skip=set())
            body.refresh()
            await read()

        async def read():
            if not st["data"]:
                return
            st.update(busy=True, error="", ext=None)
            body.refresh()
            footer.refresh()
            try:
                if st["method"] in ready:
                    st["ext"] = await run.io_bound(ready[st["method"]].extract, st["name"], st["data"])
                else:
                    st["ext"] = await run.io_bound(hld.import_document, st["name"], st["data"])
            except Exception as ex:  # noqa: BLE001 – unreadable files, API errors: show them
                st["error"] = str(ex)
            st["busy"] = False
            # Low-confidence readings start unticked: the reviewer opts in.
            if st["ext"]:
                st["skip"] = {d.param for d in st["ext"].decisions if d.confidence == "low"}
            body.refresh()
            footer.refresh()

        def apply():
            ext: hld.HldExtraction = st["ext"]
            cfg, notes = hld.apply(ext, base=self.cfg, skip=st["skip"])
            self.cfg.__dict__.update(cfg.__dict__)
            self.new_run()
            doc = ext.document
            self.deployer.journal.record(
                "hld", f"Imported {doc.get('title') or doc.get('name')} "
                       f"({hld_ai.provider_label(doc.get('provider')) if doc.get('method') == 'ai' else 'template'})",
                "success",
                document=doc, decisions=len(ext.decisions) - len(st["skip"]), rejected=sorted(st["skip"]),
                gaps=[g.requirement for g in ext.gaps], notes=notes)
            dlg.close()
            self.after_load()
            self.tabs.set_value("Export")
            ui.notify(f"Applied {len(ext.decisions) - len(st['skip'])} HLD decisions – see traceability on the "
                      "Export tab.", type="positive")
            if notes:
                with ui.dialog() as nd, ui.card().style("max-width: 680px"):
                    ui.label("What the designer adjusted").classes("text-lg font-semibold")
                    for n in notes:
                        with ui.row().classes("no-wrap items-start gap-2"):
                            ui.icon("info", color="primary", size="18px")
                            ui.label(n).classes("text-sm")
                    ui.button("OK", on_click=nd.close).props("unelevated")
                nd.open()

        def toggle(param: str, on: bool):
            (st["skip"].discard if on else st["skip"].add)(param)
            footer.refresh()

        @ui.refreshable
        def body():
            if st["busy"]:
                with ui.row().classes("items-center"):
                    ui.spinner(size="sm")
                    ui.label(f"Asking {ready[st['method']].label} to read the document… (this can take a minute)"
                             if st["method"] in ready
                             else "Reading the document…").classes("text-sm")
                return
            if st["error"]:
                ui.label(f"Could not read {st['name']}: {st['error']}").classes("text-negative text-sm")
                return
            ext: hld.HldExtraction | None = st["ext"]
            if not ext:
                return
            doc = ext.document
            ui.label(f"{doc.get('title') or doc.get('name')}" + (f" · version {doc['version']}" if doc.get("version")
                                                                   else "")).classes("text-base font-semibold")
            with ui.row().classes("gap-2 items-center"):
                ui.badge(f"{len(ext.decisions)} decisions", color="primary")
                if ext.gaps:
                    ui.badge(f"{len(ext.gaps)} not built by the templates", color="warning")
                if ext.conflicts:
                    ui.badge(f"{len(ext.conflicts)} conflicts", color="negative")
                ui.label(f"read by {hld_ai.provider_label(doc.get('provider')) if doc.get('method') == 'ai' else 'the template reader'}") \
                    .classes("lz-hint")
            if not ext.decisions:
                ui.label("Nothing recognisable. Lay the document out as the HLD template (docs/hld-template.md)"
                         + (", or read it as free-form." if ai_ok else ".")).classes("text-sm")
            with ui.column().classes("w-full gap-0").style("max-height: 46vh; overflow:auto"):
                section = None
                for d in ext.decisions:
                    if d.section != section:
                        section = d.section
                        ui.label(section or "—").classes("lz-section")
                    with ui.row().classes("w-full no-wrap items-start gap-2 q-py-xs") \
                            .style("border-bottom: 1px solid #EDEBE9"):
                        ui.checkbox(value=d.param not in st["skip"],
                                    on_change=lambda e, p=d.param: toggle(p, e.value)).props("dense")
                        with ui.column().classes("gap-0 grow").style("min-width:0"):
                            with ui.row().classes("no-wrap items-center gap-2"):
                                ui.label(d.label).classes("text-sm font-medium")
                                if d.confidence != "high":
                                    ui.badge(d.confidence, color=CONFIDENCE_COLOR.get(d.confidence, "grey")) \
                                        .props("outline")
                            ui.label(d.display).classes("text-sm text-primary").style("word-break: break-word")
                            ui.label(f"“{d.source}”").classes("lz-hint").style("word-break: break-word")
            if ext.conflicts:
                self.section("Conflicts – the first value is used; untick it or fix the HLD")
                for c in ext.conflicts:
                    vals = "; ".join(f"{hld.display_value(v['value'])} ({v.get('section') or '—'})" for v in c.values)
                    with ui.row().classes("no-wrap items-start gap-2"):
                        ui.icon("cancel", color="negative", size="18px")
                        ui.label(f"{c.label}: {vals}").classes("text-sm")
            if ext.gaps:
                self.section("Requirements the templates don't build (reported in the as-built, not generated)")
                for g in ext.gaps:
                    with ui.row().classes("no-wrap items-start gap-2"):
                        ui.icon("warning", color="warning", size="18px")
                        ui.label(g.requirement).classes("text-sm")
            if ext.notes:
                self.section("Notes")
                for n in ext.notes:
                    ui.label(n).classes("lz-hint")

        @ui.refreshable
        def footer():
            ext = st["ext"]
            with ui.row().classes("w-full items-center"):
                ui.button("Close", on_click=dlg.close).props("flat")
                ui.space()
                if ext and ext.decisions:
                    n = len(ext.decisions) - len(st["skip"])
                    ui.label("Replaces the current design (GitHub repository and environment are kept).") \
                        .classes("lz-hint")
                    ui.button(f"Apply {n} decisions", icon="done_all", on_click=apply) \
                        .props("unelevated no-caps").set_enabled(n > 0)

        def set_method(value: str):
            st["method"] = value
            privacy.set_text(ready[value].privacy if value in ready else "")
            privacy.set_visibility(value in ready)
            if st["data"]:
                asyncio.ensure_future(read())

        with ui.dialog().props("maximized=false") as dlg, ui.card().style("width: 860px; max-width: 95vw"):
            ui.label("Import a high-level design").classes("text-lg font-semibold")
            ui.label("The designer reads the HLD into landing-zone settings, shows each one with the sentence it "
                     "came from, and applies only what you accept. Requirements the templates don't build are "
                     "reported, never generated as code. Nothing is deployed.").classes("lz-hint")
            with ui.row().classes("w-full items-center no-wrap gap-4"):
                ui.upload(on_upload=upload, auto_upload=True, max_file_size=hld_ai.MAX_DOCUMENT_BYTES) \
                    .props('accept=".md,.markdown,.txt,.docx,.pdf" flat bordered label="HLD (.docx, .pdf, .md, .txt)"') \
                    .classes("w-72")
                with ui.column().classes("gap-0"):
                    methods = {"template": "Template layout (offline)", **{k: p_.option for k, p_ in ready.items()}}
                    ui.radio(methods, value="template", on_change=lambda e: set_method(e.value)).props("dense")
                    privacy = ui.label("").classes("lz-hint text-warning")
                    privacy.set_visibility(False)
                    for prov, why in not_ready:
                        ui.label(f"{prov.label}: {why}").classes("lz-hint")
                    with ui.row().classes("gap-2"):
                        ui.link("Template (Markdown)", "/docs/hld-template.md", new_tab=True).classes("text-xs")
                        ui.link("Template (Word)", "/docs/hld-template.docx").classes("text-xs")
                        ui.link("Example HLD", "/docs/examples/hld-fabrikam.docx").classes("text-xs")
            body()
            footer()
        dlg.open()

    @ui.refreshable
    def hld_view(self) -> None:
        """Export tab: where the design came from and whether it still follows the HLD."""
        if not self.cfg.hld:
            return
        ext = hld.HldExtraction.from_dict(self.cfg.hld)
        doc = ext.document
        with ui.card().props("flat bordered").classes("w-full q-pa-sm q-mb-sm"):
            with ui.row().classes("w-full items-center no-wrap"):
                ui.icon("article", color="primary")
                with ui.column().classes("gap-0 grow"):
                    ui.label(f"Designed from {doc.get('title') or doc.get('name')}").classes("text-sm font-semibold")
                    ui.label(" · ".join(x for x in (f"version {doc['version']}" if doc.get("version") else "",
                                                     doc.get("author", ""), doc.get("name", "")) if x)) \
                        .classes("lz-hint")
                ui.button("Traceability", icon="fact_check", on_click=self.open_trace).props("flat dense no-caps")
            rows = hld.trace(self.cfg)
            with ui.row().classes("gap-2 items-center"):
                for status in (hld.AS_DESIGNED, hld.CHANGED, hld.NOT_APPLIED):
                    n = sum(r.status == status for r in rows)
                    if n:
                        ui.badge(f"{n} {status}", color=TRACE_ICON[status][1])
                if ext.gaps:
                    ui.badge(f"{len(ext.gaps)} open requirements", color="warning").props("outline")

    def open_trace(self) -> None:
        rows = hld.trace(self.cfg)
        ext = hld.HldExtraction.from_dict(self.cfg.hld)
        with ui.dialog() as dlg, ui.card().style("width: 900px; max-width: 95vw"):
            ui.label("HLD traceability").classes("text-lg font-semibold")
            ui.label("Each decision in the HLD against what the design will deploy. The as-built document records "
                     "the same, with the reason for every deviation.").classes("lz-hint")
            with ui.column().classes("w-full gap-0").style("max-height: 60vh; overflow:auto"):
                for r in rows:
                    icon, color = TRACE_ICON[r.status]
                    with ui.row().classes("w-full no-wrap items-start gap-2 q-py-xs") \
                            .style("border-bottom: 1px solid #EDEBE9"):
                        ui.icon(icon, color=color, size="18px")
                        with ui.column().classes("gap-0 grow").style("min-width:0"):
                            ui.label(r.decision.label).classes("text-sm font-medium")
                            line = f"HLD: {r.decision.display}"
                            if r.status != hld.AS_DESIGNED:
                                line += f"  →  design: {hld.display_value(r.current)}"
                            ui.label(line).classes("text-sm").style("word-break: break-word")
                        ui.label(r.status).classes("lz-hint")
                for g in ext.gaps:
                    with ui.row().classes("w-full no-wrap items-start gap-2 q-py-xs"):
                        ui.icon("warning", color="warning", size="18px")
                        ui.label(f"Open: {g.requirement}").classes("text-sm")
            ui.button("Close", on_click=dlg.close).props("flat")
        dlg.open()

    # ------------------------------------------------------------------ plan, deploy, document
    @property
    def run_environment(self) -> str:
        return self.cfg.github_environment or self.cfg.environment or "production"

    def new_run(self, carry: list | None = None) -> None:
        """Start a run: a fresh journal folder for this environment and a deployer over it."""
        runner = demo.DemoRunner() if DEMO else Runner()
        journal = Journal.for_environment(REPO_ROOT, self.run_environment)
        for ev in carry or []:                     # e.g. the HLD import, when the environment was renamed after it
            journal.record(ev.stage, ev.message, ev.kind, **ev.data)
        self.deployer = Deployer(REPO_ROOT, self.cfg, journal, runner, poll_seconds=1.0 if DEMO else 15.0)

    def deployer_for_now(self) -> Deployer:
        d = self.deployer
        if d is None or d.deployment.get("state") in {"Succeeded", "Failed", "Canceled"}:
            self.new_run()
        elif d.journal.directory and d.journal.directory.parent.name != self.run_environment:
            old = d.journal.directory
            self.new_run(carry=[e for e in d.journal.events if e.stage in ("hld", "design")])
            if not any(e.stage in ("plan", "deploy", "pipeline") for e in d.journal.events):
                (old / "journal.jsonl").unlink(missing_ok=True)
                for folder in (old, old.parent):
                    if folder.is_dir() and not any(folder.iterdir()):
                        folder.rmdir()
        return self.deployer

    def log(self, line: str) -> None:
        if self.deploy_log is not None:
            self.deploy_log.push(line)

    def deploy_panel(self) -> None:
        with ui.card().props("flat bordered").classes("w-full q-pa-sm q-mb-sm lz-deploy"):
            with ui.row().classes("w-full items-center no-wrap"):
                ui.label("Plan, deploy and document").classes("lz-section").style("margin:0")
                ui.space()
                ui.toggle({"local": "From here", "pipeline": "Through the pipeline"}, value=self.deploy_route,
                          on_change=lambda e: (setattr(self, "deploy_route", e.value), self.deploy_view.refresh())) \
                    .props("dense no-caps unelevated toggle-color=primary")
            self.deploy_view()
            self.deploy_log = ui.log(max_lines=400).classes("w-full text-xs").style("height: 170px")
            self.deploy_log.set_visibility(False)

    @ui.refreshable
    def deploy_view(self) -> None:
        c = self.cfg
        d = self.deployer if self.deployer and self.deployer.cfg is c else None
        issues = validate(c)
        busy = bool(self.deploy_busy)
        local = self.deploy_route == "local"
        if local:
            ui.label("For dev and test: runs pre-deploy.sh and az with your az login. Every step is journalled in "
                     "docs/deployments/<env>/<run>/. Production should go through the pipeline.").classes("lz-hint")
        else:
            ui.label("For production: opens a pull request with the parameter file (the what-if runs on it), then "
                     "runs deploy.yml on main, which waits for the environment's approval and publishes the "
                     "as-built document as an artifact.").classes("lz-hint")
        current = d.parameters_current() if d else (REPO_ROOT / c.param_file).exists() and \
            (REPO_ROOT / c.param_file).read_text() == bicepparam.render(c)
        steps = []
        steps.append(("1", f"{c.param_file} {'is up to date' if current else 'needs writing'}", current))
        if local:
            planned = bool(d and d.what_if and not d.what_if.error)
            ok, why = d.can_deploy() if d else (False, "Run the plan first.")
            steps.append(("2", d.what_if.summary() if d and d.what_if else "Plan (what-if) not run", planned and ok))
            dep = d.deployment if d else {}
            steps.append(("3", f"Deployment {dep.get('name', '')} {dep.get('state', '').lower()}".strip()
                          if dep else "Not deployed", dep.get("state") == "Succeeded"))
        for n, text, done in steps:
            with ui.row().classes("no-wrap items-center gap-2"):
                ui.icon("check_circle" if done else "radio_button_unchecked", color="positive" if done else "grey",
                        size="18px")
                ui.label(text).classes("text-sm")
        if busy:
            with ui.row().classes("items-center"):
                ui.spinner(size="sm")
                ui.label(self.deploy_busy).classes("text-sm")
        high = [x for x in (brownfield.compare(self.baseline.parameters, c) if self.baseline else [])
                if x.risk == brownfield.HIGH]
        with ui.row().classes("gap-2 q-mt-xs"):
            ui.button(f"Write {c.param_file}", icon="save", on_click=self.do_write) \
                .props("unelevated no-caps dense").set_enabled(not issues and not busy)
            if local:
                ui.button("Plan", icon="preview", on_click=self.do_plan) \
                    .props("outline no-caps dense").set_enabled(current and not busy and not issues)
                ok = bool(d) and d.can_deploy()[0] and not d.deployment
                b = ui.button("Deploy", icon="rocket_launch", on_click=self.confirm_deploy) \
                    .props("unelevated no-caps dense color=secondary")
                b.set_enabled(ok and not busy and not high)
                if high:
                    ui.label(f"{len(high)} change(s) against Azure need care: undo them or deploy through the "
                             "pipeline.").classes("text-negative text-xs self-center")
            else:
                ui.button("Propose pull request", icon="merge_type", on_click=self.do_propose) \
                    .props("outline no-caps dense").set_enabled(current and not busy and bool(c.github_repo))
                ui.button("Run pipeline", icon="play_circle", on_click=self.do_dispatch) \
                    .props("unelevated no-caps dense color=secondary") \
                    .set_enabled(current and not busy and bool(c.github_repo))
                if not c.github_repo:
                    ui.label("Set the GitHub repository below first.").classes("lz-hint self-center")
            ui.button("As-built document", icon="description", on_click=self.do_document) \
                .props("outline no-caps dense").set_enabled(not busy)
        if d and d.what_if and d.what_if.changes and local:
            with ui.expansion(f"Change plan · {d.what_if.summary()}", icon="list").classes("w-full text-sm"):
                for ch in d.what_if.changes[:200]:
                    if ch.change_type in ("NoChange", "Ignore"):
                        continue
                    color = {"Create": "positive", "Modify": "warning", "Delete": "negative"}.get(ch.change_type, "grey")
                    with ui.row().classes("no-wrap items-center gap-2"):
                        ui.badge(ch.change_type, color=color).props("outline")
                        ui.label(f"{ch.type_name} · {ch.name}").classes("text-xs")
        if d and d.journal.events:
            with ui.expansion(f"Journal · {len(d.journal.events)} entries"
                              + (f" · {d.journal.directory.relative_to(REPO_ROOT)}" if d.journal.directory else ""),
                              icon="history").classes("w-full text-sm"):
                for ev in d.journal.events[-60:]:
                    icon, color = EVENT_ICON.get(ev.kind, EVENT_ICON["info"])
                    with ui.row().classes("no-wrap items-start gap-2"):
                        ui.icon(icon, color=color, size="16px")
                        ui.label(f"{ev.ts[11:19]}  {ev.stage}").classes("lz-hint").style("min-width: 110px")
                        ui.label(ev.message).classes("text-xs").style("word-break: break-word")

    def notify(self, message: str, **kw) -> None:
        """A toast that survives the panel refreshing under the button that started the job."""
        with self.client.layout:
            ui.notify(message, **kw)

    def show_log(self) -> None:
        if self.deploy_log is not None:
            self.deploy_log.clear()
            self.deploy_log.set_visibility(True)

    async def busy(self, what: str, job) -> object:
        self.deploy_busy = what
        self.show_log()
        self.deploy_view.refresh()
        try:
            return await job
        except DeployError as err:
            self.log(f"✖ {err}")
            self.notify(str(err), type="negative", multi_line=True, timeout=10000)
        except FileNotFoundError as err:
            self.log(f"✖ {err}")
            self.notify(f"{err.filename or err} isn't installed on this machine.", type="negative")
        finally:
            self.deploy_busy = ""
            self.deploy_view.refresh()
        return None

    def do_write(self) -> None:
        target = REPO_ROOT / self.cfg.param_file
        if not target.exists() or target.read_text() == bicepparam.render(self.cfg):
            self.write_now()
            return
        with ui.dialog() as dlg, ui.card():
            ui.label(f"Overwrite {self.cfg.param_file}?").classes("font-semibold")
            ui.label("It holds a different design. Its history stays in git; the project file landingzone.json "
                     "is saved in the repo root so you can reopen this design.").classes("lz-hint")
            with ui.row():
                ui.button("Cancel", on_click=dlg.close).props("flat")
                ui.button("Overwrite", on_click=lambda: (dlg.close(), self.write_now())).props("unelevated")
        dlg.open()

    def write_now(self) -> None:
        d = self.deployer_for_now()
        path = d.write_parameters()
        (REPO_ROOT / "landingzone.json").write_text(self.cfg.to_json())
        self.notify(f"Wrote {path.relative_to(REPO_ROOT)} and its .design.json", type="positive")
        self.deploy_view.refresh()
        self.export_view.refresh()

    async def do_plan(self) -> None:
        d = self.deployer_for_now()
        wi = await self.busy("Planning (what-if)…", d.plan(self.log))
        if wi:
            self.log(f"✔ {wi.summary()}")
            self.notify(wi.summary(), type="warning" if wi.counts().get("Delete") else "positive")

    def confirm_deploy(self) -> None:
        c, d = self.cfg, self.deployer
        env = c.github_environment or c.environment
        typed = {"v": ""}
        with ui.dialog() as dlg, ui.card().style("max-width: 560px"):
            ui.label(f"Deploy {c.param_file}?").classes("text-lg font-semibold")
            ui.label(f"{d.what_if.summary()} Subscription {c.subscription_id or '(not set)'}, {c.location}.") \
                .classes("text-sm")
            if d.what_if.counts().get("Delete"):
                ui.label("The plan deletes resources.").classes("text-negative text-sm")
            ui.label("Deployments are incremental and can take an hour or more (firewalls, gateways). The journal "
                     "records every resource as it finishes.").classes("lz-hint")
            ui.input(f"Type {env} to confirm", on_change=lambda e: (typed.update(v=e.value), go.set_enabled(
                e.value == env))).props("outlined dense autofocus").classes("w-full")
            with ui.row():
                ui.button("Cancel", on_click=dlg.close).props("flat")
                go = ui.button("Deploy", icon="rocket_launch", on_click=lambda: (dlg.close(),
                                                                                 asyncio.ensure_future(self.do_deploy())))
                go.props("unelevated color=secondary no-caps").set_enabled(False)
        dlg.open()

    async def do_deploy(self) -> None:
        d = self.deployer
        dep = await self.busy("Deploying… (you can keep this page open; the deployment continues in Azure)",
                              d.deploy(self.log))
        if dep:
            took = sum(o.seconds for o in d.operations if o.depth == 0)
            self.log(f"✔ {dep['name']} succeeded")
            self.notify(f"Deployment {dep['name']} succeeded" + (f" ({pretty_seconds(took)} of resource time)" if took
                                                                 else "") + ".",
                      type="positive")
        if d.deployment:
            await self.do_document(quiet=True)

    async def do_propose(self) -> None:
        d = self.deployer_for_now()
        info = await self.busy("Opening a pull request…", d.propose(self.log))
        if info:
            self.log(f"✔ {info['url']}")
            self.notify(f"Pull request opened: {info['url']}", type="positive")

    async def do_dispatch(self) -> None:
        d = self.deployer_for_now()
        run_ = await self.busy("Running deploy.yml (approval on GitHub may be needed)…", d.dispatch(self.log))
        if run_:
            self.notify("deploy.yml succeeded: its as-built document is a run artifact.", type="positive")

    async def do_document(self, quiet: bool = False) -> None:
        # The run just finished is the one to document; start a run only for a design not yet written down.
        d = self.deployer or self.deployer_for_now()
        directory = d.journal.directory or (REPO_ROOT / "docs" / "deployments" / "design")
        kind = "as-built" if d.deployment.get("state") == "Succeeded" else "design"
        try:
            paths = await run.io_bound(asbuilt.write_bundle, directory, self.cfg, events=d.journal.events,
                                       what_if=d.what_if, operations=d.operations, outputs=d.outputs,
                                       deployment=d.deployment or None)
        except Exception as ex:  # noqa: BLE001 – e.g. python-docx missing
            self.notify(f"Could not write the document: {ex}", type="negative")
            return
        d.journal.record("document", f"Wrote the {kind} document", "success",
                         files=[str(p.relative_to(REPO_ROOT)) for p in paths])
        self.deploy_view.refresh()
        rel = directory.relative_to(REPO_ROOT)
        if quiet:
            self.notify(f"{kind.capitalize()} document written to {rel}", type="positive")
            return
        with self.client.layout, ui.dialog() as dlg, ui.card().style("max-width: 560px"):
            ui.label(f"{kind.capitalize()} document").classes("text-lg font-semibold")
            ui.label(f"Written to {rel}/ with the diagram, compliance report, parameter file and journal. Commit the "
                     "folder to keep the record with the code.").classes("lz-hint")
            with ui.row().classes("gap-2"):
                for p in paths:
                    if p.suffix in (".docx", ".md") and p.stem == "as-built":
                        ui.button(p.name, icon="download", on_click=lambda p_=p: ui.download.file(p_)) \
                            .props("outline no-caps")
            ui.button("Close", on_click=dlg.close).props("flat")
        dlg.open()

    # ------------------------------------------------------------------ start wizard and task steps
    def journey_state(self) -> journeys.State:
        c = self.cfg
        d = self.deployer if self.deployer and self.deployer.cfg is c else None
        param = REPO_ROOT / c.param_file
        results = compliance.evaluate(c)
        events_ = d.journal.events if d else []
        return journeys.State(
            issues=len(validate(c)),
            unmet=sum(r.status == compliance.FAIL for r in results),
            hld=bool(c.hld), signed_in=self.arm is not None, baseline=self.baseline is not None,
            red_changes=sum(x.risk == brownfield.HIGH for x in brownfield.compare(self.baseline.parameters, c))
            if self.baseline else 0,
            loaded=self.loaded,
            written=param.exists() and param.read_text() == bicepparam.render(c),
            planned=bool(d and d.what_if and not d.what_if.error and d.can_deploy()[0]),
            deployed=bool(d and d.deployment.get("state") == "Succeeded"),
            proposed=any(e.stage == "pipeline" and e.kind == "success" for e in events_),
            documented=any(e.stage == "document" for e in events_),
            visited=set(self.visited))

    def watch_journey(self) -> None:
        """Re-draw the step bar when progress changes (sign-in, imports, deploys finish in their own time)."""
        if not self.journey:
            return
        sig = tuple(self.journey.progress(self.journey_state()))
        if sig != self.journey_sig:
            self.journey_sig = sig
            self.journey_bar.refresh()

    def choose_journey(self, key: str | None) -> None:
        self.journey = journeys.BY_KEY.get(key) if key else None
        self.journey_sig = ()
        self.journey_bar.refresh()
        if self.journey:
            self.go_step(self.journey.current(self.journey_state()))

    def go_step(self, index: int) -> None:
        step = self.journey.steps[index]
        kind, _, name = step.target.partition(":")
        if kind == "tab":
            self.tabs.set_value(name)
        elif name == "hld":
            self.open_hld()
        elif name == "signin":
            self.open_sign_in()
        elif name == "import":
            self.open_import() if self.arm else self.open_sign_in()
        elif name == "open":
            self.open_saved()
        elif name == "attention":
            issues = validate(self.cfg)
            self.tabs.set_value(issues[0].section if issues else "Compliance")
        else:                                            # write / plan / deploy / document: the Export tab's panel
            self.tabs.set_value("Export")
            ui.run_javascript("setTimeout(() => document.querySelector('.lz-deploy')"
                              "?.scrollIntoView({behavior: 'smooth', block: 'start'}), 150)")
        self.journey_bar.refresh()

    @ui.refreshable
    def journey_bar(self) -> None:
        j = self.journey
        with ui.row().classes("w-full items-center no-wrap gap-3 q-px-lg q-py-sm bg-white") \
                .style("border-bottom:1px solid #E1DFDD"):
            if not j:
                ui.icon("explore", color="grey-7")
                ui.label("No task chosen: every tab and action is available.").classes("text-sm text-grey-8")
                ui.space()
                ui.button("Choose a task", icon="checklist", on_click=self.open_start).props("flat dense no-caps")
                return
            state = self.journey_state()
            done = j.progress(state)
            cur = j.current(state)
            self.journey_sig = tuple(done)
            ui.icon(j.icon, color="primary", size="22px")
            with ui.column().classes("gap-0").style("min-width: 190px"):
                ui.label(j.title).classes("text-sm font-semibold")
                ui.label("Done – every step complete" if j.complete(state)
                         else f"Step {cur + 1} of {len(j.steps)} · {j.steps[cur].hint}").classes("lz-hint") \
                    .style("max-width: 330px")
            with ui.row().classes("items-center no-wrap gap-1 grow").style("overflow-x:auto"):
                for i, (step, ok) in enumerate(zip(j.steps, done)):
                    if i:
                        ui.icon("chevron_right", color="grey-5", size="16px")
                    color = "positive" if ok else ("primary" if i == cur else "grey-7")
                    b = ui.button(step.label, icon="check_circle" if ok else ("radio_button_checked" if i == cur
                                                                                else "radio_button_unchecked"),
                                  on_click=lambda i_=i: self.go_step(i_)) \
                        .props(f"dense no-caps {'unelevated' if i == cur else 'flat'} color={color}"
                               + (" text-color=white" if i == cur else ""))
                    b.tooltip(step.hint + (" (optional)" if step.optional else ""))
            ui.button("Next", icon="arrow_forward", on_click=lambda: self.go_step(j.current(self.journey_state()))) \
                .props("dense no-caps unelevated").set_visibility(not j.complete(state))
            ui.button("Change task", icon="swap_horiz", on_click=self.open_start).props("flat dense no-caps")

    def open_start(self) -> None:
        with self.client.layout, ui.dialog().props("persistent") as dlg, \
                ui.card().style("width: 980px; max-width: 96vw"):
            ui.label("What are you working on?").classes("text-xl font-semibold")
            ui.label("Pick a task and the designer walks you through it, step by step. Every tab stays available, "
                     "and you can change task at any time.").classes("lz-hint")
            with ui.grid(columns=3).classes("w-full gap-3 q-mt-sm"):
                for j in journeys.JOURNEYS:
                    with ui.card().props("flat bordered").classes("cursor-pointer q-pa-md lz-task") \
                            .on("click", lambda k=j.key: (dlg.close(), self.choose_journey(k))):
                        with ui.row().classes("items-center no-wrap gap-2"):
                            ui.icon(j.icon, color="primary", size="28px")
                            ui.label(j.title).classes("text-base font-semibold")
                        ui.label(j.summary).classes("text-sm text-grey-8")
                        ui.label(" → ".join(s.label for s in j.steps)).classes("lz-hint")
            with ui.row().classes("w-full items-center"):
                ui.button("Skip – show me everything", on_click=lambda: (dlg.close(), self.choose_journey(None))) \
                    .props("flat no-caps")
                ui.space()
                if self.journey:
                    ui.button(f"Keep: {self.journey.title}", on_click=dlg.close).props("flat no-caps")
        dlg.open()

    def open_saved(self) -> None:
        """Open a parameter file from environments/ (rebuilt with the Bicep CLI) or upload a project file."""
        files = sorted(p for p in (REPO_ROOT / "environments").glob("*.bicepparam"))

        async def load(path: Path):
            status.set_text(f"Reading {path.name}…")
            side = path.with_suffix("").with_suffix(".design.json")
            try:
                cfg, notes = await run.io_bound(asbuilt.config_from_files, path, side if side.exists() else None)
            except FileNotFoundError:
                status.set_text("Reading a parameter file needs the Bicep CLI (az bicep install, or the standalone "
                                "binary on PATH). Or upload a landingzone.json project file.")
                return
            except Exception as ex:  # noqa: BLE001 – show build errors to the user
                status.set_text(f"Could not read {path.name}: {ex}")
                return
            cfg.nva_admin_ssh_public_key = cfg.nva_admin_ssh_public_key or self.cfg.nva_admin_ssh_public_key
            self.cfg.__dict__.update(cfg.__dict__)
            self.loaded = True
            dlg.close()
            self.after_load()
            self.notify(f"Opened {path.relative_to(REPO_ROOT)}" + (" and its .design.json" if side.exists() else ""),
                        type="positive")
            if notes:
                with self.client.layout, ui.dialog() as nd, ui.card().style("max-width: 640px"):
                    ui.label(f"Opened {path.name}").classes("text-lg font-semibold")
                    for n in notes:
                        ui.label(n).classes("text-sm")
                    ui.button("OK", on_click=nd.close).props("unelevated")
                nd.open()

        with self.client.layout, ui.dialog() as dlg, ui.card().style("min-width: 600px"):
            ui.label("Open a saved design").classes("text-lg font-semibold")
            self.section("Parameter files in this repository")
            if not files:
                ui.label("None in environments/ yet.").classes("lz-hint")
            for f in files:
                side = f.with_suffix("").with_suffix(".design.json")
                with ui.row().classes("w-full no-wrap items-center gap-3"):
                    ui.icon("description", color="primary")
                    with ui.column().classes("gap-0 grow"):
                        ui.label(str(f.relative_to(REPO_ROOT))).classes("text-sm font-medium")
                        ui.label("with its design record (.design.json)" if side.exists()
                                 else "parameter file only: frameworks and spoke labels use defaults") \
                            .classes("lz-hint")
                    ui.button("Open", on_click=lambda f_=f: load(f_)).props("outline dense no-caps")
            status = ui.label("").classes("text-sm")
            self.section("Or a project file")
            ui.button("Upload landingzone.json", icon="upload_file",
                      on_click=lambda: (dlg.close(), self.open_upload())).props("flat no-caps")
            ui.button("Close", on_click=dlg.close).props("flat")
        dlg.open()

    def open_upload(self) -> None:
        async def handle(e: events.UploadEventArguments):
            try:
                self.cfg.__dict__.update(LandingZoneConfig.from_json(await e.file.text()).__dict__)
            except Exception as ex:  # noqa: BLE001 – show any parse error to the user
                ui.notify(f"Could not load project: {ex}", type="negative")
                return
            dialog.close()
            self.loaded = True
            self.after_load()
            ui.notify("Project loaded", type="positive")

        with ui.dialog() as dialog, ui.card():
            ui.label("Load a landingzone.json project file").classes("font-semibold")
            ui.upload(on_upload=handle, auto_upload=True).props("accept=.json flat bordered")
        dialog.open()


for _doc in ("hld-template.md", "hld-template.docx", "examples/hld-fabrikam.docx", "examples/hld-fabrikam.md"):
    app.add_static_file(local_file=REPO_ROOT / "docs" / _doc, url_path=f"/docs/{_doc}")


@ui.page("/")
def index(task: str | None = None) -> None:
    Designer(task).build()


def main() -> None:
    parser = argparse.ArgumentParser(description="Landing Zone Designer")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--native", action="store_true", help="open in a desktop window (requires pywebview)")
    args = parser.parse_args()
    ui.run(title="Landing Zone Designer", host=args.host, port=args.port, native=args.native,
           reload=False, show=not args.native, favicon="🛡️", window_size=(1600, 1000) if args.native else None)


if __name__ in {"__main__", "__mp_main__"}:
    main()
