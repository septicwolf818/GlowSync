"""Launch the GTK4 application with ``python -m glowsync``."""

from .gui import main


if __name__ == "__main__":
    print("Starting GlowSync...")
    raise SystemExit(main())
