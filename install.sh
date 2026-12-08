#!/bin/bash
set -eu
cd "$(dirname "$0")"
app=$(pwd -P)
role=local
case "${1:-}" in
    --detector|--printer) role=${1#--}; shift ;;
esac
if [[ "$role" == printer ]]; then
    config_dir=${1:-"$HOME/printer_data/config"}
    test -d "$config_dir"
    cp -n printsheriff.cfg "$config_dir/"
    echo "Include printsheriff.cfg in printer.cfg and RESTART Klipper while idle."
    exit 0
fi
python_bin=${1:-python3}
webroot=${2:-"$HOME/mainsail"}
config_dir=${3:-"$HOME/printer_data/config"}
if [[ "$role" == local && ! -d "$config_dir" ]]; then
    echo "Usage: bash install.sh PYTHON MAINSAIL_WEB_ROOT PRINTER_CONFIG_DIR" >&2
    exit 1
fi
if [[ ! -f printsheriff.ini ]]; then
    install -m 600 printsheriff.ini.example printsheriff.ini
fi
candidates=("$python_bin")
if [[ $# -eq 0 ]]; then
    candidates+=(python3.11 python3.12 python3.13 python3.10 python3.9)
fi
declare -A tried=()
runtime_env=
for candidate in "${candidates[@]}"; do
    command -v "$candidate" >/dev/null || continue
    tag=$("$candidate" -c 'import sys; print(sys.implementation.cache_tag)')
    [[ -z "${tried[$tag]:-}" ]] || continue
    tried[$tag]=1
    "$candidate" -c 'import platform,sys,struct; print(sys.version.split()[0], platform.machine(), struct.calcsize("P")*8, "bit")'
    for backend in ai-edge-litert tflite-runtime; do
        env_dir=".runtime/$tag-$backend"
        "$candidate" -m venv "$env_dir" || break
        runtime_python="$env_dir/bin/python"
        packages=("$backend" "Pillow>=9.1" numpy)
        if [[ "$backend" == tflite-runtime ]]; then
            packages[2]='numpy<2'
        fi
        if "$runtime_python" -m pip install --only-binary=ai-edge-litert,tflite-runtime,numpy,Pillow "${packages[@]}" &&
           "$runtime_python" -c 'from upstream.preprocessing import preprocess_rgb_bytes; from upstream.tflite_runner import _interpreter_classes; print("Selected:", _interpreter_classes()[0].__module__)'; then
            runtime_env=$env_dir
            break 2
        fi
    done
done
if [[ -z "$runtime_env" ]]; then
    echo "No usable runtime installed. Check the pip or venv error above. To select an installed interpreter, run bash install.sh /path/to/python." >&2
    exit 1
fi
if [[ "$role" == local ]]; then
    bash remove-menu.sh "$webroot" "$config_dir"
    cp -n printsheriff.cfg "$config_dir/"
fi

unit_dir=$(mktemp -d)
trap 'rm -rf -- "$unit_dir"' EXIT
unit="$unit_dir/printsheriff-klipper.service"
cat >"$unit" <<UNIT
[Unit]
Description=PrintSheriff for Klipper
After=network-online.target moonraker.service

[Service]
User=$(id -un)
WorkingDirectory=$app
ExecStart="$app/$runtime_env/bin/python" "$app/monitor.py" "$app/printsheriff.ini"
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
