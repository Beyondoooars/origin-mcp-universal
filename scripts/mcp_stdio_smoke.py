"""Smoke-test the real stdio MCP transport with the official Python client."""

from __future__ import annotations

import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main() -> int:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "origin_mcp_universal"],
        env=dict(os.environ),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = [t.name for t in tools.tools]
            print("TOOLS", len(names), names)
            assert len(names) == 12 and "origin_plot" in names
            assert all(t.annotations is not None and t.annotations.openWorldHint is False for t in tools.tools)

            help_result = await session.call_tool("origin_help", {"topic": "workflow"})
            assert help_result.isError is False
            help_payload = json.loads(help_result.content[0].text)
            assert help_payload["ok"] is True
            print("HELP ok:", help_payload["data"]["topic"])

            err_result = await session.call_tool("origin_help", {"topic": "nope"})
            assert err_result.isError is True
            err_payload = json.loads(err_result.content[0].text)
            assert err_payload["ok"] is False and err_payload["error"]["code"] == "unknown_help_topic"
            print("ERROR isError=True ok:", err_payload["error"]["code"])

            status_result = await session.call_tool("origin_status", {})
            assert status_result.isError is False
            status_payload = json.loads(status_result.content[0].text)
            assert status_payload["ok"] is True, status_payload
            print("STATUS", status_payload["data"].get("origin_version"), "graphs=", [g["name"] for g in status_payload["data"].get("graphs", [])], "workbooks=", [b["name"] for b in status_payload["data"].get("workbooks", [])])

            if any(g["name"] == "Graph1" for g in status_payload["data"].get("graphs", [])):
                view_result = await session.call_tool("origin_view_graph", {"graph": "Graph1", "width": 600})
                assert view_result.isError is False
                kinds = [getattr(c, "type", type(c).__name__) for c in view_result.content]
                print("VIEW content kinds", kinds)
                assert "image" in kinds, kinds
                text_block = next(c for c in view_result.content if getattr(c, "type", "") == "text")
                view_payload = json.loads(text_block.text)
                assert view_payload["ok"] is True and view_payload["data"]["verified"] is True
                print("VIEW ok:", view_payload["data"]["width"], view_payload["data"]["height"], "image attached")

                inspect_result = await session.call_tool("origin_inspect_graph", {"graph": "Graph1"})
                assert inspect_result.isError is False
                inspect_payload = json.loads(inspect_result.content[0].text)
                print("INSPECT ok=", inspect_payload.get("ok"), "plot_count=", inspect_payload.get("data", {}).get("layers", [{}])[0].get("plot_count"), "warnings=", inspect_payload.get("data", {}).get("warnings"))
                assert inspect_payload["ok"] is True
            else:
                print("VIEW/INSPECT skipped: Graph1 not currently open in Origin")
    print("STDIO_MCP_SMOKE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
