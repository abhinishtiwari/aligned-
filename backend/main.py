"""Start Aligned v1:  cd v1  then  py backend/main.py   (optional: a port number, e.g. py backend/main.py 4201)"""
from __future__ import annotations

import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
import web  # noqa: E402


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    overrides = {"PORT": sys.argv[1]} if len(sys.argv) > 1 and sys.argv[1].isdigit() else None
    web.serve(config.load(overrides=overrides))


if __name__ == "__main__":
    main()
