"""Origin COM backend built on the official originpro package.

Every method here runs on the process-wide SerialWorker thread. The engine never
stores business state: worksheet and graph facts are always read back from the
live Origin project.
"""

from __future__ import annotations

import logging
import math
import re
import time
from pathlib import Path
from typing import Any

from .errors import ToolError

LOG = logging.getLogger(__name__)

PLOT_TYPE_CODES = {
    "line": "l",
    "scatter": "s",
    "line_symbol": "y",
    "column": "c",
}
SCALE_NAMES = {"linear", "log10"}
SCALE_CODES = {"linear": 1, "log10": 2}
AXIS_TITLE_LABELS = {"x": "xb", "y": "yl"}
STATUS_LIST_LIMIT = 30
_HEX_COLOR = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
# Origin's built-in color names (originpro.utils.ocolor docstring), resolved here so a
# user string never reaches the LabTalk color() expression that ocolor(str) builds.
NAMED_COLORS: dict[str, tuple[int, int, int]] = {
    "black": (0, 0, 0), "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255),
    "cyan": (0, 255, 255), "magenta": (255, 0, 255), "yellow": (255, 255, 0),
    "dark yellow": (128, 128, 0), "navy": (0, 0, 128), "purple": (128, 0, 128),
    "wine": (128, 0, 0), "olive": (0, 128, 0), "dark cyan": (0, 128, 128), "royal": (0, 0, 160),
    "orange": (255, 128, 0), "violet": (128, 0, 255), "pink": (255, 0, 128), "white": (255, 255, 255),
    "lt gray": (192, 192, 192), "gray": (128, 128, 128), "lt yellow": (255, 255, 128),
    "lt cyan": (128, 255, 255), "lt magenta": (255, 128, 255), "dark gray": (64, 64, 64),
}


def _case(value: str | None) -> str:
    return (value or "").casefold()


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return True
    if isinstance(value, str) and value == "":
        return True
    return False


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _close(a: Any, b: Any, rel: float = 1e-6, abs_tol: float = 1e-9) -> bool:
    try:
        fa, fb = float(a), float(b)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(fa) and math.isfinite(fb)):
        return False
    return abs(fa - fb) <= abs_tol + rel * max(abs(fa), abs(fb))


def _hex_color(value: str | None) -> str | None:
    """Normalise #RGB / #RRGGBB to lower-case #rrggbb; None for other color forms."""
    if not isinstance(value, str):
        return None
    m = _HEX_COLOR.match(value.strip())
    if not m:
        return None
    digits = m.group(1).lower()
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return "#" + digits


