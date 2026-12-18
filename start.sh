#!/usr/bin/env bash
# Starts the app with its own Python environment (see README, Setup (Ubuntu)).
cd "$(dirname "$0")"
if [[ ! -x venv/bin/python ]]; then
  echo "The app is not installed yet. Run:  bash setup_ubuntu.sh"
  exit 1
fi
exec venv/bin/python main.py "$@"
