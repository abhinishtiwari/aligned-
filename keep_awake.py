"""Standalone Render keep-awake pinger.

Kept intentionally separate from the app codebase so it can be run or deleted
at any time without modifying application files.
"""
from __future__ import annotations

import argparse
import sys
import time
import urllib.error
import urllib.request

DEFAULT_URL = "https://aligned-252z.onrender.com/api/health"


def ping(url: str, timeout: float = 15.0) -> tuple[int, str]:
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "AlignedKeepAwake/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, "ok"
    except urllib.error.HTTPError as exc:
        return exc.code, f"http_{exc.code}"
    except Exception as exc:  # noqa: BLE001
        return 0, f"error: {exc.__class__.__name__}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Ping a Render URL periodically so the free dyno stays warm.")
    ap.add_argument("--url", default=DEFAULT_URL, help=f"Target health URL (default: {DEFAULT_URL})")
    ap.add_argument("--interval", type=int, default=60, help="Seconds between pings (default: 60)")
    ap.add_argument("--once", action="store_true", help="Send one ping and exit")
    args = ap.parse_args()

    interval = max(15, args.interval)
    while True:
        code, status = ping(args.url)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{stamp}] GET {args.url} -> {code} ({status})", flush=True)
        if args.once:
            return 0 if 200 <= code < 400 else 1
        time.sleep(interval)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
        sys.exit(0)
