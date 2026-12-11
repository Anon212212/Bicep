"""Write, plan, deploy, propose a pull request and document a run."""

from __future__ import annotations

import asyncio

from nicegui import run, ui

from lzdesigner import asbuilt, bicepparam, brownfield, demo
from lzdesigner.deploy import DeployError, Deployer, Runner, pretty_seconds
from lzdesigner.journal import Journal
from lzdesigner.validation import validate

from .common import DEMO, EVENT_ICON, REPO_ROOT


class DeployMixin:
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
