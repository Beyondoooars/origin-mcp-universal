import os

import pytest

from origin_mcp_universal.errors import ToolError
from origin_mcp_universal.paths import ensure_absent_or_overwrite, input_path, output_path


def test_input_requires_absolute(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("x\n1\n", encoding="utf-8")
    with pytest.raises(ToolError) as ei:
        input_path("a.csv")
    assert ei.value.code == "path_not_absolute"
    assert input_path(str(p)) == p.resolve()


def test_missing_input_is_structured(tmp_path):
    with pytest.raises(ToolError) as ei:
        input_path(str(tmp_path / "nope.csv"))
    assert ei.value.code == "file_not_found"
    assert ei.value.recoverable


def test_allowed_roots(monkeypatch, tmp_path):
    inside = tmp_path / "allowed"
    inside.mkdir()
    p = inside / "a.csv"
    p.write_text("x\n1\n", encoding="utf-8")
    outside = tmp_path / "outside.csv"
    outside.write_text("x\n1\n", encoding="utf-8")
    monkeypatch.setenv("ORIGIN_MCP_ALLOWED_ROOTS", str(inside))
    assert input_path(str(p)) == p.resolve()
    with pytest.raises(ToolError) as ei:
        input_path(str(outside))
    assert ei.value.code == "path_not_allowed"


def test_output_adds_suffix_and_guards_overwrite(tmp_path):
    out = output_path(str(tmp_path / "figure"), ".png")
    assert out.name == "figure.png"
    out.write_bytes(b"x")
    with pytest.raises(ToolError) as ei:
        ensure_absent_or_overwrite(out, False)
    assert ei.value.code == "file_exists"
    ensure_absent_or_overwrite(out, True)
    with pytest.raises(ToolError) as ei:
        output_path(str(tmp_path / "figure.jpg"), ".png")
    assert ei.value.code == "extension_mismatch"


def test_output_missing_parent(tmp_path):
    with pytest.raises(ToolError) as ei:
        output_path(str(tmp_path / "no_dir" / "out.png"), ".png")
    assert ei.value.code == "parent_not_found"
