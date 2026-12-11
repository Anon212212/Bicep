"""The designer's engine for AI assistants: one working design and the steps around it.

The MCP server (mcp_server.py) is a thin layer over this class, so everything an
assistant can do is plain Python and unit-tested without MCP. The assistant
proposes; the same rules as the designer decide:

  - every change goes through compliance.enforce, so a framework's required
    settings can't be switched off, and a refusal says why;
  - a parameter file is only written for a design with no input issues and no
    unmet required controls;
  - an HLD read by the assistant goes through the same interpretation and
    checks as one read by the designer (hld_ai.finish), and requirements the
    templates don't build are reported, never generated;
  - the workbench stops at a pull request. Deploying stays with the pipeline
    and its approval gate (or a person in the designer).
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
from typing import Any

from . import asbuilt, bicepparam, compliance, hld, hld_ai, pricing
from .catalog import (BACKUP_MODES, BASTION_SKUS, DC_IMAGES, ENVIRONMENTS, NVA_HA_MODES, NVA_VENDOR_SIZES,
                      NVA_VENDORS, REGIONS, RESILIENCE_PRESETS, VM_SIZES)
from .deploy import Deployer, DeployError, Runner
from .journal import Journal
from .model import DnsRule, IdentityRegion, LandingZoneConfig, NsgRule, Spoke
from .validation import validate

REPO_ROOT = Path(__file__).resolve().parents[2]
PROVIDER = "assistant"                     # hld_ai.provider_label: who read the HLD
MAX_CHANGES_SHOWN = 40
# Helpers the designer keeps for itself: the trace of the imported HLD, set through record_hld_reading.
NOT_SETTABLE = {"hld"}
# Fields whose change has to go through a model helper that keeps the rest consistent.
HELPERS = {
    "location": "set_primary_location",
    "nva_vendor": "set_nva_vendor",
    "resilience": "apply_resilience",
}


class WorkbenchError(ValueError):
    """A request the workbench refuses, with a message meant for the assistant (and the user)."""


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _fields(cls) -> dict[str, str]:
    return {f.name: str(f.type) for f in dataclasses.fields(cls)}


class Workbench:
    def __init__(self, repo_root: Path | None = None, runner: Runner | None = None) -> None:
        self.root = Path(repo_root or REPO_ROOT)
        self.runner = runner
        self.cfg = LandingZoneConfig()
        self.cfg.derive_addresses()
        self.source = "new design"
        self.reading: hld.HldExtraction | None = None      # an HLD read but not yet applied
        self.deployer: Deployer | None = None

    # ------------------------------------------------------------------ reference
    def describe_options(self) -> dict:
        """Every setting, grouped as in the parameter file, with its current value and allowed values."""
        cfg = self.cfg
        types = _fields(LandingZoneConfig)
        in_sections = set()
        sections = []
        for title, pairs in bicepparam.SECTIONS:
            rows = []
            for fld, param in pairs:
                in_sections.add(fld)
                rows.append({"field": fld, "parameter": param, "type": types[fld],
                             "value": _jsonable(getattr(cfg, fld))})
            sections.append({"section": title, "settings": rows})
        helpers = [{"field": f, "type": types[f], "value": _jsonable(getattr(cfg, f))}
                   for f in types if f not in in_sections and f not in NOT_SETTABLE]
        vendors = {k: {"label": v.label, "ha_modes": list(v.ha_modes), "licenses": v.licenses,
                       "default_license": v.default_license, "notes": v.notes} for k, v in NVA_VENDORS.items()}
        return {
            "how_to_change": "Call update_design with {field: value} using these field names. Lists and objects are "
                             "replaced whole: send the complete list (for example every spoke).",
            "sections": sections,
            "designer_helpers": helpers,
            "choices": {
                "environment": ENVIRONMENTS,
                "location": {k: r.display for k, r in REGIONS.items()},
                "nva_vendor": vendors,
                "nva_ha_mode": NVA_HA_MODES,
                "nva_size": {**VM_SIZES, **NVA_VENDOR_SIZES},
                "dc_size": VM_SIZES,
                "dc_image_sku": DC_IMAGES,
                "bastion_sku": BASTION_SKUS,
                "identity_backup_storage_mode": BACKUP_MODES,
                "resilience": {k: {"label": p.label, "description": p.description}
                               for k, p in RESILIENCE_PRESETS.items()},
                "frameworks": ["WAF", "NIS2", "DORA"],
                "spoke.subscription": ["connectivity", "shared", "prod", "avd"],
            },
            "list_items": {"spokes": _fields(Spoke), "spokes[].nsg_rules": _fields(NsgRule),
                           "dns_forwarding_rules": _fields(DnsRule), "identity_regions": _fields(IdentityRegion)},
            "notes": [
                "auto_addressing (default true) derives every address space from network_base; set it false to "
                "give hub, spoke and identity address spaces yourself.",
                "Changing location, nva_vendor or resilience also adjusts the settings that depend on it "
                "(identity regions; HA mode, licence and size; zones and backup).",
                "Settings an enabled framework requires (NIS2, DORA) can't be switched off: update_design says so.",
            ],
        }

    # ------------------------------------------------------------------ the working design
    def environments(self) -> dict:
        """Parameter files in environments/ and the documented runs in docs/deployments/."""
        envs = []
        for p in sorted((self.root / "environments").glob("*.bicepparam")):
            runs = self.root / "docs" / "deployments" / p.stem
            envs.append({"environment": p.stem, "parameter_file": str(p.relative_to(self.root)),
                         "design_json": p.with_suffix("").with_suffix(".design.json").exists(),
                         "documented_runs": sorted(d.name for d in runs.iterdir() if d.is_dir()) if runs.exists() else []})
        return {"repository": str(self.root), "environments": envs}

    def new_design(self, org_prefix: str = "", environment: str = "", location: str = "") -> dict:
        self.cfg = LandingZoneConfig()
        self.reading = None
        self.deployer = None
        changes = {k: v for k, v in {"org_prefix": org_prefix, "environment": environment,
                                     "location": location}.items() if v}
        self.source = "new design"
        self.cfg.derive_addresses()
        compliance.enforce(self.cfg)
        return self.update_design(changes) if changes else {"source": self.source, **self.check()}

    def open_design(self, name: str) -> dict:
        """Open environments/<name>.bicepparam (needs the Bicep CLI) or a project file (*.json)."""
        if name.endswith(".json"):
            path = self._inside(name)
            self.cfg = LandingZoneConfig.from_json(path.read_text())
            notes: list[str] = []
        else:
            path = self._inside(name if name.endswith(".bicepparam") else f"environments/{name}.bicepparam")
            if not path.exists():
                raise WorkbenchError(f"{path.relative_to(self.root)} doesn't exist. list_environments shows "
                                     "the parameter files.")
            try:
                self.cfg, notes = asbuilt.config_from_files(path, path.with_suffix("").with_suffix(".design.json"))
            except FileNotFoundError as err:
                raise WorkbenchError("Opening a parameter file needs the Bicep CLI on PATH (az bicep install).") from err
        if self.cfg.auto_addressing:
            self.cfg.derive_addresses()
        compliance.enforce(self.cfg)
        self.source = str(path.relative_to(self.root))
        self.reading = None
        self.deployer = None
        return {"source": self.source, "notes": notes, **self.check()}

    def get_design(self) -> dict:
        data = json.loads(self.cfg.to_json())
        trace = data.pop("hld") or {}
        return {"source": self.source, "design": data,
                "hld": {"document": trace.get("document"), "decisions": len(trace.get("decisions") or []),
                        "gaps": [g.get("requirement") for g in trace.get("gaps") or []]} if trace else None}

    def update_design(self, changes: dict[str, Any]) -> dict:
        """Apply {field: value}; the compliance baseline and the model's helpers have the last word."""
        if not isinstance(changes, dict) or not changes:
            raise WorkbenchError("Send the changes as {field: value}. describe_options lists the fields.")
        known = _fields(LandingZoneConfig)
        unknown = sorted(set(changes) - set(known))
        if unknown:
            raise WorkbenchError(f"Unknown setting(s): {', '.join(unknown)}. describe_options lists the fields.")
        blocked = sorted(set(changes) & NOT_SETTABLE)
        if blocked:
            raise WorkbenchError("The HLD trace is set by record_hld_reading and apply_hld_reading, not directly.")
        if "nva_vendor" in changes and changes["nva_vendor"] not in NVA_VENDORS:
            raise WorkbenchError(f"nva_vendor must be one of {', '.join(NVA_VENDORS)}.")
        if "location" in changes and changes["location"] not in REGIONS:
            raise WorkbenchError(f"location must be a region with Availability Zones: {', '.join(REGIONS)}.")
        if "resilience" in changes and changes["resilience"] not in RESILIENCE_PRESETS:
            raise WorkbenchError(f"resilience must be one of {', '.join(RESILIENCE_PRESETS)}.")

        before = json.loads(self.cfg.to_json())
        plain = {k: v for k, v in changes.items() if k not in HELPERS}
        try:
            cfg = LandingZoneConfig.from_json(json.dumps({**before, **plain}))
        except (TypeError, ValueError) as err:
            raise WorkbenchError(f"A value has the wrong shape: {err}. describe_options shows each type.") from err
        for fld, method in HELPERS.items():
            if fld in changes:
                getattr(cfg, method)(changes[fld])
        if cfg.auto_addressing:
            cfg.derive_addresses()
        enforced = compliance.enforce(cfg)
        locks = compliance.locked_fields(cfg)
        refused = [{"field": f, "kept": _jsonable(getattr(cfg, f)), "reason": locks[f]}
                   for f in changes if f in locks and _jsonable(getattr(cfg, f)) != _jsonable(changes[f])]
        self.cfg.__dict__.update(cfg.__dict__)      # in place: the run (journal) keeps following this design
        after = json.loads(cfg.to_json())
        changed = {k: {"from": before[k], "to": after[k]} for k in after if after[k] != before.get(k) and k != "hld"}
        side_effects = sorted(set(changed) - set(changes))
        shown = dict(list(changed.items())[:MAX_CHANGES_SHOWN])
        return {"changed": shown, "also_changed": side_effects, "refused": refused, "enforced": enforced,
                **self.check()}

    # ------------------------------------------------------------------ checks
    def check(self) -> dict:
        """Input issues, compliance, cost, what's on disk, and the next step."""
        cfg = self.cfg
        issues = validate(cfg)
        results = compliance.evaluate(cfg)
        failing = [r for r in results if r.status == compliance.FAIL]
        advisory = [r for r in results if r.status == compliance.WARN]
        est = pricing.estimate(cfg)
        written = self._written()
        d = self._deployer(create=False)
        planned = bool(d and d.what_if and not d.what_if.error and d.can_deploy()[0])
        proposed = bool(d and d.journal.last("pipeline", "success"))
        if issues:
            step = "Fix the input issues (update_design)."
        elif failing:
            step = "Meet the required controls listed under compliance.required_not_met (update_design)."
        elif not written:
            step = f"Write {cfg.param_file} (write_parameter_file)."
        elif not (planned or proposed):
            step = "Plan it (plan, needs az login) or open a pull request for the pipeline (propose_pull_request)."
        else:
            step = "Write the design document (write_document). Deploying happens in the pipeline after approval."
        return {
            "environment": cfg.environment, "parameter_file": cfg.param_file,
            "input_issues": [{"field": i.field, "section": i.section, "message": i.message} for i in issues],
            "compliance": {
                "frameworks": cfg.frameworks,
                "scores": compliance.scores(results, cfg.frameworks),
                "required_not_met": [{"id": r.control.id, "title": r.control.title, "hint": r.control.hint,
                                      "required_by": [f for f in r.frameworks if f in r.control.required_by]}
                                     for r in failing],
                "advisory": [{"id": r.control.id, "title": r.control.title} for r in advisory],
            },
            "cost": {"currency": est.currency, "monthly_total": est.total, "fixed": est.fixed,
                     "by_category": est.by_category(), "source": est.source},
            "written": written, "planned": planned, "pull_request_opened": proposed,
            "hld_reading_pending": self.reading is not None,
            "next_step": step,
        }

    def compliance_report(self) -> str:
        return compliance.report_markdown(self.cfg)

    def cost_estimate(self) -> dict:
        est = pricing.estimate(self.cfg)
        return {"currency": est.currency, "monthly_total": est.total, "fixed": est.fixed, "source": est.source,
                "lines": [dataclasses.asdict(line) for line in est.lines], "notes": est.notes}

    # ------------------------------------------------------------------ high-level design
    @staticmethod
    def hld_reading_guide() -> dict:
        """How to read a free-form HLD yourself: the designer's rules and the answer's JSON schema."""
        return {"instructions": hld_ai.SYSTEM, "answer_schema": hld_ai.schema(),
                "then": "Call record_hld_reading with the document's path and your answer."}

    def read_hld(self, path: str) -> dict:
        """Read an HLD written in the designer's template layout (Word, PDF, Markdown), offline."""
        doc = self._inside(path)
        self.reading = hld.import_document(doc.name, doc.read_bytes())
        out = self._reading_summary()
        if not self.reading.decisions:
            out["hint"] = ("No decisions in the template layout. Read the document yourself: call hld_reading_guide, "
                           "then record_hld_reading.")
        return out

    def record_hld_reading(self, path: str, answer: dict, reader: str = "") -> dict:
        """An HLD read by the assistant: checked through the same interpretation as the designer's own reading."""
        doc = self._inside(path)
        problems = schema_problems(answer, hld_ai.schema())
        if problems:
            raise WorkbenchError("The answer doesn't match the schema in hld_reading_guide: " + "; ".join(problems[:10]))
        try:
            self.reading = hld_ai.finish(answer, doc.name, doc.read_bytes(), provider=PROVIDER, model=reader)
        except (KeyError, TypeError, ValueError, AttributeError) as err:
            raise WorkbenchError(f"The answer doesn't match the schema in hld_reading_guide: {err}") from err
        return self._reading_summary()

    def apply_hld_reading(self, reject: list[str] | None = None) -> dict:
        """Build the design from the HLD reading, leaving out the decisions in `reject` (by param)."""
        if self.reading is None:
            raise WorkbenchError("Read an HLD first (read_hld or record_hld_reading).")
        ext = self.reading
        unknown = sorted(set(reject or []) - {d.param for d in ext.decisions})
        if unknown:
            raise WorkbenchError(f"No such decision(s): {', '.join(unknown)}.")
        cfg, notes = hld.apply(ext, base=self.cfg, skip=set(reject or []))
        self.cfg = cfg                              # a new design: a new run
        self.reading = None
        self.deployer = None
        self.source = f"HLD {ext.document.get('name')}"
        doc = ext.document
        how = hld_ai.provider_label(doc.get("provider")) if doc.get("method") == "ai" else "template"
        self._deployer().journal.record(
            "hld", f"Imported {doc.get('title') or doc.get('name')} ({how})", "success", document=doc,
            decisions=len(ext.decisions) - len(reject or []), rejected=sorted(reject or []),
            gaps=[g.requirement for g in ext.gaps], notes=notes)
        return {"applied": len(ext.decisions) - len(reject or []), "adjusted": notes,
                "open_requirements": [g.requirement for g in ext.gaps], **self.check()}

    def _reading_summary(self) -> dict:
        ext = self.reading
        return {
            "document": ext.document,
            "decisions": [{"param": d.param, "label": d.label, "value": d.display, "quote": d.source,
                           "section": d.section, "confidence": d.confidence} for d in ext.decisions],
            "conflicts": [{"param": c.param, "label": c.label, "values": c.values} for c in ext.conflicts],
            "open_requirements": [dataclasses.asdict(g) for g in ext.gaps],
            "notes": ext.notes,
            "review": "Show the user each decision with its quote, especially low confidence ones and conflicts. "
                      "Then apply_hld_reading, passing in reject the params the user turned down.",
        }

    # ------------------------------------------------------------------ write, plan, propose, document
    def write_parameter_file(self, overwrite: bool = False) -> dict:
        state = self.check()
        if state["input_issues"] or state["compliance"]["required_not_met"]:
            raise WorkbenchError("Not written: fix the input issues and required controls first (check_design).")
        target = self.root / self.cfg.param_file
        if target.exists() and not self._written() and not overwrite:
            raise WorkbenchError(f"{self.cfg.param_file} holds a different design. Ask the user, then call again "
                                 "with overwrite=true. Its history stays in git.")
        d = self._deployer()
        path = d.write_parameters()
        return {"written": [str(path.relative_to(self.root)), str(d.sidecar_path.relative_to(self.root))],
                "journal": str(d.journal.directory.relative_to(self.root)) if d.journal.directory else None}

    async def plan(self, on_line=None) -> dict:
        d = self._deployer()
        lines: list[str] = []
        try:
            wi = await d.plan(on_line=on_line or lines.append)
        except DeployError as err:
            raise WorkbenchError(f"{err}\n" + "\n".join(lines[-15:])) from err
        changes = [{"change": c.change_type, "resource": c.name, "type": c.type_name, "resource_group": c.resource_group}
                   for c in wi.changes]
        return {"summary": wi.summary(), "counts": wi.counts(), "changes": changes[:200],
                "more": max(0, len(changes) - 200), "error": wi.error or None}

    async def propose_pull_request(self, repository: str = "", on_line=None) -> dict:
        if repository:
            self.update_design({"github_repo": repository})
        d = self._deployer()
        lines: list[str] = []
        try:
            info = await d.propose(on_line=on_line or lines.append)
        except DeployError as err:
            raise WorkbenchError(f"{err}\n" + "\n".join(lines[-15:])) from err
        return {**info, "next": "deploy.yml runs the what-if on the pull request. After it's merged, the deployment "
                                "waits for approval on the GitHub environment."}

    def write_document(self) -> dict:
        d = self._deployer()
        directory = d.journal.directory or (self.root / "docs" / "deployments" / "design")
        kind = "as-built" if d.deployment.get("state") == "Succeeded" else "design"
        paths = asbuilt.write_bundle(directory, self.cfg, events=d.journal.events, what_if=d.what_if,
                                     operations=d.operations, outputs=d.outputs, deployment=d.deployment or None)
        files = [str(p.relative_to(self.root)) for p in paths]
        d.journal.record("document", f"Wrote the {kind} document", "success", files=files)
        return {"kind": kind, "files": files}

    # ------------------------------------------------------------------ helpers
    def _inside(self, path: str) -> Path:
        """A path in the repository (relative or absolute); nothing outside it."""
        p = Path(path).expanduser()
        p = (p if p.is_absolute() else self.root / p).resolve()
        if not p.is_relative_to(self.root.resolve()):
            raise WorkbenchError(f"{path} is outside the repository ({self.root}). Copy the file into it first.")
        if not p.exists():
            raise WorkbenchError(f"{path} doesn't exist.")
        return p

    def _written(self) -> bool:
        target = self.root / self.cfg.param_file
        return target.exists() and bicepparam.matches(target.read_text(), self.cfg)

    def _deployer(self, create: bool = True) -> Deployer | None:
        """One run (journal folder) per design and environment, like the designer."""
        d = self.deployer
        env = self.cfg.github_environment or self.cfg.environment or "production"
        renamed = d is not None and d.journal.directory is not None and d.journal.directory.parent.name != env
        stale = (d is None or d.cfg is not self.cfg or renamed
                 or d.deployment.get("state") in {"Succeeded", "Failed", "Canceled"})
        if stale and create:
            journal = Journal.for_environment(self.root, env)
            # The HLD import and design events follow the design to its new environment's run.
            carry = [e for e in d.journal.events if e.stage in ("hld", "design")] if renamed else []
            for ev in carry:
                journal.record(ev.stage, ev.message, ev.kind, **ev.data)
            self.deployer = Deployer(self.root, self.cfg, journal, self.runner or default_runner())
        return self.deployer if not stale or create else None


def schema_problems(value: Any, schema: dict, where: str = "answer") -> list[str]:
    """Check a value against the small JSON Schema subset hld_ai.schema() uses (object, array, string, enum)."""
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return [f"{where} must be an object"]
        props = schema.get("properties", {})
        out = [f"{where}.{k} is not in the schema" for k in value if k not in props]
        if where != "answer":                       # top-level lists may be left out when empty
            out += [f"{where}.{k} is missing" for k in schema.get("required", []) if k not in value]
        for k, sub in props.items():
            if k in value:
                out += schema_problems(value[k], sub, f"{where}.{k}")
        return out
    if kind == "array":
        if not isinstance(value, list):
            return [f"{where} must be a list"]
        return [p for i, item in enumerate(value) for p in schema_problems(item, schema.get("items", {}), f"{where}[{i}]")]
    if kind == "string":
        if not isinstance(value, str):
            return [f"{where} must be a string"]
        if "enum" in schema and value not in schema["enum"]:
            return [f"{where} must be one of the listed keys, not {value!r}"]
    return []


def default_runner() -> Runner:
    if os.environ.get("LZDESIGNER_DEMO"):
        from .demo import DemoRunner
        return DemoRunner()
    return Runner()
