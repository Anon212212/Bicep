"""Constants and helpers shared by the designer's panels."""

from __future__ import annotations

import os
from pathlib import Path

from lzdesigner import brownfield, compliance, hld
from lzdesigner.catalog import NVA_VENDOR_SIZES, REGIONS, VM_SIZES

REPO_ROOT = Path(__file__).resolve().parents[2]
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
