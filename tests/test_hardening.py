"""Tests for the v0.1.1 hardening of worker, server and service layers."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid

import pytest

from origin_mcp_universal import server
from origin_mcp_universal.errors import ToolError
from origin_mcp_universal.locks import NamedMutex
from origin_mcp_universal.service import OriginService
from origin_mcp_universal.worker import ABANDONED_WARNING, SerialWorker


@pytest.mark.skipif(os.name != "nt", reason="WAIT_ABANDONED is a Windows mutex state")
def test_abandoned_mutex_is_surfaced_as_warning():
    lock_name = "Local\\origin-mcp-test-" + uuid.uuid4().hex
    holder: list[NamedMutex] = []

    def die_holding_lock():
        m = NamedMutex(lock_name)
        assert m.acquire(2)
        holder.append(m)  # keep the handle open; the owning thread exits without release

    t = threading.Thread(target=die_holding_lock)
    t.start()
    t.join()
    w = SerialWorker(lock_name=lock_name)
    try:
        out = w.call(lambda: {"value": 1}, timeout_s=5)
        assert out["warnings"] == [ABANDONED_WARNING]
        assert w.abandoned_count == 1
        assert "warnings" not in w.call(lambda: {"value": 2}, timeout_s=5)
    finally:
        w.shutdown(timeout_s=5)


def test_timeout_reports_the_running_job():
    lock_name = "Local\\origin-mcp-test-" + uuid.uuid4().hex
    w = SerialWorker(lock_name=lock_name)
    try:
        with pytest.raises(ToolError) as ei:
            w.call(lambda: time.sleep(0.5), timeout_s=0.1, label="origin_import_table")
        running = ei.value.details["running_job"]
        assert running["label"] == "origin_import_table"
        assert running["running_seconds"] >= 0
    finally:
        w.shutdown(timeout_s=2)


class _StubService:
    def __init__(self):
        self.threads: list[int] = []

    def status(self):
        self.threads.append(threading.get_ident())
        time.sleep(0.2)
        return {"connected": True}

    def help(self, topic="overview"):
        self.threads.append(threading.get_ident())
        return {"topic": topic}


def test_tools_run_off_the_event_loop(monkeypatch):
    stub = _StubService()
    monkeypatch.setattr(server, "get_service", lambda: stub)

    async def scenario():
        loop_thread = threading.get_ident()
        started = time.perf_counter()
        slow = asyncio.create_task(server.mcp.call_tool("origin_status", {}))
        await asyncio.sleep(0.02)
        fast = await server.mcp.call_tool("origin_help", {"topic": "overview"})
        fast_done = time.perf_counter() - started
        slow_result = await slow
        return loop_thread, fast, fast_done, slow_result

    loop_thread, fast, fast_done, slow_result = asyncio.run(scenario())
    assert fast.isError is False
    assert slow_result.isError is False
    assert json.loads(fast.content[0].text)["ok"] is True
    assert json.loads(slow_result.content[0].text)["ok"] is True
    assert fast_done < 0.15  # help answered while status was still blocking
    assert loop_thread not in stub.threads


def test_export_path_with_labtalk_substitution_is_refused(tmp_path):
    folder = tmp_path / "50%done"
    folder.mkdir()
    svc = OriginService()
    try:
        with pytest.raises(ToolError) as ei:
            svc.export_graph("Graph1", str(folder / "fig.png"))
        assert ei.value.code == "unsupported_path_character"
    finally:
        svc.close()


def test_prune_preview_dir_keeps_newest_pngs_and_ignores_other_files(tmp_path):
    from origin_mcp_universal.config import prune_preview_dir

    keep_note = tmp_path / "notes.txt"
    keep_note.write_text("do not delete", encoding="utf-8")
    pngs = []
    for i in range(6):
        p = tmp_path / f"Graph1_{1000 + i}.png"
        p.write_bytes(b"png")
        os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
        pngs.append(p)

    assert prune_preview_dir(keep=0, directory=tmp_path) == 0
    assert len(list(tmp_path.glob("*.png"))) == 6

    removed = prune_preview_dir(keep=3, directory=tmp_path)
    assert removed == 3
    remaining = sorted(p.name for p in tmp_path.glob("*.png"))
    assert remaining == ["Graph1_1003.png", "Graph1_1004.png", "Graph1_1005.png"]
    assert keep_note.exists()
