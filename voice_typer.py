#!/usr/bin/env python3
import argparse
import json
import logging
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import List, Optional

import numpy as np
import sounddevice as sd
from pynput import keyboard
import torch
import whisper


DEFAULT_CONFIG = {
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
    "xdotool_delay_ms": 1,
}


class VoiceTyper:
    def __init__(self, config_path: Path):
        self.config_path = config_path
        self.config = self._load_config(config_path)
        self.logger = logging.getLogger("voice-typer")
        self.model = self._load_model()
        self._lock = threading.Lock()
        self._recording = False
        self._transcribing = False
        self._stream: Optional[sd.InputStream] = None
        self._frames: List[np.ndarray] = []
        self._stop_event = threading.Event()
        self._listener = None
        self._scroll_sync_timer: Optional[threading.Timer] = None

    def _load_config(self, path: Path):
        config = dict(DEFAULT_CONFIG)
        if path.exists():
            with path.open("r", encoding="utf-8") as handle:
                config.update(json.load(handle))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("w", encoding="utf-8") as handle:
                json.dump(config, handle, indent=2)
        return config

    def _load_model(self):
        model_size = self.config["model_size"]
        device = self._resolve_device()
        self._notify("Voice typer", "Loading Whisper model...")
        self.logger.info("Loading Whisper model %s on %s", model_size, device)
        return whisper.load_model(model_size, device=device)

    def _resolve_device(self):
        configured = str(self.config["device"]).strip().lower()
        if configured and configured != "auto":
            return configured
        return "cuda" if torch.cuda.is_available() else "cpu"

    def _notify(self, title: str, message: str):
        notify_send = shutil.which("notify-send")
        if not notify_send:
            self.logger.info("%s: %s", title, message)
            return
        try:
            subprocess.run(
                [notify_send, title, message],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            self.logger.exception("notify-send failed")

    def _audio_callback(self, indata, frames, callback_time, status):
        del frames, callback_time
        if status:
            self.logger.warning("Audio callback status: %s", status)
        with self._lock:
            if self._recording:
                self._frames.append(indata[:, 0].copy())

    def start_recording(self):
        with self._lock:
            if self._transcribing:
                self._notify("Voice typer", "Transcription still running")
                return
            if self._recording:
                return
            self._frames = []
            self._stream = sd.InputStream(
                samplerate=int(self.config["sample_rate"]),
                channels=int(self.config["channels"]),
                dtype="float32",
                callback=self._audio_callback,
            )
            self._stream.start()
            self._recording = True
        self._notify("Voice typer", "Recording started")
        self.logger.info("Recording started")

    def stop_recording(self):
        with self._lock:
            if not self._recording:
                return
            self._recording = False
            stream = self._stream
            self._stream = None
            frames = list(self._frames)
            self._frames = []
            self._transcribing = True
        if stream is not None:
            stream.stop()
            stream.close()
        self._notify("Voice typer", "Recording stopped, transcribing...")
        self.logger.info("Recording stopped")
        worker = threading.Thread(
            target=self._transcribe_and_type,
            args=(frames,),
            name="transcribe-worker",
            daemon=True,
        )
        worker.start()

    def toggle_recording(self):
        with self._lock:
            currently_recording = self._recording
        if currently_recording:
            self.stop_recording()
        else:
            self.start_recording()

    def _is_scroll_lock_hotkey(self) -> bool:
        hotkey = str(self.config.get("hotkey", "")).strip().lower().replace(" ", "")
        return hotkey in {"<scroll_lock>", "<scrolllock>", "scroll_lock", "scrolllock"}

    def _is_scroll_lock_on(self) -> Optional[bool]:
        xset = shutil.which("xset")
        if not xset:
            self.logger.warning("xset not found; cannot read Scroll Lock state")
            return None
        try:
            result = subprocess.run(
                [xset, "q"],
                check=False,
                capture_output=True,
                text=True,
            )
        except Exception:
            self.logger.exception("Failed to query Scroll Lock state via xset")
            return None
        if result.returncode != 0:
            self.logger.warning("xset q failed: %s", result.stderr.strip())
            return None
        match = re.search(r"Scroll Lock:\s*(on|off)", result.stdout, re.IGNORECASE)
        if not match:
            self.logger.warning("Could not parse Scroll Lock state from xset output")
            return None
        return match.group(1).lower() == "on"

    def _sync_recording_with_scroll_lock(self):
        is_on = self._is_scroll_lock_on()
        if is_on is None:
            self.logger.warning(
                "Scroll Lock state unavailable; falling back to toggle behavior"
            )
            self.toggle_recording()
            return
        self.logger.info("Scroll Lock state is %s", "on" if is_on else "off")
        with self._lock:
            currently_recording = self._recording
        if is_on and not currently_recording:
            self.start_recording()
        elif not is_on and currently_recording:
            self.stop_recording()

    def _schedule_scroll_lock_sync(self, delay_seconds: float = 0.08):
        # Scroll Lock state can update slightly after the key event; sync after a short delay.
        with self._lock:
            if self._scroll_sync_timer is not None:
                self._scroll_sync_timer.cancel()
            timer = threading.Timer(delay_seconds, self._sync_recording_with_scroll_lock)
            timer.daemon = True
            self._scroll_sync_timer = timer
            timer.start()

    def _on_hotkey_activated(self):
        if self._is_scroll_lock_hotkey():
            self._schedule_scroll_lock_sync()
            return
        self.toggle_recording()

    def _on_key_press(self, key):
        if not self._is_scroll_lock_hotkey():
            return
        if key == keyboard.Key.scroll_lock:
            self.logger.info("Scroll Lock key press detected")
            self._schedule_scroll_lock_sync()

    def _transcribe_and_type(self, frames: List[np.ndarray]):
        try:
            if not frames:
                self._notify("Voice typer", "No audio captured")
                return
            audio = np.concatenate(frames).astype(np.float32)
            minimum_samples = int(
                float(self.config["sample_rate"])
                * float(self.config["silence_guard_seconds"])
            )
            if audio.size < minimum_samples or np.max(np.abs(audio)) < 0.008:
                self._notify("Voice typer", "Ignored: no clear speech detected")
                return

            result = self.model.transcribe(
                audio=audio,
                language=self.config["language"] or None,
                initial_prompt=self.config["initial_prompt"] or None,
                beam_size=int(self.config["beam_size"]),
                fp16=self.model.device.type == "cuda",
            )
            text = str(result.get("text", "")).strip()
            if not text:
                self._notify("Voice typer", "No transcription result")
                return
            self._type_text(text)
            self._notify("Voice typer", "Typed transcript")
            self.logger.info("Typed transcript: %s", text)
        except Exception as exc:
            self.logger.exception("Transcription failed")
            self._notify("Voice typer error", str(exc))
        finally:
            with self._lock:
                self._transcribing = False

    def _type_text(self, text: str):
        backend = self.config["typing_backend"]
        if backend != "xdotool":
            raise RuntimeError("Unsupported typing backend: %s" % backend)
        xdotool = shutil.which("xdotool")
        if not xdotool:
            raise RuntimeError("xdotool is not installed")

        delay = str(int(self.config["xdotool_delay_ms"]))
        lines = text.splitlines() or [text]
        for index, line in enumerate(lines):
            if line:
                subprocess.run(
                    [xdotool, "type", "--clearmodifiers", "--delay", delay, "--", line],
                    check=True,
                )
            if index != len(lines) - 1:
                subprocess.run(
                    [xdotool, "key", "--clearmodifiers", "Return"],
                    check=True,
                )

    def run(self):
        hotkey = self.config["hotkey"]
        self.logger.info("Listening on hotkey %s", hotkey)
        self._notify("Voice typer", "Ready: %s" % hotkey)
        if self._is_scroll_lock_hotkey():
            self._listener = keyboard.Listener(on_press=self._on_key_press)
        else:
            self._listener = keyboard.GlobalHotKeys({hotkey: self._on_hotkey_activated})
        self._listener.start()
        if self._is_scroll_lock_hotkey():
            self._sync_recording_with_scroll_lock()
        while not self._stop_event.is_set():
            time.sleep(0.25)

    def shutdown(self):
        self.logger.info("Shutting down")
        self._stop_event.set()
        if self._listener is not None:
            self._listener.stop()
        with self._lock:
            timer = self._scroll_sync_timer
            self._scroll_sync_timer = None
        if timer is not None:
            timer.cancel()
        with self._lock:
            stream = self._stream
            self._stream = None
            self._recording = False
        if stream is not None:
            stream.stop()
            stream.close()


def parse_args():
    parser = argparse.ArgumentParser(description="Background Whisper voice typer")
    default_config = (
        Path.home() / ".config" / "voice-typer" / "config.json"
    )
    parser.add_argument("--config", type=Path, default=default_config)
    return parser.parse_args()


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    args = parse_args()
    app = VoiceTyper(args.config)

    def handle_signal(signum, frame):
        del signum, frame
        app.shutdown()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    try:
        app.run()
    except KeyboardInterrupt:
        app.shutdown()
    except Exception:
        logging.getLogger("voice-typer").exception("Fatal error")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
