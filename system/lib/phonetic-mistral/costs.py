"""Local Phonetic usage only. Store no audio, prompts, account IDs or credentials."""

from contextlib import closing
from contextvars import ContextVar
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
import uuid

from . import history

DAY = 86400
# Standard USD rates, https://docs.mistral.ai/inference/pricing (2026-12-29).
WINDOWS = (1, 7, 30)
_current = ContextVar("phonetic_run", default=None)


def identity(path):
    # Avoid keeping filenames from user-supplied WAVs in the usage database.
    return hashlib.sha256(os.fsencode(Path(path).absolute())).hexdigest()


def begin(path, rerun=False):
    _current.set((identity(path), uuid.uuid4().hex if rerun else "original"))


def estimate(data, model="", seconds=0):
    usage = data.get("usage") or {}
    if usage.get("cost") is not None:
        return float(usage["cost"])
    model = model or data.get("model") or ""
    duration = float(usage.get("prompt_audio_seconds") or seconds)
    prompt = int(usage.get("prompt_tokens") or 0)
    output = int(usage.get("completion_tokens") or 0)
    if model.startswith("voxtral-mini-transcribe-realtime"):
        return duration * 0.008 / 60
    if model.startswith("voxtral-small-transcribe"):
        return duration * 0.004 / 60
    if model == "voxtral-small-2507":
        return duration * 0.004 / 60 + (prompt * 0.10 + output * 0.30) / 1e6
    if model == "mistral-small-2603" and usage:
        return (prompt * 0.15 + output * 0.60) / 1e6
    return None


def database():
    folder = history.ROOT.parent / "usage"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "costs.sqlite", timeout=0.5)
    db.execute("CREATE TABLE IF NOT EXISTS charges (at REAL, clip TEXT, run TEXT, usd REAL)")
    return db


def track(data, model="", seconds=0):
    """Meter each completed response, including retries. Never block delivery on accounting."""
    try:
        amount = estimate(data, model, seconds)
        target = _current.get()
        if target and amount is not None and math.isfinite(amount) and amount >= 0:
            with closing(database()) as db, db:
                db.execute("INSERT INTO charges VALUES (?,?,?,?)", (time.time(), *target, amount))
    except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError, OverflowError):
        print("Phonetic usage unavailable")
    return data


def summary(now=None):
    now = time.time() if now is None else now
    totals = [0.0] * len(WINDOWS)
    clips = {}
    try:
        with closing(database()) as db, db:
            db.execute("DELETE FROM charges WHERE at < ?", (now - 30 * DAY,))
            for at, clip, run, usd in db.execute(
                "SELECT at,clip,run,usd FROM charges WHERE at <= ? ORDER BY at,rowid", (now,)
            ):
                for i, days in enumerate(WINDOWS):
                    if at >= now - days * DAY:
                        totals[i] += usd
                if clip:
                    runs = clips.setdefault(clip, {})
                    runs[run] = runs.get(run, 0.0) + usd
        return totals, clips
    except (OSError, sqlite3.Error):
        return [None] * len(WINDOWS), {}


def dollars(amount):
    if amount is None:
        return "—"
    if 0 < amount < 0.00001:
        return "<$0.00001"
    return f"${amount:.5f}" if amount < 0.01 else f"${amount:.4f}"


def historical(lines):
    seconds = 0
    for line in lines:
        try:
            event = json.loads(line)
            message = event["MESSAGE"]
            if " Audio: " in message:
                seconds = float(re.search(r"Audio: ([0-9.]+)s", message)[1])
                continue
            data = json.loads(message.split("Response meta: ", 1)[1])
            usd = estimate(data, seconds=seconds)
            if usd is not None and math.isfinite(usd) and usd >= 0:
                yield (int(event["__REALTIME_TIMESTAMP"]) / 1e6, None, None, usd)
            seconds = 0
        except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
            continue


def backfill():
    """Import pre-meter service usage once. New releases never log the old response line."""
    try:
        with closing(database()) as db:
            if db.execute("PRAGMA user_version").fetchone()[0]:
                return
        result = subprocess.run(
            [
                "journalctl",
                "--user",
                "-u",
                "phonetic.service",
                "--since",
                "30 days ago",
                "--no-pager",
                "--output=json",
                "--output-fields=MESSAGE",
                "--grep",
                r"^\[(asr|format|transcribe)\] (Audio:|Response meta:)",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=25,
        )
        if result.returncode not in (0, 1):
            return
        rows = list(historical(result.stdout.splitlines()))
        with closing(database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("PRAGMA user_version").fetchone()[0]:
                db.executemany("INSERT INTO charges VALUES (?,?,?,?)", rows)
                db.execute("PRAGMA user_version=1")
    except (OSError, sqlite3.Error, subprocess.SubprocessError):
        print("Past Phonetic usage unavailable")
