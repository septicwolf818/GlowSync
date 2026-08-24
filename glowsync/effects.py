"""Color effects used by the GTK controller and the command-line app."""

from __future__ import annotations

import colorsys
import math
from typing import Callable

import numpy as np

Color = tuple[int, int, int]

# Accent effect keeps LED brightness inside this HSV-value band so a
# blinding white element or a near-invisible dark one both land on a
# pleasant, visible level.
ACCENT_VALUE_RANGE = (0.2, 0.8)

# "Colorful accent" ignores clusters whose channel spread (max - min)
# stays below this fraction of full scale, so near-grayscale elements
# never win the accent - only genuinely colored ones do.
ACCENT_MIN_CHROMA = 0.16


def _clamp(value: float) -> int:
    return max(0, min(255, int(round(value))))


def apply_brightness(color: Color, brightness: float) -> Color:
    """Scale an RGB color by a 0..1 brightness value."""
    brightness = max(0.0, min(1.0, brightness))
    return tuple(_clamp(channel * brightness) for channel in color)  # type: ignore[return-value]


def clamp_value(color: Color, bounds: tuple[float, float] = ACCENT_VALUE_RANGE) -> Color:
    """Keep a color's HSV value (perceived brightness) inside ``bounds``.

    Hue and saturation are preserved, so the accent keeps its identity;
    only how intensely the LEDs show it is normalized.
    """
    low, high = bounds
    red, green, blue = (channel / 255 for channel in color)
    hue, saturation, value = colorsys.rgb_to_hsv(red, green, blue)
    red, green, blue = colorsys.hsv_to_rgb(hue, saturation, min(high, max(low, value)))
    return (_clamp(red * 255), _clamp(green * 255), _clamp(blue * 255))


def rainbow_color(phase: float) -> Color:
    """Return a smoothly cycling RGB color for ``phase`` in turns."""
    red, green, blue = colorsys.hsv_to_rgb(phase % 1.0, 0.9, 1.0)
    return (_clamp(red * 255), _clamp(green * 255), _clamp(blue * 255))


def vivid_color(color: Color) -> Color:
    """Increase saturation while preserving the source color's hue."""
    red, green, blue = (channel / 255 for channel in color)
    hue, saturation, value = colorsys.rgb_to_hsv(red, green, blue)
    red, green, blue = colorsys.hsv_to_rgb(hue, min(1.0, saturation * 1.8 + 0.1), value)
    return (_clamp(red * 255), _clamp(green * 255), _clamp(blue * 255))


def effect_color(
    frame_bgr: np.ndarray,
    effect: str,
    phase: float = 0.0,
    solid_color: Color = (255, 80, 20),
    dominant: Callable[..., tuple[int, int, int]] | None = None,
    accent: Callable[..., tuple[int, int, int]] | None = None,
) -> Color:
    """Compute the next RGB value for a named effect."""
    if effect == "Solid":
        return solid_color
    if effect == "Rainbow":
        return rainbow_color(phase)

    if accent is None:
        from .capture import accent_color_bgr

        accent = accent_color_bgr

    if effect == "Accent":
        blue, green, red = accent(frame_bgr)
        return clamp_value((_clamp(red), _clamp(green), _clamp(blue)))

    if effect == "Colorful accent":
        blue, green, red = accent(frame_bgr, min_chroma=ACCENT_MIN_CHROMA)
        return clamp_value((_clamp(red), _clamp(green), _clamp(blue)))

    if dominant is None:
        from .capture import dominant_color_bgr

        dominant = dominant_color_bgr

    if effect == "Average":
        blue, green, red = frame_bgr.mean(axis=(0, 1))
        color = (_clamp(red), _clamp(green), _clamp(blue))
    else:
        blue, green, red = dominant(frame_bgr, k=4, downsample=16)
        color = (_clamp(red), _clamp(green), _clamp(blue))
        if effect == "Vivid":
            color = vivid_color(color)
        elif effect == "Pulse":
            color = apply_brightness(color, 0.35 + 0.65 * ((math.sin(phase * math.tau) + 1) / 2))

    return color


class SmoothColor:
    """Adaptive critically-damped chase filter for LED colors.

    The response is the continuous analog of an ease-in-out bezier S-curve:
    changes start gently, accelerate through the middle and settle softly,
    without overshooting the target.  Small corrections converge almost
    instantly while large jumps are spread over up to ``tau_max`` seconds so
    the lights never flash when the scene changes abruptly.

    There is no transition queue: every call retargets the filter using the
    real elapsed ``dt``, so it always chases the freshest sample and cannot
    fall out of sync with the capture loop.
    """

    def __init__(
        self,
        tau_min: float = 0.08,
        tau_max: float = 0.9,
        small_delta: float = 10.0,
        large_delta: float = 110.0,
    ):
        self._tau_min = max(tau_min, 1e-3)
        self._tau_max = max(tau_max, self._tau_min)
        self._small_delta = small_delta
        self._large_delta = max(large_delta, small_delta + 1e-6)
        self._current: list[float] | None = None
        self._velocity = [0.0, 0.0, 0.0]

    def reset(self) -> None:
        self._current = None
        self._velocity = [0.0, 0.0, 0.0]

    def seed(self, color: Color) -> None:
        """Continue from ``color`` without snapping, e.g. when enabled mid-run."""
        self._current = [float(c) for c in color]
        self._velocity = [0.0, 0.0, 0.0]

    def _tau_for(self, delta: float) -> float:
        span = self._large_delta - self._small_delta
        frac = (delta - self._small_delta) / span
        frac = min(1.0, max(0.0, frac))
        return self._tau_min * (self._tau_max / self._tau_min) ** frac

    def next(self, target: Color, dt: float) -> Color:
        """Advance toward ``target`` over ``dt`` seconds and return the RGB to show."""
        if self._current is None:
            self._current = [float(c) for c in target]
            return (_clamp(target[0]), _clamp(target[1]), _clamp(target[2]))

        dt = min(max(dt, 1e-4), 1.0)
        delta = max(abs(t - c) for c, t in zip(self._current, target))
        tau = self._tau_for(delta)
        decay = math.exp(-dt / tau)

        out: list[float] = []
        for i, (c, t) in enumerate(zip(self._current, target)):
            offset = c - t
            drift = self._velocity[i] + offset / tau
            c_new = t + (offset + drift * dt) * decay
            v_new = (drift - (offset + drift * dt) / tau) * decay
            # snap when settled to avoid an endless asymptotic tail
            if abs(t - c_new) < 0.5 and abs(v_new) < 8.0:
                c_new = float(t)
                v_new = 0.0
            self._current[i] = c_new
            self._velocity[i] = v_new
            out.append(c_new)
        return (_clamp(out[0]), _clamp(out[1]), _clamp(out[2]))
