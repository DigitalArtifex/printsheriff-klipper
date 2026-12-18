# PrintSheriff for Klipper v0.7.2

On the detector device, extract the archive into your home directory:

    cd ~/printsheriff-klipper
    bash install.sh

The installer uses python3, creates a virtual environment, installs the inference dependencies, and starts the PrintSheriff systemd service. On Debian-based hosts it can install missing Python venv support with apt. Initial setup requires internet access for packages and model weights. A fresh install creates printsheriff.ini from the Artifex and PowerSpec example. An existing INI takes precedence. Keep the extracted folder in place.

    nano printsheriff.ini
    sudo systemctl restart printsheriff-klipper
    journalctl -u printsheriff-klipper -f

On a printer that needs the console alert macro, run bash install-printer.sh in the extracted folder, include printsheriff.cfg in printer.cfg and RESTART Klipper while idle. Existing receivers can continue using their installed macro. If upgrading from the older sidebar version, remove-menu.sh is available for manual cleanup on the printer.

To install or update the printer-side macro remotely from a machine on the same LAN, run:

    bash install.sh --client

The client installer scans local IPv4 networks (up to /24 by default) for Moonraker on port 7125, then asks before installing on each newly discovered printer. Use `--port 7125` to select another Moonraker port, or repeat `--network 192.168.12.0/24` to scan specific subnets. If Moonraker requires an API key, the installer prompts for it and does not save it. Accepted printers are remembered in `~/.config/printsheriff/clients.json`; subsequent runs update their macro without asking again. The installer backs up `printer.cfg` before adding the include, preserves the rest of the file, and restarts Klipper so updated macros take effect. The client path uses Python standard-library modules only and does not install detector dependencies.

For each [host NAME], set ip to the printer IP and port to its directly accessible Moonraker HTTP port (default 7125). A webcam path is fetched over HTTP from that IP on port 80. An absolute HTTP(S) webcam URL can point to any camera and port. Set api_key per printer if required. When upgrading named hosts from v0.4.0, replace host with ip and replace any moonraker URL with its direct port before restarting. Legacy single-printer [printsheriff] configuration is still supported. A 5 ms scheduler checks deadlines while one FIFO worker handles complete updates. Each printer can have only one pending or active job; its next deadline is measured from completion even after a failed attempt. Each section accepts enabled, threshold (0–1), update_interval (seconds), and on_failure (alert or stop). Save and restart the detector service to apply changes.

A confirmed detection defaults to a console alert. Setting on_failure=stop sends PRINT_SHERIFF_CANCEL to the printer through Moonraker. The macro runs Klipper's CANCEL_PRINT command, allowing the printer's configured cancellation behavior (including cleanup and parking) to run. Install and include printsheriff.cfg on every printer using on_failure=stop; the macro is required for automatic cancellation. The worker checks the print identity and state again after scoring. Per-host snapshots never receive the Moonraker API key. The sample interval is the delay after each poll. Named hosts publish state transitions and scored samples to their own Moonraker database. Read GET /server/database/item?namespace=printsheriff&key=status on the printer. timestamp is Unix time of the last published observation; an offline detector cannot refresh it. Scores use the probability field (0–1). Log output identifies the host section.

Upstream PrintSheriff source and AGPL-3.0 license are in upstream/.

For a Raspberry Pi camera connected to the detector by CSI ribbon, set webcam=rpi0 in that host section. Use rpicam-still --list-cameras on the detector to find indexes. Install rpicam-apps on Raspberry Pi OS if needed. Set ip to the Moonraker printer, or omit it for Moonraker running on the detector itself. For the legacy [printsheriff] section, replace snapshot with webcam=rpi0. Physical camera access must be available to the service user. Stop other applications that hold that CSI camera open. Use the existing HTTP snapshot option when the camera is attached to a different device.

webcam is the source selector. Examples: rpi0, rpi1, /webcam/?action=snapshot, http://camera.local:8080/?action=stream, file:///home/digital/test.mp4, and file:///home/digital/latest.jpg. Existing rpi_camera and legacy snapshot entries remain supported. Use only one source per section. Multipart MJPEG yields one JPEG per poll. Video files play according to elapsed time from first capture and loop. The TUI is a separate reader with its own video clock. Install ffmpeg on the detector for local videos. A file URI refers to a regular file on the detector. For recorded footage, keep on_failure=alert during playback tests.
