"""Brownfield: import a deployed landing zone, changes against Azure, VNet inventory."""

from __future__ import annotations

from nicegui import run, ui

from lzdesigner import brownfield

from .common import FINDING_ICON, RISK_ICON


class BrownfieldMixin:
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
