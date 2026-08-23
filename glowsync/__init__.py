"""GTK4 and terminal applications for screen-driven OpenRGB lighting."""

from . import _openrgb_compat

if _openrgb_compat.OPENRGB_COMPAT_ENABLED:
    _openrgb_compat.apply()
