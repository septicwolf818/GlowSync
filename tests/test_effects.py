from __future__ import annotations

import numpy as np

from glowsync import effects


def test_average_effect_converts_bgr_to_rgb():
    frame = np.array([[[10, 20, 30]]], dtype=np.uint8)
    assert effects.effect_color(frame, "Average") == (30, 20, 10)


def test_solid_and_rainbow_effects():
    frame = np.zeros((2, 2, 3), dtype=np.uint8)
    assert effects.effect_color(frame, "Solid", solid_color=(1, 2, 3)) == (1, 2, 3)
    assert effects.effect_color(frame, "Rainbow", phase=0) == (255, 25, 25)


def test_vivid_effect_uses_dominant_color():
    frame = np.zeros((2, 2, 3), dtype=np.uint8)

    def dominant(*_args, **_kwargs):
        return (40, 80, 120)

    assert effects.effect_color(frame, "Vivid", dominant=dominant) == (120, 60, 0)


def test_smooth_first_sample_returns_target():
    smoother = effects.SmoothColor()
    assert smoother.next((200, 100, 50), dt=0.1) == (200, 100, 50)


def test_smooth_converges_to_target():
    smoother = effects.SmoothColor()
    smoother.next((0, 0, 0), dt=0.05)
    value = None
    for _ in range(400):
        value = smoother.next((255, 128, 64), dt=0.05)
    assert value is not None
    assert all(abs(v - t) <= 1 for v, t in zip(value, (255, 128, 64)))


def test_smooth_never_overshoots_target():
    smoother = effects.SmoothColor()
    smoother.next((10, 10, 10), dt=0.05)
    previous = (10, 10, 10)
    for _ in range(200):
        current = smoother.next((240, 240, 240), dt=0.05)
        for p, c in zip(previous, current):
            assert c >= p - 1e-9
            assert c <= 240 + 1e-9
        previous = current


def test_smooth_large_jumps_move_slower_than_small_ones():
    def progress(start, target):
        s = effects.SmoothColor(tau_min=0.08, tau_max=0.9)
        s.next(start, dt=0.1)
        total = max(abs(t - o) for t, o in zip(target, start)) or 1
        remaining = total
        for _ in range(6):  # 0.6 s of simulated runtime
            value = s.next(target, dt=0.1)
            remaining = max(abs(t - v) for t, v in zip(target, value))
        return (total - remaining) / total

    small = progress((100, 100, 100), (130, 130, 130))
    large = progress((0, 0, 0), (255, 255, 255))
    assert large < small
