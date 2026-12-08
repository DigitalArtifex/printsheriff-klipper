"""Remove the sidebar link installed by PrintSheriff v0.2.x."""
import json
import os
import stat
import sys
import tempfile
from pathlib import Path


def remove_link(config):
    path = (config / ".theme" / "navi.json").resolve()
    if not path.is_file():
        return
    entries = json.loads(path.read_text())
    if not isinstance(entries, list):
        raise ValueError(f"Expected a navigation array in {path}")
    kept = [item for item in entries if not (
        isinstance(item, dict) and item.get("href") == "/printsheriff-settings.html"
        and item.get("title") == "PrintSheriff"
    )]
    if kept == entries:
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        json.dump(kept, output, indent=2)
        output.write("\n")
        os.fchmod(output.fileno(), stat.S_IMODE(path.stat().st_mode))
    os.replace(output.name, path)


if __name__ == "__main__":
    remove_link(Path(sys.argv[1]))
