"""Optional Azure sign-in, the account chip and the pre-flight checks."""

from __future__ import annotations

import os

from nicegui import run, ui

from lzdesigner import azure


class AzureMixin:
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
