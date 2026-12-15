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
import sys
from pathlib import Path

from nicegui import app, ui

sys.path.insert(0, str(Path(__file__).parent))

from lzdesigner import azure, brownfield, compliance, journeys, pricing  # noqa: E402
from lzdesigner.deploy import Deployer  # noqa: E402
from lzdesigner.model import LandingZoneConfig  # noqa: E402

from views.common import CSS, REPO_ROOT  # noqa: E402
from views.tabs import TabsMixin  # noqa: E402
from views.azure_panel import AzureMixin  # noqa: E402
from views.overview import OverviewMixin  # noqa: E402
from views.brownfield_panel import BrownfieldMixin  # noqa: E402
from views.hld_panel import HldMixin  # noqa: E402
from views.deploy_panel import DeployMixin  # noqa: E402
from views.wizard import WizardMixin  # noqa: E402


class Designer(TabsMixin, AzureMixin, OverviewMixin, BrownfieldMixin, HldMixin, DeployMixin, WizardMixin):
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

    # ------------------------------------------------------------------ actions
    def after_load(self) -> None:
        """Rebuild the views built from values or object lists, which don't follow bindings."""
        for view in (self.identity_regions_view, self.resilience_cards, self.manual_addresses,
                     self.spokes_view, self.firewall_view, self.subscription_fields, self.dns_view):
            view.refresh()
        self.changed()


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
