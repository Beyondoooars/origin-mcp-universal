"""Error types shared by the service layer and MCP wrappers."""

from __future__ import annotations

from typing import Any


class ToolError(Exception):
    """A user-facing, structured tool failure."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        recoverable: bool = False,
        next_actions: list[str] | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.recoverable = recoverable
        self.next_actions = list(next_actions or [])
        self.details = details

    def to_error(self) -> dict[str, Any]:
        error: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "recoverable": self.recoverable,
            "next_actions": self.next_actions,
        }
        if self.details:
            error["details"] = self.details
        return error
