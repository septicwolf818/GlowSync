# GlowSync

GlowSync turns the colors on your screen into reactive lighting for your
OpenRGB devices. Your PC glow follows what happens on screen - movies,
games, music - with soft, living light instead of harsh flashing.

GlowSync runs on **Linux**.

## Platform support

Only Linux desktops are supported. GlowSync depends on the freedesktop
screen-sharing portal and PipeWire for capture, which have no equivalent on
Windows or macOS, so those platforms are out of scope. If you manage to port
it, issues and pull requests are welcome.

## Features

- Native GTK4 / libadwaita interface that adapts from narrow to wide windows
- Screen capture through the freedesktop screen-sharing portal and PipeWire -
  no root, no X11 hacks
- Eight light recipes: dominant color, accent, colorful accent, screen
  average, vivid dominant, soft pulse, rainbow cycle and solid color
- Smooth transitions mode: large color changes fade gently instead of flashing
- Brightness, update interval and per-device connection settings
- Settings are remembered between sessions
- English and Polish interfaces
- A terminal mode for diagnostics and scripting

## Requirements

GlowSync is developed, verified and daily-driven on **Arch Linux** with
GNOME against real OpenRGB devices - the instructions below are the exact,
tested set. Other distributions may work with equivalent
packages but are not documented here.

```bash
sudo pacman -S --needed base-devel git gtk4 libadwaita \
  gobject-introspection cairo gstreamer gst-plugins-base \
  pipewire wireplumber xdg-desktop-portal xdg-desktop-portal-gnome \
  desktop-file-utils
```

On desktop environments other than GNOME you will need your DE's portal
backend instead of `xdg-desktop-portal-gnome` (for example
`xdg-desktop-portal-kde` or `xdg-desktop-portal-wlr`). GlowSync talks only
to the standard ScreenCast portal interface, but only the GNOME backend has
been verified so far.

## Installing

GlowSync installs into your home directory (`~/.local/share/GlowSync`) and
creates an application menu entry. No administrator rights are needed.

```bash
git clone https://github.com/septicwolf818/GlowSync.git
cd GlowSync
make install
```

To remove it again:

```bash
make uninstall
```

## Using GlowSync

1. Start **OpenRGB** and enable its SDK server (in OpenRGB:
   *Tools → SDK Server*). The default endpoint is `127.0.0.1:6742`.
2. Launch **GlowSync** from the applications menu.
3. Press **Start GlowSync** and pick a monitor when the system asks for
   screen-sharing permission.
4. Pick a light recipe, adjust brightness to taste, and enjoy the glow.

If the connection fails, make sure OpenRGB is actually running with the SDK
server enabled - GlowSync will tell you the address it tried and lets you
retry with one click.

### Smooth transitions

Large scene changes (a bright page next to a dark video, sudden explosions)
can otherwise make LEDs flash. With *Smooth transitions* enabled, big color
jumps fade over about a second while small corrections stay instant, so the
light follows the mood of the screen rather than every pixel flip. It works
with every effect and can be toggled while the lights are running.

### Terminal mode

```bash
glowsync-cli --interval 0.2 --downsample 16
```

Run `glowsync-cli --help` for all options.

## Translations

GlowSync ships with English and Polish. Translation fixes and new languages
are welcome - the catalogues live under `po/`.

## License

GlowSync is licensed under the [MIT License](LICENSE).
