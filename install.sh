#!/bin/bash
set -eu
cd "$(dirname "$0")"
app=$(pwd -P)
# Printer-side installation is independent of the detector environment.
if [[ ${1:-} == --client ]]; then
    shift
    exec python3 "$app/install-client.py" "$@"
fi
# Compatibility with the previously documented commands.
if [[ ${1:-} == --printer ]]; then
    shift
    exec bash install-printer.sh "$@"
fi
if [[ ${1:-} == --detector ]]; then shift; fi
python_bin=${1:-python3}
if [[ "$python_bin" == python3 ]] && ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
    sudo apt-get update
    sudo apt-get install -y python3 python3-venv
fi
"$python_bin" -m venv .venv
python=.venv/bin/python
if ! "$python" -m pip install --only-binary=ai-edge-litert,numpy,Pillow ai-edge-litert numpy 'Pillow>=9.1'; then
    "$python" -m pip install --only-binary=tflite-runtime,numpy,Pillow tflite-runtime 'numpy<2' 'Pillow>=9.1'
fi
"$python" -c 'from upstream.preprocessing import preprocess_rgb_bytes; from upstream.tflite_runner import _interpreter_classes; _interpreter_classes()'
if [[ ! -f printsheriff.ini ]]; then
    install -m 600 printsheriff-hosts.ini.example printsheriff.ini
fi

unit_dir=$(mktemp -d)
trap 'rm -rf -- "$unit_dir"' EXIT
unit="$unit_dir/printsheriff-klipper.service"
cat >"$unit" <<UNIT
[Unit]
Description=PrintSheriff for Klipper
After=network-online.target

[Service]
User=$(id -un)
WorkingDirectory=$app
ExecStart="$app/$python" "$app/monitor.py" "$app/printsheriff.ini"
Restart=on-failure
RestartSec=15
Nice=10
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT
systemd-analyze verify "$unit"
sudo install -m 644 "$unit" /etc/systemd/system/printsheriff-klipper.service
sudo systemctl daemon-reload
sudo systemctl enable printsheriff-klipper
sudo systemctl restart printsheriff-klipper
