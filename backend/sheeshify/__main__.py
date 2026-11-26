"""python -m sheeshify [--port 7420] : start the local API server."""
from __future__ import annotations

import argparse
import os
import sys

import uvicorn


def main() -> None:
    ap = argparse.ArgumentParser(prog="sheeshify")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("SHEESHIFY_PORT", "7420")))
    args = ap.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("Refusing to bind to a non-loopback address: this app has no authentication.", file=sys.stderr)
        sys.exit(2)
    uvicorn.run("sheeshify.server:app", host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
