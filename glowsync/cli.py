"""Terminal entry point for the screen-to-OpenRGB loop."""

from __future__ import annotations

import argparse

from openrgb import OpenRGBClient

from . import capture


def main() -> int:
    print("Starting GlowSync...")
    parser = argparse.ArgumentParser(description="Send screen colors to OpenRGB")
    parser.add_argument("--interval", type=float, default=0.12, help="seconds between updates")
    parser.add_argument("--downsample", type=int, default=32, help="pixel sampling step")
    parser.add_argument("--host", default="127.0.0.1", help="OpenRGB SDK host")
    parser.add_argument("--port", type=int, default=6742, help="OpenRGB SDK port")
    args = parser.parse_args()
    try:
        client = OpenRGBClient(address=args.host, port=args.port, name="GlowSync")
        capture.run_loop(interval=args.interval, downsample=args.downsample, client=client)
    except Exception as e:
        print(f"Error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
