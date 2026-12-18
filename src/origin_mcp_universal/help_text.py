"""Static help returned by the origin_help tool (no connection, no side effects)."""

from __future__ import annotations

from . import __version__

TOPICS: dict[str, str] = {
    "overview": (
        f"Origin MCP Universal (v{__version__}) drives a local Origin 2026b on Windows. "
        "Typical flow: origin_import_table -> origin_inspect_worksheet -> origin_plot "
        "-> origin_inspect_graph -> origin_style_graph/origin_style_plot -> origin_view_graph "
        "-> origin_export_graph -> origin_save_project. "
        "Pass absolute file paths. Start with origin_status to check the connection."
    ),
    "workflow": (
        "1) origin_status: confirm Origin is connected. 2) origin_import_table(path=r'D:\\Data\\sample.csv', book_name='MyData'): "
        "imports numeric/text columns as a new workbook. 3) origin_inspect_worksheet(workbook, sheet) to see column names and a preview. "
        "4) origin_plot(workbook='Book1', sheet='Sheet1', x_column='Time', y_column='Signal', plot_type='line_symbol', graph_name='My Plot'): "
        "creates a graph. 5) origin_view_graph(graph='Graph1') to look at the PNG. "
        "6) origin_style_graph(...) / origin_style_plot(...) to adjust labels, limits, legend, color, line width, symbol size. "
        "7) origin_export_graph(graph='Graph1', file_path=r'D:\\Data\\figure.png', width=1200) and origin_save_project(file_path=r'D:\\Data\\work.opju'). "
        "Use the short graph name returned by origin_plot (often Graph1, Graph2, ...); a long name is also accepted when unique."
    ),
    "plotting": (
        "plot_type values: line, scatter, line_symbol, column. x_column/y_column accept a 0-based column index or a column name. "
        "Use origin_add_plot to add another curve to an existing graph. Calling origin_plot with an existing graph_name is an error "
        "unless replace=true (which deletes the existing graph). A layer has 0-based plot indices, in the order shown by origin_inspect_graph."
    ),
    "styling": (
        "origin_style_graph changes axis titles, x/y limits, linear/log10 scale and legend visibility for layer 0. "
        "origin_style_plot changes one plot's color (#RRGGBB, #RGB or an Origin color name such as Navy), line width and symbol size (0-based plot index). "
        "Both tools read every requested value back; a mismatch returns style_not_applied with the differing fields, never ok:true. "
        "After styling, call origin_view_graph to visually check the result; the snapshot is also returned by the style tool."
    ),
    "troubleshooting": (
        "If a call reports origin_timeout, check Origin for a modal dialog and do not blindly retry a write; details.running_job names the call still running. "
        "style_not_applied means Origin did not keep some requested values (details.mismatches; for axis limits also details.axis_rescale). "
        "plot_metadata_unavailable means Origin reported more curves than it returned as objects (inspect_graph shows plot_count vs enumerated_plot_count); "
        "the graph can still be viewed/exported/saved; save, reopen the project in Origin, then retry styling. "
        "origin_save_project works like Save As: the open project is then associated with the saved file. "
        "Use origin_status to see what graphs and workbooks exist. Only absolute paths are accepted. "
        "If ORIGIN_MCP_ALLOWED_ROOTS is set, files must be inside one of those directories. "
        "Known limits: Windows + licensed Origin 2026b only was live-tested; numeric columns are required for plotting; "
        "no MCP resources/prompts are exposed (use this tool and the separate Skill)."
    ),
}


def help_payload(topic: str = "overview") -> dict:
    key = (topic or "overview").strip().lower()
    if key not in TOPICS:
        from .errors import ToolError
        raise ToolError("unknown_help_topic", f"未知帮助主题：{topic!r}", recoverable=True, details={"topics": list(TOPICS)})
    return {"topic": key, "text": TOPICS[key], "topics": list(TOPICS)}
