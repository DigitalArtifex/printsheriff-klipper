# PrintSheriff for Klipper v0.4.0

For an existing v0.2.x system, extract this archive into the same home directory used for installation. Run the following as the printer user:

    cd ~/printsheriff-klipper
    bash remove-menu.sh
    nano printsheriff.ini
    sudo systemctl restart printsheriff-klipper
    systemctl status printsheriff-klipper --no-pager

Refresh Mainsail after removing the menu. For custom paths, pass the Mainsail web root and printer configuration directory to remove-menu.sh in that order. The cleanup preserves unrelated links and removes the installed settings HTML when it matches the distributed copy.

The service reads printsheriff.ini at startup. If you previously used the web page to change the camera, enabled state, sampling interval, or threshold, enter the desired values in the INI before restarting. Use the absolute still-image URL for snapshot. Set interval in seconds (minimum 1) and threshold as a probability from 0 to 1. Use enabled = false to stop monitoring, or enabled = true to monitor prints. Older INIs default to enabled. Restart the service after editing.

For a fresh install, run bash install.sh in the extracted folder. The installer accepts optional Python, legacy web root, and printer configuration directory arguments. It selects an available LiteRT or TFLite runtime, installs the alert macro and starts the service. Add [include printsheriff.cfg] to printer.cfg and run RESTART while idle. The first setup requires internet for packages and model weights. If Moonraker requires local authentication, set api_key in the private INI. The service scores local camera frames while printing and reports a console alert when three of the most recent five frames reach the threshold. View scores with journalctl -u printsheriff-klipper -f.

PrintSheriff modules from https://github.com/xeonqq/octoprint_printsheriff (tag 0.1.0) and the AGPL-3.0 license are under upstream/.

## Separate detector device

On the Linux systemd device that will run inference, copy printsheriff-hosts.ini.example to printsheriff.ini (mode 600) or edit your existing INI. Run bash install.sh --detector. The detector needs network access to each printer's Moonraker API and webcam. On each printer run bash install.sh --printer from the extracted folder and include printsheriff.cfg in printer.cfg, then RESTART while idle. Existing installations with the macro enabled already have the receiver. When moving inference off a printer, disable its old worker with sudo systemctl disable --now printsheriff-klipper.

Each [host NAME] section creates an independent polling worker. Named sections take precedence over the old single [printsheriff] section. host is the printer web origin (bare IP implies HTTP port 80). webcam accepts an absolute URL or a path on that origin. Moonraker normally uses that same reverse proxy. To connect directly, add moonraker=http://PRINTER_IP:7125 to the appropriate section. Set api_key in each section when that printer requires it. Use a trusted LAN or HTTPS for authenticated connections. Each section accepts enabled, threshold (0–1), update_interval (seconds), and on_failure (alert or stop). Save and restart the detector service to apply changes.

A confirmed detection defaults to a console alert. Setting on_failure=stop cancels that printer's active print via Moonraker. The worker checks the print identity and state again after scoring. The printer must support Moonraker print cancellation. Per-host snapshots never receive the Moonraker API key. The sample interval is the delay after each poll. Named hosts publish state transitions and scored samples to their own Moonraker database. Read GET /server/database/item?namespace=printsheriff&key=status on the printer. timestamp is Unix time of the last published observation; an offline detector cannot refresh it. Scores use the probability field (0–1). Log output identifies the host section.
