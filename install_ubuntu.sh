#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$APP_DIR/.venv"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/voice-typer"
CONFIG_PATH="$CONFIG_DIR/config.json"
SYSTEMD_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
SERVICE_PATH="$SYSTEMD_DIR/voice-typer.service"
TEMPLATE_PATH="$APP_DIR/voice-typer.service.template"
DISPLAY_VALUE="${DISPLAY:-:0}"
XAUTHORITY_VALUE="${XAUTHORITY:-$HOME/.Xauthority}"

echo "Installing Ubuntu packages..."
sudo apt-get update
sudo apt-get install -y python3-venv xdotool libportaudio2 libnotify-bin ffmpeg

echo "Creating virtual environment..."
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -r "$APP_DIR/requirements.txt"

mkdir -p "$CONFIG_DIR"
if [[ ! -f "$CONFIG_PATH" ]]; then
  cp "$APP_DIR/config.example.json" "$CONFIG_PATH"
  echo "Created config at $CONFIG_PATH"
fi

mkdir -p "$SYSTEMD_DIR"
sed \
  -e "s#__VENV_PYTHON__#$VENV_DIR/bin/python#g" \
  -e "s#__APP_PY__#$APP_DIR/voice_typer.py#g" \
  -e "s#__CONFIG_PATH__#$CONFIG_PATH#g" \
  -e "s#__DISPLAY__#$DISPLAY_VALUE#g" \
  -e "s#__XAUTHORITY__#$XAUTHORITY_VALUE#g" \
  "$TEMPLATE_PATH" > "$SERVICE_PATH"

systemctl --user import-environment DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS
systemctl --user daemon-reload
systemctl --user enable --now voice-typer.service

echo
echo "voice-typer is installed."
echo "Edit $CONFIG_PATH to change the hotkey or Whisper model."
echo "Check logs with: journalctl --user -u voice-typer.service -f"
echo "The first transcription run will download the Whisper model if it is not already cached."
