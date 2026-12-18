"""Live acceptance for Origin MCP Universal v0.1.

Run only on Windows with Origin 2026b installed. It deliberately uses the service
layer directly in ONE process (same COM worker as the stdio MCP server).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from origin_mcp_universal.errors import ToolError
from origin_mcp_universal.service import OriginService

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "cache" / "acceptance_final"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%H%M%S")
    data_path = OUT / "iv.csv"
    data_path.write_text("Voltage,Current\n0.0,0.00\n0.5,0.48\n1.0,1.03\n1.5,1.52\n2.0,2.05\n2.5,2.54\n3.0,3.06\n", encoding="utf-8")
    png_path = OUT / "iv_curve.png"
    opju_path = OUT / "iv_curve.opju"
    for p in (png_path, opju_path):
        if p.exists():
            p.unlink()

    svc = OriginService()
    steps: list[dict] = []
    try:
        status = svc.status()
        assert status["connected"] is True, status
        assert status["origin_version"].startswith("10.350"), status["origin_version"]
        steps.append({"step": "status", "connected": status["connected"], "origin_version": status["origin_version"]})

        book = f"Acceptance{stamp}"
        imp = svc.import_table(str(data_path), book_name=book)
        assert imp["rows"] == 7 and imp["cols"] == 2, imp
        assert all(c["kind"] == "number" for c in imp["columns"])
        assert imp["workbook_long_name"] == book or imp["workbook"] == book
        steps.append({"step": "import", "workbook": imp["workbook"], "long_name": imp["workbook_long_name"], "rows": imp["rows"], "cols": imp["cols"]})

        inspect = svc.inspect_worksheet(imp["workbook"])
        assert inspect["rows"] == 7 and [c["name"] for c in inspect["columns"]] == ["Voltage", "Current"]
        assert inspect["columns"][1]["max"] == 3.06
        steps.append({"step": "inspect_worksheet", "names": [c["name"] for c in inspect["columns"]]})

        plotted = svc.plot(
            workbook=imp["workbook"], x_column="Voltage", y_column="Current",
            plot_type="line_symbol", graph_name=f"IV Curve {stamp}",
        )
        assert plotted["layers"][0]["plot_count"] == 1, plotted
        graph = plotted["graph"]
        steps.append({"step": "plot", "graph": graph, "plot_count": plotted["layers"][0]["plot_count"], "plot_index": plotted.get("plot_index")})

        graph_info = svc.inspect_graph(graph)
        assert graph_info["layers"][0]["plot_count"] == 1
        assert graph_info["layers"][0]["plots"][0]["color"].startswith("#")
        steps.append({"step": "inspect_graph", "plot_count": graph_info["layers"][0]["plot_count"]})

        styled = svc.style_graph(
            graph, x_label="Voltage (V)", y_label="Current (A)",
            x_min=0, x_max=3, y_min=0, y_max=3.5, legend=True,
        )
        layer = styled["layers"][0]
        assert layer["x_title"] == "Voltage (V)" and layer["y_title"] == "Current (A)", layer
        assert layer["x_limits"][:2] == [0.0, 3.0], layer["x_limits"]
        assert layer["y_limits"][:2] == [0.0, 3.5], layer["y_limits"]
        steps.append({"step": "style_graph", "x_title": layer["x_title"], "y_title": layer["y_title"], "x_limits": layer["x_limits"], "y_limits": layer["y_limits"]})

        styled_plot = svc.style_plot(graph, 0, color="#0072B2", line_width=2.0, symbol_size=7.5)
        plot = styled_plot["layers"][0]["plots"][0]
        assert plot["color"].lower() == "#0072b2", plot
        assert plot["symbol_size"] == 7.5, plot
        assert abs(plot["line_width"] - 2.0) < 0.01, plot
        steps.append({"step": "style_plot", "color": plot["color"], "symbol_size": plot["symbol_size"], "line_width": plot["line_width"]})

        view_meta, view_path = svc.view_graph(graph, width=900)
        assert Path(view_path).exists() and view_meta["verified"] is True and view_meta["width"] == 900
        steps.append({"step": "view_graph", "image_path": view_path, "width": view_meta["width"], "height": view_meta["height"]})

        exported = svc.export_graph(graph, str(png_path), fmt="png", width=1200)
        assert exported["verified"] is True and exported["width"] == 1200 and exported["height"] > 0
        assert png_path.exists() and png_path.stat().st_size == exported["bytes"]
        steps.append({"step": "export_graph", "path": str(png_path), "bytes": exported["bytes"], "width": exported["width"], "height": exported["height"]})

        saved = svc.save_project(str(opju_path))
        assert saved["verified"] is True and opju_path.exists() and opju_path.stat().st_size > 0
        steps.append({"step": "save_project", "path": str(opju_path), "bytes": saved["bytes"]})

        # Structured error path: missing workbook must be an actionable error, not a hang.
        try:
            svc.inspect_worksheet("__missing_workbook__")
            raise AssertionError("expected workbook_not_found")
        except ToolError as exc:
            assert exc.code == "workbook_not_found" and exc.recoverable
            steps.append({"step": "error_path", "code": exc.code, "recoverable": exc.recoverable})

        # Existing output guard.
        try:
            svc.export_graph(graph, str(png_path), fmt="png", width=1200)
            raise AssertionError("expected file_exists")
        except ToolError as exc:
            assert exc.code == "file_exists"
            steps.append({"step": "overwrite_guard", "code": exc.code})

        summary = {"ok": True, "steps": steps, "graph": graph, "workbook": imp["workbook"]}
        (OUT / "acceptance_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    finally:
        svc.close()


if __name__ == "__main__":
    raise SystemExit(main())
