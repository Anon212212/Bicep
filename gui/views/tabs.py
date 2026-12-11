"""The option tabs: basics, network (DNS, spokes, addresses), firewall, resilience, identity, security, operations."""

from __future__ import annotations

from nicegui import run, ui

from lzdesigner import brownfield
from lzdesigner.catalog import (BACKUP_MODES, BASTION_SKUS, DC_IMAGES, ENVIRONMENTS, NVA_HA_MODES, NVA_VENDOR_SIZES,
                                NVA_VENDORS, RESILIENCE_PRESETS, VM_SIZES)
from lzdesigner.model import DEFAULT_PRIVATE_DNS_ZONES, SPOKE_SUBSCRIPTIONS, DnsRule

from .common import ALL_NVA_SIZES, REGION_OPTIONS, SUBSCRIPTION_FIELDS, ZONES, join_list, parse_list


class TabsMixin:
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
