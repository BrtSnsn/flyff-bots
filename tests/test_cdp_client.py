import base64
import io
import json

import cv2 as cv
import numpy as np
import pytest

from universe_bot.cdp_client import CDPClient, CDPError, discover_tab_ws_url


class _FakeHTTPResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class _FakeWS:
    def __init__(self, responses):
        self.sent = []
        self._responses = list(responses)
        self.closed = False

    def send(self, data: str):
        self.sent.append(json.loads(data))

    def recv(self) -> str:
        return self._responses.pop(0)

    def close(self):
        self.closed = True


def test_discover_tab_ws_url_matches_target():
    payload = json.dumps(
        [
            {"type": "page", "url": "https://google.com", "webSocketDebuggerUrl": "ws://x/1"},
            {"type": "page", "url": "https://universe.flyff.com/play", "webSocketDebuggerUrl": "ws://x/flyff"},
        ]
    ).encode("utf-8")
    ws_url = discover_tab_ws_url(opener=lambda _: _FakeHTTPResp(payload))
    assert ws_url == "ws://x/flyff"


def test_discover_tab_ws_url_raises_when_missing():
    payload = json.dumps([{"type": "page", "url": "https://google.com"}]).encode("utf-8")
    with pytest.raises(CDPError):
        discover_tab_ws_url(opener=lambda _: _FakeHTTPResp(payload))


def test_cdp_client_ignores_events_and_decodes_screenshot():
    img = np.full((20, 30, 3), (0, 128, 255), dtype=np.uint8)
    _, png = cv.imencode(".png", img)
    b64 = base64.b64encode(png.tobytes()).decode("ascii")

    ws = _FakeWS(
        [
            json.dumps({"method": "Network.webSocketFrameReceived", "params": {}}),
            json.dumps({"id": 1, "result": {"data": b64}}),
        ]
    )
    client = CDPClient("ws://fake", ws_factory=lambda _: ws)
    frame = client.capture_frame()
    assert frame.shape == (20, 30, 3)
    assert ws.sent[0]["method"] == "Page.captureScreenshot"
    client.close()
    assert ws.closed


def test_cdp_client_click_and_press_key():
    ws = _FakeWS(
        [
            json.dumps({"id": 1, "result": {}}),
            json.dumps({"id": 2, "result": {}}),
            json.dumps({"id": 3, "result": {}}),
            json.dumps({"id": 4, "result": {}}),
            json.dumps({"id": 5, "result": {}}),
        ]
    )
    client = CDPClient("ws://fake", ws_factory=lambda _: ws)
    client.click(100, 200, hold_sec=0)
    client.press_key("1", hold_sec=0)

    methods = [m["method"] for m in ws.sent]
    assert methods == [
        "Input.dispatchMouseEvent",
        "Input.dispatchMouseEvent",
        "Input.dispatchMouseEvent",
        "Input.dispatchKeyEvent",
        "Input.dispatchKeyEvent",
    ]
    assert ws.sent[3]["params"]["type"] == "rawKeyDown"
    assert ws.sent[3]["params"]["code"] == "Digit1"
    assert ws.sent[4]["params"]["type"] == "keyUp"

    with pytest.raises(ValueError):
        client.press_key("unsupported_key_name")
