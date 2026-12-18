"""FastMCP server exposing the Origin MCP Universal v0.1 tools."""

from __future__ import annotations

import atexit
import functools
import logging
from typing import Any, Literal

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.utilities.types import Image
from mcp.types import TextContent

from .config import configure_logging
from .engine import PLOT_TYPE_CODES
from .envelope import dumps, error_envelope, ok_envelope
from .errors import ToolError
from .service import OriginService

LOG = logging.getLogger(__name__)

mcp = FastMCP(
    "origin-plot",
    instructions=(
        "Local OriginLab Origin plotting MCP for Windows. Call origin_status first; "
        "call origin_help for the workflow. Paths are absolute. Never treat a failed "
        "verification as success: check the ok/data fields. Origin state is the source of truth."
    ),
)

_SERVICE: OriginService | None = None
_ATEXIT_REGISTERED = False


def get_service() -> OriginService:
    global _SERVICE, _ATEXIT_REGISTERED
    if _SERVICE is None:
        configure_logging()
        _SERVICE = OriginService()
        if not _ATEXIT_REGISTERED:
            atexit.register(close_service)
            _ATEXIT_REGISTERED = True
    return _SERVICE


def close_service() -> None:
    global _SERVICE
    svc = _SERVICE
    _SERVICE = None
    if svc is not None:
        try:
            svc.close()
        except Exception:
            LOG.debug("service close failed", exc_info=True)


def _success_text(data: dict[str, Any]) -> str:
    if isinstance(data, dict) and "warnings" in data:
        warnings = data.get("warnings")
        payload = {k: v for k, v in data.items() if k != "warnings"}
        return dumps(ok_envelope(payload, warnings=warnings))
    return dumps(ok_envelope(data))


def _call_text(fn, *args, **kwargs) -> str:
    try:
        data = fn(*args, **kwargs)
        return _success_text(data)
    except ToolError as exc:
        return dumps(error_envelope(exc))
    except Exception as exc:  # defensive boundary: tools return structured errors, never crash the server
        LOG.exception("unexpected tool failure")
        err = ToolError(
            "internal_error",
            f"工具内部错误：{type(exc).__name__}: {exc}",
            recoverable=False,
            next_actions=["查看 origin-mcp-universal 的日志；如可重试，先调用 origin_status。"],
        )
        return dumps(error_envelope(err))


async def _run_text(fn, *args, **kwargs) -> str:
    """Run a blocking service call in a worker thread so the MCP event loop stays responsive.

    Origin calls themselves are still serialized by SerialWorker; this only keeps the
    stdio session able to receive other requests, pings and cancellations meanwhile.
    """
    return await anyio.to_thread.run_sync(functools.partial(_call_text, fn, *args, **kwargs))


PLOT_TYPES = Literal["line", "scatter", "line_symbol", "column"]


@mcp.tool()
async def origin_help(topic: str = "overview") -> str:
    """Get the Origin MCP usage guide (调用前帮助/工作流).

    Topics: overview (default), workflow, plotting, styling, troubleshooting.
    This tool never connects to Origin. It summarizes the recommended chain:
    import -> inspect worksheet -> plot -> inspect/style -> view -> export -> save OPJU.
    Use this for 中文: Origin 绘图、画图、折线图、散点图、柱状图、导出图片、保存工程.
    """
    return await _run_text(get_service().help, topic)


@mcp.tool()
async def origin_status() -> str:
    """Connect/check local Origin and return observed state: version, visible flag,
    workbooks (short and long names), sheet names, graphs and their layer counts.

    Use first to diagnose: Origin 状态、版本、已打开的工作簿和图、连接诊断.
    This may launch Origin if it is not running and makes Origin visible.
    Read-only with respect to worksheets and graphs.
    """
    return await _run_text(get_service().status)


