"""Threaded runtime controller for the GTK application."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable

from openrgb import OpenRGBClient

from . import capture, effects

# Status tuples sent to the UI thread. Keeping them structured (instead of
# pre-formatted English strings) lets the GUI translate everything properly.
Status = tuple


class GlowController:
    """Own the capture/OpenRGB loop without blocking the GTK main thread."""

    def __init__(self, status: Callable[[Status], None], color: Callable[[effects.Color], None]):
        self._status = status
        self._color = color
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._settings_lock = threading.Lock()
        self._settings: tuple[str, float, float, effects.Color, bool] | None = None
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, effect: str, interval: float, brightness: float, solid_color: effects.Color, host: str, port: int, smooth: bool = False) -> None:
        if self.running:
            return
        with self._settings_lock:
            self._settings = (effect, interval, brightness, solid_color, smooth)
        self._stop.clear()
        self._wake.clear()
        self._thread = threading.Thread(
            target=self._run,
            args=(effect, interval, brightness, solid_color, host, port, smooth),
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def update(
        self,
        effect: str,
        interval: float,
        brightness: float,
        solid_color: effects.Color,
        smooth: bool = False,
    ) -> None:
        """Change settings while running and wake the worker immediately."""
        with self._settings_lock:
            self._settings = (effect, interval, brightness, solid_color, smooth)
        self._wake.set()

    def _get_settings(self) -> tuple[str, float, float, effects.Color, bool]:
        with self._settings_lock:
            if self._settings is None:
                raise RuntimeError("controller has not been started")
            return self._settings

    def _run(self, effect: str, interval: float, brightness: float, solid_color: effects.Color, host: str, port: int, smooth: bool = False) -> None:
        screen = None
        try:
            # Fail fast on OpenRGB before asking for screen access, so a
            # stopped SDK server never costs the user a permission dialog.
            self._status(("connecting",))
            try:
                client = OpenRGBClient(address=host, port=port, name="GlowSync")
            except (OSError, socket.gaierror) as exc:
                self._status(("error", "connection", host, port, str(exc)))
                return
            writer = capture.RGBWriter(client)

            self._status(("screen-permission",))
            try:
                fd, node_id = capture.acquire_portal_stream()
            except capture.ScreenCaptureError as exc:
                self._status(("error", "screen", str(exc)))
                return
            if self._stop.is_set():
                return

            screen = capture.ScreenCastCapture(fd=fd, node_id=node_id)
            self._status(("running", len(client.devices)))
            smoother: effects.SmoothColor | None = effects.SmoothColor() if smooth else None
            last_color: effects.Color = (0, 0, 0)
            phase = 0.0
            last_tick = time.monotonic()

            while not self._stop.is_set():
                effect, interval, brightness, solid_color, smooth = self._get_settings()
                # Smooth mode can be toggled while running; engage/disengage
                # the filter on the fly, seeded from the color on the LEDs so
                # flipping the switch never causes a jump of its own.
                if smooth and smoother is None:
                    smoother = effects.SmoothColor()
                    smoother.seed(last_color)
                elif not smooth and smoother is not None:
                    smoother = None
                frame = screen.capture_frame(timeout=max(1.0, interval * 4))
                color = effects.effect_color(frame, effect, phase, solid_color)
                color = effects.apply_brightness(color, brightness)
                now = time.monotonic()
                dt = now - last_tick
                last_tick = now
                if smoother is not None:
                    color = smoother.next(color, dt)
                writer.set_all(color)
                last_color = color
                self._color(color)
                phase = (phase + interval * 0.08) % 1.0
                self._wake.wait(max(0.01, interval))
                self._wake.clear()
        except KeyboardInterrupt:
            print("\n[Controller] Exiting on user request.")
        except (OSError, socket.gaierror) as exc:
            self._status(("error", "connection", host, port, str(exc)))
        except Exception as exc:
            self._status(("error", "runtime", str(exc)))
        finally:
            if screen is not None:
                screen.close()
            self._status(("stopped",))