def _exc_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def _parse_color(value: str) -> tuple[int, int, int]:
    """#RGB / #RRGGBB or an Origin color name -> (r, g, b); anything else is rejected."""
    hex_value = _hex_color(value)
    if hex_value is not None:
        return tuple(int(hex_value[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]
    if isinstance(value, str) and value.strip().casefold() in NAMED_COLORS:
        return NAMED_COLORS[value.strip().casefold()]
    raise ToolError(
        "invalid_color",
        f"无法识别颜色 {value!r}。",
        recoverable=True,
        next_actions=["使用 #RRGGBB（如 #0072B2）、#RGB，或 Origin 内置颜色名（如 Red、Navy、Dark Gray）。"],
        details={"named_colors": sorted(NAMED_COLORS)},
    )


class OriginEngine:
    """Stateful only in its worker-local originpro module reference."""

    def __init__(self) -> None:
        self._op: Any = None
        self.reconnects = 0
        self._notices: list[str] = []

    # ------------------------------------------------------------------ lifecycle

    def pop_notices(self) -> list[str]:
        notices, self._notices = self._notices, []
        return notices

    def connect(self) -> Any:
        op = self._op
        if op is not None:
            try:
                op.org_ver()  # cheap round trip; fails when the Origin server went away
                return op
            except Exception as exc:
                LOG.warning("cached Origin connection failed a health check; re-attaching", exc_info=True)
                self._notices.append(
                    f"与 Origin 的旧连接已失效（{type(exc).__name__}），本次已重新连接。之前读到的工作簿/图名请以本次结果为准。"
                )
                self.detach()
                self.reconnects += 1
        try:
            op = self._load_originpro()
            op.attach()
            op.set_show(True)
        except Exception as exc:
            raise ToolError(
                "origin_connect_failed",
                f"无法连接本机 Origin：{exc}",
                recoverable=True,
                next_actions=[
                    "确认 Origin 2026b 已安装且能正常启动。",
                    "先手动打开 Origin 并确认没有阻塞弹窗，再重试 origin_status。",
                ],
                details={"exception_type": type(exc).__name__},
            ) from exc
        self._op = op
        return op

    @staticmethod
    def _load_originpro() -> Any:
        import originpro  # imported on the worker thread only

        return originpro

    def detach(self) -> None:
        if self._op is None:
            return
        op = self._op
        self._op = None
        try:
            op.detach()
        except Exception:
            LOG.debug("originpro detach failed", exc_info=True)

    # ------------------------------------------------------------------ discovery helpers

    @staticmethod
    def _pages(op: Any, kind: str, what: str) -> list[Any]:
        try:
            return list(op.pages(kind))
        except Exception as exc:
            LOG.warning("failed to enumerate %s", what, exc_info=True)
            raise ToolError(
                "origin_read_failed",
                f"无法从 Origin 列出{what}：{_exc_text(exc)}",
                recoverable=True,
                next_actions=["检查 Origin 是否仍在运行、是否有弹窗，然后重试 origin_status。"],
                details={"exception_type": type(exc).__name__},
            ) from exc

    def _books(self, op: Any) -> list[Any]:
        return self._pages(op, "w", "工作簿")

    def _graphs(self, op: Any) -> list[Any]:
        return self._pages(op, "g", "图")

    def _book_brief(self, book: Any) -> dict[str, Any]:
        try:
            sheets = [s.name for s in book]
        except Exception:
            sheets = []
        return {
            "name": _clean_text(book.name),
            "long_name": _clean_text(book.lname),
            "sheets": sheets[:20],
        }

    def _graph_brief(self, graph: Any) -> dict[str, Any]:
        try:
            n_layers = int(len(graph))
        except Exception:
            n_layers = 0
        return {
            "name": _clean_text(graph.name),
            "long_name": _clean_text(graph.lname),
            "layers": n_layers,
        }

    def _book_names(self, op: Any) -> list[str]:
        return [_clean_text(b.name) or _clean_text(b.lname) for b in self._books(op)]

    def _graph_names(self, op: Any) -> list[str]:
        return [_clean_text(g.name) for g in self._graphs(op)]

    def _find_book(self, name: str) -> Any:
        op = self.connect()
        books = self._books(op)
        wanted = _case(name)
        for b in books:
            if _case(b.name) == wanted:
                return b
        matches = [b for b in books if _case(b.lname) == wanted]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ToolError(
                "ambiguous_workbook",
                f"有多个工作簿的长名称都是 {name!r}，请改用短名称。",
                recoverable=True,
                next_actions=["调用 origin_status 查看工作簿的短名称。"],
                details={"candidates": [self._book_brief(b) for b in matches]},
            )
        raise ToolError(
            "workbook_not_found",
            f"找不到工作簿 {name!r}。",
            recoverable=True,
            next_actions=["检查名称，或用 origin_status 查看当前工程的工作簿。"],
            details={"available_workbooks": [_clean_text(b.name) or _clean_text(b.lname) for b in books][:30]},
        )

    def _find_sheet(self, workbook_name: str, sheet_name: str | None = None) -> Any:
        book = self._find_book(workbook_name)
        try:
            sheets = list(book)
        except Exception as exc:
            raise ToolError("sheet_lookup_failed", f"无法列举工作簿 {workbook_name!r} 的工作表：{exc}", recoverable=True) from exc
        if not sheets:
            raise ToolError("worksheet_not_found", f"工作簿 {workbook_name!r} 中没有工作表。", recoverable=True)
        if sheet_name is None or str(sheet_name).strip() == "":
            return sheets[0]
        wanted = _case(str(sheet_name))
        for s in sheets:
            if _case(s.name) == wanted:
                return s
        matches = [s for s in sheets if _case(s.lname) == wanted]
        if len(matches) == 1:
            return matches[0]
        raise ToolError(
            "worksheet_not_found",
            f"工作簿 {workbook_name!r} 中找不到工作表 {sheet_name!r}。",
            recoverable=True,
            next_actions=["如果不指定 sheet，默认使用第一个工作表。"],
            details={"available_sheets": [_clean_text(s.name) for s in sheets]},
        )

    def _find_graph(self, graph_name: str) -> Any:
        op = self.connect()
        graphs = self._graphs(op)
        wanted = _case(graph_name)
        for g in graphs:
            if _case(g.name) == wanted:
                return g
        matches = [g for g in graphs if _case(g.lname) == wanted]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ToolError(
                "ambiguous_graph",
                f"有多个图的长名称都是 {graph_name!r}，请改用短名称。",
                recoverable=True,
                next_actions=["调用 origin_status 查看图的短名称。"],
                details={"candidates": [g.name for g in matches]},
            )
        raise ToolError(
            "graph_not_found",
            f"找不到图 {graph_name!r}。",
            recoverable=True,
            next_actions=["用 origin_status 查看当前工程的图，或先用 origin_plot 创建图。"],
            details={"available_graphs": [_clean_text(g.name) for g in graphs][:30]},
        )

    def _graph_exists(self, short_name: str) -> bool:
        op = self.connect()
        wanted = _case(short_name)
        return any(_case(g.name) == wanted for g in self._graphs(op))

    @staticmethod
    def _get_layer(graph: Any, layer_index: int = 0) -> Any:
        try:
            n = int(len(graph))
        except Exception:
            n = 0
        if layer_index < 0 or layer_index >= n:
            raise ToolError(
                "layer_not_found",
                f"图 {graph.name!r} 没有第 {layer_index} 层（共 {n} 层，0 起始）。",
                recoverable=True,
                details={"layers": n},
            )
        return graph[layer_index]

    @staticmethod
    def _destroy_quietly(page: Any) -> bool:
        if page is None:
            return False
        try:
            page.destroy()
            return True
        except Exception:
            LOG.warning("failed to remove a partially created Origin page", exc_info=True)
            return False

    @staticmethod
    def _project_info(op: Any) -> dict[str, Any]:
        info: dict[str, Any] = {}
        for key, var in (("project_folder", "%X"), ("project_name", "%G")):
            try:
                value = _clean_text(op.get_lt_str(var)).strip()
            except Exception:
                LOG.debug("reading %s failed", var, exc_info=True)
                continue
            if value:
                info[key] = value
        return info

    # ------------------------------------------------------------------ read helpers

    def _column_names(self, wks: Any) -> tuple[list[str], list[str]]:
        try:
            longs = [_clean_text(x) for x in (wks.get_labels("L") or [])]
        except Exception:
            longs = []
        try:
            shorts = [_clean_text(x) for x in (wks.get_labels("G") or [])]
        except Exception:
            shorts = []
        n = int(wks.cols)
        longs = (longs + [""] * n)[:n]
        shorts = (shorts + [""] * n)[:n]
        return longs, shorts

    def _resolve_column(self, wks: Any, column: str | int) -> int:
        n = int(wks.cols)
        if isinstance(column, bool):
            raise ToolError("invalid_column", "column 必须是 0 起始的列号或列名。", recoverable=True)
        if isinstance(column, int):
            idx = column
        else:
            target = _case(str(column).strip())
            longs, shorts = self._column_names(wks)
            found = [i for i, nme in enumerate(longs) if _case(nme) == target and target]
            if len(found) > 1:
                raise ToolError("ambiguous_column", f"多个列的名称都是 {column!r}。", recoverable=True)
            if not found:
                found = [i for i, nme in enumerate(shorts) if _case(nme) == target and target]
            if found:
                idx = found[0]
            else:
                try:
                    lt = int(wks.lt_col_index(str(column)))
                except Exception:
                    lt = 0
                idx = lt - 1 if lt > 0 else -1
        if idx < 0 or idx >= n:
            longs, shorts = self._column_names(wks)
            raise ToolError(
                "column_not_found",
                f"找不到列 {column!r}（可用列数 {n}）。",
                recoverable=True,
                next_actions=["使用 0 起始的列号，或传入 origin_inspect_worksheet 返回的列名。"],
                details={"available_columns": [{"index": i, "name": longs[i] or shorts[i]} for i in range(n)]},
            )
        return int(idx)

    def _column_snapshot(self, wks: Any, preview_rows: int) -> dict[str, Any]:
        ncols = int(wks.cols)
        rows = int(wks.rows)
        longs, shorts = self._column_names(wks)
        values: list[list[Any]] = []
        cols: list[dict[str, Any]] = []
        for i in range(ncols):
            try:
                vals = list(wks.to_list(i))
            except Exception as exc:
                vals = []
                LOG.debug("to_list failed for column %s: %s", i, exc)
            values.append(vals)
            numeric = [float(v) for v in vals if _finite_number(v)]
            nonempty = sum(1 for v in vals if not _is_missing(v))
            info: dict[str, Any] = {
                "index": i,
                "name": longs[i] or shorts[i] or f"Column{i + 1}",
                "short_name": shorts[i],
                "units": "",
                "kind": "number" if numeric else ("empty" if nonempty == 0 else "text"),
                "non_empty": nonempty,
            }
            try:
                info["units"] = _clean_text(wks.get_label(i, "U"))
                info["comment"] = _clean_text(wks.get_label(i, "C"))
            except Exception:
                pass
            if numeric:
                info["min"] = min(numeric)
                info["max"] = max(numeric)
            cols.append(info)
        nshow = max(0, min(int(preview_rows), rows, 20))
        preview: list[list[Any]] = []
        for r in range(nshow):
            preview.append([values[c][r] if r < len(values[c]) else None for c in range(ncols)])
        if nshow:
            for i in range(ncols):
                cols[i]["preview"] = values[i][:nshow]
        return {"rows": rows, "cols": ncols, "columns": cols, "preview": preview, "preview_rows": nshow}

    # ------------------------------------------------------------------ plot discovery

    @staticmethod
    def _plot_cls() -> Any:
        from originpro.graph import Plot

        return Plot

    def _item_fallback(self, gl: Any, declared: int) -> tuple[list[Any] | None, list[str]]:
        """Read plots one by one through DataPlots.Item when enumeration came back short.

        Every item must be a valid object whose own index matches its position and whose
        range is readable and unique; otherwise the fallback is rejected as a whole.
        """
        problems: list[str] = []
        try:
            plot_cls = self._plot_cls()
            coll = gl.obj.DataPlots
        except Exception as exc:
            return None, [f"DataPlots: {_exc_text(exc)}"]
        out: list[Any] = []
        seen: set[str] = set()
        for i in range(declared):
            try:
                item = coll.GetItem(i)
            except Exception as exc:
                problems.append(f"GetItem({i}): {_exc_text(exc)}")
                return None, problems
            if item is None:
                problems.append(f"GetItem({i}) 返回 None")
                return None, problems
            try:
                if not item.IsValid():
                    problems.append(f"GetItem({i}) 对象无效")
                    return None, problems
                p = plot_cls(item, gl.obj)
                idx = int(p.index())
                rng = _clean_text(p.lt_range())
            except Exception as exc:
                problems.append(f"GetItem({i}) 校验失败: {_exc_text(exc)}")
                return None, problems
            if idx != i or not rng or rng in seen:
                problems.append(f"GetItem({i}) 索引/范围不一致（index={idx}, range={rng!r}）")
                return None, problems
            seen.add(rng)
            out.append(p)
        return out, problems

    def _collect_plots(self, gl: Any) -> tuple[list[Any], dict[str, Any]]:
        meta: dict[str, Any] = {"declared_plot_count": None, "enumerated_plot_count": 0, "plot_source": "enumeration"}
        declared: int | None
        try:
            declared = int(gl.obj.DataPlots.GetCount())
            meta["declared_plot_count"] = declared
        except Exception as exc:
            declared = None
            meta["count_error"] = _exc_text(exc)
            LOG.warning("DataPlots.GetCount failed", exc_info=True)
        try:
            plots = list(gl.plot_list())
        except Exception as exc:
            plots = []
            meta["enumeration_error"] = _exc_text(exc)
            LOG.warning("plot_list enumeration failed", exc_info=True)
        meta["enumerated_plot_count"] = len(plots)
        if declared is not None and declared > len(plots):
            LOG.warning("DataPlots declared %s plots but enumeration returned %s", declared, len(plots))
            fallback, problems = self._item_fallback(gl, declared)
            if fallback is not None:
                plots = fallback
                meta["plot_source"] = "item_fallback"
            else:
                meta["fallback_problems"] = problems
        return plots, meta

    @staticmethod
    def _plot_info(p: Any, j: int) -> dict[str, Any]:
        info: dict[str, Any] = {"index": j}
        try:
            info["range"] = p.lt_range()
        except Exception:
            pass
        try:
            rgb = p.color
            info["color"] = "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in rgb[:3])
            info["color_rgb"] = list(rgb[:3])
        except Exception:
            pass
        for attr in ("symbol_size", "symbol_kind"):
            try:
                info[attr] = getattr(p, attr)
            except Exception:
                pass
        try:
            info["line_width"] = p.get_float("line.width")
        except Exception:
            pass
        return info

    def _graph_snapshot(self, graph: Any, preview_only: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "graph": _clean_text(graph.name),
            "graph_long_name": _clean_text(graph.lname),
            "layers": [],
        }
        warnings: list[str] = []
        try:
            n_layers = int(len(graph))
        except Exception:
            n_layers = 0
        for i in range(n_layers):
            try:
                gl = graph[i]
            except Exception:
                continue
            layer: dict[str, Any] = {"index": i}
            for axis in ("x", "y"):
                try:
                    ax = gl.axis(axis)
                except Exception:
                    continue
                try:
                    layer[axis + "_title"] = _clean_text(ax.title)
                except Exception:
                    pass
                try:
                    layer[axis + "_scale"] = int(ax.scale)
                except Exception:
                    pass
                try:
                    layer[axis + "_limits"] = list(ax.limits)
                except Exception:
                    pass
                try:
                    layer[axis + "_rescale"] = int(gl.obj.GetNumProp(f"{axis}.rescale"))
                except Exception:
                    pass
            try:
                layer["legend"] = gl.label("Legend") is not None
            except Exception:
                pass
            plots, meta = self._collect_plots(gl)
            infos = [self._plot_info(p, j) for j, p in enumerate(plots)]
            declared = meta["declared_plot_count"]
            layer["plot_count"] = declared if declared is not None else len(infos)
            layer["enumerated_plot_count"] = meta["enumerated_plot_count"]
            layer["plots_complete"] = len(infos) == layer["plot_count"]
            if meta["plot_source"] != "enumeration":
                layer["plot_source"] = meta["plot_source"]
            for key in ("count_error", "enumeration_error", "fallback_problems"):
                if key in meta:
                    layer[key] = meta[key]
            if declared is not None and declared > meta["enumerated_plot_count"]:
                msg = f"图层 {i}：Origin 报告有 {declared} 条曲线，但集合枚举只返回 {meta['enumerated_plot_count']} 条"
                if "enumeration_error" in meta:
                    msg += f"（枚举异常：{meta['enumeration_error']}）"
                if meta["plot_source"] == "item_fallback":
                    msg += "；已逐项读取并校验补全曲线元数据（只读）。origin_style_plot 在此状态下仍会拒绝修改。"
                else:
                    msg += "；逐条曲线元数据不完整。图本身仍可查看/导出/保存；需要逐条改样式时，可保存工程后在 Origin 重新打开再试。"
                warnings.append(msg)
            elif "count_error" in meta:
                warnings.append(f"图层 {i}：无法读取 Origin 报告的曲线数（{meta['count_error']}），plot_count 取枚举结果。")
            layer["plots"] = infos
            out["layers"].append(layer)
        if warnings:
            out["warnings"] = warnings
        if preview_only:
            for layer in out["layers"]:
                layer.pop("plots", None)
        return out

    @staticmethod
    def _declared_count(gl: Any) -> int | None:
        try:
            return int(gl.obj.DataPlots.GetCount())
        except Exception:
            LOG.warning("DataPlots.GetCount failed", exc_info=True)
            return None

    # ------------------------------------------------------------------ operations

    def get_status(self) -> dict[str, Any]:
        op = self.connect()
        try:
            ver = op.org_ver()
        except Exception:
            ver = None
        books = self._books(op)
        graphs = self._graphs(op)
        out: dict[str, Any] = {
            "connected": True,
            "origin_version": _clean_text(ver),
            "visible": bool(op.get_show()),
            "workbook_count": len(books),
            "graph_count": len(graphs),
            "workbooks": [self._book_brief(b) for b in books[:STATUS_LIST_LIMIT]],
            "graphs": [self._graph_brief(g) for g in graphs[:STATUS_LIST_LIMIT]],
            "reconnects": self.reconnects,
        }
        if len(books) > STATUS_LIST_LIMIT or len(graphs) > STATUS_LIST_LIMIT:
            out["truncated"] = True
            out["warnings"] = [
                f"只列出前 {STATUS_LIST_LIMIT} 个工作簿/图（共 {len(books)} 个工作簿、{len(graphs)} 张图）；按名字调用工具不受此限制。"
            ]
        out.update(self._project_info(op))
        return out

    def import_table(
        self,
        *,
        book_name: str,
        columns: list[str],
        values: list[list[Any]],
        numeric: list[bool],
        preview_rows: int = 5,
    ) -> dict[str, Any]:
        op = self.connect()
        wanted = _case(book_name)
        for b in self._books(op):
            if _case(b.name) == wanted or _case(b.lname) == wanted:
                raise ToolError(
                    "workbook_exists",
                    f"已存在名为 {book_name!r} 的工作簿。",
                    recoverable=True,
                    next_actions=["换一个 book_name，或在 Origin 里先重命名已有工作簿。"],
                    details={"existing": self._book_brief(b)},
                )
        wks = op.new_sheet("w", lname=book_name)
        if wks is None:
            raise ToolError("import_failed", "Origin 没有创建工作簿。", recoverable=True)
        wb = None
        try:
            wb = wks.get_book()
            ncols = len(columns)
            try:
                wks.cols = ncols
            except Exception:
                LOG.debug("setting column count failed", exc_info=True)
            # First numeric column is X; the remaining numeric columns are Y.
            first_numeric = next((i for i, flag in enumerate(numeric) if flag), -1)
            for i, (col_name, vals) in enumerate(zip(columns, values)):
                axis = ""
                if numeric[i]:
                    axis = "X" if i == first_numeric else "Y"
                wks.from_list(i, vals, lname=col_name, axis=axis)
        except Exception as exc:
            removed = self._destroy_quietly(wb)
            if isinstance(exc, ToolError):
                raise
            raise ToolError(
                "import_failed",
                f"写入 Origin 工作簿失败：{_exc_text(exc)}",
                recoverable=True,
                next_actions=["检查数据后重试；如 Origin 有弹窗请先处理。"],
                details={"partial_workbook_removed": removed},
            ) from exc
        # Verify the write through Origin's own column storage.
        readback_issues: list[str] = []
        for i, (expected, flag) in enumerate(zip(values, numeric)):
            try:
                got = list(wks.to_list(i))
            except Exception as exc:
                readback_issues.append(f"column {i} readback failed: {exc}")
                continue
            expected_nonempty = sum(1 for v in expected if not _is_missing(v))
            got_nonempty = sum(1 for v in got if not _is_missing(v))
            if expected_nonempty != got_nonempty:
                readback_issues.append(f"column {i} expected {expected_nonempty} non-empty cells, got {got_nonempty}")
                continue
            if flag:
                for r, want in enumerate(expected):
                    if _is_missing(want):
                        continue
                    have = got[r] if r < len(got) else None
                    if not _close(have, want, rel=1e-9, abs_tol=0.0):
                        readback_issues.append(f"column {i} row {r}: expected {want!r}, Origin has {have!r}")
                        break
        # op.new_sheet(lname=...) did not keep the long name in our Origin 2026b probe.
        # Set it explicitly after all writes and return the actually observed value.
        try:
            wb.lname = book_name
        except Exception:
            LOG.debug("setting workbook long name failed", exc_info=True)
        snap = self._column_snapshot(wks, preview_rows)
        result = {
            "workbook": _clean_text(wb.name),
            "workbook_long_name": _clean_text(wb.lname),
            "sheet": _clean_text(wks.name),
            **snap,
        }
        if readback_issues:
            result["warnings"] = readback_issues
        return result

    def inspect_worksheet(self, workbook: str, sheet: str | None, preview_rows: int = 8) -> dict[str, Any]:
        wks = self._find_sheet(workbook, sheet)
        wb = wks.get_book()
        snap = self._column_snapshot(wks, preview_rows)
        return {
            "workbook": _clean_text(wb.name),
            "workbook_long_name": _clean_text(wb.lname),
            "sheet": _clean_text(wks.name),
            "sheet_long_name": _clean_text(wks.lname),
            **snap,
        }

    def create_plot(
        self,
        *,
        workbook: str,
        sheet: str | None,
        x_column: str | int,
        y_column: str | int,
        plot_type: str,
        graph_name: str | None,
        replace: bool,
        layer_index: int = 0,
    ) -> dict[str, Any]:
        code = PLOT_TYPE_CODES.get(plot_type)
        if code is None:
            raise ToolError("invalid_plot_type", f"不支持的图型 {plot_type!r}。", recoverable=True, details={"supported": list(PLOT_TYPE_CODES)})
        op = self.connect()
        wks = self._find_sheet(workbook, sheet)
        xi = self._resolve_column(wks, x_column)
        yi = self._resolve_column(wks, y_column)
        existing = None
        if graph_name:
            try:
                existing = self._find_graph(graph_name)
            except ToolError as exc:
                if exc.code != "graph_not_found":
                    raise
            if existing is not None and not replace:
                raise ToolError(
                    "graph_exists",
                    f"已存在名为 {graph_name!r} 的图。",
                    recoverable=True,
                    next_actions=[
                        "用 origin_add_plot 给现有图加曲线；或换一个 graph_name；或确认替换后传 replace=true（会删除旧图）。",
                        "先用 origin_view_graph 查看现有图再决定。",
                    ],
                    details={"graph": _clean_text(existing.name), "layers": int(len(existing))},
                )
        # Build the new graph completely before touching the old one, so a failed
        # replace never loses the existing graph.
        g = op.new_graph(lname=graph_name or "")
        if g is None:
            raise ToolError("plot_failed", "Origin 没有创建图页。", recoverable=True)
        try:
            gl = self._get_layer(g, layer_index)
            p = gl.add_plot(wks, coly=yi, colx=xi, type=code)
            if p is None:
                raise ToolError("plot_failed", "Origin add_plot 未返回图元。", recoverable=True)
        except Exception as exc:
            removed = self._destroy_quietly(g)
            if isinstance(exc, ToolError):
                exc.details = {**(exc.details or {}), "new_graph_removed": removed, "existing_graph_kept": existing is not None}
                raise
            raise ToolError(
                "plot_failed",
                f"Origin 添加曲线失败：{_exc_text(exc)}",
                recoverable=True,
                details={"new_graph_removed": removed, "existing_graph_kept": existing is not None},
            ) from exc
        try:
            gl.rescale()
        except Exception:
            LOG.debug("rescale after plot failed", exc_info=True)
        replaced: str | None = None
        warnings: list[str] = []
        if existing is not None:
            replaced = _clean_text(existing.name)
            try:
                existing.destroy()
            except Exception:
                LOG.warning("destroying the replaced graph failed", exc_info=True)
            if self._graph_exists(replaced):
                warnings.append(f"新图已创建，但旧图 {replaced} 没有被删除；请在 Origin 中手动处理。")
            try:
                g.lname = graph_name
            except Exception:
                LOG.debug("restoring graph long name failed", exc_info=True)
        snap = self._graph_snapshot(g)
        declared = self._declared_count(gl)
        snap["plot_index"] = max(0, declared - 1) if declared else None
        snap["workbook"] = _clean_text(wks.get_book().name)
        snap["sheet"] = _clean_text(wks.name)
        snap["x_column"] = xi
        snap["y_column"] = yi
        snap["plot_type"] = plot_type
        if replaced:
            snap["replaced_graph"] = replaced
        if warnings:
            snap.setdefault("warnings", []).extend(warnings)
        return snap

    def add_plot(
        self,
        *,
        graph: str,
        workbook: str,
        sheet: str | None,
        x_column: str | int,
        y_column: str | int,
        plot_type: str,
        layer_index: int = 0,
    ) -> dict[str, Any]:
        code = PLOT_TYPE_CODES.get(plot_type)
        if code is None:
            raise ToolError("invalid_plot_type", f"不支持的图型 {plot_type!r}。", recoverable=True)
        g = self._find_graph(graph)
        gl = self._get_layer(g, layer_index)
        wks = self._find_sheet(workbook, sheet)
        xi = self._resolve_column(wks, x_column)
        yi = self._resolve_column(wks, y_column)
        before = self._declared_count(gl)
        p = gl.add_plot(wks, coly=yi, colx=xi, type=code)
        if p is None:
            raise ToolError("plot_failed", "Origin add_plot 未返回图元。", recoverable=True)
        try:
            gl.rescale()
        except Exception:
            LOG.debug("rescale after add_plot failed", exc_info=True)
        after = self._declared_count(gl)
        snap = self._graph_snapshot(g)
        snap["plot_index"] = after - 1 if (before is not None and after is not None and after > before) else None
        if snap["plot_index"] is None:
            snap.setdefault("warnings", []).append(
                f"无法确认新曲线的编号（添加前 {before} 条，添加后 {after} 条）；请用 origin_inspect_graph 核对。"
            )
        snap["workbook"] = _clean_text(wks.get_book().name)
        snap["sheet"] = _clean_text(wks.name)
        snap["x_column"] = xi
        snap["y_column"] = yi
        snap["plot_type"] = plot_type
        return snap

    def inspect_graph(self, graph: str) -> dict[str, Any]:
        g = self._find_graph(graph)
        return self._graph_snapshot(g)

    # ------------------------------------------------------------------ styling

    @staticmethod
    def _set_axis_title(gl: Any, axis: str, text: str) -> None:
        """Set an axis title through the label object's Text property.

        The title text never goes into a LabTalk command line, so ';', '%(' or '$('
        in user text cannot split or inject LabTalk statements.
        """
        name = AXIS_TITLE_LABELS[axis]
        lab = gl.label(name)
        if lab is None:
            gl.lt_exec(f"label -{name} _")  # constant placeholder creates the title object
            lab = gl.label(name)
        if lab is None:
            raise ToolError("style_failed", f"无法创建 {axis} 轴标题对象。", recoverable=True)
        lab.text = text

    @staticmethod
    def _set_limits(ax: Any, new_from: float, new_to: float) -> None:
        """Write from/to in an order that never makes from >= to on the way."""
        try:
            cur_to = float(ax.sto)
        except Exception:
            cur_to = math.inf
        if new_from >= cur_to:
            ax.sto = new_to
            ax.sfrom = new_from
        else:
            ax.sfrom = new_from
            ax.sto = new_to

    def style_graph(
        self,
        *,
        graph: str,
        x_label: str | None,
        y_label: str | None,
        x_min: float | None,
        x_max: float | None,
        y_min: float | None,
        y_max: float | None,
        x_scale: str | None,
        y_scale: str | None,
        legend: bool | None,
    ) -> dict[str, Any]:
        self.connect()
        g = self._find_graph(graph)
        gl = self._get_layer(g, 0)
        if x_scale is not None and x_scale not in SCALE_NAMES:
            raise ToolError("invalid_axis_scale", f"不支持的 x_scale {x_scale!r}。", recoverable=True)
        if y_scale is not None and y_scale not in SCALE_NAMES:
            raise ToolError("invalid_axis_scale", f"不支持的 y_scale {y_scale!r}。", recoverable=True)
        axes = {"x": gl.axis("x"), "y": gl.axis("y")}
        plan: dict[str, tuple[float, float]] = {}
        for axis, lo, hi, scale in (("x", x_min, x_max, x_scale), ("y", y_min, y_max, y_scale)):
            if lo is None and hi is None:
                continue
            ax = axes[axis]
            try:
                cur_from, cur_to = float(ax.sfrom), float(ax.sto)
                cur_scale = int(ax.scale)
            except Exception as exc:
                raise ToolError("style_failed", f"读取 {axis} 轴当前范围失败：{_exc_text(exc)}", recoverable=True) from exc
            new_from = float(lo) if lo is not None else cur_from
            new_to = float(hi) if hi is not None else cur_to
            if new_from >= new_to:
                raise ToolError(
                    "invalid_axis_limits",
                    f"{axis} 轴下限必须小于上限（生效后为 {new_from:g} .. {new_to:g}；未给出的一端沿用当前值）。",
                    recoverable=True,
                    details={"current_limits": [cur_from, cur_to], "requested": [lo, hi]},
                )
            effective_log = (scale == "log10") if scale is not None else cur_scale == SCALE_CODES["log10"]
            if effective_log and (new_from <= 0 or new_to <= 0):
                raise ToolError(
                    "invalid_axis_limits",
                    f"{axis} 轴是 log10 刻度，上下限必须大于 0（生效后为 {new_from:g} .. {new_to:g}）。",
                    recoverable=True,
                    details={"current_limits": [cur_from, cur_to], "requested": [lo, hi], "scale": "log10"},
                )
            plan[axis] = (new_from, new_to)
        try:
            g.activate()
            if x_label is not None:
                self._set_axis_title(gl, "x", x_label)
            if y_label is not None:
                self._set_axis_title(gl, "y", y_label)
            if x_scale is not None:
                axes["x"].scale = x_scale
            if y_scale is not None:
                axes["y"].scale = y_scale
            for axis, (new_from, new_to) in plan.items():
                self._set_limits(axes[axis], new_from, new_to)
            if legend is not None:
                # Run on the layer object itself, not on whatever window is active.
                if legend:
                    gl.lt_exec("legend -r")
                else:
                    lab = gl.label("Legend")
                    if lab is not None:
                        lab.remove()
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError("style_failed", f"设置图样式失败：{exc}", recoverable=True) from exc
        snap = self._graph_snapshot(g)
        layer0 = snap["layers"][0] if snap["layers"] else {}
        mismatches: list[dict[str, Any]] = []
        for axis, text in (("x", x_label), ("y", y_label)):
            if text is not None and _clean_text(layer0.get(f"{axis}_title")).strip() != text.strip():
                mismatches.append({"field": f"{axis}_label", "requested": text, "readback": layer0.get(f"{axis}_title")})
        for axis, scale in (("x", x_scale), ("y", y_scale)):
            if scale is not None and layer0.get(f"{axis}_scale") != SCALE_CODES[scale]:
                mismatches.append({"field": f"{axis}_scale", "requested": scale, "readback": layer0.get(f"{axis}_scale")})
        for axis, lo, hi in (("x", x_min, x_max), ("y", y_min, y_max)):
            if axis not in plan:
                continue
            lim = layer0.get(f"{axis}_limits") or [None, None]
            for field, want, have in ((f"{axis}_min", lo, lim[0]), (f"{axis}_max", hi, lim[1] if len(lim) > 1 else None)):
                if want is not None and not _close(have, want):
                    mismatches.append({"field": field, "requested": want, "readback": have})
        if legend is not None and layer0.get("legend") is not None and layer0.get("legend") != legend:
            mismatches.append({"field": "legend", "requested": legend, "readback": layer0.get("legend")})
        if mismatches:
            raise ToolError(
                "style_not_applied",
                "部分样式写入后在 Origin 中读回与请求不一致；其余字段已写入。不要声称这些字段已修改。",
                recoverable=True,
                next_actions=[
                    "用 origin_view_graph 查看实际效果；坐标轴范围不生效时，查看 details 中的 axis_rescale（Origin 的轴重缩放模式）。",
                    "可保存工程并在 Origin 重新打开后重试。",
                ],
                details={
                    "mismatches": mismatches,
                    "axis_rescale": {"x": layer0.get("x_rescale"), "y": layer0.get("y_rescale")},
                    "snapshot": snap,
                },
            )
        return snap

    def style_plot(
        self,
        *,
        graph: str,
        plot_index: int,
        color: str | None,
        line_width: float | None,
        symbol_size: float | None,
    ) -> dict[str, Any]:
        self.connect()
        g = self._find_graph(graph)
        gl = self._get_layer(g, 0)
        if symbol_size is not None and symbol_size <= 0:
            raise ToolError("invalid_symbol_size", "symbol_size 必须大于 0。", recoverable=True)
        if line_width is not None and line_width <= 0:
            raise ToolError("invalid_line_width", "line_width 必须大于 0。", recoverable=True)
        rgb: tuple[int, int, int] | None = _parse_color(color) if color is not None else None
        plots, meta = self._collect_plots(gl)
        declared = meta["declared_plot_count"]
        count = declared if declared is not None else len(plots)
        if plot_index < 0 or plot_index >= count:
            raise ToolError(
                "plot_index_not_found",
                f"图层中没有索引为 {plot_index} 的曲线（0 起始，共 {count} 条）。",
                recoverable=True,
                details={"plot_count": count},
            )
        if meta["plot_source"] != "enumeration" or len(plots) < count:
            raise ToolError(
                "plot_metadata_unavailable",
                "Origin 没有通过集合枚举返回完整的曲线对象；为避免改错曲线，本次没有改样式。",
                recoverable=True,
                next_actions=["用 origin_view_graph 查看图，或保存工程后在 Origin 重新打开再试。"],
                details={k: v for k, v in meta.items()},
            )
        p = plots[plot_index]
        previous: dict[str, Any] = {}
        try:
            if color is not None:
                previous["color"] = tuple(p.color[:3])
            if symbol_size is not None:
                previous["symbol_size"] = float(p.symbol_size)
            if line_width is not None:
                previous["line_width"] = float(p.get_float("line.width"))
        except Exception:
            LOG.warning("could not read previous plot style; rollback will be partial", exc_info=True)
        applied: list[str] = []
        try:
            if rgb is not None:
                try:
                    p.color = rgb
                except Exception as exc:
                    raise ToolError("invalid_color", f"无法设置颜色 {color!r}：{exc}", recoverable=True) from exc
                applied.append("color")
            if symbol_size is not None:
                p.symbol_size = float(symbol_size)
                applied.append("symbol_size")
            if line_width is not None:
                # Direct numeric property; this was verified against Origin 2026b.
                p.set_float("line.width", float(line_width))
                applied.append("line_width")
        except Exception as exc:
            rolled_back = self._rollback_plot_style(p, applied, previous)
            if isinstance(exc, ToolError):
                exc.details = {**(exc.details or {}), "rolled_back": rolled_back}
                raise
            raise ToolError("style_failed", f"设置曲线样式失败：{_exc_text(exc)}", recoverable=True, details={"rolled_back": rolled_back}) from exc
        readback = self._plot_info(p, plot_index)
        mismatches: list[dict[str, Any]] = []
        want_hex = "#%02x%02x%02x" % rgb if rgb is not None else None
        if want_hex is not None and readback.get("color") != want_hex:
            mismatches.append({"field": "color", "requested": want_hex, "readback": readback.get("color")})
        if symbol_size is not None and not _close(readback.get("symbol_size"), symbol_size, rel=1e-3):
            mismatches.append({"field": "symbol_size", "requested": symbol_size, "readback": readback.get("symbol_size")})
        if line_width is not None and not _close(readback.get("line_width"), line_width, rel=1e-3):
            mismatches.append({"field": "line_width", "requested": line_width, "readback": readback.get("line_width")})
        if mismatches:
            raise ToolError(
                "style_not_applied",
                "曲线样式写入后在 Origin 中读回与请求不一致；不要声称这些字段已修改。",
                recoverable=True,
                next_actions=["用 origin_view_graph 查看实际效果后再决定是否重试。"],
                details={"mismatches": mismatches, "readback": readback},
            )
        snap = self._graph_snapshot(g)
        snap["requested_plot_index"] = plot_index
        return snap

    @staticmethod
    def _rollback_plot_style(p: Any, applied: list[str], previous: dict[str, Any]) -> list[str]:
        restored: list[str] = []
        for field in reversed(applied):
            if field not in previous:
                continue
            try:
                if field == "color":
                    p.color = previous["color"]
                elif field == "symbol_size":
                    p.symbol_size = previous["symbol_size"]
                elif field == "line_width":
                    p.set_float("line.width", previous["line_width"])
                restored.append(field)
            except Exception:
                LOG.warning("rolling back %s failed", field, exc_info=True)
        return restored

    # ------------------------------------------------------------------ export/save

    def export_graph(self, *, graph: str, file_path: str, fmt: str, width: int | None, overwrite: bool) -> dict[str, Any]:
        g = self._find_graph(graph)
        path = Path(file_path)
        before = path.stat() if path.exists() else None
        try:
            returned = g.save_fig(str(path), type=fmt, replace=True, width=int(width or 0))
        except Exception as exc:
            raise ToolError("export_failed", f"Origin 导出图失败：{exc}", recoverable=True) from exc
        if not path.exists():
            raise ToolError(
                "export_failed",
                "Origin 的 save_fig 没有生成文件。",
                recoverable=True,
                next_actions=["确认图名存在、目标目录可写；也可先调用 origin_view_graph 确认图能否渲染。"],
                details={"graph": graph, "path": str(path), "returned": str(returned or "")},
            )
        st = path.stat()
        if st.st_size <= 0:
            raise ToolError("export_failed", "导出文件为空。", recoverable=True, details={"path": str(path)})
        if before is not None and before.st_size == st.st_size and before.st_mtime_ns == st.st_mtime_ns:
            raise ToolError("export_failed", "导出后文件没有变化（可能是静默失败）。", recoverable=True, details={"path": str(path)})
        info: dict[str, Any] = {"graph": graph, "path": str(path), "format": fmt, "bytes": st.st_size, "width": width, "returned": str(returned or "")}
        if fmt == "png":
            try:
                from PIL import Image
                with Image.open(path) as im:
                    im.verify()
                with Image.open(path) as im:
                    info["width"], info["height"] = im.size
                    info["pixel_format"] = im.format
            except Exception as exc:
                raise ToolError("export_verification_failed", f"PNG 已生成但无法通过图像校验：{exc}", recoverable=True, details={"path": str(path)}) from exc
        else:
            with open(path, "rb") as fh:
                head = fh.read(8)
            if fmt == "pdf" and not head.startswith(b"%PDF"):
                raise ToolError("export_verification_failed", "生成的文件不是 PDF。", recoverable=True, details={"path": str(path)})
            if fmt == "svg" and b"<svg" not in head.lower():
                # svg text starts after XML declaration; read a larger prefix
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    txt = fh.read(2048)
                if "<svg" not in txt.lower():
                    raise ToolError("export_verification_failed", "生成的文件不是 SVG。", recoverable=True, details={"path": str(path)})
        info["verified"] = True
        return info

    def save_project(self, *, file_path: str) -> dict[str, Any]:
        op = self.connect()
        path = Path(file_path)
        before = path.stat() if path.exists() else None
        try:
            ok = bool(op.save(str(path)))
        except Exception as exc:
            raise ToolError("save_failed", f"Origin 保存工程失败：{exc}", recoverable=True) from exc
        details = {"path": str(path), "save_returned": ok, "file_existed_before": before is not None}
        if not ok:
            raise ToolError("save_failed", "Origin 报告保存失败（返回 False）。", recoverable=True, details=details)
        if not path.exists() or path.stat().st_size <= 0:
            raise ToolError("save_failed", "Origin 报告保存完成，但工程文件不存在或为空。", recoverable=True, details=details)
        st = path.stat()
        if before is not None and before.st_size == st.st_size and before.st_mtime_ns == st.st_mtime_ns:
            raise ToolError("save_failed", "保存后工程文件没有变化（可能是静默失败）。", recoverable=True, details=details)
        result: dict[str, Any] = {"path": str(path), "bytes": st.st_size, "save_returned": ok, "verified": True}
        project = self._project_info(op)
        result.update(project)
        folder = project.get("project_folder", "")
        name = project.get("project_name", "")
        if folder and name:
            same_folder = _case(str(Path(folder))) == _case(str(path.parent))
            same_name = _case(name) in (_case(path.name), _case(path.stem))
            result["project_now_points_here"] = bool(same_folder and same_name)
            if same_folder and same_name:
                result["warnings"] = [
                    "Origin 按“另存为”处理：当前工程现在关联到这个文件。之后在 Origin 里直接保存会写到这里，而不是原来的工程文件。"
                ]
        return result
