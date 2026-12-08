#!/bin/bash
set -eu
cd "$(dirname "$0")"
webroot=${1:-"$HOME/mainsail"}
config_dir=${2:-"$HOME/printer_data/config"}
python3 navigation.py "$config_dir"
page="$webroot/printsheriff-settings.html"
if [[ -f "$page" ]]; then
    signature=$(sha256sum -- "$page")
    if [[ ${signature%% *} == aaac40a66822d7fe77f0f668c25ceb0725cf2afc473fe611a6bb370d1dc767fa ]]; then
        sudo rm -- "$page"
    else
        echo "Preserved locally modified page: $page"
    fi
fi
