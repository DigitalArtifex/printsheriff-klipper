#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
python=.venv/bin/python
[[ -x "$python" ]] || python=python3
exec "$python" /dev/fd/3 "${1:-printsheriff.ini}" 3<<'PY'
import configparser
import curses
import io
import json
import os
import queue
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from PIL import Image, UnidentifiedImageError

sys.path.insert(0, os.getcwd())
from monitor import capture, fetch, hosts


def reason(exc):
    if isinstance(exc, RuntimeError):
        return str(exc)
    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, URLError):
        return str(exc.reason)
    if isinstance(exc, UnidentifiedImageError):
        return "Response is not an image"
    return type(exc).__name__


def snapshot(url):
    start = time.monotonic()
    try:
        if urlsplit(url).scheme not in ("http", "https", "rpicam", "file"):
            return "UNAVAILABLE", "Unsupported snapshot protocol"
        with Image.open(io.BytesIO(capture(url))) as frame:
            frame.load()
            ms = round((time.monotonic() - start) * 1000)
            return "ACTIVE", f"{frame.width} × {frame.height}   {ms} ms"
    except Exception as exc:
        return "UNAVAILABLE", reason(exc)


def detector_stats(base, headers):
    try:
        reply = fetch(base + "/server/database/item?namespace=printsheriff&key=status", headers)
        status = json.loads(reply)["result"]["value"]
        state = status.get("state")
        if state not in ("monitoring", "failure"):
            return "No score · " + str(state or "waiting"), None
        score, hits, count = status["probability"], status["flagged"], status["samples"]
        if not (0 <= score <= 1 and 1 <= count <= 5 and 0 <= hits <= count):
            raise ValueError("invalid detector sample")
        return (f"Failure {score:.1%}   High {hits/count:.0%} ({hits}/{count})",
                float(status["timestamp"]))
    except HTTPError as exc:
        return ("Awaiting detector score" if exc.code == 404 else reason(exc)), None
    except Exception as exc:
        return "Score unavailable · " + reason(exc), None


def inspect(config):
    base = config["moonraker"].rstrip("/")
    address = urlsplit(base).hostname
    origin = f"http://[{address}]" if ":" in address else f"http://{address}"
    headers = {"X-Api-Key": config["api_key"]} if config.get("api_key") else {}
    rows, warning = [], ""
    try:
        reply = json.loads(fetch(base + "/server/webcams/list", headers))
        for cam in reply["result"]["webcams"]:
            url = (cam.get("snapshot_url") or "").strip()
            if url and not urlsplit(url).scheme:
                url = origin + "/" + url.lstrip("/")
            if url and urlsplit(url).scheme not in ("http", "https"):
                url = ""
            rows.append((cam["name"], url, cam.get("enabled", True)))
    except Exception as exc:
        warning = "Discovery unavailable · " + reason(exc)
    selected = config["snapshot"]
    if not any(url == selected and enabled for _, url, enabled in rows):
        label = ("Raspberry Pi camera " + selected.split(":")[1]
                 if selected.startswith("rpicam:") else "Configured webcam")
        if selected.startswith("file:"):
            label = "File · " + selected.rsplit("/", 1)[-1]
        rows.append((label, selected, True))
    cache, result = {}, []
    for label, url, enabled in rows:
        if not enabled:
            state, detail = "DISABLED", "Disabled in Moonraker"
        elif not url:
            state, detail = "NO SNAPSHOT", "No snapshot URL configured"
        else:
            if url not in cache:
                cache[url] = snapshot(url)
            state, detail = cache[url]
        result.append((label, state, detail, enabled and url == selected))
    return result, warning, detector_stats(base, headers)


def scan(configured, events, wake):
    while True:
        wake.clear()
        for name, config, _, _ in configured:
            events.put(("scanning", name))
            try:
                rows, warning, stats = inspect(config)
            except Exception as exc:
                rows, warning, stats = [], reason(exc), ("Score unavailable", None)
            events.put(("result", (name, rows, warning, time.strftime("%H:%M:%S"), stats)))
        events.put(("idle", None))
        wake.wait(10)


