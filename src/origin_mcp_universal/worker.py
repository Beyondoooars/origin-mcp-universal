"""A single dedicated worker thread for all Origin COM calls."""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Any, Callable

from .errors import ToolError
from .locks import NamedMutex

LOG = logging.getLogger(__name__)

ABANDONED_WARNING = (
    "上一个持有 Origin 自动化锁的进程没有正常释放就结束了（WAIT_ABANDONED），"
    "它当时的 Origin 操作可能只做了一半。请用 origin_status / origin_inspect_* 核对当前状态。"
)


@dataclass
class _Job:
    fn: Callable[[], Any]
    deadline: float
    future: Future
    label: str = ""


class SerialWorker:
    """Run every Origin call on one long-lived STA thread and serialize across processes."""

    def __init__(self, lock_name: str = "Local\\origin-mcp-universal-com") -> None:
        self._queue: queue.Queue[_Job | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock_name = lock_name
        self._state_lock = threading.Lock()
        self._current: tuple[str, float] | None = None
        self._com_init_error: str | None = None
        self.abandoned_count = 0

    def start(self) -> None:
        with self._state_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, name="origin-com-worker", daemon=True)
            self._thread.start()

    def current_job(self) -> dict[str, Any] | None:
        """The job running on the worker right now (label and seconds running), if any."""
        cur = self._current
        if cur is None:
            return None
        label, started = cur
        return {"label": label, "running_seconds": round(time.monotonic() - started, 1)}

    def call(self, fn: Callable[[], Any], timeout_s: float = 120.0, label: str = "") -> Any:
        self.start()
        deadline = time.monotonic() + timeout_s
        future: Future = Future()
        self._queue.put(_Job(fn=fn, deadline=deadline, future=future, label=label or getattr(fn, "__name__", "")))
        try:
            return future.result(timeout=timeout_s)
        except FutureTimeout as exc:
            details: dict[str, Any] = {"timeout_seconds": timeout_s, "job": label or None}
            busy = self.current_job()
            if busy is not None:
                details["running_job"] = busy
            raise ToolError(
                "origin_timeout",
                f"等待 Origin 响应超时（{timeout_s:g} 秒）。操作可能仍在 Origin 内进行，请勿立即重试写操作。",
                recoverable=True,
                next_actions=[
                    "检查 Origin 是否弹出等待确认的对话框，手动处理后再调用 origin_status。",
                    "确认另一个进程或另一个 agent 是否正在操作同一个 Origin。",
                ],
                details=details,
            ) from exc

    def _init_com(self) -> None:
        try:
            import pythoncom  # type: ignore[import-not-found]
        except ImportError:
            if os.name == "nt":
                self._com_init_error = "pywin32 (pythoncom) 不可用"
                LOG.error("pythoncom import failed on Windows", exc_info=True)
            return
        try:
            pythoncom.CoInitialize()
        except Exception as exc:  # pragma: no cover - only relevant on real Windows runs
            self._com_init_error = f"{type(exc).__name__}: {exc}"
            LOG.error("CoInitialize failed on the Origin worker thread", exc_info=True)
        else:
            LOG.info("Origin worker thread %s initialised COM (STA)", threading.get_ident())

    def _run(self) -> None:
        self._init_com()
        try:
            while True:
                job = self._queue.get()
                if job is None:
                    break
                if self._com_init_error is not None:
                    job.future.set_exception(ToolError(
                        "com_init_failed",
                        f"Origin 工作线程初始化 COM 失败：{self._com_init_error}",
                        recoverable=False,
                        next_actions=["查看 origin-mcp-universal 日志；确认 pywin32 安装完整后重启 MCP 服务。"],
                    ))
                    continue
                started = time.monotonic()
                mutex = NamedMutex(self._lock_name)
                got = False
                try:
                    remaining = max(0.001, job.deadline - started)
                    got = mutex.acquire(remaining)
                    if not got:
                        job.future.set_exception(ToolError(
                            "origin_busy",
                            "另一个进程或另一个 MCP 会话正在占用 Origin 自动化通道。",
                            recoverable=True,
                            next_actions=["等前一个调用结束后重试 origin_status。"],
                        ))
                        continue
                    abandoned = mutex.abandoned
                    if abandoned:
                        self.abandoned_count += 1
                        LOG.warning("named mutex %s was abandoned by its previous owner", self._lock_name)
                    if time.monotonic() >= job.deadline:
                        job.future.set_exception(ToolError(
                            "origin_timeout",
                            "调用在排队等待 Origin 时已超过时限，未执行。",
                            recoverable=True,
                            next_actions=["检查先前调用是否仍阻塞后重试。"],
                        ))
                        continue
                    self._current = (job.label, time.monotonic())
                    try:
                        value = job.fn()
                    except BaseException as exc:
                        if abandoned and isinstance(exc, ToolError):
                            exc.details = dict(exc.details or {})
                            exc.details["previous_lock_owner_abandoned"] = True
                        job.future.set_exception(exc)
                    else:
                        if abandoned and isinstance(value, dict):
                            value.setdefault("warnings", []).append(ABANDONED_WARNING)
                        job.future.set_result(value)
                    finally:
                        self._current = None
                finally:
                    if got:
                        mutex.release()
        finally:
            try:
                import pythoncom  # type: ignore[import-not-found]
                if self._com_init_error is None:
                    pythoncom.CoUninitialize()
            except Exception:  # pragma: no cover
                LOG.debug("CoUninitialize unavailable", exc_info=True)

    def shutdown(self, detach: Callable[[], Any] | None = None, timeout_s: float = 5.0) -> None:
        """Best-effort release of the COM connection and the daemon thread."""
        if self._thread is None or not self._thread.is_alive():
            return
        if detach is not None:
            try:
                self.call(detach, timeout_s=timeout_s, label="detach")
            except Exception:
                LOG.debug("detach during shutdown failed", exc_info=True)
        self._queue.put(None)
        self._thread.join(timeout=timeout_s)
