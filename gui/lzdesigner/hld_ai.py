"""Read a free-form HLD with the Claude API.

The document (PDF as is; Word and Markdown as text) goes to Claude with a JSON
schema built from hld.SETTINGS and hld.ITEM_TABLES. Claude returns what the
document states, each with a verbatim quote, its section and a confidence. The
values go through the same hld.interpret() as a template import, so
normalisation, conflicts and gaps work the same way and nothing Claude returns
reaches the design without that check and the reviewer's approval.

Optional: needs `pip install anthropic` and credentials (`ant auth login`, or
ANTHROPIC_API_KEY). LZDESIGNER_AI=0 turns it off. The document leaves the
machine: the designer says so before it sends anything.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from . import hld

MODEL = "claude-opus-5-5"
MAX_DOCUMENT_BYTES = 30 * 1024 * 1024        # the API takes requests up to 32 MB


class AiUnavailable(RuntimeError):
    pass


class AiFailed(RuntimeError):
    pass


def available() -> tuple[bool, str]:
    """Whether AI extraction can run here, and if not, why (shown in the import dialog)."""
    if os.environ.get("LZDESIGNER_AI", "").lower() in {"0", "false", "off", "no"}:
        return False, "AI extraction is turned off (LZDESIGNER_AI=0)."
    try:
        import anthropic  # noqa: F401  (installed?)
    except ImportError:
        return False, "Install the Anthropic SDK to read free-form documents: pip install anthropic."
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or \
            os.environ.get("ANTHROPIC_PROFILE") or os.environ.get("ANTHROPIC_FEDERATION_RULE_ID"):
        return True, ""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "anthropic"
    if config.is_dir() and any(config.iterdir()):
        return True, ""
    return False, "Sign in to the Claude API first: run `ant auth login`, or set ANTHROPIC_API_KEY."


# ---------------------------------------------------------------- schema
def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_STR = {"type": "string"}
_SOURCE = {"source": {"type": "string", "description": "Verbatim quote from the document (one sentence or table row)."},
           "section": {"type": "string", "description": "Heading of the section the quote is in."},
           "confidence": {"type": "string", "enum": ["high", "medium", "low"]}}


def schema() -> dict:
    item_props = {}
    for t in hld.ITEM_TABLES:
        props = {fld: {"type": "string", "description": f"{fld.replace('_', ' ')} as written; empty if not stated"}
                 for fld, _ in t.columns}
        item_props[t.kind] = {"type": "array", "items": _obj({**props, **_SOURCE})}
    return _obj({
        "title": _STR, "version": _STR, "author": _STR, "date": _STR,
        "settings": {"type": "array", "items": _obj({
            "key": {"type": "string", "enum": [s.key for s in hld.SETTINGS]},
            "value": {"type": "string", "description": "The value as the document states it."},
            **_SOURCE})},
        "spokes": item_props["spoke"],
        "inbound_rules": item_props["nsg"],
        "identity_regions": item_props["region"],
        "dns_forwarding_rules": item_props["dns"],
        "gaps": {"type": "array", "items": _obj({
            "requirement": _STR, "source": _SOURCE["source"], "section": _SOURCE["section"],
            "reason": {"type": "string", "description": "Why the landing zone settings can't express it."}})},
        "notes": {"type": "array", "items": _STR,
                  "description": "Ambiguities the reviewer should know about, one sentence each."},
    })


def _settings_guide() -> str:
    lines = []
    for s in hld.SETTINGS:
        hint = f" ({s.hint})" if s.hint else ""
        lines.append(f"- {s.key}: {s.label}{hint}. Example: {s.example or '(empty)'}")
    return "\n".join(lines)


SYSTEM = f"""You read Azure landing zone high-level design (HLD) documents and record the design decisions they \
state, for a tool that turns them into a Bicep deployment. A reviewer checks every value you return against the \
quote you give, so accuracy and honest sourcing matter more than coverage.

The landing zone is a hub & spoke network in up to five subscriptions (connectivity, identity, shared services, \
production, Azure Virtual Desktop), a hub firewall, a DNS Private Resolver, tier-0 domain controllers in two or \
more regions, and monitoring. These are the settings it takes:

{_settings_guide()}

Lists of items:
- spokes: workload networks. key is a short lowercase name; subscription is connectivity, shared services, \
production or Azure Virtual Desktop.
- inbound_rules: rules allowing traffic into a spoke (spoke key, rule name, priority, source ranges, ports, protocol).
- identity_regions: Azure regions with domain controllers (key such as primary/secondary, Azure region, address \
space, DC zones).
- dns_forwarding_rules: conditional forwarders (rule name, domain, DNS server IPs).

