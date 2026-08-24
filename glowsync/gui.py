"""GTK4 dashboard for GlowSync."""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path
from typing import Any

import cairo
import gi
import numpy as np

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, GObject, Gtk  # type: ignore

from . import effects
from .controller import GlowController
from .i18n import _, ngettext

APP_VERSION = "0.1.0"
DEBUG = bool(os.environ.get("GLOWSYNC_DEBUG"))
DEVELOPER = "Rafał Widło"
WEBSITE_URL = "https://septicwolf818.pl"
GITHUB_URL = "https://github.com/septicwolf818"


EFFECTS = ("Dominant", "Accent", "Colorful accent", "Average", "Vivid", "Pulse", "Rainbow", "Solid")
EFFECT_LABELS = {
    "Dominant": _("Dominant color"),
    "Accent": _("Accent color"),
    "Colorful accent": _("Colorful accent"),
    "Average": _("Screen average"),
    "Vivid": _("Vivid"),
    "Pulse": _("Soft pulse"),
    "Rainbow": _("Rainbow"),
    "Solid": _("Solid color"),
}
EFFECT_DESCRIPTIONS = {
    "Dominant": _("Follows the strongest color on screen."),
    "Accent": _("Follows the one color that stands out from the screen."),
    "Colorful accent": _("Like Accent, but only true colors - whites and grays are ignored."),
    "Average": _("Blends the whole screen into one calm color."),
    "Vivid": _("Boosts saturation for richer, more expressive colors."),
    "Pulse": _("Gently breathes while following the screen color."),
    "Rainbow": _("Cycles through the color spectrum."),
    "Solid": _("Keeps all devices on your chosen color."),
}
ANIMATED_EFFECTS = frozenset({"Pulse", "Rainbow"})
# Demo breathing speed (seconds per cycle) shown in the preview while stopped.
PREVIEW_CYCLE_S = {"Pulse": 10.0, "Rainbow": 7.0}

# Characteristic color stops for each effect's picker icon (top → bottom).
EFFECT_ICON_STOPS = {
    "Dominant": ((0.0, "#E01B24"), (1.0, "#3A3844")),
    "Accent": ((0.0, "#33D17A"), (1.0, "#111217")),
    "Colorful accent": ((0.0, "#DC8ADD"), (1.0, "#111217")),
    "Average": ((0.0, "#F5C211"), (1.0, "#9141AC")),
    "Vivid": ((0.0, "#FF00A0"), (1.0, "#00E0FF")),
    "Pulse": ((0.0, "#FF7800"), (1.0, "#C64600")),
    "Rainbow": ((0.0, "#E01B24"), (0.25, "#FF7800"), (0.5, "#F5C211"), (0.75, "#2EC27E"), (1.0, "#9141AC")),
    "Solid": ((0.0, "#FF4F14"), (1.0, "#FF4F14")),
}
ICON_SIZE = 22


def _parse_hex(color: str) -> tuple[float, float, float]:
    return (
        int(color[1:3], 16) / 255,
        int(color[3:5], 16) / 255,
        int(color[5:7], 16) / 255,
    )


class EffectIcon(GObject.GObject, Gdk.Paintable):
    """Small painted color swatch shown next to the selected effect."""

    def __init__(self, key: str):
        super().__init__()
        self._stops = EFFECT_ICON_STOPS[key]

    def do_get_flags(self) -> int:
        return int(Gdk.PaintableFlags.SIZE)

    def do_get_intrinsic_width(self) -> int:
        return ICON_SIZE

    def do_get_intrinsic_height(self) -> int:
        return ICON_SIZE

    def do_snapshot(self, snapshot: Any, width: int, height: int) -> None:
        rect = Graphene.Rect.alloc()
        rect.init(0, 0, float(width), float(height))
        context = snapshot.append_cairo(rect)
        r = min(width, height) / 2 - 1
        cx, cy = width / 2, height / 2

        context.save()
        context.arc(cx, cy, r, 0, math.tau)
        context.clip()
        gradient = cairo.LinearGradient(cx, cy - r, cx, cy + r)
        for pos, hexcolor in self._stops:
            red, green, blue = _parse_hex(hexcolor)
            gradient.add_color_stop_rgba(pos, red, green, blue, 1.0)
        context.set_source(gradient)
        context.rectangle(0, 0, width, height)
        context.fill()
        context.restore()

        context.set_source_rgba(1, 1, 1, 0.28)
        context.set_line_width(1)
        context.arc(cx, cy, r, 0, math.tau)
        context.stroke()


