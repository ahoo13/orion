"""ORION launcher: python -m orion.launch [--lan] [--port 8000] [--no-browser]

Local-only (127.0.0.1) by default. --lan binds to the network and requires a random access
key that is printed here (phones open the printed link once; a cookie keeps them signed in).
"""
from __future__ import annotations

import argparse
import os
import secrets
import socket
import sys
import threading
import time
import urllib.request
import webbrowser


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.0.1", 9))  # no packet is sent for UDP connect; picks the LAN interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="orion")
    ap.add_argument("--lan", action="store_true", help="allow phones on the same Wi-Fi (access key required)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)

    from orion.api import storage
    local = f"http://127.0.0.1:{args.port}"
    if not port_free(args.port):
        print(f"ORION already seems to be running on port {args.port}. Opening {local}")
        if not args.no_browser:
            webbrowser.open(local)
        return 0

    host = "127.0.0.1"
    if args.lan:
        token = secrets.token_urlsafe(18)
        os.environ["ORION_LAN_TOKEN"] = token
        host = "0.0.0.0"
    print("=" * 64)
    print(" ORION  (analysis only - no bets are placed)")
    print(f" Open on this computer:  {local}")
    if args.lan:
        print(f" Phone (same Wi-Fi):     http://{lan_ip()}:{args.port}/?key={os.environ['ORION_LAN_TOKEN']}")
        print("   Keep this key private. Windows may ask to allow Python on PRIVATE networks: allow it.")
    print(f" Data folder:            {storage.data_dir()}")
    print(" Close this window (or press Ctrl+C) to stop ORION.")
    print("=" * 64, flush=True)

    if not args.no_browser:
        def open_when_ready():
            for _ in range(100):
                try:
                    urllib.request.urlopen(local + "/api/health", timeout=1)
                    webbrowser.open(local)
                    return
                except OSError:
                    time.sleep(0.2)
        threading.Thread(target=open_when_ready, daemon=True).start()

    import uvicorn
    uvicorn.run("orion.api.main:app", host=host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
