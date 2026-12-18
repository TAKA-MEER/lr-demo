#!/usr/bin/env bash
# One-time setup on Ubuntu (22.04 / 24.04): system packages, the app's own
# Python environment (venv/) and its packages. Run in the app folder:
#     bash setup_ubuntu.sh            # CPU only
#     bash setup_ubuntu.sh --gpu      # also the NVIDIA libraries (~1.3 GB)
# Safe to run again (e.g. after updating the app).
set -euo pipefail
cd "$(dirname "$0")"

GPU=0
[[ "${1:-}" == "--gpu" ]] && GPU=1

echo "== 1/3 System packages (asks for your password) =="
# python3-tk: the window toolkit; libportaudio2: sound output (beeps);
# pulseaudio-utils: pactl/parec, to list and record microphones through
# PipeWire; fonts-noto-cjk: Japanese font; xdg-utils: opens the minutes;
# x11-xserver-utils: xrdb, to read the desktop's text scaling.
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip python3-tk libportaudio2 \
    pulseaudio-utils fonts-noto-cjk xdg-utils x11-xserver-utils

PY="${PY:-python3}"
VER=$($PY -c 'import sys; print("%d.%d" % sys.version_info[:2])')
case "$VER" in
  3.10|3.11|3.12) ;;
  *) echo "Python $VER found; the app needs 3.10, 3.11 or 3.12 (numpy 1.26 / scipy 1.13 have no build for newer)."
     echo "If a suitable Python is installed under another name, run e.g.:  PY=python3.12 bash setup_ubuntu.sh"
     exit 1 ;;
esac

echo "== 2/3 The app's Python environment (venv/) =="
[[ -x venv/bin/python ]] || $PY -m venv venv
venv/bin/python -m pip install --upgrade pip
venv/bin/pip install -r requirements.txt

if [[ $GPU == 1 ]]; then
  echo "== 3/3 NVIDIA libraries for the GPU =="
  venv/bin/pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
  command -v nvidia-smi >/dev/null || echo "NOTE: no NVIDIA driver found. Install one with:  sudo ubuntu-drivers install   then reboot."
else
  echo "== 3/3 GPU libraries skipped (run again with --gpu to add them) =="
fi

echo
echo "Done. Start the app with:   bash start.sh"
