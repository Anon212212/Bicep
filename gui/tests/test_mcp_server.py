"""The MCP server: the tools an assistant sees, their safety hints, and refusals that explain themselves."""

import asyncio

import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

from conftest import ROOT  # noqa: E402
from lzdesigner.demo import DemoRunner  # noqa: E402
from lzdesigner.mcp_server import build  # noqa: E402
from lzdesigner.workbench import Workbench  # noqa: E402

TOOLS = {"describe_options", "list_environments", "new_design", "open_design", "get_design", "update_design",
         "check_design", "compliance_report", "cost_estimate", "read_hld", "hld_reading_guide",
         "record_hld_reading", "apply_hld_reading", "write_parameter_file", "plan", "propose_pull_request",
         "write_document"}


def session(fn, root=ROOT):
    async def go():
        async with Client(build(Workbench(root, runner=DemoRunner()))) as client:
            return await fn(client)
    return asyncio.run(go())


def test_tools_and_their_hints():
    tools = {t.name: t for t in session(lambda c: c.list_tools()).tools}
    assert set(tools) == TOOLS
    assert not {n for n in tools if "deploy" in n and n != "write_document"}          # no deploy tool
    for name in ("describe_options", "check_design", "read_hld", "plan", "get_design"):
        assert tools[name].annotations.read_only_hint, name
    for name in ("update_design", "write_parameter_file", "propose_pull_request", "apply_hld_reading"):
        assert not tools[name].annotations.read_only_hint, name
    assert tools["propose_pull_request"].annotations.open_world_hint
    assert "changes" in tools["update_design"].input_schema["properties"]
    assert all(t.description for t in tools.values())


def test_a_change_returns_structured_checks():
    async def go(c):
        return await c.call_tool("update_design", {"changes": {"frameworks": ["WAF", "NIS2"]}})
    res = session(go)
    assert not res.is_error
    assert res.structured_content["changed"]["frameworks"]["to"] == ["WAF", "NIS2"]
    assert "next_step" in res.structured_content


def test_a_refusal_reaches_the_assistant_with_its_reason():
    async def go(c):
        return await c.call_tool("write_parameter_file", {})
    res = session(go)
    assert res.is_error
    assert "fix the input issues" in res.content[0].text


def test_the_server_says_how_to_work():
    async def go(c):
        return c.instructions
    assert "no deploy tool" in session(go).lower()
