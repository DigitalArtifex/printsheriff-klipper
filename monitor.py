"""PrintSheriff Moonraker adapter. Licensed under AGPL-3.0."""
import argparse
import configparser
import fcntl
import shutil
import subprocess
import ipaddress
import json
import queue
import logging
import math
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from upstream.detection import DetectionState
from upstream.model_sync import ModelSync
from upstream.server_client import InferenceServerClient


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url, headers=None, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    request = Request(url, data=data, headers=dict(headers or {}))
    if data is not None:
        request.add_header("Content-Type", "application/json")
    opener = build_opener(NoRedirect()).open if headers or payload is not None else urlopen
    with opener(request, timeout=8) as response:
        content = response.read(8 * 1024 * 1024 + 1)
    if len(content) > 8 * 1024 * 1024:
        raise ValueError("Response exceeds 8 MiB. Check the snapshot URL.")
    return content


def capture(source):
    if not source.startswith("rpicam:"):
        return fetch(source)
    index = int(source.split(":", 1)[1])
    tool = shutil.which("rpicam-still") or shutil.which("libcamera-still")
    if not tool:
        raise RuntimeError("Install rpicam-apps on the detector Pi")
    # The status dashboard and inference service can run as separate processes.
    directory = Path.home() / ".cache" / "printsheriff-klipper"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / f"camera-{index}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = subprocess.run(
            [tool, "--camera", str(index), "--nopreview", "--timeout", "700",
             "--width", "640", "--height", "480", "--encoding", "jpg", "--output", "-"],
            capture_output=True, timeout=10)
    if result.returncode or not result.stdout:
        detail = result.stderr.decode(errors="replace").strip().splitlines()
        raise RuntimeError(f"Pi camera {index}: " + (detail[-1] if detail else "no frame"))
    return result.stdout


class Monitor:
    def __init__(self, config, predict):
        self.base = config["moonraker"].rstrip("/")
        self.snapshot = config["snapshot"]
        key = config.get("api_key", "").strip()
        self.headers = {"X-Api-Key": key} if key else {}
        self.predict = predict
        self.window = DetectionState()
        self.previous = None
        self.named = config.get("named", False)
        self.action = config.get("on_failure", "alert")
        if self.action not in ("alert", "stop"):
            raise ValueError("on_failure must be alert or stop")
        self.last_status = None
        self.threshold = float(config.get("threshold", 0.8))
        if not 0 <= self.threshold <= 1:
            raise ValueError("threshold must be between zero and one")

    def job(self):
        reply = fetch(self.base + "/printer/objects/query?print_stats", self.headers)
        return json.loads(reply)["result"]["status"]["print_stats"]

    def reset(self):
        self.previous = None
        self.window.reset()

    def status(self, state, **details):
        if not self.named or (not details and state == self.last_status):
            return
        payload = dict(state=state, timestamp=time.time(), **details)
        fetch(self.base + "/server/database/item", self.headers,
              {"namespace": "printsheriff", "key": "status", "value": payload})
        self.last_status = state

    def sample(self):
        job = self.job()
        if job["state"] != "printing":
            self.reset()
            self.status(job["state"])
            return
        marker = (job["filename"], job["total_duration"])
        if self.previous is None or marker[0] != self.previous[0] or marker[1] < self.previous[1]:
            self.window.reset()
        score = float(self.predict(capture(self.snapshot)))
        if not 0 <= score <= 1:
            raise ValueError("Invalid probability from detector")
        latest = self.job()
        if (latest["state"] != "printing" or latest["filename"] != marker[0]
                or latest["total_duration"] < marker[1]):
            self.reset()
            return
        self.previous = (marker[0], latest["total_duration"])
        count, size, triggered = self.window.update(score, self.threshold, 3, 5)
        logging.info("failure probability %.1f%% (%d/%d flagged)", 100 * score, count, size)
        if triggered:
            logging.warning("Possible print failure")
            if self.action == "stop":
                fetch(self.base + "/printer/print/cancel", self.headers, {})
            else:
                fetch(self.base + "/printer/gcode/script", self.headers,
                      {"script": "PRINT_SHERIFF_ALERT SCORE=%.1f" % (100 * score)})
        self.status("failure" if self.window.alert_active else "monitoring",
                    filename=marker[0], probability=score, flagged=count, samples=size)


