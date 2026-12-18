"""Cross-process serialization for Origin COM access on Windows."""

from __future__ import annotations

import os
import threading
import time


WAIT_OBJECT_0 = 0x00000000
WAIT_ABANDONED = 0x00000080
WAIT_TIMEOUT = 0x00000102
WAIT_FAILED = 0xFFFFFFFF


class NamedMutex:
    """A Windows named mutex; a no-op local lock on other platforms."""

    def __init__(self, name: str = "Local\\origin-mcp-universal-com") -> None:
        self.name = name
        self._handle = None
        self._fallback = threading.Lock()
        self._is_windows = os.name == "nt"
        # True when the last successful acquire inherited a mutex whose previous owner
        # died without releasing it (WAIT_ABANDONED): the previous Origin call may have
        # been interrupted half-way.
        self.abandoned = False

    def acquire(self, timeout_s: float | None = None) -> bool:
        self.abandoned = False
        if not self._is_windows:
            return self._fallback.acquire(timeout=timeout_s)
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel32.ReleaseMutex.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.CreateMutexW(None, False, self.name)
        if not handle:
            return False
        if timeout_s is None:
            ms = 0xFFFFFFFF
        else:
            ms = max(0, int(timeout_s * 1000))
        result = kernel32.WaitForSingleObject(handle, ms)
        if result not in (WAIT_OBJECT_0, WAIT_ABANDONED):
            kernel32.CloseHandle(handle)
            return False
        self._handle = handle
        self._kernel32 = kernel32
        self.abandoned = result == WAIT_ABANDONED
        return True

    def release(self) -> None:
        if not self._is_windows:
            try:
                self._fallback.release()
            except RuntimeError:
                pass
            return
        if self._handle:
            self._kernel32.ReleaseMutex(self._handle)
            self._kernel32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self) -> "NamedMutex":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()
