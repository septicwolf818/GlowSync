#!/usr/bin/env python3
"""Deploy the .mo translation file from .po source."""
import polib
import os
import sys

po_path = sys.argv[1] if len(sys.argv) > 1 else "po/pl.po"
mo_dir = sys.argv[2] if len(sys.argv) > 2 else "glowsync/locale/pl/LC_MESSAGES"

os.makedirs(mo_dir, exist_ok=True)
po = polib.pofile(po_path)
po.save_as_mofile(os.path.join(mo_dir, "glowsync.mo"))
print(f"MO deployed to {os.path.join(mo_dir, 'glowsync.mo')}")