def _add_css() -> None:
    css = """
    .glow-overline { color: @accent_color; letter-spacing: 0.14em; }
    .glow-lead { color: alpha(@window_fg_color, 0.75); }
    .glow-caption { color: alpha(@window_fg_color, 0.58); }
    .glow-preview-frame { border-radius: 18px; background: #111217; }
    .glow-chip {
        border-radius: 999px; padding: 3px 10px;
        background: alpha(black, 0.55); color: white; font-size: 13px;
    }
    .glow-pill { border-radius: 999px; padding: 4px 11px; background: alpha(@window_fg_color, 0.1); font-weight: 700; }
    .glow-pill-running { background: alpha(@success_color, 0.18); color: @success_color; }
    .glow-pill-error { background: alpha(@error_color, 0.18); color: @error_color; }
    .glow-run { min-height: 46px; font-weight: 700; }
    """
    provider = Gtk.CssProvider()
    provider.load_from_data(css.encode())
    display = Gdk.Display.get_default()
    if display is not None:
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


class GlowWindow(Adw.ApplicationWindow):
    def __init__(self, app: Gtk.Application):
        super().__init__(application=app, title=_("GlowSync"))
        self.set_default_size(1000, 720)
        self.set_size_request(360, 480)
        self._current_color: effects.Color = (30, 36, 52)
        self._pending_color: effects.Color | None = None
        self._color_source_id = 0
        self._queued_total = 0
        self._flushed_total = 0
        self._last_flush_time = 0.0
        self._preview_phase = 0.1
        self._tick_source_id = 0
        self._device_count = 0
        self._demo_frame = self._make_demo_frame()
        self._controller = GlowController(
            lambda status: GLib.idle_add(self._handle_status, status),
            self._queue_color,
        )
        self.connect("close-request", self._on_close_request)
        self.connect("map", lambda *_: self._update_ticker())
        _add_css()
        self._build_ui()
        self._load_settings()

    @staticmethod
    def _make_demo_frame() -> np.ndarray:
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        frame[:, :65] = (40, 80, 210)
        frame[:, 65:135] = (40, 190, 70)
        frame[:, 135:] = (210, 70, 35)
        return frame

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        toolbar = Adw.ToolbarView()

        header = Adw.HeaderBar()
        wt = Adw.WindowTitle()
        wt.set_title(_("GlowSync"))
        header.set_title_widget(wt)

        menu = Gio.Menu()
        menu.append(_("About GlowSync"), "app.about")
        menu_button = Gtk.MenuButton(
            icon_name="open-menu-symbolic",
            menu_model=menu,
            tooltip_text=_("Main menu"),
        )
        header.pack_end(menu_button)

        self._pill = Gtk.Label(label=_("Ready"))
        self._pill.add_css_class("glow-pill")
        self._pill.set_valign(Gtk.Align.CENTER)
        header.pack_end(self._pill)
        toolbar.add_top_bar(header)

        self._banner = Adw.Banner(revealed=False)
        self._banner.set_button_label(_("Retry"))
        self._banner.connect("button-clicked", self._on_banner_retry)
        toolbar.add_top_bar(self._banner)

        scrolled = Gtk.ScrolledWindow(vexpand=True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        toolbar.set_content(scrolled)
        clamp = Adw.Clamp(maximum_size=1000, tightening_threshold=640)
        scrolled.set_child(clamp)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        content.set_margin_top(24)
        content.set_margin_bottom(24)
        content.set_margin_start(22)
        content.set_margin_end(22)
        clamp.set_child(content)

        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        overline = Gtk.Label(label=_("OpenRGB Companion"), xalign=0)
        overline.add_css_class("caption")
        overline.add_css_class("glow-overline")
        hero.append(overline)
        title = Gtk.Label(label=_("Let your screen set the mood."), xalign=0)
        title.add_css_class("title-1")
        hero.append(title)
        lead = Gtk.Label(
            label=_("GlowSync turns your screen colors into soft, living light around your computer."),
            xalign=0,
            wrap=True,
        )
        lead.add_css_class("glow-lead")
        hero.append(lead)
        content.append(hero)

        dashboard = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        dashboard.set_hexpand(True)
        content.append(dashboard)
        self._dashboard = dashboard

        stage = self._build_stage()
        stage.set_hexpand(True)
        dashboard.append(stage)

        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        controls.set_size_request(370, -1)
        dashboard.append(controls)
        controls.append(self._build_effect_group())
        controls.append(self._build_output_group())
        controls.append(self._build_connection_group())

        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 700px"))
        narrow.add_setter(dashboard, "orientation", Gtk.Orientation.VERTICAL)
        narrow.add_setter(dashboard, "spacing", 16)
        narrow.add_setter(controls, "width-request", 0)
        narrow.add_setter(content, "margin-top", 16)
        narrow.add_setter(content, "margin-bottom", 16)
        narrow.connect("apply", self._on_narrow_apply)
        narrow.connect("unapply", self._on_narrow_unapply)
        self.add_breakpoint(narrow)

        action_bar = Gtk.Box(spacing=12)
        action_bar.set_margin_top(10)
        action_bar.set_margin_bottom(12)
        action_bar.set_margin_start(22)
        action_bar.set_margin_end(22)
        self._run_content = Adw.ButtonContent(
            icon_name="media-playback-start-symbolic",
            label=_("Start GlowSync"),
        )
        self._run_button = Gtk.Button()
        self._run_button.set_child(self._run_content)
        self._run_button.add_css_class("suggested-action")
        self._run_button.add_css_class("pill")
        self._run_button.add_css_class("glow-run")
        self._run_button.set_tooltip_text(_("Start syncing your lights with the screen"))
        self._run_button.set_hexpand(True)
        self._run_button.connect("clicked", self._toggle_running)
        action_bar.append(self._run_button)
        toolbar.add_bottom_bar(action_bar)
        toolbar.set_bottom_bar_style(Adw.ToolbarStyle.RAISED)

        self.set_content(toolbar)
        self._connect_signals()

    def _build_stage(self) -> Gtk.Box:
        stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)

        overlay = Gtk.Overlay()
        frame = Gtk.Frame()
        frame.add_css_class("glow-preview-frame")
        self._preview = Gtk.DrawingArea(content_height=300)
        self._preview.set_draw_func(self._draw_preview)
        self._preview.set_hexpand(True)
        frame.set_child(self._preview)
        overlay.set_child(frame)

        self._rgb_chip = Gtk.Label(label="#1E2434")
        self._rgb_chip.add_css_class("glow-chip")
        self._rgb_chip.add_css_class("monospace")
        self._rgb_chip.set_halign(Gtk.Align.START)
        self._rgb_chip.set_valign(Gtk.Align.END)
        self._rgb_chip.set_margin_start(12)
        self._rgb_chip.set_margin_bottom(12)
        self._rgb_chip.set_tooltip_text(_("Current light color"))
        overlay.add_overlay(self._rgb_chip)

        self._device_chip = Gtk.Label(label="")
        self._device_chip.add_css_class("glow-chip")
        self._device_chip.add_css_class("monospace")
        self._device_chip.set_halign(Gtk.Align.END)
        self._device_chip.set_valign(Gtk.Align.END)
        self._device_chip.set_margin_end(12)
        self._device_chip.set_margin_bottom(12)
        self._device_chip.set_visible(False)
        overlay.add_overlay(self._device_chip)

        stage.append(overlay)

        self._effect_description = Gtk.Label(label="", xalign=0, wrap=True)
        self._effect_description.add_css_class("glow-caption")
        stage.append(self._effect_description)
        return stage

    def _build_effect_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title=_("Light recipe"),
            description=_("Choose how screen color becomes light."),
        )
        self._effect = Adw.ComboRow(title=_("Effect"))
        self._effect.set_model(Gtk.StringList.new([EFFECT_LABELS[key] for key in EFFECTS]))
        self._effect.set_selected(0)
        self._effect_icon = Gtk.Image(pixel_size=ICON_SIZE)
        self._effect_icon.set_from_paintable(EffectIcon(EFFECTS[0]))
        self._effect.add_prefix(self._effect_icon)
        group.add(self._effect)

        self._solid_color = Gtk.ColorDialogButton.new(Gtk.ColorDialog())
        self._solid_color.set_rgba(Gdk.RGBA(1.0, 0.31, 0.08, 1.0))
        self._solid_row = Adw.ActionRow(title=_("Color"))
        self._solid_row.add_suffix(self._solid_color)
        self._solid_row.set_visible(False)
        group.add(self._solid_row)
        return group

    def _build_output_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title=_("Output"), description=_("Keep the light comfortable and responsive."))
        self._brightness = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.05, 1.0, 0.05)
        self._brightness.set_value(1.0)
        self._brightness.set_digits(2)
        self._brightness.set_hexpand(True)
        self._brightness.set_tooltip_text(_("Maximum LED intensity"))
        brightness_row = Adw.ActionRow(title=_("Brightness"))
        brightness_row.add_suffix(self._brightness)
        group.add(brightness_row)

        adjustment = Gtk.Adjustment(value=0.12, lower=0.05, upper=10.0, step_increment=0.05, page_increment=0.5)
        self._interval = Adw.SpinRow.new(adjustment, 0.0, 2)
        self._interval.set_title(_("Update interval"))
        self._interval.set_subtitle(_("Seconds between screen samples"))
        group.add(self._interval)

        self._smooth = Adw.SwitchRow(
            title=_("Smooth transitions"),
            subtitle=_("Large color jumps fade gently instead of flashing"),
        )
        group.add(self._smooth)
        return group

    def _build_connection_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title=_("OpenRGB connection"), description=_("The local SDK server usually uses port 6742."))
        self._host = Gtk.Entry()
        self._host.set_text("127.0.0.1")
        self._host.set_width_chars(14)
        self._host.set_placeholder_text(_("Host"))
        host_row = Adw.ActionRow(title=_("Host"), subtitle=_("SDK server address"))
        host_row.add_suffix(self._host)
        group.add(host_row)

        port_adjustment = Gtk.Adjustment(value=6742, lower=1, upper=65535, step_increment=1, page_increment=100)
        self._port = Adw.SpinRow.new(port_adjustment, 0.0, 0)
        self._port.set_title(_("Port"))
        self._port.set_subtitle(_("SDK server port"))
        group.add(self._port)

        hint = Gtk.Label(label=_("Start OpenRGB and enable its SDK server before starting."), xalign=0, wrap=True)
        hint.add_css_class("glow-caption")
        group.add(hint)
        return group

    def _connect_signals(self) -> None:
        self._effect.connect("notify::selected", self._settings_changed)
        self._solid_color.connect("notify::rgba", self._settings_changed)
        self._brightness.connect("value-changed", self._settings_changed)
        self._interval.connect("notify::value", self._settings_changed)
        self._smooth.connect("notify::active", self._settings_changed)
        self._host.connect("changed", self._settings_changed)
        self._port.connect("notify::value", self._settings_changed)

    def _on_narrow_apply(self, *_args: Any) -> None:
        self._preview.set_content_height(150)

    def _on_narrow_unapply(self, *_args: Any) -> None:
        self._preview.set_content_height(300)

    # ------------------------------------------------------------------
    # Settings persistence
    # ------------------------------------------------------------------
    @staticmethod
    def _settings_path() -> Path:
        return Path(GLib.get_user_config_dir()) / "GlowSync" / "settings.json"

    def _collect_settings(self) -> dict[str, Any]:
        rgba = self._solid_color.get_rgba()
        return {
            "effect": EFFECTS[self._effect.get_selected()],
            "interval": self._interval.get_value(),
            "brightness": self._brightness.get_value(),
            "host": self._host.get_text().strip(),
            "port": round(self._port.get_value()),
            "solid": rgba.to_string(),
            "smooth": self._smooth.get_active(),
        }

    def _save_settings(self) -> None:
        path = self._settings_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self._collect_settings()), encoding="utf-8")
        except OSError:
            pass

    def _load_settings(self) -> None:
        try:
            data = json.loads(self._settings_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        if data.get("effect") in EFFECTS:
            self._effect.set_selected(EFFECTS.index(data["effect"]))
        if isinstance(data.get("interval"), (int, float)):
            self._interval.set_value(float(data["interval"]))
        if isinstance(data.get("brightness"), (int, float)):
            self._brightness.set_value(float(data["brightness"]))
        if isinstance(data.get("host"), str) and data["host"]:
            self._host.set_text(data["host"])
        if isinstance(data.get("port"), int) and 1 <= data["port"] <= 65535:
            self._port.set_value(data["port"])
        if isinstance(data.get("solid"), str):
            rgba = Gdk.RGBA()
            if rgba.parse(data["solid"]):
                self._solid_color.set_rgba(rgba)
        if isinstance(data.get("smooth"), bool):
            self._smooth.set_active(data["smooth"])

    # ------------------------------------------------------------------
    # Runtime behavior
    # ------------------------------------------------------------------
    def _settings(self) -> tuple[str, float, float, effects.Color, bool]:
        effect = EFFECTS[self._effect.get_selected()]
        rgba = self._solid_color.get_rgba()
        solid = (round(rgba.red * 255), round(rgba.green * 255), round(rgba.blue * 255))
        return effect, self._interval.get_value(), self._brightness.get_value(), solid, self._smooth.get_active()

    def _settings_changed(self, *_args: Any) -> None:
        effect, _interval, _brightness, _solid, _smooth = self._settings()
        self._effect_icon.set_from_paintable(EffectIcon(effect))
        self._solid_row.set_visible(effect == "Solid")
        description = EFFECT_DESCRIPTIONS[effect]
        self._effect.set_subtitle(description)
        self._effect_description.set_label(description)
        # While running the controller owns the preview color; painting a
        # demo-frame sample here would show a stale fake color until the
        # next capture tick.
        if not self._controller.running:
            self._refresh_preview()
        self._update_ticker()
        self._save_settings()
        if self._controller.running:
            self._controller.update(*self._settings())

    def _refresh_preview(self) -> None:
        effect, _interval, brightness, solid, _smooth = self._settings()
        self._set_color(effects.apply_brightness(effects.effect_color(self._demo_frame, effect, self._preview_phase, solid), brightness))

    def _toggle_running(self, _button: Gtk.Button | None = None) -> None:
        if self._controller.running:
            self._controller.stop()
            self._stop_ui()
            return
        self._banner.set_revealed(False)
        effect, interval, brightness, solid, smooth = self._settings()
        # Start the controller first: _start_ui() re-evaluates the preview
        # ticker, which must see the runtime as already live, or the demo
        # animation keeps painting over real device colors while running.
        self._controller.start(
            effect, interval, brightness, solid,
            self._host.get_text().strip() or "127.0.0.1",
            round(self._port.get_value()),
            smooth=smooth,
        )
        self._start_ui()

    def _on_banner_retry(self, *_args: Any) -> None:
        self._banner.set_revealed(False)
        if not self._controller.running:
            self._toggle_running()

    def _start_ui(self) -> None:
        self._run_content.set_label(_("Stop GlowSync"))
        self._run_content.set_icon_name("media-playback-stop-symbolic")
        self._run_button.remove_css_class("suggested-action")
        self._update_ticker()

    def _stop_ui(self) -> None:
        self._run_content.set_label(_("Start GlowSync"))
        self._run_content.set_icon_name("media-playback-start-symbolic")
        self._run_button.add_css_class("suggested-action")
        self._device_chip.set_visible(False)
        self._refresh_preview()
        self._update_ticker()

    def _set_pill(self, text: str, state: str = "") -> None:
        self._pill.set_label(text)
        for css in ("glow-pill-running", "glow-pill-error"):
            self._pill.remove_css_class(css)
        if state == "running":
            self._pill.add_css_class("glow-pill-running")
        elif state == "error":
            self._pill.add_css_class("glow-pill-error")

    def _handle_status(self, status: tuple) -> bool:
        kind = status[0]
        if kind == "connecting":
            self._set_pill(_("Connecting to OpenRGB…"))
        elif kind == "screen-permission":
            self._set_pill(_("Requesting screen permission…"))
        elif kind == "running":
            self._device_count = int(status[1])
            self._set_pill(ngettext(
                "Live on %d device", "Live on %d devices", self._device_count
            ) % self._device_count, "running")
            self._device_chip.set_label(ngettext(
                "%d device", "%d devices", self._device_count
            ) % self._device_count)
            self._device_chip.set_visible(True)
        elif kind == "stopped":
            self._stop_ui()
            self._set_pill(_("Stopped"))
        elif kind == "error":
            code = status[1]
            if code == "connection":
                host, port, detail = status[2], status[3], status[4]
                self._banner.set_title("%s %s" % (
                    _("Could not reach the OpenRGB SDK server at %(host)s:%(port)s.") % {"host": host, "port": port},
                    _("Make sure OpenRGB is running and its SDK server is enabled."),
                ))
                self._set_pill(_("Connection failed"), "error")
            elif code == "screen":
                self._banner.set_title(_("Screen capture failed: %(reason)s") % {"reason": status[2]})
                self._set_pill(_("Capture failed"), "error")
            else:
                self._banner.set_title(_("Error: %(detail)s") % {"detail": status[2]})
                self._set_pill(_("Error"), "error")
            self._banner.set_revealed(True)
        return GLib.SOURCE_REMOVE

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        self._controller.stop()
        self._save_settings()
        return False

    # ------------------------------------------------------------------
    # Preview rendering
    # ------------------------------------------------------------------
    def _set_color(self, color: effects.Color) -> bool:
        self._current_color = color
        self._rgb_chip.set_label("#%02X%02X%02X" % color)
        self._preview.queue_draw()
        return GLib.SOURCE_REMOVE

    def _queue_color(self, color: effects.Color) -> None:
        self._pending_color = color
        if self._color_source_id == 0:
            # Above GDK's paint priority (120): on a busy Wayland desktop,
            # default-priority idles can be postponed almost indefinitely,
            # which coalesces most live color updates into nothing.
            self._color_source_id = GLib.idle_add(
                self._flush_color, priority=GLib.PRIORITY_HIGH_IDLE
            )
        self._queued_total += 1

    def _flush_color(self) -> bool:
        color = self._pending_color
        self._pending_color = None
        self._color_source_id = 0
        if color is not None:
            self._flushed_total += 1
            now = GLib.get_monotonic_time() / 1e6
            if DEBUG:
                print(
                    "[glowsync] flush #%d queued=%d gap=%.3fs color=#%02X%02X%02X"
                    % (
                        self._flushed_total,
                        self._queued_total,
                        now - self._last_flush_time,
                        color[0],
                        color[1],
                        color[2],
                    ),
                    file=sys.stderr,
                    flush=True,
                )
            self._last_flush_time = now
            self._set_color(color)
        return GLib.SOURCE_REMOVE

    def _update_ticker(self) -> None:
        effect = EFFECTS[self._effect.get_selected()]
        # While GlowSync is running the preview is driven by the real device
        # colors (which already reflect the screen); the demo animation only
        # exists to illustrate Pulse/Rainbow while stopped.
        should_tick = (
            effect in ANIMATED_EFFECTS
            and self.get_mapped()
            and not self._controller.running
        )
        if should_tick and self._tick_source_id == 0:
            self._last_tick_time = GLib.get_monotonic_time() / 1e6
            self._tick_source_id = GLib.timeout_add(50, self._tick)
        elif not should_tick and self._tick_source_id != 0:
            GLib.source_remove(self._tick_source_id)
            self._tick_source_id = 0

    def _tick(self) -> bool:
        now = GLib.get_monotonic_time() / 1e6
        dt = min(now - self._last_tick_time, 0.2)
        self._last_tick_time = now
        cycle = PREVIEW_CYCLE_S.get(EFFECTS[self._effect.get_selected()], 8.0)
        self._preview_phase = (self._preview_phase + dt / cycle) % 1.0
        effect, _interval, brightness, solid, _smooth = self._settings()
        self._set_color(effects.apply_brightness(effects.effect_color(self._demo_frame, effect, self._preview_phase, solid), brightness))
        return GLib.SOURCE_CONTINUE

    def _draw_preview(self, _area: Gtk.DrawingArea, context: Any, width: int, height: int) -> None:
        red, green, blue = (channel / 255 for channel in self._current_color)
        context.set_source_rgb(0.035, 0.04, 0.06)
        context.paint()
        gradient = cairo.LinearGradient(0, 0, width, height)
        gradient.add_color_stop_rgba(0.0, red, green, blue, 0.9)
        gradient.add_color_stop_rgba(0.55, red * 0.35, green * 0.35, blue * 0.35, 0.7)
        gradient.add_color_stop_rgba(1.0, 0.02, 0.025, 0.04, 0.95)
        context.set_source(gradient)
        context.rectangle(0, 0, width, height)
        context.fill()
        radius = min(width, height) * 0.17
        glow = cairo.RadialGradient(width * 0.18, height * 0.3, 0, width * 0.18, height * 0.3, radius)
        glow.add_color_stop_rgba(0, red, green, blue, 0.7)
        glow.add_color_stop_rgba(1, red, green, blue, 0)
        context.set_source(glow)
        context.paint()


class GlowApplication(Adw.Application):
    def __init__(self):
        super().__init__(application_id="pl.septicwolf818.GlowSync")

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        about_action = Gio.SimpleAction.new("about")
        about_action.connect("activate", self._on_about)
        self.add_action(about_action)
        quit_action = Gio.SimpleAction.new("quit")
        quit_action.connect("activate", self._on_quit)
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])

    def do_activate(self) -> None:
        window = self.props.active_window or GlowWindow(self)
        window.present()

    def _on_about(self, _action: Gio.SimpleAction, _param: Any) -> None:
        window = self.props.active_window
        if window is None:
            return
        about = Adw.AboutDialog()
        about.set_application_name(_("GlowSync"))
        about.set_version(APP_VERSION)
        about.set_developer_name(DEVELOPER)
        about.set_website(WEBSITE_URL)
        about.set_copyright("© 2026 " + DEVELOPER)
        about.set_license_type(Gtk.License.MIT_X11)
        about.set_comments(_("Screen-reactive lighting for OpenRGB"))
        about.add_link(_("GitHub"), GITHUB_URL)
        about.present(window)

    def _on_quit(self, _action: Gio.SimpleAction, _param: Any) -> None:
        window = self.props.active_window
        if window is not None:
            window.close()
        self.quit()


def main() -> int:
    return GlowApplication().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