@mcp.tool()
async def origin_import_table(
    path: str,
    book_name: str | None = None,
    excel_sheet: str | int | None = None,
    delimiter: str | None = None,
    preview_rows: int = 5,
) -> str:
    """Import a local CSV/TSV/TXT/DAT/XLSX/XLS table into a NEW Origin workbook and
    return read-back shape, column metadata and a small preview.

    path must be an absolute file path. The first row is a header; numeric columns
    get X (first numeric column) and Y designations. book_name defaults to the file
    stem; an existing workbook name is rejected. excel_sheet picks an Excel sheet.
    Keywords: 导入 CSV Excel 表格 数据 worksheet 工作表; 绘图前准备.
    """
    return await _run_text(
        get_service().import_table,
        path,
        book_name=book_name,
        excel_sheet=excel_sheet,
        delimiter=delimiter,
        preview_rows=preview_rows,
    )


@mcp.tool()
async def origin_inspect_worksheet(workbook: str, sheet: str | None = None, preview_rows: int = 8) -> str:
    """Read back a worksheet's shape, column names, units, numeric summaries,
    non-empty counts and a few sample rows from the live Origin project.

    workbook is the short or long workbook name. sheet defaults to the first sheet.
    Use the returned column names/indices in origin_plot. Keywords: 查看工作表、列信息、预览数据.
    """
    return await _run_text(get_service().inspect_worksheet, workbook, sheet=sheet, preview_rows=preview_rows)


@mcp.tool()
async def origin_plot(
    workbook: str,
    x_column: str | int,
    y_column: str | int,
    sheet: str | None = None,
    plot_type: PLOT_TYPES = "line",
    graph_name: str | None = None,
    replace: bool = False,
) -> str:
    """Create a new Origin graph from worksheet columns and return its read-back state.

    plot_type is line, scatter, line_symbol (line+symbol) or column. x_column/y_column
    accept 0-based indices or column names. graph_name is an optional long name.
    If a graph with that name exists the call errors unless replace=true (destructive):
    it deletes the old graph. Use origin_add_plot to add curves to an existing graph.
    Keywords: 画图 绘图 科研作图 折线图 散点图 柱状图 create chart figure graph.
    """
    return await _run_text(
        get_service().plot,
        workbook,
        x_column,
        y_column,
        sheet=sheet,
        plot_type=plot_type,
        graph_name=graph_name,
        replace=replace,
    )


@mcp.tool()
async def origin_add_plot(
    graph: str,
    workbook: str,
    x_column: str | int,
    y_column: str | int,
    sheet: str | None = None,
    plot_type: PLOT_TYPES = "line",
) -> str:
    """Add another curve to an existing Origin graph layer and return the fresh snapshot.

    graph is the short name returned by origin_plot (or a unique long name).
    Columns are 0-based indices or names. Keywords: 添加曲线、多曲线、叠加图.
    """
    return await _run_text(
        get_service().add_plot,
        graph,
        workbook,
        x_column,
        y_column,
        sheet=sheet,
        plot_type=plot_type,
    )


@mcp.tool()
async def origin_inspect_graph(graph: str) -> str:
    """Read back a graph's layers, axis titles, scales, limits, rescale modes, legend
    presence and per-plot metadata (index, range, color, symbol size, line width).

    plot_count is the count Origin reports; enumerated_plot_count / plots_complete
    show whether every curve object could be read.
    Keywords: 查看图、图层、曲线、图表信息、inspect chart.
    """
    return await _run_text(get_service().inspect_graph, graph)


@mcp.tool()
async def origin_style_graph(
    graph: str,
    x_label: str | None = None,
    y_label: str | None = None,
    x_min: float | None = None,
    x_max: float | None = None,
    y_min: float | None = None,
    y_max: float | None = None,
    x_scale: str | None = None,
    y_scale: str | None = None,
    legend: bool | None = None,
) -> str:
    """Change layer-0 graph formatting: axis titles, limits, linear/log10 scales,
    and legend visibility. Omitted fields are unchanged. Returns the read-back snapshot.

    x_scale/y_scale: "linear" or "log10". legend: true refreshes/shows the legend,
    false hides it. Every requested field is read back from Origin; if any differs
    the call fails with style_not_applied (details list the mismatches) instead of ok.
    Keywords: 改样式 坐标轴 范围 对数轴 图例 标题.
    """
    return await _run_text(
        get_service().style_graph,
        graph,
        x_label=x_label,
        y_label=y_label,
        x_min=x_min,
        x_max=x_max,
        y_min=y_min,
        y_max=y_max,
        x_scale=x_scale,
        y_scale=y_scale,
        legend=legend,
    )


