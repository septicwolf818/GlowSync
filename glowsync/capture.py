from __future__ import annotations

import time
import threading
import random
import string
from typing import Any, Protocol, Tuple

import numpy as np
import cv2

import dbus
import dbus.mainloop.glib
from gi.repository import GLib  # type: ignore

from openrgb import OpenRGBClient
from openrgb.utils import RGBColor


# -----------------------------
# Custom Exceptions
# -----------------------------
class ScreenCaptureError(RuntimeError):
    pass


# -----------------------------
# Writer protocol
# -----------------------------
class ColorWriter(Protocol):
    """Anything that can apply an RGB color to all devices."""

    def set_all(self, color: Tuple[int, int, int]) -> None: ...


# -----------------------------
# Portal session acquisition
# -----------------------------
def acquire_portal_stream() -> Tuple[int, int]:
    """
    Show the GNOME screen picker dialog and return (fd, node_id)
    for use with pipewiresrc.
    """
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)

    session_bus = dbus.SessionBus()
    portal = session_bus.get_object(
        'org.freedesktop.portal.Desktop',
        '/org/freedesktop/portal/desktop'
    )
    screencast = dbus.Interface(portal, 'org.freedesktop.portal.ScreenCast')

    loop = GLib.MainLoop()
    result: dict[str, Any] = {'fd': None, 'node_id': None, 'error': None}
    session_path = None

    def random_token():
        return ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))

    sender = session_bus.get_unique_name().replace('.', '_').lstrip(':')

    def make_request_path(token):
        return f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    def on_create_session(response, results):
        nonlocal session_path
        if response != 0:
            result['error'] = "Session creation failed"
            loop.quit()
            return
        session_path = str(results['session_handle'])
        print(f"[Portal] Session: {session_path}")

        req_token = random_token()
        req_obj = session_bus.get_object('org.freedesktop.portal.Desktop', make_request_path(req_token))
        req_obj.connect_to_signal('Response', on_select_sources)

        screencast.SelectSources(
            session_path,
            {
                'handle_token': req_token,
                'types': dbus.UInt32(1),       # 1=monitor, 2=window, 3=both
                'multiple': False,
                'cursor_mode': dbus.UInt32(2),
            }
        )

    def on_select_sources(response, results):
        if response != 0:
            result['error'] = "Source selection failed/cancelled"
            loop.quit()
            return

        req_token = random_token()
        req_obj = session_bus.get_object('org.freedesktop.portal.Desktop', make_request_path(req_token))
        req_obj.connect_to_signal('Response', on_start)

        screencast.Start(session_path, '', {'handle_token': req_token})

    def on_start(response, results):
        if response != 0:
            result['error'] = "Start failed/cancelled"
            loop.quit()
            return

        streams = results['streams']
        result['node_id'] = int(streams[0][0])
        print(f"[Portal] Node ID: {result['node_id']}")

        fd_obj = screencast.OpenPipeWireRemote(session_path, {})
        result['fd'] = fd_obj.take()
        print(f"[Portal] FD: {result['fd']}")

        loop.quit()

    # Kick off
    session_token = random_token()
    request_token = random_token()

    req_obj = session_bus.get_object('org.freedesktop.portal.Desktop', make_request_path(request_token))
    req_obj.connect_to_signal('Response', on_create_session)

    screencast.CreateSession({
        'handle_token': request_token,
        'session_handle_token': session_token,
            'app_id': 'pl.septicwolf818.GlowSync',
    })

    loop.run()

    if result['error']:
        raise ScreenCaptureError(result['error'])

    return result['fd'], result['node_id']


# -----------------------------
# PipeWire ScreenCast backend
# -----------------------------
class ScreenCastCapture:
    """
    Captures frames from PipeWire and stores them as BGR
    (OpenCV native format). RGB values for OpenRGB are derived
    directly from this without any further swapping.
    """

    def __init__(self, fd: int, node_id: int):
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst  # type: ignore

        Gst.init(None)
        self.Gst = Gst

        self.frame_bgr = None  # Always stored as BGR
        self.lock = threading.Lock()

        # Request BGRx from GStreamer - videoconvert will handle
        # any source format. BGRx is 4 bytes/pixel so no rowstride
        # ambiguity, then we drop the padding channel ourselves.
        pipeline_str = f"""
            pipewiresrc fd={fd} path={node_id} do-timestamp=true !
            videoconvert !
            video/x-raw,format=BGRx !
            appsink name=sink emit-signals=true max-buffers=1 drop=true
        """

        self.pipeline = Gst.parse_launch(pipeline_str)
        self.appsink = self.pipeline.get_by_name("sink")
        if self.appsink is None:
            raise RuntimeError("Failed to get appsink from pipeline")

        self.appsink.connect("new-sample", self._on_new_sample)
        self.pipeline.set_state(Gst.State.PLAYING)

    def _on_new_sample(self, sink):
        sample = sink.emit("pull-sample")
        if not sample:
            return self.Gst.FlowReturn.ERROR

        buffer = sample.get_buffer()
        caps = sample.get_caps()
        structure = caps.get_structure(0)
        width = structure.get_value("width")
        height = structure.get_value("height")

        success, mapinfo = buffer.map(self.Gst.MapFlags.READ)
        if not success:
            return self.Gst.FlowReturn.ERROR

        # BGRx = 4 bytes per pixel, x is padding - drop it to get BGR
        frame = np.frombuffer(mapinfo.data, dtype=np.uint8).reshape((height, width, 4))
        frame_bgr = frame[:, :, :3]  # drop the x (alpha/padding) channel → BGR

        buffer.unmap(mapinfo)

        with self.lock:
            self.frame_bgr = frame_bgr.copy()

        return self.Gst.FlowReturn.OK

    def capture_frame(self, timeout: float = 5.0) -> np.ndarray:
        """Returns a BGR frame (OpenCV native)."""
        start = time.time()
        while True:
            with self.lock:
                if self.frame_bgr is not None:
                    return self.frame_bgr.copy()
            if time.time() - start > timeout:
                raise ScreenCaptureError("Timed out waiting for first frame")
            time.sleep(0.01)

    def close(self) -> None:
        """Stop the PipeWire pipeline and release its resources."""
        self.pipeline.set_state(self.Gst.State.NULL)


