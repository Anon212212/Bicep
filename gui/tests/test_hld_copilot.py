"""GitHub Copilot extraction: the locked-down session, the request, and how the answer is checked (no network)."""

import json
import os
import subprocess
from types import SimpleNamespace

import pytest

from conftest import ROOT
from lzdesigner import hld, hld_ai, hld_copilot
from test_hld_ai import SAMPLE, answer_from

PROSE = ROOT / "docs/examples/hld-fabrikam-prose.md"


class FakeSession:
    def __init__(self, client):
        self.client, self.session_id = client, "s-1"

    async def send_and_wait(self, prompt, *, response_schema=None, timeout=60.0):
        self.client.sent.append({"prompt": prompt, "response_schema": response_schema, "timeout": timeout})
        if self.client.error:
            raise self.client.error
        if self.client.text is None:
            return None
        return SimpleNamespace(data=SimpleNamespace(content=self.client.text, model="gpt-5.4"))

    async def disconnect(self):
        self.client.log.append("disconnect")


class FakeCopilot:
    def __init__(self, text="{}", error=None):
        self.text, self.error = text, error
        self.options, self.sent, self.log = {}, [], []

    async def start(self):
        self.log.append("start")

    async def create_session(self, **options):
        self.options = options
        wd = options["working_directory"]
        self.workdir_was_empty = os.path.isdir(wd) and not os.listdir(wd)
        return FakeSession(self)

    async def delete_session(self, session_id):
        self.log.append(f"delete {session_id}")

    async def stop(self):
        self.log.append("stop")


def perfect() -> FakeCopilot:
    raw = hld.parse_blocks(hld.read_document(SAMPLE.name, SAMPLE.read_bytes()))
    return FakeCopilot(json.dumps(answer_from(raw)))


def test_perfect_answer_matches_the_template_import():
    got = hld_copilot.extract(PROSE.name, PROSE.read_bytes(), client=perfect())
    want = hld.import_document(SAMPLE.name, SAMPLE.read_bytes())
    assert [(d.param, d.value) for d in got.decisions] == [(d.param, d.value) for d in want.decisions]
    assert got.document["method"] == "ai" and got.document["provider"] == "copilot"
    assert got.document["model"] == "gpt-5.4" and len(got.gaps) == 5


def test_session_can_only_read_and_answer(monkeypatch):
    monkeypatch.delenv("LZDESIGNER_COPILOT_MODEL", raising=False)
    client = perfect()
    hld_copilot.extract(PROSE.name, PROSE.read_bytes(), client=client)
    o = client.options
    assert o["tools"] == {"available_tools": []}                 # no shell, file, web or MCP tools
    assert o["agents"] == {"included_builtin_agents": []}
    assert o["enable_config_discovery"] is False
    assert o["state"] == {"enable_cross_session_store": False}
    assert "permissions" not in o                                # nothing that needs approval is approved
    assert "model" not in o                                      # the organisation's default model
    assert o["system_message"] == {"mode": "append", "content": hld_ai.SYSTEM}
    assert client.workdir_was_empty and not os.path.exists(o["working_directory"])
    assert client.log == ["start", "disconnect", "delete s-1", "stop"]


def test_request_carries_the_document_and_the_schema(monkeypatch):
    monkeypatch.setenv("LZDESIGNER_COPILOT_MODEL", "claude-sonnet-5.5")
    client = perfect()
    docx = (ROOT / "docs/examples/hld-fabrikam.docx").read_bytes()
    hld_copilot.extract("hld.docx", docx, client=client)
    sent = client.sent[0]
    assert sent["response_schema"] == hld_ai.schema()
    assert sent["prompt"].startswith('<document name="hld.docx">') and sent["prompt"].endswith(hld_ai.INSTRUCTION)
    assert "| Organisation prefix | fabrikam |" in sent["prompt"]      # Word sent as Markdown text
    assert client.options["model"] == "claude-sonnet-5.5"


def test_pdf_without_text_is_refused_before_sending():
    pypdf = pytest.importorskip("pypdf")
    import io
    w = pypdf.PdfWriter()
    w.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    w.write(buf)
    client = FakeCopilot()
    with pytest.raises(hld_ai.AiFailed, match="no text layer"):
        hld_copilot.extract("scan.pdf", buf.getvalue(), client=client)
    assert client.sent == []


