#!/usr/bin/env python3
"""Discover Moonraker printers and install/update the PrintSheriff client macro."""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import getpass
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_PORT = 7125
TIMEOUT = 2.0
MACRO_NAME = "printsheriff.cfg"
INCLUDE_LINE = "[include printsheriff.cfg]"
STATE_FILE = Path.home() / ".config" / "printsheriff" / "clients.json"


class MoonrakerError(Exception):
    pass


def request(base: str, endpoint: str, *, method: str = "GET", data: bytes | None = None,
            headers: dict[str, str] | None = None, api_key: str | None = None,
            timeout: float = TIMEOUT) -> bytes:
    url = base.rstrip("/") + endpoint
    request_headers = dict(headers or {})
    if api_key:
        request_headers["X-Api-Key"] = api_key
    req = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        if exc.code in (401, 403):
            raise MoonrakerError("authentication required or access denied") from exc
        raise MoonrakerError(f"HTTP {exc.code}: {detail or exc.reason}") from exc
    except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
        raise MoonrakerError(str(getattr(exc, "reason", exc))) from exc


def json_request(base: str, endpoint: str, *, api_key: str | None = None,
                 method: str = "GET", payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {} if data is None else {"Content-Type": "application/json"}
    raw = request(base, endpoint, method=method, data=data, headers=headers, api_key=api_key)
    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MoonrakerError("Moonraker returned invalid JSON") from exc
    if isinstance(result, dict) and result.get("error"):
        raise MoonrakerError(str(result["error"].get("message", result["error"])))
    return result


def printer_info(base: str, api_key: str | None = None) -> dict:
    response = json_request(base, "/printer/info", api_key=api_key)
    info = response.get("result", response)
    if not isinstance(info, dict) or not info.get("hostname"):
        raise MoonrakerError("response did not identify a Klipper printer")
    return info


def local_networks() -> list[ipaddress.IPv4Network]:
    try:
        output = subprocess.check_output(
            ["ip", "-o", "-4", "addr", "show", "scope", "global"],
            text=True, stderr=subprocess.DEVNULL,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        print("Could not enumerate local networks (the 'ip' command is required).", file=sys.stderr)
        return []
    networks: set[ipaddress.IPv4Network] = set()
    for line in output.splitlines():
        match = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+/\d+)", line)
        if not match:
            continue
        try:
            network = ipaddress.ip_interface(match.group(1)).network
        except ValueError:
            continue
        if network.is_private and network.prefixlen < 32:
            networks.add(network)
    return sorted(networks, key=lambda n: (int(n.network_address), n.prefixlen))


def discover(port: int, explicit_networks: list[str] | None = None) -> list[tuple[str, dict]]:
    networks = [ipaddress.ip_network(item, strict=False) for item in explicit_networks] if explicit_networks else local_networks()
    addresses: set[str] = set()
    for network in networks:
        if network.num_addresses > 256:
            print(f"Skipping {network}: larger than /24. Pass a narrower --network to scan it.")
            continue
        addresses.update(str(address) for address in network.hosts())
    if not addresses:
        return []

    def probe(host: str):
        base = f"http://{host}:{port}"
        try:
            info = printer_info(base)
            return host, info
        except MoonrakerError as exc:
            if "authentication required" in str(exc):
                return host, {"_auth_required": True}
            return None

    found: list[tuple[str, dict]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
        for result in pool.map(probe, sorted(addresses, key=lambda value: tuple(int(p) for p in value.split(".")))):
            if result:
                found.append(result)
    return found


def load_state() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError):
        print(f"Warning: could not read {STATE_FILE}; starting with an empty client list.", file=sys.stderr)
        return {}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(STATE_FILE)
    os.chmod(STATE_FILE, 0o600)


def upload(base: str, filename: str, content: bytes, api_key: str | None) -> None:
    boundary = "----PrintSheriff" + os.urandom(12).hex()
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="root"\r\n\r\nconfig\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("ascii")
    request(base, "/server/files/upload", method="POST", data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, api_key=api_key)


def ensure_include(config: str) -> tuple[str, bool]:
    # Klipper include sections may contain globs or paths; only suppress a duplicate
    # include that explicitly names this macro file.
    for line in config.splitlines():
        match = re.match(r"\s*\[include\s+([^\]]+)\]", line, re.IGNORECASE)
        if match:
            patterns = [part.strip() for part in match.group(1).split()]
            if any(Path(pattern).name == MACRO_NAME for pattern in patterns):
                return config, False
    separator = "" if not config or config.endswith("\n") else "\n"
    return config + separator + "\n# Added by PrintSheriff client installer\n" + INCLUDE_LINE + "\n", True


def authenticated_call(operation, api_key: str | None, prompt: str):
    try:
        return operation(api_key), api_key
    except MoonrakerError as exc:
        if "authentication required" not in str(exc) or api_key:
            raise
        api_key = getpass.getpass(prompt)
        return operation(api_key), api_key


def install_one(host: str, info: dict, macro: bytes, state: dict, port: int) -> bool:
    hostname = str(info.get("hostname") or host)
    key = hostname.casefold()
    known = state.get(key)
    base = f"http://{host}:{port}"
    api_key = None
    if info.get("_auth_required"):
        api_key = getpass.getpass(f"Moonraker API key for {hostname} ({host}): ")
        info = printer_info(base, api_key)
        hostname = str(info.get("hostname") or hostname)
        key = hostname.casefold()
        known = state.get(key)

    if known:
        print(f"\n{hostname} ({host}) — previously accepted; updating.")
    else:
        answer = input(f"\nInstall PrintSheriff on {hostname} ({host})? [y/N] ").strip().casefold()
        if answer not in ("y", "yes"):
            return False

    original_bytes, api_key = authenticated_call(
        lambda token: request(base, "/server/files/config/printer.cfg", api_key=token),
        api_key, f"Moonraker API key for {hostname} ({host}): ",
    )
    try:
        original = original_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MoonrakerError("printer.cfg is not valid UTF-8; refusing to modify it") from exc

    updated, changed = ensure_include(original)
    # Always update the macro. If printer.cfg needs changing, upload a timestamped
    # backup first and only then replace the live config.
    _, api_key = authenticated_call(
        lambda token: upload(base, MACRO_NAME, macro, token),
        api_key, f"Moonraker API key for {hostname} ({host}): ",
    )
    if changed:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_name = f"printer.cfg.printsheriff-{stamp}.bak"
        upload(base, backup_name, original.encode("utf-8"), api_key)
        upload(base, "printer.cfg", updated.encode("utf-8"), api_key)

    state[key] = {"hostname": hostname, "last_address": host, "port": port,
                  "installed_at": (known or {}).get("installed_at") or dt.datetime.now().isoformat(timespec="seconds")}
    save_state(state)
    try:
        _, api_key = authenticated_call(
            lambda token: json_request(base, "/printer/restart", method="POST", api_key=token),
            api_key, f"Moonraker API key for {hostname} ({host}): ",
        )
    except MoonrakerError as exc:
        print(f"  Files installed, but Klipper restart failed: {exc}")
        return True
    if changed:
        print("  Macro installed, printer.cfg backed up, include added, Klipper restarted.")
    else:
        print("  Macro updated; existing include retained and Klipper restarted.")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Install/update PrintSheriff macros on Moonraker printers")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Moonraker HTTP port (default: {DEFAULT_PORT})")
    parser.add_argument("--network", action="append", help="IPv4 subnet to scan (repeatable, e.g. 192.168.12.0/24)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    macro_path = Path(__file__).resolve().with_name(MACRO_NAME)
    try:
        macro = macro_path.read_bytes()
    except OSError as exc:
        print(f"Cannot read {macro_path}: {exc}", file=sys.stderr)
        return 1

    print("Searching local IPv4 networks for Moonraker printers...")
    printers = discover(args.port, args.network)
    if not printers:
        print("No accessible Moonraker printers found.")
        return 0
    print(f"Found {len(printers)} Moonraker endpoint(s).")
    state = load_state()
    installed = 0
    for host, info in printers:
        if info.get("_auth_required"):
            hostname = host
        else:
            hostname = str(info.get("hostname") or host)
        try:
            if install_one(host, info, macro, state, args.port):
                installed += 1
        except (MoonrakerError, OSError) as exc:
            print(f"  {hostname} ({host}): installation failed: {exc}")
    print(f"Finished. Installed/updated {installed} printer(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
