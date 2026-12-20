"""User-customizable sound feedback for transaction edits.

Built-in presets are synthesized as small WAV files in the system temporary
directory, so no audio assets need to ship with the app. Custom files are
played through Qt Multimedia (WAV uses QSoundEffect; other supported formats
use QMediaPlayer). Everything stays local; no network access is involved.
"""

from __future__ import annotations

import math
import struct
import tempfile
import time
import wave
from pathlib import Path

from .config import (
    EDIT_SOUND_PRESETS,
    edit_sound_choice,
    edit_sound_enabled,
    edit_sound_file,
    edit_sound_volume,
)

SAMPLE_RATE = 44100
PLAY_COOLDOWN_SECONDS = 0.12

# (frequency Hz, start seconds, duration seconds, amplitude)
_PRESET_TONES: dict[str, list[tuple[float, float, float, float]]] = {
    "chime": [
        (880.0, 0.00, 0.16, 0.46),
        (1318.5, 0.085, 0.22, 0.40),
    ],
    "click": [
        (1560.0, 0.00, 0.045, 0.50),
    ],
    "bell": [
        (1046.5, 0.00, 0.32, 0.42),
        (2093.0, 0.00, 0.32, 0.14),
    ],
    "soft": [
        (660.0, 0.00, 0.15, 0.38),
    ],
}

_PLAYER = None
_LAST_PLAY = 0.0


def preset_sound_path(choice: str) -> Path:
    """Return the generated WAV path for one built-in sound preset."""
    if choice not in EDIT_SOUND_PRESETS:
        choice = EDIT_SOUND_PRESETS[0]
    folder = Path(tempfile.gettempdir()) / "letobank-sounds"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{choice}.wav"
    if not target.is_file() or target.stat().st_size == 0:
        _write_preset(target, _PRESET_TONES[choice])
    return target


def _write_preset(
    target: Path, notes: list[tuple[float, float, float, float]]
) -> None:
    duration = max(start + length for _freq, start, length, _amp in notes)
    total = max(1, int(duration * SAMPLE_RATE))
    samples = [0.0] * total
    for freq, start, length, amplitude in notes:
        start_frame = int(start * SAMPLE_RATE)
        frames = max(1, int(length * SAMPLE_RATE))
        for index in range(frames):
            position = index / SAMPLE_RATE
            attack = min(1.0, position / 0.004)
            decay = math.exp(-5.5 * position / max(length, 0.001))
            # A touch of second harmonic gives the tones a clear, pleasant
            # body without becoming harsh.
            wave_value = math.sin(2.0 * math.pi * freq * position)
            wave_value += 0.22 * math.sin(4.0 * math.pi * freq * position)
            sample = amplitude * attack * decay * wave_value / 1.22
            frame = start_frame + index
            if 0 <= frame < total:
                samples[frame] += sample
    pcm = bytearray()
    for value in samples:
        clipped = max(-1.0, min(1.0, value))
        pcm += struct.pack("<h", int(clipped * 32767))
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(bytes(pcm))


def resolve_sound_path(
    choice: str | None = None, custom_path: str | None = None
) -> Path | None:
    """Resolve the configured sound to a real file, or ``None``."""
    chosen = choice or edit_sound_choice()
    if chosen == "custom":
        candidate = Path(
            custom_path if custom_path is not None else edit_sound_file()
        ).expanduser()
        if candidate.is_file():
            return candidate
        chosen = EDIT_SOUND_PRESETS[0]
    try:
        return preset_sound_path(chosen)
    except OSError:
        return None


class _SoundPlayer:
    """Keeps persistent Qt Multimedia objects so short sounds finish cleanly."""

    def __init__(self) -> None:
        self._effect = None
        self._effect_path: str | None = None
        self._player = None
        self._audio = None
        self._media_path: str | None = None

    def play(self, path: Path, volume: int) -> bool:
        try:
            from PySide6.QtCore import QUrl

            volume_fraction = max(0.0, min(1.0, float(volume) / 100.0))
            if path.suffix.lower() in (".wav", ".wave"):
                from PySide6.QtMultimedia import QSoundEffect

                if self._effect is None:
                    self._effect = QSoundEffect()
                source = str(path)
                if self._effect_path != source:
                    self._effect.setSource(QUrl.fromLocalFile(source))
                    self._effect_path = source
                self._effect.setVolume(volume_fraction)
                self._effect.play()
                return True
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

            if self._player is None:
                self._audio = QAudioOutput()
                self._player = QMediaPlayer()
                self._player.setAudioOutput(self._audio)
            source = str(path)
            if self._media_path != source:
                self._player.setSource(QUrl.fromLocalFile(source))
                self._media_path = source
            self._audio.setVolume(volume_fraction)
            self._player.setPosition(0)
            self._player.play()
            return True
        except Exception:
            return self._fallback_beep()

    @staticmethod
    def _fallback_beep() -> bool:
        try:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is not None:
                app.beep()
                return True
        except Exception:
            pass
        return False


def _get_player() -> _SoundPlayer:
    global _PLAYER
    if _PLAYER is None:
        _PLAYER = _SoundPlayer()
    return _PLAYER


def _play_file(path: Path, volume: int) -> bool:
    return _get_player().play(path, max(0, min(100, int(volume))))


def play_sound(
    choice: str | None = None,
    volume: int | None = None,
    custom_path: str | None = None,
    *,
    force: bool = False,
) -> bool:
    """Play a configured or explicitly supplied sound file.

    Used by Preferences for previews (``force=True`` ignores the enabled
    toggle) and by :func:`play_transaction_sound` after transaction edits.
    """
    if not force and not edit_sound_enabled():
        return False
    path = resolve_sound_path(choice, custom_path)
    if path is None:
        return False
    resolved_volume = edit_sound_volume() if volume is None else int(volume)
    return _play_file(path, resolved_volume)


def play_transaction_sound() -> bool:
    """Play the configured sound after a successful transaction edit.

    Runs only on the Qt GUI thread and is suppressed in headless/offscreen
    sessions. Rapid calls (for example deleting and re-adding both sides of a
    moved transaction) are coalesced into a single audible cue.
    """
    global _LAST_PLAY
    try:
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return False
        if app.platformName().lower() == "offscreen":
            return False
        if QThread.currentThread() != app.thread():
            return False
    except Exception:
        return False
    if not edit_sound_enabled():
        return False
    now = time.monotonic()
    if now - _LAST_PLAY < PLAY_COOLDOWN_SECONDS:
        return False
    played = play_sound(force=True)
    if played:
        _LAST_PLAY = now
    return played
