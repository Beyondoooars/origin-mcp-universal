"""Offline engine tests against a small fake of the originpro surface the engine uses."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from origin_mcp_universal.engine import OriginEngine
from origin_mcp_universal.errors import ToolError

SCALES = {"linear": 1, "log10": 2}


# ---------------------------------------------------------------- fakes


class FakeLabel:
    def __init__(self, layer, name, text=""):
        self.layer, self.name, self.text = layer, name, text

    def remove(self):
        self.layer.labels.pop(self.name.lower(), None)


class FakeAxis:
    def __init__(self, layer, name, lo=0.0, hi=10.0, scale=1):
        self.layer, self.name = layer, name
        self._from, self._to, self.sstep, self._scale = lo, hi, 2.0, scale
        self.reject_limits = False

    @property
    def sfrom(self):
        return self._from

    @sfrom.setter
    def sfrom(self, v):
        # Origin-like: a from value that is not below "to" is refused silently.
        if not self.reject_limits and v < self._to:
            self._from = v

    @property
    def sto(self):
        return self._to

    @sto.setter
    def sto(self, v):
        if not self.reject_limits and v > self._from:
            self._to = v

    @property
    def limits(self):
        return (self._from, self._to, self.sstep)

    @property
    def scale(self):
        return self._scale

    @scale.setter
    def scale(self, v):
        self._scale = SCALES[v] if isinstance(v, str) else int(v)

    @property
    def title(self):
        lab = self.layer.labels.get({"x": "xb", "y": "yl"}[self.name])
        return lab.text if lab else ""


class FakePlot:
    def __init__(self, idx, rng):
        self._idx, self._rng = idx, rng
        self.color = (0, 0, 0)
        self.symbol_size = 5.0
        self.symbol_kind = 2
        self.line_width = 1.0
        self.ignore_line_width = False
        self.fail_symbol = False

    def __setattr__(self, key, value):
        if key == "symbol_size" and getattr(self, "fail_symbol", False):
            raise RuntimeError("symbol write failed")
        if key == "color" and isinstance(value, str):
            h = value.lstrip("#")
            value = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        object.__setattr__(self, key, value)

    def lt_range(self):
        return self._rng

    def index(self):
        return self._idx

    def get_float(self, prop):
        assert prop == "line.width"
        return self.line_width

    def set_float(self, prop, value):
        if not self.ignore_line_width:
            self.line_width = value


class FakeItem:
    def __init__(self, plot, valid=True):
        self.plot, self.valid = plot, valid

    def IsValid(self):
        return self.valid


class FakeDataPlots:
    def __init__(self, layer):
        self.layer = layer

    def GetCount(self):
        return len(self.layer.plots) if self.layer.declared is None else self.layer.declared

    def GetItem(self, i):
        if self.layer.item_fails:
            raise RuntimeError("Item failed")
        return FakeItem(self.layer.plots[i]) if i < len(self.layer.plots) else None


class FakeLayerObj:
    def __init__(self, layer):
        self.layer = layer

    @property
    def DataPlots(self):
        return FakeDataPlots(self.layer)

    def GetNumProp(self, name):
        if name.endswith(".rescale"):
            return 2
        raise KeyError(name)


class FakeLayer:
    def __init__(self, graph):
        self.graph = graph
        self.labels = {"xb": FakeLabel(self, "xb", "X"), "yl": FakeLabel(self, "yl", "Y")}
        self.axes = {"x": FakeAxis(self, "x"), "y": FakeAxis(self, "y")}
        self.plots: list[FakePlot] = []
        self.declared: int | None = None
        self.enumeration_limit: int | None = None
        self.enumeration_raises = False
        self.item_fails = False
        self.lt_calls: list[str] = []
        self.add_plot_raises = False
        self.obj = FakeLayerObj(self)

    def axis(self, name):
        return self.axes[name]

    def label(self, name):
        return self.labels.get(name.lower())

    def lt_exec(self, cmd):
        self.lt_calls.append(cmd)
        if cmd.startswith("label -xb"):
            self.labels["xb"] = FakeLabel(self, "xb", cmd.split(" ", 2)[2])
        elif cmd == "legend -r":
            self.labels["legend"] = FakeLabel(self, "Legend", "legend")

    def plot_list(self):
        if self.enumeration_raises:
            raise SystemError("enum failed")
        n = len(self.plots) if self.enumeration_limit is None else self.enumeration_limit
        return list(self.plots[:n])

    def add_plot(self, wks, coly, colx, type):
        if self.add_plot_raises:
            raise RuntimeError("add_plot failed")
        p = FakePlot(len(self.plots), f"[{self.graph.name}]1!{len(self.plots) + 1}")
        self.plots.append(p)
        return p

    def rescale(self):
        pass


class FakeGraph:
    def __init__(self, op, name, lname=""):
        self.op, self.name, self.lname = op, name, lname
        self.layers = [FakeLayer(self)]

    def __len__(self):
        return len(self.layers)

    def __getitem__(self, i):
        return self.layers[i]

    def activate(self):
        pass

    def destroy(self):
        self.op.graphs.remove(self)


class FakeSheet:
    def __init__(self, book, fail_on_col=None):
        self.book, self.name, self.lname = book, "Sheet1", ""
        self.data: dict[int, list] = {}
        self.cols, self.fail_on_col, self.corrupt = 0, fail_on_col, False

    @property
    def rows(self):
        return max((len(v) for v in self.data.values()), default=0)

    def from_list(self, i, vals, lname="", axis=""):
        if self.fail_on_col == i:
            raise RuntimeError("write failed")
        self.data[i] = list(vals)

    def to_list(self, i):
        vals = list(self.data.get(i, []))
        if self.corrupt and vals:
            vals[0] = (vals[0] or 0) + 1
        return vals

    def get_book(self):
        return self.book

    def get_labels(self, kind):
        return [""] * self.cols

    def get_label(self, i, kind):
        return ""

    def lt_col_index(self, name):
        return 0


class FakeBook:
    def __init__(self, op, name):
        self.op, self.name, self.lname = op, name, ""
        self.sheets: list[FakeSheet] = []

    def __iter__(self):
        return iter(self.sheets)

    def destroy(self):
        self.op.books.remove(self)


class FakeOp:
    def __init__(self):
        self.graphs: list[FakeGraph] = []
        self.books: list[FakeBook] = []
        self.alive = True
        self.attached = 0
        self.save_result = True
        self.save_writes = True
        self.project = ("", "")
        self.sheet_fail_on_col = None
        self.sheet_corrupt = False

    def org_ver(self):
        if not self.alive:
            raise OSError("RPC server unavailable")
        return 10.35

    def attach(self):
        self.attached += 1

    def detach(self):
        pass

    def set_show(self, v):
        pass

    def get_show(self):
        return True

    def pages(self, kind):
        if not self.alive:
            raise OSError("RPC server unavailable")
        return list(self.graphs if kind == "g" else self.books)

    def new_graph(self, lname=""):
        g = FakeGraph(self, f"Graph{len(self.graphs) + 1 + sum(1 for _ in range(0))}", lname)
        while any(x.name == g.name for x in self.graphs):
            g.name += "x"
        self.graphs.append(g)
        return g

    def new_sheet(self, kind, lname=""):
        b = FakeBook(self, f"Book{len(self.books) + 1}")
        s = FakeSheet(b, self.sheet_fail_on_col)
        s.corrupt = self.sheet_corrupt
        b.sheets.append(s)
        self.books.append(b)
        return s

    def save(self, path):
        if self.save_writes:
            Path(path).write_bytes(b"opju" + str(time.time_ns()).encode())
        return self.save_result

    def get_lt_str(self, var):
        return {"%X": self.project[0], "%G": self.project[1]}[var]

    def ocolor(self, c):
        if not isinstance(c, (str, tuple)) or (isinstance(c, str) and not c.startswith("#")):
            raise ValueError("bad color")
        return 0


@pytest.fixture
def setup():
    op = FakeOp()
    eng = OriginEngine()
    eng._op = op
    eng._plot_cls = lambda: (lambda item, layer_obj: item.plot)  # type: ignore[method-assign]
    return eng, op


def _graph_with_plots(op, n=1):
    g = op.new_graph(lname="G")
    for _ in range(n):
        g[0].add_plot(None, 1, 0, "l")
    return g


def _style_graph(eng, graph="Graph1", **kw):
    args = dict(x_label=None, y_label=None, x_min=None, x_max=None, y_min=None, y_max=None, x_scale=None, y_scale=None, legend=None)
    args.update(kw)
    return eng.style_graph(graph=graph, **args)


def _style_plot(eng, graph="Graph1", plot_index=0, color=None, line_width=None, symbol_size=None):
    return eng.style_plot(graph=graph, plot_index=plot_index, color=color, line_width=line_width, symbol_size=symbol_size)


# ---------------------------------------------------------------- style_graph


def test_axis_title_text_never_enters_labtalk(setup):
    eng, op = setup
    g = _graph_with_plots(op)
    text = "Strain; doc -s; %(1) $(1+1)"
    snap = _style_graph(eng, x_label=text)
    assert snap["layers"][0]["x_title"] == text
    assert all(text not in c and "doc -s" not in c for c in g[0].lt_calls)


def test_missing_title_object_is_created_with_constant_placeholder(setup):
    eng, op = setup
    g = _graph_with_plots(op)
    del g[0].labels["xb"]
    snap = _style_graph(eng, x_label="Voltage; V")
    assert g[0].lt_calls == ["label -xb _"]
    assert snap["layers"][0]["x_title"] == "Voltage; V"


def test_limits_that_origin_ignores_are_reported_not_ok(setup):
    eng, op = setup
    g = _graph_with_plots(op)
    g[0].axes["x"].reject_limits = True
    with pytest.raises(ToolError) as ei:
        _style_graph(eng, x_min=1, x_max=5, x_label="kept")
    err = ei.value
    assert err.code == "style_not_applied"
    fields = {m["field"] for m in err.details["mismatches"]}
    assert fields == {"x_min", "x_max"}
    assert err.details["axis_rescale"]["x"] == 2
    assert g[0].labels["xb"].text == "kept"


def test_limits_written_in_safe_order(setup):
    eng, op = setup
    _graph_with_plots(op)
    snap = _style_graph(eng, x_min=20, x_max=30)  # current 0..10: from must not be set first
    assert snap["layers"][0]["x_limits"][:2] == [20, 30]


def test_existing_log_axis_rejects_nonpositive_limit_without_scale_arg(setup):
    eng, op = setup
    g = _graph_with_plots(op)
    g[0].axes["x"]._scale = 2
    g[0].axes["x"]._from, g[0].axes["x"]._to = 1.0, 100.0
    with pytest.raises(ToolError) as ei:
        _style_graph(eng, x_min=0)
    assert ei.value.code == "invalid_axis_limits"
    assert g[0].axes["x"].sfrom == 1.0


def test_single_bound_checked_against_current_other_bound(setup):
    eng, op = setup
    _graph_with_plots(op)
    with pytest.raises(ToolError) as ei:
        _style_graph(eng, x_min=50)  # current x_max is 10
    assert ei.value.code == "invalid_axis_limits"


def test_legend_runs_on_layer_not_global(setup):
    eng, op = setup
    g = _graph_with_plots(op)
    snap = _style_graph(eng, legend=True)
    assert g[0].lt_calls == ["legend -r"]
    assert snap["layers"][0]["legend"] is True
    snap = _style_graph(eng, legend=False)
    assert snap["layers"][0]["legend"] is False


# ---------------------------------------------------------------- plot discovery / style_plot


def test_declared_vs_enumerated_counts_and_item_fallback(setup):
    eng, op = setup
    g = _graph_with_plots(op, 2)
    g[0].enumeration_limit = 0
    snap = eng.inspect_graph("Graph1")
    layer = snap["layers"][0]
    assert layer["plot_count"] == 2
    assert layer["enumerated_plot_count"] == 0
    assert layer["plot_source"] == "item_fallback"
    assert layer["plots_complete"] is True
    assert [p["range"] for p in layer["plots"]] == ["[Graph1]1!1", "[Graph1]1!2"]
    assert snap["warnings"] and "重连" not in snap["warnings"][0]


def test_failed_fallback_keeps_counts_honest(setup):
    eng, op = setup
    g = _graph_with_plots(op, 1)
    g[0].enumeration_raises = True
    g[0].item_fails = True
    layer = eng.inspect_graph("Graph1")["layers"][0]
    assert layer["plot_count"] == 1
    assert layer["plots"] == []
    assert layer["plots_complete"] is False
    assert layer["enumeration_error"].startswith("SystemError")
    assert layer["fallback_problems"]


def test_style_plot_refuses_partial_enumeration_without_index_error(setup):
    eng, op = setup
    g = _graph_with_plots(op, 2)
    g[0].enumeration_limit = 1
    g[0].item_fails = True
    with pytest.raises(ToolError) as ei:
        _style_plot(eng, plot_index=1, color="#ff0000")
    assert ei.value.code == "plot_metadata_unavailable"
    assert g[0].plots[1].color == (0, 0, 0)


def test_style_plot_refuses_item_fallback_for_writes(setup):
    eng, op = setup
    g = _graph_with_plots(op, 1)
    g[0].enumeration_limit = 0
    with pytest.raises(ToolError) as ei:
        _style_plot(eng, color="#ff0000")
    assert ei.value.code == "plot_metadata_unavailable"
    assert g[0].plots[0].color == (0, 0, 0)


def test_style_plot_rolls_back_on_partial_failure(setup):
    eng, op = setup
    g = _graph_with_plots(op, 1)
    p = g[0].plots[0]
    p.fail_symbol = True
    with pytest.raises(ToolError) as ei:
        _style_plot(eng, color="#ff0000", symbol_size=9)
    assert ei.value.code == "style_failed"
    assert ei.value.details["rolled_back"] == ["color"]
    assert p.color == (0, 0, 0)


def test_style_plot_readback_mismatch_is_error(setup):
    eng, op = setup
    g = _graph_with_plots(op, 1)
    g[0].plots[0].ignore_line_width = True
    with pytest.raises(ToolError) as ei:
        _style_plot(eng, line_width=2.5)
    assert ei.value.code == "style_not_applied"


def test_style_plot_success_and_invalid_color_before_writes(setup):
    eng, op = setup
    g = _graph_with_plots(op, 1)
    snap = _style_plot(eng, color="#0072B2", line_width=2, symbol_size=7.5)
    info = snap["layers"][0]["plots"][0]
    assert (info["color"], info["line_width"], info["symbol_size"]) == ("#0072b2", 2, 7.5)
    for bad in ("blue-ish", "red)+0;doc -s;(", "#12345"):
        with pytest.raises(ToolError) as ei:
            _style_plot(eng, color=bad, line_width=3)
        assert ei.value.code == "invalid_color"
    assert g[0].plots[0].line_width == 2
    snap = _style_plot(eng, color="Dark Gray")
    assert snap["layers"][0]["plots"][0]["color"] == "#404040"
    snap = _style_plot(eng, color="#f80")
    assert snap["layers"][0]["plots"][0]["color"] == "#ff8800"


# ---------------------------------------------------------------- create / replace


def test_replace_failure_keeps_old_graph_and_removes_new(setup):
    eng, op = setup
    old = _graph_with_plots(op, 1)
    old.lname = "Target"
    op.books.append(FakeBook(op, "Data"))
    sheet = FakeSheet(op.books[-1])
    sheet.cols = 2
    op.books[-1].sheets.append(sheet)
    original_new_graph = op.new_graph

    def failing_new_graph(lname=""):
        g = original_new_graph(lname)
        g[0].add_plot_raises = True
        return g

    op.new_graph = failing_new_graph
    with pytest.raises(ToolError) as ei:
        eng.create_plot(workbook="Data", sheet=None, x_column=0, y_column=1, plot_type="line", graph_name="Target", replace=True)
    assert ei.value.details["new_graph_removed"] is True
    assert ei.value.details["existing_graph_kept"] is True
    assert op.graphs == [old]


def test_replace_success_removes_old_after_new_is_ready(setup):
    eng, op = setup
    old = _graph_with_plots(op, 1)
    old.lname = "Target"
    op.books.append(FakeBook(op, "Data"))
    sheet = FakeSheet(op.books[-1])
    sheet.cols = 2
    op.books[-1].sheets.append(sheet)
    snap = eng.create_plot(workbook="Data", sheet=None, x_column=0, y_column=1, plot_type="line", graph_name="Target", replace=True)
    assert snap["replaced_graph"] == "Graph1"
    assert [g.name for g in op.graphs] == [snap["graph"]]
    assert snap["plot_index"] == 0


# ---------------------------------------------------------------- import


def test_import_failure_removes_partial_workbook(setup):
    eng, op = setup
    op.sheet_fail_on_col = 1
    with pytest.raises(ToolError) as ei:
        eng.import_table(book_name="T", columns=["a", "b"], values=[[1, 2], [3, 4]], numeric=[True, True])
    assert ei.value.code == "import_failed"
    assert ei.value.details["partial_workbook_removed"] is True
    assert op.books == []


def test_import_value_mismatch_is_warned(setup):
    eng, op = setup
    op.sheet_corrupt = True
    out = eng.import_table(book_name="T", columns=["a"], values=[[1.0, 2.0]], numeric=[True])
    assert any("row 0" in w for w in out["warnings"])


# ---------------------------------------------------------------- save


def test_save_false_return_is_failure(setup, tmp_path):
    eng, op = setup
    op.save_result = False
    with pytest.raises(ToolError) as ei:
        eng.save_project(file_path=str(tmp_path / "a.opju"))
    assert ei.value.code == "save_failed"


def test_save_over_existing_file_must_change_it(setup, tmp_path):
    eng, op = setup
    target = tmp_path / "a.opju"
    target.write_bytes(b"old")
    op.save_writes = False
    with pytest.raises(ToolError) as ei:
        eng.save_project(file_path=str(target))
    assert ei.value.code == "save_failed"
    assert ei.value.details["file_existed_before"] is True


def test_save_reports_that_project_now_points_to_file(setup, tmp_path):
    eng, op = setup
    target = tmp_path / "proj.opju"
    op.project = (str(tmp_path) + os.sep, "proj")
    out = eng.save_project(file_path=str(target))
    assert out["verified"] is True
    assert out["project_now_points_here"] is True
    assert out["warnings"]


# ---------------------------------------------------------------- connection


def test_dead_connection_is_reattached_and_noticed(setup):
    eng, op = setup
    op.alive = False
    fresh = FakeOp()
    eng._load_originpro = lambda: fresh  # type: ignore[method-assign]
    out = eng.get_status()
    assert fresh.attached == 1
    assert out["reconnects"] == 1
    assert eng.pop_notices()


def test_enumeration_failure_is_not_reported_as_missing_workbook(setup):
    eng, op = setup
    op.pages = lambda kind: (_ for _ in ()).throw(OSError("busy"))  # type: ignore[method-assign]
    with pytest.raises(ToolError) as ei:
        eng.inspect_worksheet("Book1", None)
    assert ei.value.code == "origin_read_failed"


def test_status_reports_totals_and_truncation(setup):
    eng, op = setup
    for i in range(35):
        op.books.append(FakeBook(op, f"B{i}"))
    out = eng.get_status()
    assert out["workbook_count"] == 35
    assert len(out["workbooks"]) == 30
    assert out["truncated"] is True
