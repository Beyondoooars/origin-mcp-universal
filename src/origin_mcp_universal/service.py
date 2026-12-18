"""High-level tool operations: validation, file IO, and worker dispatch."""

from __future__ import annotations

import logging
import math
import os
import platform
import re
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__
from .config import call_timeout_s, preview_dir, preview_keep_count, prune_preview_dir
from .data_io import load_table, table_values
from .engine import OriginEngine, PLOT_TYPE_CODES
from .errors import ToolError
from .help_text import help_payload
from .paths import allowed_roots, ensure_absent_or_overwrite, input_path, output_path
from .worker import SerialWorker

LOG = logging.getLogger(__name__)

PLOT_ALIASES = {
    "line": "line",
    "scatter": "scatter",
    "line_symbol": "line_symbol",
    "linesymbol": "line_symbol",
    "line+symbol": "line_symbol",
    "line-symbol": "line_symbol",
    "line_symbols": "line_symbol",
    "column": "column",
    "bar": "column",
}
EXPORT_FORMATS = ("png", "pdf", "svg")
# Origin exports through a LabTalk X-Function command line; these sequences would be
# substituted by LabTalk inside the quoted path, so such paths are refused up front.
LABTALK_UNSAFE_PATH_PARTS = ("%", "$(")


def _require_labtalk_safe_path(path: Path) -> None:
    text = str(path)
    bad = [part for part in LABTALK_UNSAFE_PATH_PARTS if part in text]
    if bad:
        raise ToolError(
            "unsupported_path_character",
            f"导出路径中含有 Origin 导出命令会做替换的字符 {bad}，无法可靠导出。",
            recoverable=True,
            next_actions=["换一个不含 % 或 $( 的目录/文件名。"],
            details={"path": text},
        )


def _require_finite(name: str, value: float | None) -> None:
    if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value))):
        raise ToolError("invalid_argument", f"{name} 必须是有限数字。", recoverable=True)


def _require_positive(name: str, value: float | None) -> None:
    _require_finite(name, value)
    if value is not None and value <= 0:
        raise ToolError("invalid_argument", f"{name} 必须大于 0。", recoverable=True)