def hosts(settings):
    named = [s for s in settings.sections() if s.startswith("host ")]
    configs = []
    destinations = set()
    for section in named or ["printsheriff"]:
        src = settings[section]
        config = dict(src)
        pi_camera = src.get("rpi_camera")
        if pi_camera is not None:
            if not pi_camera.isascii() or not pi_camera.isdigit():
                raise ValueError(f"[{section}] rpi_camera must be a camera index, starting at 0")
            if src.get("webcam" if named else "snapshot", "").strip():
                raise ValueError(f"[{section}] choose one snapshot source")
            config["snapshot"] = f"rpicam:{int(pi_camera)}"
            config.setdefault("moonraker", "http://127.0.0.1:7125")
        if named:
            if "host" in src or "moonraker" in src or ("ip" not in src and pi_camera is None):
                raise ValueError(f"[{section}] use ip=PRINTER_IP and port=7125 for direct Moonraker access")
            address = ipaddress.ip_address(src.get("ip", "127.0.0.1"))
            network_host = f"[{address}]" if address.version == 6 else str(address)
            port = src.getint("port", fallback=7125)
            if not 1 <= port <= 65535:
                raise ValueError(f"[{section}] port must be between 1 and 65535")
            config["moonraker"] = f"http://{network_host}:{port}"
            if pi_camera is None:
                webcam = src["webcam"].strip()
                if not webcam:
                    raise ValueError(f"[{section}] webcam is empty")
                parts = urlsplit(webcam)
                if parts.scheme:
                    if parts.scheme not in ("http", "https") or not parts.hostname:
                        raise ValueError(f"[{section}] expected an HTTP(S) snapshot URL")
                    config["snapshot"] = webcam
                else:
                    config["snapshot"] = f"http://{network_host}/" + webcam.lstrip("/")
            config["named"] = True
        interval = float(src.get("update_interval", src.get("interval", 10)))
        if not math.isfinite(interval) or interval < 1:
            raise ValueError(f"[{section}] interval must be at least one second")
        enabled = src.getboolean("enabled", fallback=True)
        dest = config["moonraker"].rstrip("/")
        if enabled and dest in destinations:
            raise ValueError(f"[{section}] duplicate Moonraker destination")
        if enabled:
            destinations.add(dest)
        configs.append((section, config, interval, enabled))
    return configs


class UpdateQueue:
    def __init__(self, monitors):
        self.monitors = monitors
        self.jobs = queue.Queue()
        self.completed = queue.SimpleQueue()
        # A name is absent while its job is queued or running.
        self.due = dict.fromkeys(monitors, 0.0)

    def tick(self, now):
        while True:
            try:
                name, finished = self.completed.get_nowait()
            except queue.Empty:
                break
            self.due[name] = finished + self.monitors[name][1]
        for name, deadline in list(self.due.items()):
            if deadline <= now:
                del self.due[name]
                self.jobs.put(name)

    def process_one(self):
        name = self.jobs.get()
        monitor, _ = self.monitors[name]
        threading.current_thread().name = name
        try:
            monitor.sample()
        except Exception:
            logging.exception("Sampling or delivery failed")
            monitor.reset()
        finally:
            self.completed.put((name, time.monotonic()))
            self.jobs.task_done()

    def work(self):
        while True:
            self.process_one()

    def run(self):
        threading.Thread(target=self.work, daemon=True).start()
        while True:
            self.tick(time.monotonic())
            time.sleep(0.005)


def main():
    from upstream.preprocessing import preprocess_rgb_bytes
    from upstream.tflite_runner import TFLiteRunner

    parser = argparse.ArgumentParser()
    parser.add_argument("config")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    settings = configparser.ConfigParser(interpolation=None)
    with open(args.config) as handle:
        settings.read_file(handle)
    selected = [entry for entry in hosts(settings) if entry[3] or args.check]
    if not selected:
        logging.info("Detection disabled in printsheriff.ini")
        return
    cache = ModelSync(str(Path.home() / ".cache" / "printsheriff-klipper"))
    if cache.load_cached() is None:
        cache.sync(InferenceServerClient("https://api.printsheriff.com", 60))
    runner = TFLiteRunner(cache.model_path, 1)

    def predict(frame):
        pixels = preprocess_rgb_bytes(frame, runner.input_height, runner.input_width, 1.0)
        return runner.predict(pixels)

    monitors = {}
    for name, config, interval, _ in selected:
        monitor = Monitor(config, predict)
        if args.check:
            print(name, monitor.job()["state"], "snapshot failure probability: %.1f%%" %
                  (100 * predict(capture(monitor.snapshot))))
        else:
            monitors[name] = (monitor, interval)
    if monitors:
        UpdateQueue(monitors).run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(threadName)s %(levelname)s %(message)s")
    main()
