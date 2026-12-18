"""Small environment-driven settings and logging setup."""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def call_timeout_s() -> float:
    return env_float("ORIGIN_MCP_CALL_TIMEOUT", 120.0)


def state_dir() -> Path:
    raw = os.environ.get("ORIGIN_MCP_STATE_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP") or str(Path.home())
    return Path(base) / "origin-mcp-universal"


def configure_logging() -> None:
    level = os.environ.get("ORIGIN_MCP_LOG_LEVEL", "INFO").upper()
    logger = logging.getLogger()
    if getattr(logger, "_origin_mcp_configured", False):
        return
    logger.setLevel(getattr(logging, level, logging.INFO))
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(fmt)
    logger.addHandler(stream)
    try:
        log_dir = state_dir() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(log_dir / "server.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except Exception:
        pass
    logger._origin_mcp_configured = True  # type: ignore[attr-defined]


def preview_dir() -> Path:
    p = state_dir() / "preview"
    p.mkdir(parents=True, exist_ok=True)
    return p
