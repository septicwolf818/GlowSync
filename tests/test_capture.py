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


def test_accent_color_finds_standing_out_element():
    # dark desktop with one red element: accent must be red, not black
    frame = np.zeros((80, 80, 3), dtype=np.uint8)
    frame[20:60, 20:60] = (0, 0, 255)  # pure red in BGR

    blue, green, red = latest.accent_color_bgr(frame)
    assert red > 200
    assert blue < 60
    assert green < 60


def test_accent_color_prefers_saturated_over_bright_background():
    # bright gray desktop with a small vivid green element
    frame = np.full((80, 80, 3), 120, dtype=np.uint8)
    frame[30:45, 30:45] = (80, 255, 20)  # green in BGR

    blue, green, red = latest.accent_color_bgr(frame)
    assert green > 180
    assert abs(green - red) > 60


def test_colorful_accent_ignores_grayscale_elements():
    # gray desktop, big bright white panel, small red icon: without the
    # chroma gate the white panel outscores the icon; with it, red wins.
    frame = np.full((160, 160, 3), 120, dtype=np.uint8)
    frame[16:144, 16:112] = (235, 235, 235)   # white panel, ~30% of screen
    frame[64:96, 128:152] = (0, 0, 220)       # red icon, ~3% of screen

    plain = latest.accent_color_bgr(frame)
    colorful = latest.accent_color_bgr(frame, min_chroma=0.16)

    blue, green, red = plain
    assert min(blue, green, red) > 140        # plain follows the white panel
    blue, green, red = colorful
    assert red > 150 and max(blue, green) < 90  # colorful stays red


def test_colorful_accent_falls_back_on_grayscale_screen():
    frame = np.full((64, 64, 3), 200, dtype=np.uint8)

    result = latest.accent_color_bgr(frame, min_chroma=0.16)

    assert all(abs(channel - 200) <= 25 for channel in result)


def test_accent_color_uniform_screen_follows_background():
    frame = np.full((64, 64, 3), 70, dtype=np.uint8)

    result = latest.accent_color_bgr(frame)
    assert all(abs(channel - 70) <= 12 for channel in result)


def test_accent_color_dark_screen_stays_dim():
    frame = np.full((64, 64, 3), 6, dtype=np.uint8)

    result = latest.accent_color_bgr(frame)
    assert max(result) <= 40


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
