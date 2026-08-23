"""Unit tests for the PipeWire capture loop."""
from __future__ import annotations

import time
import numpy as np
import pytest

from glowsync import capture as latest


def test_transition_color_basic(monkeypatch):
    # record calls and ensure 10 evenly spaced updates + final value
    calls = []

    class FakeWriter:
        def set_all(self, color):
            calls.append(color)

    # disable sleeping so test runs instantly
    monkeypatch.setattr(time, "sleep", lambda x: None)

    # starting from None should just apply once
    latest._transition_color(FakeWriter(), None, (10, 20, 30), interval=1.0, steps=10)
    assert calls == [(10, 20, 30)]

    calls.clear()
    # now transition from black to (100,50,0)
    latest._transition_color(FakeWriter(), (0, 0, 0), (100, 50, 0), interval=1.0, steps=10)
    assert len(calls) == 10
    assert calls[-1] == (100, 50, 0)
    # all intermediate steps should be monotonic in each channel
    for earlier, later in zip(calls, calls[1:]):
        assert earlier[0] <= later[0]
        assert earlier[1] <= later[1]
        assert earlier[2] <= later[2]


def test_run_loop_gradual(monkeypatch):
    # simulate two color changes and ensure output sequence contains
    # an initial black and then a ramp to red (255,0,0)
    recorded = []

    class FakeWriter:
        def __init__(self, client):
            pass

        def set_all(self, color):
            recorded.append(color)
            # force exit after a bunch of updates
            if len(recorded) > 20:
                raise KeyboardInterrupt

    monkeypatch.setattr(latest, "RGBWriter", FakeWriter)
    monkeypatch.setattr(latest, "acquire_portal_stream", lambda: (0, 0))
    # supply two frames: first black, then blue in BGR (makes red after swap)
    frames = [np.zeros((1, 1, 3), dtype=np.uint8), np.array([[[0, 0, 255]]], dtype=np.uint8)]

    class DummyCapture:
        def capture_frame(self, timeout=5.0):
            if not frames:
                raise KeyboardInterrupt
            return frames.pop(0)

    monkeypatch.setattr(latest, "ScreenCastCapture", lambda fd, node_id: DummyCapture())
    # dominant_color_bgr simply returns pixel value so we can predict
    monkeypatch.setattr(latest, "dominant_color_bgr", lambda img, k, downsample: tuple(int(c) for c in img[0, 0, :]))
    # avoid real sleeping
    monkeypatch.setattr(time, "sleep", lambda s: None)

    # run the loop; it will break via KeyboardInterrupt from FakeWriter
    latest.run_loop(interval=1.0, downsample=1, client=None, preview=False)

    # first call should be black, last should be red
    assert recorded[0] == (0, 0, 0)
    assert recorded[-1] == (255, 0, 0)
    # there should be more than 1 update, confirming a transition happened
    assert len(recorded) > 1


def test_smooth_mode_engages_mid_run(monkeypatch):
    """Smooth toggled while running must ramp later target changes instead of jumping."""
    import numpy as np
    import time as _time
    from glowsync.controller import GlowController
    from glowsync import capture as latest

    white = np.full((64, 64, 3), 255, np.uint8)
    black = np.zeros((64, 64, 3), np.uint8)
    holder = {"frame": white}

    class FakeCapture:
        def __init__(self, fd, node_id):
            pass

        def capture_frame(self, timeout=None):
            return holder["frame"]

        def close(self):
            pass

    sent = []

    class FakeWriter:
        def __init__(self, client):
            pass

        def set_all(self, color):
            sent.append(tuple(int(x) for x in color))

    monkeypatch.setattr(latest, "acquire_portal_stream", lambda: (7, 42))
    monkeypatch.setattr(latest, "ScreenCastCapture", FakeCapture)
    monkeypatch.setattr(latest, "RGBWriter", FakeWriter)

    class FakeClient:
        def __init__(self, address=None, port=None, name=None):
            self.devices = [object()]

    monkeypatch.setattr("glowsync.controller.OpenRGBClient", FakeClient)

    statuses = []
    c = GlowController(statuses.append, lambda col: None)
    try:
        c.start("Dominant", 0.05, 1.0, (255, 80, 20), "127.0.0.1", 6742, smooth=False)
        deadline = _time.monotonic() + 3
        while (not sent or sent[-1] != (255, 255, 255)) and _time.monotonic() < deadline:
            _time.sleep(0.01)
        assert sent and sent[-1] == (255, 255, 255), f"never settled on white: {sent}"

        # enable smooth while showing white, then darken the screen
        c.update("Dominant", 0.05, 1.0, (255, 80, 20), smooth=True)
        _time.sleep(0.15)
        holder["frame"] = black
        mark = len(sent)
        deadline = _time.monotonic() + 8
        while len(sent) < mark + 120 and _time.monotonic() < deadline:
            _time.sleep(0.01)
    finally:
        c.stop()
        _time.sleep(0.1)

    post = sent[mark:]
    assert post, "no writes after screen change"
    first5_max = max(v for s in post[:5] for v in s)
    assert first5_max > 60, f"jumped to target instantly: {post[:5]}"
    assert any(0 < v < 255 for s in post for v in s), f"no intermediate ramp: {post[:10]}"
    assert min(v for s in post[-10:] for v in s) < 40, f"never approached black: {post[-5:]}"
