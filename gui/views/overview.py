"""The right-hand column: cost, live diagram, status, compliance and the Export tab."""

from __future__ import annotations

from nicegui import run, ui

from lzdesigner import bicepparam, compliance, diagram, pricing
from lzdesigner.validation import validate

from .common import STATUS_ICON


class OverviewMixin:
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
