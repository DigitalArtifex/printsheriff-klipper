#!/bin/bash
set -eu
cd "$(dirname "$0")"
config_dir=${1:-"$HOME/printer_data/config"}
cp -n printsheriff.cfg "$config_dir/"
echo "Include printsheriff.cfg in printer.cfg and RESTART Klipper while idle."
