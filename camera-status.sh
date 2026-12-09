#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
python=.venv/bin/python
if [[ ! -x "$python" ]]; then python=python3; fi
exec "$python" - "${1:-printsheriff.ini}" <<'PY'
import configparser
import io
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from PIL import Image, UnidentifiedImageError
from monitor import hosts, fetch


def reason(error):
    if isinstance(error, HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, URLError):
        return str(error.reason)
    if isinstance(error, UnidentifiedImageError):
        return "response is not a recognized image"
    return type(error).__name__


def report(name, config, enabled):
    base = config["moonraker"].rstrip("/")
    address = urlsplit(base).hostname
    if ":" in address:
        address = f"[{address}]"
    selected = config["snapshot"]
    headers = {"X-Api-Key": config["api_key"]} if config.get("api_key") else {}
    print(f"[{name}]  {address}" + ("" if enabled else "  (monitoring disabled)"), flush=True)
    cameras = []
    try:
        reply = fetch(base + "/server/webcams/list", headers)
        cameras = json.loads(reply)["result"]["webcams"]
    except Exception as error:
        print("  Moonraker camera list unavailable —", reason(error))
    rows = []
    for camera in cameras:
        url = camera.get("snapshot_url", "").strip()
        if url and not urlsplit(url).scheme:
            url = f"http://{address}/" + url.lstrip("/")
        rows.append((camera["name"], url, camera.get("enabled", True)))
    if not any(url == selected and active for _, url, active in rows):
        rows.append(("Configured webcam", selected, True))
    probes = {}
    for label, url, active in rows:
        if not active:
            state = "DISABLED"
        elif not url:
            state = "NO SNAPSHOT"
        else:
            if url not in probes:
                try:
                    if urlsplit(url).scheme not in ("http", "https"):
                        raise ValueError("unsupported scheme")
                    with Image.open(io.BytesIO(fetch(url))) as frame:
                        frame.load()
                        probes[url] = f"ACTIVE  {frame.width}×{frame.height}"
                except Exception as error:
                    probes[url] = "UNAVAILABLE  " + reason(error)
            state = probes[url]
        marker = " [PrintSheriff]" if active and url == selected else ""
        print(f"  {label}{marker}  {state}", flush=True)


settings = configparser.ConfigParser(interpolation=None)
try:
    with open(sys.argv[1]) as handle:
        settings.read_file(handle)
    configured = hosts(settings)
except (OSError, ValueError, KeyError, configparser.Error) as error:
    sys.exit(f"Configuration error: {error}")
for name, config, _, enabled in configured:
    report(name, config, enabled)
PY
