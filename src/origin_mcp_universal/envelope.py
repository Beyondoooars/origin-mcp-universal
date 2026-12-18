"""JSON-safe result envelopes shared by every MCP tool."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .errors import ToolError


def json_safe(value: Any) -> Any:
    """Convert common Python/NumPy/path values to strict-JSON-friendly values."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v) for v in value]
    # numpy / pandas scalar (numpy is a transitive dependency of pandas)
    item = getattr(value, 'item', None)
    if callable(item):
        try:
            return json_safe(item())
        except Exception:
            pass
    try:
        import numpy as np
        if isinstance(value, np.generic):
            return json_safe(value.item())
    except Exception:
        pass
    return str(value)


def ok_envelope(data: dict[str, Any] | None = None, warnings: list[str] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": True}
    if data is not None:
        payload["data"] = json_safe(data)
    if warnings:
        payload["warnings"] = warnings
    return payload


def error_envelope(error: ToolError) -> dict[str, Any]:
    return {"ok": False, "error": error.to_error()}


def dumps(payload: dict[str, Any]) -> str:
    return json.dumps(json_safe(payload), ensure_ascii=False, allow_nan=False)
