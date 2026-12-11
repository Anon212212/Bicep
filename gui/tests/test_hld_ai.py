"""AI extraction: the request sent to Claude, and how its answer becomes an extraction (no network)."""

import base64
import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from conftest import ROOT
from lzdesigner import hld, hld_ai

SAMPLE = ROOT / "docs/examples/hld-fabrikam.md"
PROSE = ROOT / "docs/examples/hld-fabrikam-prose.md"
KIND_FIELD = {"spoke": "spokes", "nsg": "inbound_rules", "region": "identity_regions", "dns": "dns_forwarding_rules"}


def answer_from(raw: hld.RawHld) -> dict:
    """What a perfect extraction of `raw` looks like in Claude's JSON."""
    out = {"title": raw.title, "version": raw.version, "author": raw.author, "date": raw.date,
           "settings": [{"key": r.key, "value": r.value, "source": r.source, "section": r.section,
                         "confidence": r.confidence} for r in raw.rows],
           "spokes": [], "inbound_rules": [], "identity_regions": [], "dns_forwarding_rules": [],
           "gaps": [asdict(g) for g in raw.gaps], "notes": []}
    tables = {t.kind: t for t in hld.ITEM_TABLES}
    for it in raw.items:
        out[KIND_FIELD[it.kind]].append({**{f: it.values.get(f, "") for f, _ in tables[it.kind].columns},
                                         "source": it.source, "section": it.section, "confidence": it.confidence})
    return out


class FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.message


class FakeClient:
    def __init__(self, text="{}", stop_reason="end_turn", error=None):
        self.calls = []
        self.text, self.stop_reason, self.error = text, stop_reason, error
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self.stream))

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return FakeStream(SimpleNamespace(stop_reason=self.stop_reason, model=kwargs["model"],
                                          content=[SimpleNamespace(type="thinking", thinking=""),
                                                   SimpleNamespace(type="text", text=self.text)]))


def perfect_client() -> FakeClient:
    raw = hld.parse_blocks(hld.read_document(SAMPLE.name, SAMPLE.read_bytes()))
    return FakeClient(json.dumps(answer_from(raw)))


def _walk(node):
    yield node
    if isinstance(node, dict):
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def test_schema_fits_structured_outputs():
    s = hld_ai.schema()
    for node in _walk(s):
        if isinstance(node, dict) and node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert sorted(node["required"]) == sorted(node["properties"])
        if isinstance(node, dict):
            assert not {"minimum", "maximum", "minLength", "maxLength"} & node.keys()
    keys = s["properties"]["settings"]["items"]["properties"]["key"]["enum"]
    assert keys == [x.key for x in hld.SETTINGS]


def test_request_shape():
    client = perfect_client()
    hld_ai.extract(PROSE.name, PROSE.read_bytes(), client=client)
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["output_config"]["effort"] == "high"
    assert call["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in call["betas"]
    assert "thinking" not in call and "temperature" not in call
    content = call["messages"][0]["content"]
    assert content[0]["type"] == "text" and "Fabrikam" in content[0]["text"]
    assert content[-1]["type"] == "text"
    assert "Never fill in a value the document leaves open" in call["system"]


def test_pdf_goes_as_a_document_block():
    blocks = hld_ai.document_content("design.pdf", b"%PDF-1.7 test")
    assert blocks[0]["type"] == "document"
    assert blocks[0]["source"]["media_type"] == "application/pdf"
    assert base64.b64decode(blocks[0]["source"]["data"]) == b"%PDF-1.7 test"


def test_word_goes_as_markdown_text():
    data = (ROOT / "docs/examples/hld-fabrikam.docx").read_bytes()
    text = hld_ai.document_content("design.docx", data)[0]["text"]
    assert "| Firewall vendor | Palo Alto VM-Series |" in text and "## 6. Firewall" in text


def test_too_large_is_refused():
    with pytest.raises(hld_ai.AiFailed, match="larger than"):
        hld_ai.document_content("big.pdf", b"x" * (hld_ai.MAX_DOCUMENT_BYTES + 1))


def test_perfect_answer_matches_the_template_import():
    got = hld_ai.extract(PROSE.name, PROSE.read_bytes(), client=perfect_client())
    want = hld.import_document(SAMPLE.name, SAMPLE.read_bytes())
    assert [(d.param, d.value) for d in got.decisions] == [(d.param, d.value) for d in want.decisions]
    assert got.document["method"] == "ai" and got.document["model"] == "claude-opus-5-5"
    assert got.document["name"] == PROSE.name and got.document["sha256"]
    assert len(got.gaps) == 5


def test_answer_is_checked_again():
    answer = {"settings": [
        {"key": "nvaVendor", "value": "Cisco ASA", "source": "We use Cisco ASA.", "section": "Firewall",
         "confidence": "high"},
        {"key": "notASetting", "value": "x", "source": "", "section": "", "confidence": "high"},
        {"key": "location", "value": "West Europe", "source": "West Europe", "section": "", "confidence": "bogus"},
        {"key": "owner", "value": "", "source": "", "section": "", "confidence": "high"}],
        "spokes": [{"key": "", "purpose": "no key", "subscription": "", "address_space": "", "subnet": "",
                    "source": "", "section": "", "confidence": "high"}],
        "notes": ["The document mentions two budgets."]}
    ext = hld_ai.extract("x.md", b"text", client=FakeClient(json.dumps(answer)))
    assert [d.param for d in ext.decisions] == ["location"]
    assert ext.decisions[0].confidence == "low"
    assert any("Cisco" in g.requirement for g in ext.gaps)
    assert ext.notes[0].startswith("Claude was unsure about Primary region")
    assert "The document mentions two budgets." in ext.notes


@pytest.mark.parametrize("client,match", [
    (FakeClient("{}", stop_reason="refusal"), "declined"),
    (FakeClient("{\"settings\": [", stop_reason="max_tokens"), "cut off"),
    (FakeClient("not json"), "valid JSON"),
    (FakeClient(error=RuntimeError("connection reset")), "connection reset"),
])
def test_failures_have_a_message(client, match):
    with pytest.raises(hld_ai.AiFailed, match=match):
        hld_ai.extract("x.md", b"text", client=client)


def test_available_explains_why_not(monkeypatch, tmp_path):
    monkeypatch.setenv("LZDESIGNER_AI", "0")
    assert hld_ai.available() == (False, "AI extraction is turned off (LZDESIGNER_AI=0).")
    monkeypatch.delenv("LZDESIGNER_AI")
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_FEDERATION_RULE_ID"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    pytest.importorskip("anthropic")
    ok, why = hld_ai.available()
    assert not ok and "ant auth login" in why
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
    assert hld_ai.available() == (True, "")
    with pytest.raises(hld_ai.AiUnavailable):
        monkeypatch.setenv("LZDESIGNER_AI", "off")
        hld_ai.extract("x.md", b"")


def test_eval_compare():
    import sys
    sys.path.insert(0, str(ROOT / "gui/tools"))
    import hld_eval
    want = hld.import_document(SAMPLE.name, SAMPLE.read_bytes())
    got = hld.HldExtraction.from_dict(want.to_dict())
    got.decisions = [d for d in got.decisions if d.param != "owner"]
    got.decisions[0].value = "contoso"
    r = hld_eval.compare(got, want)
    assert r["missing"] == ["owner"] and list(r["wrong"]) == ["orgPrefix"]
    assert r["correct"] == r["decisions"] - 2
