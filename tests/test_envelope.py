import json
import math

from origin_mcp_universal.envelope import dumps, error_envelope, json_safe, ok_envelope
from origin_mcp_universal.errors import ToolError


def test_json_safe_and_envelopes():
    data = json_safe({"x": float("nan"), "y": (1, 2), "z": "中文"})
    assert data["x"] is None and data["y"] == [1, 2]
    text = dumps(ok_envelope({"a": 1}))
    parsed = json.loads(text)
    assert parsed["ok"] is True and parsed["data"]["a"] == 1


def test_error_envelope_shape():
    err = ToolError("bad_thing", "出了点问题", recoverable=True, next_actions=["retry"])
    payload = error_envelope(err)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "bad_thing"
    assert payload["error"]["recoverable"] is True
    assert payload["error"]["next_actions"] == ["retry"]
    assert "data" not in payload
