# Whisper Typer

Ubuntu voice typing app that runs in the background, listens for a global shortcut, records speech, transcribes it with a local Whisper model, and types the result into the currently focused window.

## What it does

- Runs as a user service you can leave on all day.
- Press `F4` once to start recording.
- Press `F4` again to stop recording.
- The transcript is typed into whatever X11 window is focused, using synthetic keyboard input.

## Current assumptions

- Ubuntu on X11. This machine reports `XDG_SESSION_TYPE=x11`, which matches the implementation.
- `xdotool` is used for text injection.
- A local Whisper model is used through the regular `openai-whisper` package.

Wayland note: global hotkeys and fake typing are much more restricted on Wayland. If you switch to Wayland later, this implementation will likely need a different injector such as `ydotool` plus extra system setup.

## Install

Run:

```bash
git clone https://github.com/<your-username>/whisper-typer.git
cd whisper-typer
chmod +x install_ubuntu.sh
./install_ubuntu.sh
```

This will:

- install Ubuntu packages with `apt`
- create `.venv`
- install Python dependencies
- create `~/.config/voice-typer/config.json`
- install and start a user `systemd` service

## Configure

Edit:

`~/.config/voice-typer/config.json`

Default config:

```json
{
  "hotkey": "<f4>",
  "sample_rate": 16000,
  "channels": 1,
  "model_size": "base.en",
  "device": "auto",
  "beam_size": 1,
  "language": "en",
  "initial_prompt": "",
  "silence_guard_seconds": 0.35,
  "typing_backend": "xdotool",
  "xdotool_delay_ms": 1
}
```

Useful model sizes:

- `tiny.en`: fastest, lowest accuracy
- `base.en`: good default for English
- `small.en`: better accuracy, more CPU/RAM

## Service commands

```bash
systemctl --user status voice-typer.service
systemctl --user stop voice-typer.service
systemctl --user disable --now voice-typer.service
systemctl --user restart voice-typer.service
journalctl --user -u voice-typer.service -f
```

- `stop` stops it for the current session.
- `disable --now` stops it and prevents auto-start on login.

## Publish to GitHub

Initialize and push:

```bash
git init
git add .
git commit -m "Initial commit: whisper typer"
git branch -M main
git remote add origin https://github.com/<your-username>/whisper-typer.git
git push -u origin main
```

Or with GitHub CLI:

```bash
gh repo create <your-username>/whisper-typer --public --source=. --remote=origin --push
```

## How it behaves

- Short presses with no usable speech are ignored.
- The app shows desktop notifications when recording starts, stops, or fails.
- The first time a model is used, `openai-whisper` may download it into the local model cache.

## License

MIT. See `LICENSE`.