def dashboard(screen, configured):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    screen.timeout(150)
    colors = [0] * 5
    if curses.has_colors():
        curses.start_color()
        try:
            curses.use_default_colors()
            bg = -1
        except curses.error:
            bg = curses.COLOR_BLACK
        for i, fg in enumerate((curses.COLOR_CYAN, curses.COLOR_GREEN, curses.COLOR_YELLOW,
                                curses.COLOR_RED), 1):
            curses.init_pair(i, fg, bg)
            colors[i] = curses.color_pair(i)
    accent, good, warn, bad = colors[1:]
    bold, dim = curses.A_BOLD, curses.A_DIM
    records, folded = {}, set()
    events, wake = queue.Queue(), threading.Event()
    threading.Thread(target=scan, args=(configured, events, wake), daemon=True).start()
    scanning, selection, offset = "", 0, 0
    focus = None
    while True:
        while True:
            try:
                kind, value = events.get_nowait()
            except queue.Empty:
                break
            if kind == "result":
                name, rows, warning, checked, stats = value
                records[name] = rows, warning, checked, stats
            else:
                scanning = value or ""
        screen.erase()
        height, width = screen.getmaxyx()
        def draw(y, x, text, style=0, limit=None):
            room = width - x - 1
            if limit is not None:
                room = min(room, limit)
            if 0 <= y < height and room > 0:
                clean = "".join(c if c.isprintable() else " " for c in str(text))
                try:
                    screen.addnstr(y, x, clean, room, style)
                except curses.error:
                    pass
        def rule(y):
            draw(y, 1, "─" * max(0, width-3), dim)
        entries = []
        for name, config, interval, enabled in configured:
            rows, warning, checked, stats = records.get(name, ([], "", "pending", ("Awaiting score", None)))
            entries.append(((name,), ("▸ " if name in folded else "▾ ") + name.removeprefix("host "),
                            "" if enabled else "MONITOR OFF", accent | bold,
                            f"{urlsplit(config['moonraker']).hostname}   ·   {warning or 'Last check ' + checked}"))
            if name not in folded:
                for index, (label, state, detail, detector) in enumerate(rows):
                    style = {"ACTIVE": good, "UNAVAILABLE": bad, "NO SNAPSHOT": warn}.get(state, dim)
                    entries.append(((name, label, index), "   " + label + (" ★" if detector else ""),
                                    state, style, f"{detail}   ·   Checked {checked}"))
                    if detector:
                        metrics, stamp = stats if enabled else ("Detection disabled", None)
                        if stamp is not None:
                            age = max(0, int(time.time() - stamp))
                            freshness = ("STALE · " if age > max(30, interval * 3) else "") + f"{age}s ago"
                        else:
                            freshness = ""
                        entries.append(((name, label, index, "score"), "     " + metrics,
                                        freshness, dim, metrics + "   " + freshness))
        if focus is not None:
            selection = next((i for i, entry in enumerate(entries) if entry[0] == focus), selection)
        selection = min(selection, len(entries)-1)
        visible = max(1, height - 8)
        offset = max(0, min(max(offset, selection-visible+1), selection, len(entries)-visible))
        states = [row[1] for rows, _, _, _ in records.values() for row in rows]
        draw(0, 1, "PrintSheriff", accent | bold)
        draw(0, 15, "Camera status", bold)
        draw(1, 1, f"{len(configured)} hosts   {states.count('ACTIVE')}/{len(states)} active"
             + ("   ·   Checking " + scanning.removeprefix("host ") if scanning else "   ·   Auto refresh 10s"), dim)
        rule(2)
        state_col = max(12, min(44, width-16))
        for i, (_, label, state, style, detail) in enumerate(entries[offset:offset+visible], offset):
            y = 3+i-offset
            highlight = curses.A_REVERSE if i == selection else 0
            if len(entries[i][0]) == 4:
                draw(y, 1, label + ("   " + state if state else ""), highlight | accent)
                continue
            draw(y, 1, label.ljust(state_col-2), highlight | (bold if not label.startswith("   ") else 0), state_col-2)
            draw(y, state_col, state, style)
            if width >= 82:
                draw(y, state_col+15, detail, dim)
        rule(height-4)
        if entries:
            key, label, _, _, detail = entries[selection]
            draw(height-3, 1, detail, accent)
        draw(height-2, 1, "↑↓ Move   Enter Fold host   R Refresh   Q Quit", bold)
        draw(height-1, 1, "★ PrintSheriff camera", dim)
        screen.refresh()
        keypress = screen.getch()
        if keypress in (ord('q'), ord('Q'), 27):
            return
        if keypress in (ord('r'), ord('R')):
            wake.set()
        if entries:
            if keypress in (curses.KEY_UP, ord('k')):
                selection = max(0, selection-1)
            elif keypress in (curses.KEY_DOWN, ord('j')):
                selection = min(len(entries)-1, selection+1)
            elif keypress in (10, 13, curses.KEY_ENTER, ord(' ')):
                host = entries[selection][0][0]
                folded.symmetric_difference_update({host})
                focus = (host,)
                continue
            focus = entries[selection][0]


settings = configparser.ConfigParser(interpolation=None)
try:
    with open(sys.argv[1]) as handle:
        settings.read_file(handle)
    configured = hosts(settings)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        sys.exit("Run camera-status.sh in an interactive terminal.")
    curses.wrapper(dashboard, configured)
except KeyboardInterrupt:
    pass
except (OSError, ValueError, KeyError, configparser.Error, curses.error) as exc:
    sys.exit(str(exc))
PY
