from __future__ import annotations

import base64
import json
import time
from typing import Any, Callable
import urllib.request

import cv2 as cv
import numpy as np
import websocket


class CDPError(RuntimeError):
    """Raised when Chrome DevTools Protocol communication fails."""


_KEY_CODE_MAP: dict[str, tuple[str, str, int]] = {
    " ": (" ", "Space", 0x20),
    "tab": ("Tab", "Tab", 0x09),
    "enter": ("Enter", "Enter", 0x0D),
    "escape": ("Escape", "Escape", 0x1B),
}


def _resolve_key(key: str) -> tuple[str, str, int]:
    lower = key.lower()
    if lower in _KEY_CODE_MAP:
        return _KEY_CODE_MAP[lower]
    if len(key) == 1 and key.isdigit():
        return (key, f"Digit{key}", ord(key))
    if len(key) == 1 and key.isalpha():
        upper = key.upper()
        return (key, f"Key{upper}", ord(upper))
    if lower.startswith("f") and lower[1:].isdigit():
        fn_num = int(lower[1:])
        if 1 <= fn_num <= 12:
            return (f"F{fn_num}", f"F{fn_num}", 0x6F + fn_num)
    raise ValueError(f"Unsupported key specification: {key!r}")


def discover_tab_ws_url(
    host: str = "127.0.0.1",
    port: int = 9222,
    url_substring: str = "universe.flyff.com",
    opener: Callable[[str], Any] | None = None,
) -> str:
    """Query Chrome's /json/list endpoint and return the matching tab's WebSocket URL."""
    endpoint = f"http://{host}:{port}/json/list"
    open_fn = opener or (lambda u: urllib.request.urlopen(u, timeout=3.0))
    with open_fn(endpoint) as resp:
        targets = json.loads(resp.read().decode("utf-8"))

    for target in targets:
        if target.get("type") == "page" and url_substring in target.get("url", ""):
            ws_url = target.get("webSocketDebuggerUrl")
            if ws_url:
                return ws_url

    raise CDPError(
        f"No Chrome page tab matching {url_substring!r} found at {endpoint}. "
        "Ensure Chrome was launched with --remote-debugging-port."
    )


class CDPClient:
    """Minimal synchronous Chrome DevTools Protocol client scoped to a single tab."""

    def __init__(
        self,
        ws_url: str,
        ws_factory: Callable[[str], Any] | None = None,
        timeout_sec: float = 5.0,
    ) -> None:
        self.ws_url = ws_url
        self.timeout_sec = timeout_sec
        factory = ws_factory or (lambda u: websocket.create_connection(u, timeout=timeout_sec))
        self._ws = factory(ws_url)
        self._next_id = 1

    def close(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            finally:
                self._ws = None

    def send_command(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._ws is None:
            raise CDPError("CDPClient is closed")

        cmd_id = self._next_id
        self._next_id += 1
        payload = {"id": cmd_id, "method": method, "params": params or {}}
        self._ws.send(json.dumps(payload))

        deadline = time.monotonic() + self.timeout_sec
        while time.monotonic() < deadline:
            raw = self._ws.recv()
            msg = json.loads(raw)
            if msg.get("id") != cmd_id:
                continue  # Ignore async CDP events
            if "error" in msg:
                raise CDPError(f"CDP error on {method}: {msg['error']}")
            return msg.get("result", {})

        raise CDPError(f"Timed out waiting for CDP response to {method}")

    def capture_frame(self) -> np.ndarray:
        """Capture the tab viewport as a BGR OpenCV ndarray."""
        result = self.send_command("Page.captureScreenshot", {"format": "png"})
        data_b64 = result.get("data")
        if not data_b64:
            raise CDPError("Page.captureScreenshot returned empty image data")
        png_bytes = base64.b64decode(data_b64)
        arr = np.frombuffer(png_bytes, dtype=np.uint8)
        frame = cv.imdecode(arr, cv.IMREAD_COLOR)
        if frame is None:
            raise CDPError("Failed to decode PNG screenshot from CDP")
        return frame

    def click(self, x: int, y: int, button: str = "left", hold_sec: float = 0.03) -> None:
        """Dispatch mouse move + press + release directly to the Chrome tab."""
        ix, iy = int(x), int(y)
        self.send_command("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": ix, "y": iy})
        self.send_command(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": ix, "y": iy, "button": button, "clickCount": 1},
        )
        if hold_sec > 0:
            time.sleep(hold_sec)
        self.send_command(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": ix, "y": iy, "button": button, "clickCount": 1},
        )

    def press_key(self, key: str, hold_sec: float = 0.04) -> None:
        """Dispatch keyDown + keyUp directly to the Chrome tab."""
        key_name, code, vk = _resolve_key(key)
        base = {"key": key_name, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
        self.send_command("Input.dispatchKeyEvent", {**base, "type": "rawKeyDown"})
        if hold_sec > 0:
            time.sleep(hold_sec)
        self.send_command("Input.dispatchKeyEvent", {**base, "type": "keyUp"})
