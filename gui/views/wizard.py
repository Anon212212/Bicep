"""The start wizard: choose a task, the step bar, and opening a saved design."""

from __future__ import annotations

from pathlib import Path

from nicegui import events, run, ui

from lzdesigner import asbuilt, bicepparam, brownfield, compliance, journeys
from lzdesigner.model import LandingZoneConfig
from lzdesigner.validation import validate

from .common import REPO_ROOT


class WizardMixin:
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
            written=param.exists() and bicepparam.matches(param.read_text(), c),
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
        # The bar is refreshed below, which deletes whatever was created inside it: open dialogs on the page.
        with self.client.layout:
            self._go_step(index)
        self.journey_bar.refresh()

    def _go_step(self, index: int) -> None:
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