# -----------------------------
# Image processing
# -----------------------------
def average_color_bgr(img_bgr: np.ndarray, downsample: int = 16) -> Tuple[int, int, int]:
    """
    Takes a BGR image, returns (R, G, B) tuple for OpenRGB.
    Downsamples before averaging for performance.
    """
    if downsample > 1:
        img_bgr = img_bgr[::downsample, ::downsample, :]
    avg = img_bgr.mean(axis=(0, 1))  # (B, G, R)
    b, g, r = int(avg[0]), int(avg[1]), int(avg[2])
    return (r, g, b)  # OpenRGB expects RGB


def dominant_color_bgr(
    img: np.ndarray,
    k: int = 4,
    downsample: int = 16,
    min_intensity: int = 30,
) -> Tuple[int, int, int]:
    """
    Compute the dominant color in BGR order using k-means clustering.

    This function normally returns the cluster center with the highest
    pixel count.  However, a very dark cluster (e.g. black) may dominate
    when the screen contains large areas of shadow or letterbox borders.
    To avoid driving the LEDs to black, we optionally ignore clusters
    whose total intensity (B+G+R) falls below ``min_intensity``.

    Args:
        img: input image (BGR as supplied by OpenCV).
        k: number of clusters for k-means.
        downsample: factor to reduce image resolution for speed.
        min_intensity: minimum sum of B+G+R required for a cluster to be
            considered; if the most populous cluster is too dark the next
            one is used.  Set to 0 to disable this behaviour (default 30).

    Returns:
        Tuple of (B, G, R) representing the chosen color.
    """
    if downsample > 1:
        img = img[::downsample, ::downsample, :]

    # flatten the pixels for k-means
    pixels = img.reshape(-1, 3).astype(np.float32)

    # run k-means
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, labels, centers = cv2.kmeans(
        pixels, k, None, criteria, 10, cv2.KMEANS_RANDOM_CENTERS  # type: ignore[arg-type]
    )

    counts = np.bincount(labels.flatten())

    # sort clusters by population descending
    order = np.argsort(counts)[::-1]
    for idx in order:
        center = centers[idx]
        if center.sum() >= min_intensity or min_intensity <= 0:
            # choose first sufficiently bright cluster
            b, g, r = (int(c) for c in center)
            return b, g, r

    # fallback: just return the most populous cluster
    dominant = centers[order[0]]
    b, g, r = (int(c) for c in dominant)
    return b, g, r


