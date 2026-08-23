"""gettext setup for GlowSync."""

from __future__ import annotations

import gettext
from pathlib import Path


DOMAIN = "glowsync"
LOCALE_DIR = Path(__file__).with_name("locale")


def install_translation() -> gettext.NullTranslations:
    """Install the best available translation and return it."""
    translation = gettext.translation(DOMAIN, LOCALE_DIR, fallback=True)
    translation.install()
    return translation


translation = install_translation()
_ = translation.gettext
ngettext = translation.ngettext
