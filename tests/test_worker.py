import threading
import uuid

import pytest

from origin_mcp_universal.worker import SerialWorker


def test_worker_uses_one_thread_and_propagates_errors():
    lock_name = "Local\\origin-mcp-test-" + uuid.uuid4().hex
    w = SerialWorker(lock_name=lock_name)
    try:
        first = w.call(threading.get_ident, timeout_s=5)
        second = w.call(threading.get_ident, timeout_s=5)
        assert first != threading.get_ident()
        assert first == second
        assert w.call(lambda: 7, timeout_s=5) == 7
        def boom():
            raise RuntimeError("boom")
        with pytest.raises(RuntimeError):
            w.call(boom, timeout_s=5)
        assert w.call(lambda: "still alive", timeout_s=5) == "still alive"
    finally:
        w.shutdown(timeout_s=5)


def test_worker_timeout_is_structured():
    from origin_mcp_universal.errors import ToolError
    import time
    lock_name = "Local\\origin-mcp-test-" + uuid.uuid4().hex
    w = SerialWorker(lock_name=lock_name)
    try:
        with pytest.raises(ToolError) as ei:
            w.call(lambda: time.sleep(0.4), timeout_s=0.05)
        assert ei.value.code == "origin_timeout"
        assert w.call(lambda: 1, timeout_s=2) == 1
    finally:
        w.shutdown(timeout_s=2)