def accent_color_bgr(
    img: np.ndarray,
    k: int = 5,
    downsample: int = 16,
    min_intensity: int = 30,
    min_fraction: float = 0.002,
    min_chroma: float = 0.0,
) -> Tuple[int, int, int]:
    """
    Return the BGR of the color that stands out most on screen.

    Clusters the frame like ``dominant_color_bgr``, treats the most
    populous cluster as the background, then scores every remaining
    cluster by its distance from that background weighted by its share
    of pixels. A small saturated element (a red icon on a dark desktop)
    wins over the dominant but unremarkable background color.

    Args are the same as in ``dominant_color_bgr`` plus ``min_fraction``
    (the minimum share of the screen a cluster must cover to count as an
    accent; filters single-pixel compression noise) and ``min_chroma``
    (the minimum ``(max - min) / 255`` channel spread a cluster needs;
    values above zero reject clusters too close to grayscale, so a big
    bright window can no longer outscore a small truly colorful one).

    Returns:
        Tuple of (B, G, R).
    """
    if downsample > 1:
        img = img[::downsample, ::downsample]

    pixels = img.reshape(-1, 3).astype(np.float32)
    k = max(1, min(k, len(pixels)))
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, labels, centers = cv2.kmeans(
        pixels, k, None, criteria, 10, cv2.KMEANS_RANDOM_CENTERS  # type: ignore[call-overload]
    )

    counts = np.bincount(labels.flatten(), minlength=k)
    total = int(counts.sum())
    order = np.argsort(counts)[::-1]
    background = centers[order[0]]

    best: Tuple[int, int, int] | None = None
    best_score = -1.0
    for idx in order[1:]:
        center = centers[idx]
        fraction = int(counts[idx]) / total
        if center.sum() < min_intensity or fraction < min_fraction:
            continue
        if min_chroma > 0 and (float(center.max()) - float(center.min())) / 255.0 < min_chroma:
            continue
        distance = float(np.linalg.norm(center - background))
        score = distance * (fraction ** 0.5)
        if score > best_score:
            best_score = score
            best = (int(center[0]), int(center[1]), int(center[2]))

    if best is not None:
        return best

    # Nothing stands out (uniform or nearly black screen): follow the
    # background itself while it is lit, otherwise the brightest cluster,
    # so the LEDs do not jump to pure black noise.
    chosen = background if background.sum() >= min_intensity else centers[int(np.argmax(centers.sum(axis=1)))]
    return int(chosen[0]), int(chosen[1]), int(chosen[2])

# -----------------------------
# OpenRGB writer
# -----------------------------
class RGBWriter:
    def __init__(self, client: OpenRGBClient):
        self.client = client

    def _safe_set(self, dev, rgb: RGBColor) -> None:
        """Helper to update a single device, ignoring errors."""
        try:
            dev.set_color(rgb)
        except Exception:
            print(f"[OpenRGB] Warning: failed to set color for device {dev.name}")

    def set_all(self, color: Tuple[int, int, int]) -> None:
        """Apply ``color`` to every device in parallel.

        Each device update runs in its own thread so that a slow or
        unresponsive peripheral doesn't stall the overall loop.  Threads
        are joined before returning to preserve synchronous behaviour for
        callers.
        """
        rgb = RGBColor(*color)
        threads: list[threading.Thread] = []

        for dev in self.client.devices:
            t = threading.Thread(target=self._safe_set, args=(dev, rgb))
            t.start()
            threads.append(t)

        for t in threads:
            t.join()


# -----------------------------
# Smooth color changes
# -----------------------------
def _transition_color(
    writer: ColorWriter,
    previous: Tuple[int, int, int] | None,
    target: Tuple[int, int, int],
    interval: float,
    steps: int = 10,
) -> None:
    """Move the devices from ``previous`` to ``target`` in small steps."""
    if previous is None or previous == target:
        writer.set_all(target)
        return

    steps = max(1, steps)
    delay = interval / steps
    for step in range(1, steps + 1):
        r, g, b = (
            int(start + (end - start) * step / steps)
            for start, end in zip(previous, target)
        )
        writer.set_all((r, g, b))
        if step < steps:
            time.sleep(delay)


# -----------------------------
# Main loop
# -----------------------------
def run_loop(
    interval: float = 0.1,
    downsample: int = 16,
    client: OpenRGBClient | None = None,
    preview: bool = False
) -> None:
    print("[Portal] Requesting screen capture permission...")
    fd, node_id = acquire_portal_stream()
    print(f"[Portal] Got stream - fd={fd}, node_id={node_id}")

    if client is None:
        client = OpenRGBClient(name="GlowSync")
    writer = RGBWriter(client)
    capture = ScreenCastCapture(fd=fd, node_id=node_id)

    print("[Capture] Starting main loop. Press Q in preview window or Ctrl+C to quit.")
    previous_color = None
    try:
        # calculate the time at which the next iteration should run. this
        # approach lets us adjust for drift instead of simply sleeping a
        # fixed duration after each iteration.
        next_run = time.time()

        while True:
            now = time.time()
            to_sleep = next_run - now
            if to_sleep > 0:
                time.sleep(to_sleep)

            start_time = time.time()
            frame_bgr = capture.capture_frame()         # BGR - correct for OpenCV
            color_rgb = average_color_bgr(frame_bgr, downsample)  # (R, G, B) - correct for OpenRGB
            color_dom_rgb = dominant_color_bgr(frame_bgr, k=4, downsample=downsample)

            #print(f"Color RGB: {color_rgb}, Dominant RGB: {color_dom_rgb}")
            target_color = (color_dom_rgb[2], color_dom_rgb[1], color_dom_rgb[0])
            _transition_color(writer, previous_color, target_color, interval)
            previous_color = target_color

            if preview:
                # Preview: frame is already BGR, imshow is happy
                preview_frame = cv2.resize(frame_bgr, (640, 360))
                cv2.imshow("ScreenCast Preview", preview_frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break

            # schedule the next iteration relative to the start time so that
            # slow iterations don't accumulate delay.
            next_run = start_time + interval
    except KeyboardInterrupt:
        print("\n[Capture] Exiting on user request.")
    finally:
        cv2.destroyAllWindows()
