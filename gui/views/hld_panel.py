"""Import a high-level design: read, review, apply, and its traceability."""

from __future__ import annotations

import asyncio

from nicegui import events, run, ui

from lzdesigner import hld, hld_ai

from .common import CONFIDENCE_COLOR, TRACE_ICON


class HldMixin:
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
