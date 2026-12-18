import asyncio
import json

from origin_mcp_universal.server import mcp

EXPECTED = {
    "origin_help",
    "origin_status",
    "origin_import_table",
    "origin_inspect_worksheet",
    "origin_plot",
    "origin_add_plot",
    "origin_inspect_graph",
    "origin_style_graph",
    "origin_style_plot",
    "origin_export_graph",
    "origin_view_graph",
    "origin_save_project",
}


def test_registry_is_the_v01_surface():
    tools = asyncio.run(mcp.list_tools())
    assert {t.name for t in tools} == EXPECTED
    by_name = {t.name: t for t in tools}
    assert "折线图" in (by_name["origin_plot"].description or "")


def test_help_works_without_origin():
    result = asyncio.run(mcp.call_tool("origin_help", {"topic": "overview"}))
    payload = json.loads(result[0].text)
    assert payload["ok"] is True
    assert "Origin" in payload["data"]["text"]
    assert "workflow" in payload["data"]["topics"]


def test_unknown_help_topic_returns_error_envelope():
    result = asyncio.run(mcp.call_tool("origin_help", {"topic": "nope"}))
    payload = json.loads(result[0].text)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "unknown_help_topic"


def test_style_validation_rejects_empty_request():
    result = asyncio.run(mcp.call_tool("origin_style_graph", {"graph": "Graph1"}))
    payload = json.loads(result[0].text)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "empty_request"
