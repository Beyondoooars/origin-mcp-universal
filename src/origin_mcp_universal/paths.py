"""Absolute-path validation and optional allowed-root enforcement."""

from __future__ import annotations

import os
from pathlib import Path

from .errors import ToolError


def allowed_roots() -> list[Path]:
    raw = os.environ.get("ORIGIN_MCP_ALLOWED_ROOTS", "").strip()
    if not raw:
        return []
    return [Path(part.strip()).expanduser().resolve(strict=False) for part in raw.split(os.pathsep) if part.strip()]


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        # Windows paths are case-insensitive and resolve() usually normalises this; be explicit.
        return os.path.normcase(str(path)).startswith(os.path.normcase(str(root)) + os.sep)


def _ensure_allowed(path: Path) -> None:
    roots = allowed_roots()
    if roots and not any(_is_within(path, root) for root in roots):
        raise ToolError(
            "path_not_allowed",
            "路径不在 ORIGIN_MCP_ALLOWED_ROOTS 允许的范围内。",
            recoverable=True,
            next_actions=["换用允许目录下的文件，或调整环境变量 ORIGIN_MCP_ALLOWED_ROOTS。"],
            details={"path": str(path), "allowed_roots": [str(r) for r in roots]},
        )


def input_path(path_text: str) -> Path:
    if not path_text or not str(path_text).strip():
        raise ToolError("invalid_path", "文件路径不能为空。", recoverable=True)
    candidate = Path(str(path_text).strip()).expanduser()
    if not candidate.is_absolute():
        raise ToolError(
            "path_not_absolute",
            "请传入文件的绝对路径（服务的工作目录不固定）。",
            recoverable=True,
            next_actions=["传入如 D:\\Data\\sample.csv 的绝对路径。"],
            details={"path": str(path_text)},
        )
    path = candidate.resolve(strict=False)
    _ensure_allowed(path)
    if not path.exists():
        raise ToolError(
            "file_not_found",
            f"找不到文件：{path}",
            recoverable=True,
            next_actions=["确认文件存在并检查路径拼写。"],
            details={"path": str(path)},
        )
    if not path.is_file():
        raise ToolError("not_a_file", f"路径不是文件：{path}", recoverable=True)
    return path


def output_path(path_text: str, expected_suffix: str) -> Path:
    """Validate an output path and return the final path (adds suffix when missing)."""
    if not path_text or not str(path_text).strip():
        raise ToolError("invalid_path", "输出文件路径不能为空。", recoverable=True)
    candidate = Path(str(path_text).strip()).expanduser()
    if not candidate.is_absolute():
        raise ToolError(
            "path_not_absolute",
            "输出路径必须是绝对路径（服务的工作目录不固定）。",
            recoverable=True,
            details={"path": str(path_text)},
        )
    if candidate.suffix == "":
        candidate = candidate.with_suffix(expected_suffix)
    if candidate.suffix.lower() != expected_suffix.lower():
        raise ToolError(
            "extension_mismatch",
            f"输出文件后缀应为 {expected_suffix}，实际为 {candidate.suffix}。",
            recoverable=True,
            next_actions=[f"改名为 {expected_suffix} 后缀，或换一个路径。"],
            details={"path": str(candidate), "expected_suffix": expected_suffix},
        )
    path = candidate.resolve(strict=False)
    _ensure_allowed(path)
    if not path.parent.exists():
        raise ToolError(
            "parent_not_found",
            f"输出目录不存在：{path.parent}",
            recoverable=True,
            next_actions=["先创建目录，或改用已存在目录的路径。"],
            details={"parent": str(path.parent)},
        )
    if path.exists() and not path.is_file():
        raise ToolError("not_a_file", f"输出路径已存在但不是文件：{path}", recoverable=True)
    return path


def ensure_absent_or_overwrite(path: Path, overwrite: bool) -> None:
    if path.exists() and not overwrite:
        raise ToolError(
            "file_exists",
            f"文件已存在：{path}",
            recoverable=True,
            next_actions=["换一个文件名，或确认覆盖后传入 overwrite=true。"],
            details={"path": str(path)},
        )