def test_answer_is_checked_again():
    answer = {"settings": [
        {"key": "location", "value": "West Europe", "source": "West Europe", "section": "", "confidence": "low"},
        {"key": "notASetting", "value": "x", "source": "", "section": "", "confidence": "high"}]}
    ext = hld_copilot.extract("x.md", b"text", client=FakeCopilot(json.dumps(answer)))
    assert [d.param for d in ext.decisions] == ["location"]
    assert ext.notes[0].startswith("GitHub Copilot was unsure about Primary region")


@pytest.mark.parametrize("client,match", [
    (FakeCopilot(None), "no answer"),
    (FakeCopilot("not json"), "valid JSON"),
    (FakeCopilot("[1, 2]"), "JSON object"),
    (FakeCopilot(error=RuntimeError("Authentication failed: Failed to validate SDK token (401)")), "Copilot licence"),
    (FakeCopilot(error=RuntimeError("connection reset")), "connection reset"),
    (FakeCopilot(error=TimeoutError()), "didn't answer"),
])
def test_failures_have_a_message_and_clean_up(client, match):
    with pytest.raises(hld_ai.AiFailed, match=match):
        hld_copilot.extract("x.md", b"text", client=client)
    assert client.log[-1] == "stop" and "delete s-1" in client.log


def test_token_comes_from_the_environment_then_the_github_cli(monkeypatch):
    for v in hld_copilot.TOKEN_VARIABLES:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "from-actions")
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "for-copilot")
    assert hld_copilot.github_token() == "for-copilot"
    for v in hld_copilot.TOKEN_VARIABLES:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(hld_copilot.shutil, "which", lambda _: "/usr/bin/gh")
    monkeypatch.setattr(hld_copilot.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, "gho_from_gh\n", ""))
    assert hld_copilot.github_token() == "gho_from_gh"
    monkeypatch.setattr(hld_copilot.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "no"))
    assert hld_copilot.github_token() is None
    monkeypatch.setattr(hld_copilot.shutil, "which", lambda _: None)
    assert hld_copilot.github_token() is None


def test_available_explains_why_not(monkeypatch):
    monkeypatch.setenv("LZDESIGNER_AI", "0")
    assert hld_copilot.available() == (False, "AI extraction is turned off (LZDESIGNER_AI=0).")
    monkeypatch.delenv("LZDESIGNER_AI")
    monkeypatch.setattr(hld_copilot, "_sdk_version", lambda: None)
    assert "pip install microsoft-copilot-sdk" in hld_copilot.available()[1]
    monkeypatch.setattr(hld_copilot, "_sdk_version", lambda: "1.0.35")
    assert "Update the Copilot SDK" in hld_copilot.available()[1]
    monkeypatch.setattr(hld_copilot, "_sdk_version", lambda: "2.0.12")
    monkeypatch.setattr(hld_copilot, "github_token", lambda: None)
    ok, why = hld_copilot.available()
    assert not ok and "gh auth login" in why and "Copilot licence" in why
    monkeypatch.setattr(hld_copilot, "github_token", lambda: "gho_x")
    assert hld_copilot.available() == (True, "")
    monkeypatch.setattr(hld_copilot, "github_token", lambda: None)
    with pytest.raises(hld_ai.AiUnavailable):
        hld_copilot.extract("x.md", b"")


def test_providers():
    keys = [p.key for p in hld_ai.providers()]
    assert keys == ["claude", "copilot"]
    assert hld_ai.provider("copilot").extract is hld_copilot.extract
    assert hld_ai.provider_label("copilot") == "GitHub Copilot" and hld_ai.provider_label(None) == "Claude"
    with pytest.raises(KeyError, match="Unknown AI provider"):
        hld_ai.provider("gemini")


def test_as_built_names_copilot_as_the_reader():
    from conftest import VALID_KEY
    from lzdesigner import asbuilt
    ext = hld_copilot.extract(PROSE.name, PROSE.read_bytes(), client=perfect())
    cfg, _ = hld.apply(ext)
    cfg.nva_admin_ssh_public_key = VALID_KEY
    assert "| HLD read by | GitHub Copilot (gpt-5.4) |" in asbuilt.markdown(asbuilt.build(cfg))
