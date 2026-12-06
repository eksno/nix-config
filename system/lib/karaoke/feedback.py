"""Feedback detection controls native PipeWire filters; it is not in the audio path."""
from collections import deque
import argparse
import json
import math
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys

import numpy as np

RATE = 16000
WINDOW = 1024
HOP = 320
FILTERS = 4


class Detector:
    """Conservative heuristic for growing narrow tones, not a feedback guarantee."""

    def __init__(self):
        self.samples = np.zeros(WINDOW, dtype=np.float32)
        self.window = np.hanning(WINDOW)
        self.history = deque(maxlen=8)
        self.notches = []
        self.elapsed = 0.0
        self.last_action = -1.0
        self.filled = 0

    def process(self, block):
        if len(block) != HOP:
            raise ValueError("The feedback detector requires 320 samples per block.")
        self.elapsed += HOP / RATE
        if not np.isfinite(block).all():
            return "stop", 0.0, 0.0
        self.samples[:-HOP] = self.samples[HOP:]
        self.samples[-HOP:] = block
        self.filled += HOP
        if self.filled < WINDOW:
            return None
        rms = float(np.sqrt(np.mean(self.samples ** 2)))
        level = 20 * math.log10(max(rms, 1e-12))
        spectrum = np.abs(np.fft.rfft(self.samples * self.window)) ** 2
        spectrum[:2] = 0
        peak = int(np.argmax(spectrum))
        frequency = peak * RATE / WINDOW
        # Use neighboring bins to tolerate leakage and small frequency movement.
        power = float(np.sum(spectrum[max(0, peak - 2):peak + 3]))
        concentration = power / max(float(np.sum(spectrum)), 1e-20)
        if frequency < 650 or frequency > 7500 or concentration < 0.72 or level < -50:
            self.history.clear()
            return None
        if self.history and abs(self.history[-1][0] - frequency) > 60:
            self.history.clear()
        self.history.append((frequency, level))
        # Stop a loud, sustained narrow tone before attempting another filter change.
        if len(self.history) >= 4 and all(v > -12 for _, v in list(self.history)[-4:]):
            return "stop", frequency, level
        if len(self.history) < 6 or self.elapsed - self.last_action < 0.30:
            return None
        levels = np.array([v for _, v in self.history])
        growing = levels[-1] - levels[0] >= 4 and np.count_nonzero(np.diff(levels) > 0.25) >= 3
        already_loud = len(self.history) == 8 and min(levels) > -24
        if not growing and not already_loud:
            return None
        if any(abs(frequency - f) < max(60, f / 20) for f in self.notches) or len(self.notches) >= FILTERS:
            return "stop", frequency, level
        self.notches.append(frequency)
        self.last_action = self.elapsed
        self.history.clear()
        return "notch", frequency, level


def filter_config(source, sink, latency):
    nodes = [{"type": "builtin", "name": f"notch{i}", "label": "bq_peaking",
              "control": {"Freq": 1000.0, "Q": 20.0, "Gain": 0.0}} for i in range(FILTERS)]
    pinned = {"node.dont-reconnect": True, "node.dont-fallback": True}
    return {
        "node.description": "Karaoke feedback filters", "audio.rate": 48000,
        "audio.channels": 1, "audio.position": ["MONO"], "node.latency": f"{latency}/1000",
        "filter.graph": {"nodes": nodes,
                         "links": [{"output": f"notch{i}:Out", "input": f"notch{i + 1}:In"}
                                   for i in range(FILTERS - 1)],
                         "inputs": ["notch0:In"], "outputs": [f"notch{FILTERS - 1}:Out"]},
        "capture.props": {**pinned, "node.name": "karaoke.filters", "target.object": source},
        "playback.props": {**pinned, "node.name": "karaoke.monitor", "target.object": sink,
                           "node.description": "Karaoke monitor", "state.restore-props": False,
                           "volume": 0.0},
    }


def checked(*args):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, check=True, timeout=2)


def guard(args):
    state = Path(args.state)
    detector = Detector()
    recorder = subprocess.Popen([
        "pw-record", "--target", args.source, "--rate", str(RATE), "--channels", "1",
        "--format", "f32", "--raw", "--latency", "20ms", "--properties",
        '{ node.name = "karaoke.detector" node.dont-reconnect = true node.dont-fallback = true }', "-"],
        stdout=subprocess.PIPE)
    selector = selectors.DefaultSelector()
    selector.register(recorder.stdout, selectors.EVENT_READ)
    buffer = bytearray()
    ready = False
    detail = {"status": "starting", "notches_hz": []}

    def write_state():
        temp = state.with_suffix(".tmp")
        temp.write_text(json.dumps(detail))
        temp.replace(state)

    def mute():
        # Muting is the first response. The supervisor then removes the graph.
        try:
            checked("pactl", "set-sink-input-mute", args.monitor, "1")
        except Exception:
            # If PulseAudio controls fail, terminate the process owning the monitor.
            os.kill(args.monitor_pid, 15)

    try:
        while True:
            events = selector.select(timeout=1)
            if not events:
                raise RuntimeError("The feedback detector received no audio for one second.")
            data = os.read(recorder.stdout.fileno(), HOP * 4)
            if not data:
                raise RuntimeError("The feedback detector audio stream stopped.")
            buffer.extend(data)
            while len(buffer) >= HOP * 4:
                block = np.frombuffer(bytes(buffer[:HOP * 4]), dtype="<f4")
                del buffer[:HOP * 4]
                event = detector.process(block)
                if event:
                    action, frequency, level = event
                    if action == "stop":
                        mute()
                        detail.update(status="stopped", reason="Possible feedback", frequency_hz=frequency)
                        write_state()
                        print(f"Possible feedback at {frequency:.0f} Hz. Monitoring stopped. Run karaoke on to start again.", flush=True)
                        return 2
                    index = len(detector.notches) - 1
                    controls = {"params": [f"notch{index}:Freq", frequency, f"notch{index}:Gain", -18.0]}
                    checked("pw-cli", "set-param", args.filter, "Props", json.dumps(controls))
                    detail["notches_hz"] = detector.notches.copy()
                    write_state()
                    print(f"Feedback filter: {frequency:.0f} Hz, -18 dB (input {level:.1f} dBFS).", flush=True)
                if not ready and detector.filled >= WINDOW:
                    ready = True
                    detail["status"] = "watching"
                    write_state()
    except Exception as error:
        mute()
        detail.update(status="stopped", reason=str(error))
        write_state()
        print(f"Feedback protection stopped monitoring: {error}", file=sys.stderr, flush=True)
        return 2
    finally:
        selector.close()
        recorder.terminate()
        try:
            recorder.wait(timeout=1)
        except subprocess.TimeoutExpired:
            recorder.kill()
            recorder.wait()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    parser = argparse.ArgumentParser()
    for name in ("source", "monitor", "filter", "state"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--monitor-pid", required=True, type=int)
    sys.exit(guard(parser.parse_args()))
