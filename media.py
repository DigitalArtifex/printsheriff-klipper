"""Single-frame reads for configured detector sources."""
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit, unquote
import math
import subprocess
import time

LIMIT = 8 * 1024 * 1024


def http_image(response):
    kind = response.headers.get_content_type()
    streaming = kind.startswith("multipart/") or kind in ("video/mjpeg", "video/x-motion-jpeg")
    data = bytearray()
    deadline = time.monotonic() + 8
    start = -1
    while len(data) <= LIMIT and time.monotonic() < deadline:
        before = len(data)
        chunk = response.read1(min(65536, LIMIT + 1 - before))
        if not chunk:
            if streaming:
                break
            return bytes(data)
        data.extend(chunk)
        if streaming:
            if start < 0:
                start = data.find(b'\xff\xd8', max(0, before - 1))
            if start >= 0:
                end = data.find(b'\xff\xd9', max(start+2, before-1))
                if end >= 0:
                    return bytes(data[start:end+2])
    raise ValueError("No complete snapshot within 8 seconds and 8 MiB")


@lru_cache(maxsize=32)
def video_clock(path, modified):
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file",
         "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)], timeout=8)
    duration = float(raw)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Video file needs a finite duration")
    return time.monotonic(), duration


def file_image(source):
    parts = urlsplit(source)
    path = Path(unquote(parts.path))
    if parts.netloc.lower() not in ("", "localhost") or not path.is_absolute() or not path.is_file():
        raise ValueError("Expected file:///absolute/path on the detector")
    if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
        with path.open("rb") as stream:
            data = stream.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("Image exceeds 8 MiB")
        return data
    try:
        start, duration = video_clock(path, path.stat().st_mtime_ns)
        offset = (time.monotonic() - start) % duration
        for position in (offset, 0):
            frame = subprocess.check_output(
                ["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file",
                 "-threads", "1", "-ss", f"{position:.6f}", "-i", str(path),
                 "-map", "0:v:0", "-frames:v", "1", "-threads", "1",
                 "-vf", "scale='min(1280,iw)':-2", "-c:v", "mjpeg", "-f", "image2pipe", "-"],
                timeout=10)
            if frame:
                return frame
        raise ValueError("No decodable video frame")
    except FileNotFoundError as exc:
        raise RuntimeError("Install ffmpeg on the detector for video file sources") from exc
