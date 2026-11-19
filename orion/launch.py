"""ORION launcher: python -m orion.launch [--lan] [--port 8000] [--no-browser]

Local-only (127.0.0.1) by default. --lan binds to the network and requires a random access
key that is printed here (phones open the printed link once; a cookie keeps them signed in).
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

LOCAL_SHORTCUT = "ORION"
LAN_SHORTCUT = "ORION (phone access)"
ALREADY_RUNNING = 3
PORT_BUSY = 4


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


def running_info(port: int, timeout: float = 2.0) -> dict | None:
    """Ask whatever is on the port whether it is ORION and in which mode. None = not ORION."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/system", timeout=timeout) as r:
            info = json.loads(r.read().decode("utf-8"))
        return info if isinstance(info, dict) and "lan_mode" in info else None
    except (OSError, ValueError):
        return None


def already_running_message(info: dict | None, want_lan: bool, port: int) -> tuple[str, bool]:
    """(message, open_browser). Phone mode is reported as active ONLY if the running server says so."""
    local = f"http://127.0.0.1:{port}"
    if info is None:
        return (f"Port {port} is already used by another program (not ORION). Close that program, "
                f"or start ORION on another port: python -m orion.launch --port {port + 1}", False)
    if info.get("lan_mode"):
        if want_lan:
            return ("ORION is already running in PHONE-ACCESS mode. Use the phone link shown in that "
                    f"ORION window (the access key is only shown there). On this computer: {local}", True)
        return ("ORION is already running in PHONE-ACCESS mode (phones on this Wi-Fi with the key can connect). "
                f"To switch to local-only: close that ORION window, then start '{LOCAL_SHORTCUT}'. "
                f"On this computer: {local}", True)
    if want_lan:
        return ("ORION is already running in LOCAL-ONLY mode, so phone access is NOT active. "
                f"To enable phones: close the existing ORION window, then start '{LAN_SHORTCUT}'. "
                f"On this computer: {local}", True)
    return f"ORION is already running (local-only). Opening {local}", True


def confirm_started(port: int, want_lan: bool, token: str | None, attempts: int = 100) -> str:
    """Wait for this server; return the status line. The phone link is printed only when the
    server we started confirms LAN mode."""
    for _ in range(attempts):
        info = running_info(port, timeout=1)
        if info is not None:
            if want_lan and info.get("lan_mode") and token:
                return (f" Phone (same Wi-Fi):     http://{lan_ip()}:{port}/?key={token}\n"
                        "   Keep this key private. Windows may ask to allow Python on PRIVATE networks: allow it.")
            if want_lan:
                return " Phone access is NOT active (server did not confirm LAN mode)."
            return " Mode: local-only (this computer). Use 'ORION (phone access)' for phones."
        time.sleep(0.2)
    return " ORION did not respond - see messages above."


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="orion")
    ap.add_argument("--lan", action="store_true", help="allow phones on the same Wi-Fi (access key required)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)

    from orion.api import storage
    local = f"http://127.0.0.1:{args.port}"
    if not port_free(args.port):
        msg, open_it = already_running_message(running_info(args.port), args.lan, args.port)
        print(msg, flush=True)
        if open_it and not args.no_browser:
            webbrowser.open(local)
        return ALREADY_RUNNING if open_it else PORT_BUSY  # non-zero: the .cmd window pauses so this stays readable

    token = None
    host = "127.0.0.1"
    if args.lan:
        token = secrets.token_urlsafe(18)
        os.environ["ORION_LAN_TOKEN"] = token
        host = "0.0.0.0"
    else:
        os.environ.pop("ORION_LAN_TOKEN", None)
    print("=" * 64)
    print(" ORION  (analysis only - no bets are placed)")
    print(f" Open on this computer:  {local}")
    print(f" Data folder:            {storage.data_dir()}")
    print(" Close this window (or press Ctrl+C) to stop ORION.")
    print("=" * 64, flush=True)

    def after_start():
        print(confirm_started(args.port, args.lan, token), flush=True)
        if not args.no_browser:
            webbrowser.open(local)
    threading.Thread(target=after_start, daemon=True).start()

    import uvicorn
    uvicorn.run("orion.api.main:app", host=host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