Rules:
- Record only what the document states or clearly decides. Never fill in a value the document leaves open, and \
don't infer one from general practice. A setting the document doesn't mention is left out.
- value is the document's own wording; the tool normalises it. Quote the sentence or table row in source, word for \
word, and give the heading of its section.
- confidence: high when the document states it plainly, medium when you had to interpret wording, low when it is \
implied or uncertain.
- When the document states two different values for one setting, return both as separate settings entries: the \
tool reports the conflict.
- Requirements these settings can't express (hybrid connectivity, Azure Policy, Defender, PIM, other services) go \
in gaps, with the reason. So does a stated choice outside the options, such as an unsupported firewall vendor.
- Leave every field you can't fill as an empty string, and lists empty."""


def document_content(name: str, data: bytes) -> list[dict]:
    """The document as message content: a PDF as a document block, anything else as text."""
    if len(data) > MAX_DOCUMENT_BYTES:
        raise AiFailed(f"{name} is larger than {MAX_DOCUMENT_BYTES // 1024 // 1024} MB, the most one request takes.")
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if ext == "pdf":
        return [{"type": "document", "title": name,
                 "source": {"type": "base64", "media_type": "application/pdf",
                            "data": base64.standard_b64encode(data).decode()}}]
    if ext == "docx":
        text = hld.blocks_markdown(hld.docx_blocks(data))
    else:
        text = data.decode("utf-8-sig", errors="replace")
    return [{"type": "text", "text": f"<document name=\"{name}\">\n{text}\n</document>"}]


INSTRUCTION = ("Record the landing zone design decisions this HLD states, following the rules. Return the JSON "
               "object only.")


# ---------------------------------------------------------------- the call
def _call(client, content: list[dict]):
    with client.beta.messages.stream(
        model=MODEL,
        max_tokens=64000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",                     # a policy decline is retried on a fallback model in the same call
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": schema()}},
        system=SYSTEM,
        messages=[{"role": "user", "content": [*content, {"type": "text", "text": INSTRUCTION}]}],
    ) as stream:
        return stream.get_final_message()


def raw_from_json(data: dict) -> hld.RawHld:
    """Claude's JSON → RawHld (defensive: keys and types are checked again here)."""
    def s(x) -> str:
        return x.strip() if isinstance(x, str) else ""

    def conf(x) -> str:
        return x if x in {"high", "medium", "low"} else "low"

    raw = hld.RawHld(title=s(data.get("title")), version=s(data.get("version")), author=s(data.get("author")),
                     date=s(data.get("date")))
    for r in data.get("settings") or []:
        if isinstance(r, dict) and r.get("key") in hld.BY_KEY and s(r.get("value")):
            raw.rows.append(hld.Row(r["key"], s(r["value"]), s(r.get("source")), s(r.get("section")),
                                    conf(r.get("confidence"))))
    kinds = {"spokes": "spoke", "inbound_rules": "nsg", "identity_regions": "region", "dns_forwarding_rules": "dns"}
    tables = {t.kind: t for t in hld.ITEM_TABLES}
    for field_, kind in kinds.items():
        for it in data.get(field_) or []:
            if not isinstance(it, dict):
                continue
            values = {fld: s(it.get(fld)) for fld, _ in tables[kind].columns}
            if all(values.get(r) for r in tables[kind].required):
                raw.items.append(hld.Item(kind, values, s(it.get("source")), s(it.get("section")),
                                          conf(it.get("confidence"))))
    for g in data.get("gaps") or []:
        if isinstance(g, dict) and s(g.get("requirement")):
            raw.gaps.append(hld.Gap(s(g["requirement"]), s(g.get("source")), s(g.get("section")),
                                    s(g.get("reason")) or hld.Gap.__dataclass_fields__["reason"].default))
    raw.notes = [s(n) for n in data.get("notes") or [] if s(n)]
    return raw


def extract(name: str, data: bytes, client=None) -> hld.HldExtraction:
    """Read an HLD with Claude. Raises AiUnavailable / AiFailed with a message for the user."""
    if client is None:
        ok, why = available()
        if not ok:
            raise AiUnavailable(why)
        import anthropic
        client = anthropic.Anthropic()
    try:
        msg = _call(client, document_content(name, data))
    except AiFailed:
        raise
    except Exception as err:                       # noqa: BLE001 – SDK errors are shown to the user as they are
        raise AiFailed(f"The Claude API call failed: {err}") from err
    if msg.stop_reason == "refusal":
        raise AiFailed("Claude declined to read this document. Import it as a template instead.")
    if msg.stop_reason == "max_tokens":
        raise AiFailed("The extraction was cut off (output limit). Split the document, or use the template.")
    text = next((b.text for b in msg.content if getattr(b, "type", "") == "text"), "")
    try:
        data_ = json.loads(text)
    except json.JSONDecodeError as err:
        raise AiFailed(f"Claude's answer wasn't valid JSON: {err}") from err
    ext = hld.interpret(raw_from_json(data_), name=name, data=data, method="ai", model=getattr(msg, "model", MODEL))
    low = [d.label for d in ext.decisions if d.confidence == "low"]
    if low:
        ext.notes.insert(0, f"Claude was unsure about {', '.join(low)}: check them against the quotes.")
    return ext
