"""Read CSV/TXT/XLSX inputs into a clean pandas table."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pandas as pd

from .errors import ToolError

MAX_COLUMNS = 200
MAX_ROWS = 2_000_000


def _decode_text(raw: bytes, encoding: str | None) -> str:
    encodings = [encoding] if encoding else ["utf-8-sig", "utf-8", "gb18030", "cp1252"]
    last_error: Exception | None = None
    for enc in encodings:
        try:
            return raw.decode(enc or "utf-8")
        except (UnicodeDecodeError, LookupError) as exc:
            last_error = exc
    raise ToolError(
        "encoding_failed",
        "无法识别文本文件编码，请另存为 UTF-8 后重试。",
        recoverable=True,
        next_actions=["用记事本或 Excel 将文件另存为 UTF-8 CSV。"],
    ) from last_error


def _normalise_columns(columns: list[Any]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for i, raw in enumerate(columns):
        name = str(raw).strip() if raw is not None else ""
        if not name or name.lower() == "nan":
            name = f"Column{i + 1}"
        base = name
        n = 2
        while name.lower() in seen:
            name = f"{base}_{n}"
            n += 1
        seen.add(name.lower())
        cleaned.append(name)
    return cleaned


def _cell(value: Any) -> Any:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    if isinstance(value, (bool, int, float, str)):
        return value
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return _cell(item())
        except Exception:
            pass
    return str(value)


def table_values(df: pd.DataFrame) -> list[list[Any]]:
    """Return column-major values as plain Python objects with None for missing cells."""
    out: list[list[Any]] = []
    for column in df.columns:
        out.append([_cell(v) for v in df[column].tolist()])
    return out


def load_table(
    path: Path,
    *,
    excel_sheet: str | int | None = None,
    delimiter: str | None = None,
    encoding: str | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    suffix = path.suffix.lower()
    warnings: list[str] = []
    try:
        if suffix in (".csv", ".tsv", ".tab", ".txt", ".dat"):
            text = _decode_text(path.read_bytes(), encoding)
            if delimiter:
                sep = delimiter
                engine = "python" if len(delimiter) > 1 else None
            elif suffix in (".tsv", ".tab"):
                sep, engine = "\t", None
            elif suffix == ".csv":
                sep, engine = ",", None
            else:
                sep, engine = None, "python"
            kwargs: dict[str, Any] = {"sep": sep}
            if engine:
                kwargs["engine"] = engine
            df = pd.read_csv(io.StringIO(text), **kwargs)
        elif suffix in (".xlsx", ".xls"):
            df = pd.read_excel(path, sheet_name=excel_sheet if excel_sheet is not None else 0)
        else:
            raise ToolError(
                "unsupported_format",
                f"不支持的表格格式：{suffix or '（无后缀）'}",
                recoverable=True,
                next_actions=["使用 .csv、.tsv、.txt、.xlsx 或 .xls 文件。"],
            )
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(
            "table_read_failed",
            f"读取表格失败：{exc}",
            recoverable=True,
            next_actions=["检查文件是否损坏、编码/分隔符是否正确；Excel 文件可检查工作表名称。"],
            details={"path": str(path), "suffix": suffix},
        ) from exc

    # Excel header names can be non-string and duplicate; always normalise for the Origin workbook.
    df.columns = _normalise_columns(list(df.columns))
    df = df.dropna(how="all")
    if df.shape[1] == 0 or df.shape[0] == 0:
        raise ToolError("empty_table", "表格没有可用数据行或列。", recoverable=True)
    if df.shape[1] > MAX_COLUMNS:
        raise ToolError("too_many_columns", f"列数 {df.shape[1]} 超过上限 {MAX_COLUMNS}。", recoverable=True)
    if df.shape[0] > MAX_ROWS:
        raise ToolError("too_many_rows", f"行数 {df.shape[0]} 超过上限 {MAX_ROWS}。", recoverable=True)
    if suffix in (".txt", ".dat") and df.shape[1] == 1:
        warnings.append("只解析到 1 列：如果原文件不是单列，请传入 delimiter（如逗号或制表符）。")
    return df, warnings


def describe_dataframe(df: pd.DataFrame, preview_rows: int = 5) -> dict[str, Any]:
    """Compact column metadata derived from the source table (for immediate import feedback)."""
    cols: list[dict[str, Any]] = []
    for i, name in enumerate(df.columns):
        s = df[name]
        is_num = bool(pd.api.types.is_numeric_dtype(s))
        notna = s.dropna()
        item: dict[str, Any] = {
            "index": i,
            "name": str(name),
            "kind": "number" if is_num else "text",
            "non_empty": int(notna.shape[0]),
        }
        if is_num and notna.shape[0]:
            item["min"] = float(notna.min())
            item["max"] = float(notna.max())
        cols.append(item)
    sample = [[_cell(v) for v in row] for row in df.head(preview_rows).itertuples(index=False, name=None)]
    return {"rows": int(df.shape[0]), "cols": int(df.shape[1]), "columns": cols, "sample": sample, "sample_rows": min(preview_rows, int(df.shape[0]))}