class OriginService:
    def __init__(self) -> None:
        self.worker = SerialWorker()
        self.engine = OriginEngine()
        self._closed = False

    def _call(self, fn, timeout_s: float | None = None, label: str = "") -> Any:
        engine = self.engine

        def run() -> Any:
            engine.pop_notices()  # drop anything left over from an earlier failed call
            try:
                value = fn()
            except ToolError as exc:
                notices = engine.pop_notices()
                if notices:
                    exc.details = {**(exc.details or {}), "notices": notices}
                raise
            notices = engine.pop_notices()
            if notices and isinstance(value, dict):
                value.setdefault("warnings", []).extend(notices)
            return value

        return self.worker.call(run, timeout_s=timeout_s or call_timeout_s(), label=label)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.worker.shutdown(detach=self.engine.detach, timeout_s=5.0)

    # ------------------------------------------------------------------ meta

    def status(self) -> dict[str, Any]:
        data = self._call(self.engine.get_status, label="origin_status")
        data.update({
            "server": "origin-mcp-universal",
            "server_version": __version__,
            "python_version": sys.version.split()[0],
            "platform": platform.platform(),
            "call_timeout_seconds": call_timeout_s(),
            "preview_keep_count": preview_keep_count(),
            "allowed_roots": [str(p) for p in allowed_roots()],
            "abandoned_lock_count": self.worker.abandoned_count,
        })
        return data

    def help(self, topic: str = "overview") -> dict[str, Any]:
        return help_payload(topic)

    # ------------------------------------------------------------------ data

    def import_table(
        self,
        path: str,
        book_name: str | None = None,
        excel_sheet: str | int | None = None,
        delimiter: str | None = None,
        preview_rows: int = 5,
    ) -> dict[str, Any]:
        p = input_path(path)
        df, warnings = load_table(p, excel_sheet=excel_sheet, delimiter=delimiter)
        name = (book_name or p.stem or "ImportedData").strip()
        if not name:
            name = "ImportedData"
        if len(name) > 80:
            warnings.append(f"工作簿名超过 80 个字符，已截短为 {name[:80]!r}。")
            name = name[:80]
        values = table_values(df)
        import pandas as pd
        numeric = [bool(pd.api.types.is_numeric_dtype(df[c])) for c in df.columns]
        data = self._call(lambda: self.engine.import_table(
            book_name=name, columns=[str(c) for c in df.columns], values=values, numeric=numeric, preview_rows=preview_rows,
        ), label="origin_import_table")
        data["source_path"] = str(p)
        if warnings:
            data.setdefault("warnings", []).extend(warnings)
        return data

    def inspect_worksheet(self, workbook: str, sheet: str | None = None, preview_rows: int = 8) -> dict[str, Any]:
        if preview_rows < 0 or preview_rows > 20:
            raise ToolError("invalid_argument", "preview_rows 必须在 0 到 20 之间。", recoverable=True)
        return self._call(lambda: self.engine.inspect_worksheet(workbook, sheet, preview_rows), label="origin_inspect_worksheet")

    # ------------------------------------------------------------------ graphs

    def _canonical_plot_type(self, plot_type: str) -> str:
        key = (plot_type or "line").strip().lower()
        canonical = PLOT_ALIASES.get(key)
        if canonical is None:
            raise ToolError("invalid_plot_type", f"不支持的图型 {plot_type!r}。", recoverable=True, next_actions=["使用 line、scatter、line_symbol 或 column。"] )
        return canonical

    def plot(
        self,
        workbook: str,
        x_column: str | int,
        y_column: str | int,
        sheet: str | None = None,
        plot_type: str = "line",
        graph_name: str | None = None,
        replace: bool = False,
    ) -> dict[str, Any]:
        canonical = self._canonical_plot_type(plot_type)
        if replace and not graph_name:
            raise ToolError("invalid_argument", "replace=true 时必须给出 graph_name。", recoverable=True)
        return self._call(lambda: self.engine.create_plot(
            workbook=workbook, sheet=sheet, x_column=x_column, y_column=y_column,
            plot_type=canonical, graph_name=(graph_name or None), replace=bool(replace), layer_index=0,
        ), label="origin_plot")

    def add_plot(
        self,
        graph: str,
        workbook: str,
        x_column: str | int,
        y_column: str | int,
        sheet: str | None = None,
        plot_type: str = "line",
    ) -> dict[str, Any]:
        canonical = self._canonical_plot_type(plot_type)
        return self._call(lambda: self.engine.add_plot(
            graph=graph, workbook=workbook, sheet=sheet, x_column=x_column, y_column=y_column,
            plot_type=canonical, layer_index=0,
        ), label="origin_add_plot")

    def inspect_graph(self, graph: str) -> dict[str, Any]:
        return self._call(lambda: self.engine.inspect_graph(graph), label="origin_inspect_graph")

    def style_graph(
        self,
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
    ) -> dict[str, Any]:
        if not any(v is not None for v in (x_label, y_label, x_min, x_max, y_min, y_max, x_scale, y_scale, legend)):
            raise ToolError("empty_request", "至少提供一个要修改的样式字段。", recoverable=True)
        for n, v in (("x_min", x_min), ("x_max", x_max), ("y_min", y_min), ("y_max", y_max)):
            _require_finite(n, v)
        if x_scale is not None:
            x_scale = x_scale.strip().lower()
            if x_scale not in ("linear", "log10"):
                raise ToolError("invalid_axis_scale", "x_scale 只支持 linear 或 log10。", recoverable=True)
        if y_scale is not None:
            y_scale = y_scale.strip().lower()
            if y_scale not in ("linear", "log10"):
                raise ToolError("invalid_axis_scale", "y_scale 只支持 linear 或 log10。", recoverable=True)
        return self._call(lambda: self.engine.style_graph(
            graph=graph, x_label=x_label, y_label=y_label, x_min=x_min, x_max=x_max,
            y_min=y_min, y_max=y_max, x_scale=x_scale, y_scale=y_scale, legend=legend,
        ), label="origin_style_graph")

    def style_plot(
        self,
        graph: str,
        plot_index: int = 0,
        color: str | None = None,
        line_width: float | None = None,
        symbol_size: float | None = None,
    ) -> dict[str, Any]:
        if not any(v is not None for v in (color, line_width, symbol_size)):
            raise ToolError("empty_request", "至少提供 color、line_width 或 symbol_size 之一。", recoverable=True)
        _require_positive("line_width", line_width)
        _require_positive("symbol_size", symbol_size)
        return self._call(lambda: self.engine.style_plot(
            graph=graph, plot_index=int(plot_index), color=color, line_width=line_width, symbol_size=symbol_size,
        ), label="origin_style_plot")

    # ------------------------------------------------------------------ export/save

    def export_graph(self, graph: str, file_path: str, fmt: str = "png", width: int | None = None, overwrite: bool = False) -> dict[str, Any]:
        fmt = (fmt or "png").strip().lower()
        if fmt not in EXPORT_FORMATS:
            raise ToolError("invalid_export_format", f"不支持的导出格式 {fmt!r}。", recoverable=True, details={"supported": list(EXPORT_FORMATS)})
        if width is not None and (not isinstance(width, int) or width < 50 or width > 10000):
            raise ToolError("invalid_argument", "width 必须是 50 到 10000 之间的整数像素值。", recoverable=True)
        if fmt == "png" and width is None:
            width = 1200
        path = output_path(file_path, "." + fmt)
        _require_labtalk_safe_path(path)
        ensure_absent_or_overwrite(path, overwrite)
        return self._call(lambda: self.engine.export_graph(
            graph=graph, file_path=str(path), fmt=fmt, width=width, overwrite=bool(overwrite),
        ), label="origin_export_graph")

    def view_graph(self, graph: str, width: int = 1200) -> tuple[dict[str, Any], str]:
        if width < 50 or width > 4000:
            raise ToolError("invalid_argument", "width 必须在 50 到 4000 之间。", recoverable=True)
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", graph).strip("._") or "graph"
        path = preview_dir() / f"{safe}_{int(time.time() * 1000)}.png"
        _require_labtalk_safe_path(path)
        info = self._call(lambda: self.engine.export_graph(
            graph=graph, file_path=str(path), fmt="png", width=int(width), overwrite=True,
        ), label="origin_view_graph")
        prune_preview_dir(directory=path.parent)
        info["image_attached"] = True
        return info, str(path)

    def save_project(self, file_path: str, overwrite: bool = False) -> dict[str, Any]:
        path = output_path(file_path, ".opju")
        ensure_absent_or_overwrite(path, overwrite)
        return self._call(lambda: self.engine.save_project(file_path=str(path)), label="origin_save_project")
