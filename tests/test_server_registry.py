import asyncio
import json

from PIL import Image as PILImage

from origin_mcp_universal import server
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

READ_ONLY_TOOLS = {
    "origin_help",
    "origin_status",
    "origin_inspect_worksheet",
    "origin_inspect_graph",
    "origin_view_graph",
}
DESTRUCTIVE_TOOLS = {
    "origin_plot",
    "origin_export_graph",
    "origin_save_project",
}


def test_registry_is_the_expected_surface_with_annotations_and_schemas():
    tools = asyncio.run(mcp.list_tools())
    assert {t.name for t in tools} == EXPECTED
    by_name = {t.name: t for t in tools}
    assert "折线图" in (by_name["origin_plot"].description or "")

    for name, tool in by_name.items():
        ann = tool.annotations
        assert ann is not None, f"{name} missing ToolAnnotations"
        assert ann.openWorldHint is False
        assert ann.readOnlyHint is (name in READ_ONLY_TOOLS)
        assert ann.destructiveHint is (name in DESTRUCTIVE_TOOLS)

        props = (tool.inputSchema or {}).get("properties", {})
        for prop_name, schema in props.items():
            assert schema.get("description"), f"{name}.{prop_name} missing JSON Schema description"

    style_props = by_name["origin_style_graph"].inputSchema["properties"]
    for axis in ("x_scale", "y_scale"):
        axis_schema = style_props[axis]
        variants = axis_schema.get("anyOf", [axis_schema])
        enums = [v.get("enum") for v in variants if "enum" in v]
        assert enums == [["linear", "log10"]]


def test_help_works_without_origin():
    result = asyncio.run(mcp.call_tool("origin_help", {"topic": "overview"}))
    assert result.isError is False
    payload = json.loads(result.content[0].text)
    assert payload["ok"] is True
    assert "Origin" in payload["data"]["text"]
    assert "0.2.0" in payload["data"]["text"]
    assert "workflow" in payload["data"]["topics"]


def test_unknown_help_topic_returns_error_envelope_and_is_error():
    result = asyncio.run(mcp.call_tool("origin_help", {"topic": "nope"}))
    assert result.isError is True
    payload = json.loads(result.content[0].text)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "unknown_help_topic"


def test_style_validation_rejects_empty_request():
    result = asyncio.run(mcp.call_tool("origin_style_graph", {"graph": "Graph1"}))
    assert result.isError is True
    payload = json.loads(result.content[0].text)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "empty_request"


def test_view_graph_returns_inline_image_and_metadata(monkeypatch, tmp_path):
    png_path = tmp_path / "preview.png"
    PILImage.new("RGB", (32, 24), color=(0, 114, 178)).save(png_path)

    class _StubViewService:
        def view_graph(self, graph, width=1200):
            return {"graph": graph, "width": 32, "height": 24, "verified": True, "image_attached": True}, str(png_path)

    monkeypatch.setattr(server, "get_service", lambda: _StubViewService())
    result = asyncio.run(mcp.call_tool("origin_view_graph", {"graph": "Graph1", "width": 600}))
    assert result.isError is False
    assert [c.type for c in result.content] == ["text", "image"]
    payload = json.loads(result.content[0].text)
    assert payload["ok"] is True
    assert payload["data"]["verified"] is True
    assert result.content[1].mimeType == "image/png"