@mcp.tool()
async def origin_style_plot(
    graph: str,
    plot_index: int = 0,
    color: str | None = None,
    line_width: float | None = None,
    symbol_size: float | None = None,
) -> str:
    """Style one curve: color (#RRGGBB like #0072B2, #RGB, or an Origin color name
    such as Red/Navy/Dark Gray), line width and symbol size. plot_index is 0-based and
    matches the order in origin_inspect_graph. Values are read back; a mismatch fails
    with style_not_applied, and a failed write rolls back the fields already changed.
    Call origin_view_graph to visually verify.

    Keywords: 曲线颜色 线宽 符号大小 美化图表.
    """
    return await _run_text(
        get_service().style_plot,
        graph,
        plot_index=plot_index,
        color=color,
        line_width=line_width,
        symbol_size=symbol_size,
    )


@mcp.tool()
async def origin_export_graph(
    graph: str,
    file_path: str,
    fmt: Literal["png", "pdf", "svg"] = "png",
    width: int | None = None,
    overwrite: bool = False,
) -> str:
    """Export a graph to an absolute file path and verify the artifact.

    PNG (default width 1200 px) is verified by decoding the PNG and reading its
    pixel size; PDF/SVG are checked by their signature. width also sets the vector
    page size (SVG width attribute; PDF page at 300 dpi). The file extension must
    match fmt (it is added when missing). Paths containing % or $( are refused.
    Existing files are refused unless
    overwrite=true. Returns path, bytes, width/height and verified=true.
    Keywords: 导出 图片 保存图 PNG PDF SVG 出版级配图.
    """
    return await _run_text(
        get_service().export_graph,
        graph,
        file_path,
        fmt=fmt,
        width=width,
        overwrite=overwrite,
    )


@mcp.tool()
async def origin_view_graph(graph: str, width: int = 1200):
    """Render a graph to a temporary PNG and return it INLINE as an image, plus a
    JSON text block with its path and verified dimensions. Use this to inspect
    whether the figure really looks right before delivering it.

    Keywords: 看图 预览图 检查渲染 视觉效果 view preview chart image.
    """
    try:
        data, img_path = await anyio.to_thread.run_sync(functools.partial(get_service().view_graph, graph, width=width))
        text = TextContent(type="text", text=_success_text(data))
        image = Image(path=img_path)
        return [text, image]
    except ToolError as exc:
        return dumps(error_envelope(exc))
    except Exception as exc:
        LOG.exception("origin_view_graph failed")
        err = ToolError("internal_error", f"查看图失败：{type(exc).__name__}: {exc}", recoverable=False)
        return dumps(error_envelope(err))


@mcp.tool()
async def origin_save_project(file_path: str, overwrite: bool = False) -> str:
    """Save the current Origin project as an editable .opju file and verify the file
    was written (overwrites must change the file).

    file_path must be absolute (a .opju suffix is added when missing). Existing
    files are refused unless overwrite=true. Does not close Origin. Origin treats
    this as Save As: the open project is now associated with file_path
    (project_now_points_here=true), so later saves inside Origin go there.
    Keywords: 保存工程 可编辑 OPJU 项目.
    """
    return await _run_text(get_service().save_project, file_path, overwrite=overwrite)


def run_stdio() -> None:
    configure_logging()
    try:
        mcp.run()
    finally:
        close_service()


if __name__ == "__main__":
    run_stdio()
