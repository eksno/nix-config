"""Private, per-take audio and text. Existing rescue files stay user-owned."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile
import time
import uuid

import soundfile as sf

ROOT = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "phonetic/history"
MAX_AGE = 7 * 86400
MAX_BYTES = 512 * 1024**2
MAX_COUNT = 100


@dataclass
class Clip:
    path: Path
    when: float
    seconds: float
    profile: str
    status: str
    text: str = ""
    rerun: str = ""

    @property
    def latest(self):
        return self.rerun or self.text

    @property
    def managed(self):
        return self.path.parent == ROOT

    def update(self, status, text=""):
        # Keep reruns separate so a late daemon result cannot overwrite one.
        rerun = status == "Rescued"
        if self.managed and self.path.exists():
            suffix = ".rerun" if rerun else ".json"
            with tempfile.NamedTemporaryFile(mode="w", dir=ROOT, delete=False) as tmp:
                if rerun:
                    tmp.write(text)
                else:
                    json.dump(dict(profile=self.profile, status=status, text=text), tmp)
            os.replace(tmp.name, self.path.with_suffix(suffix))
        if rerun:
            self.rerun = text
        else:
            self.text = text
        self.status = "Rescued" if self.rerun else status

    def delete(self):
        if self.managed:
            self.path.unlink(missing_ok=True)
            self.path.with_suffix(".json").unlink(missing_ok=True)
            self.path.with_suffix(".rerun").unlink(missing_ok=True)


def recordings(include_saved=True):
    paths = list(ROOT.glob("take-*.wav"))
    if include_saved:
        paths.extend((Path.home() / "phonetic-rescue").glob("*.wav"))
    clips = []
    for path in paths:
        try:
            if path.is_symlink() or not path.is_file():
                continue
            info = sf.info(path)
            clip = Clip(path, path.stat().st_mtime, info.duration, "Saved WAV", "Saved")
            if clip.managed:
                clip.profile = "Recording"
                try:
                    meta = json.loads(path.with_suffix(".json").read_text())
                    clip.profile, clip.status, clip.text = meta["profile"], meta["status"], meta["text"]
                except (OSError, KeyError, ValueError, TypeError):
                    pass
                try:
                    clip.rerun = path.with_suffix(".rerun").read_text()
                    clip.status = "Rescued"
                except (OSError, UnicodeError):
                    pass
            clips.append(clip)
        except (OSError, RuntimeError):
            continue
    return sorted(clips, key=lambda clip: clip.when, reverse=True)


def prune():
    size = 0
    for i, clip in enumerate(recordings(False)):
        try:
            size += clip.path.stat().st_size
            if i >= MAX_COUNT or time.time() - clip.when > MAX_AGE or (i and size > MAX_BYTES):
                clip.delete()
        except FileNotFoundError:
            continue


def save(audio, rate, profile, take_id=None):
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    ROOT.chmod(0o700)
    path = ROOT / f"take-{take_id or uuid.uuid4().hex}.wav"
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as tmp:
        sf.write(tmp, audio, rate, format="WAV", subtype="PCM_16")
    os.replace(tmp.name, path)
    clip = Clip(path, path.stat().st_mtime, len(audio) / rate, profile, "Saved")
    clip.update("Saved")
    prune()
    return clip


class RecordingQueue:
    """Associate the final message, including timeouts, with its own recording."""

    def __init__(self, queue, audio, rate, profile, take_id=None):
        self.queue = queue
        self.clip = None
        try:
            from .costs import begin
            self.clip = save(audio, rate, profile, take_id)
            begin(self.clip.path)
        except Exception as exc:
            print(f"Voice history unavailable: {type(exc).__name__}")

    def put(self, message):
        try:
            if self.clip:
                kind, text = message
                if kind == "no_speech":
                    self.clip.update("No speech")
                elif kind == "transcription_error" or (kind == "transcription_done" and not text):
                    self.clip.update("Failed")
                elif kind == "transcription_done":
                    self.clip.update("Ready", text)
        except OSError:
            print("Unable to update voice history")
        finally:
            self.queue.put(message)
