"""Local Silero speech detection and per-take limits."""
from functools import cache
from pathlib import Path
import threading
import numpy as np


@cache
def speech_detector():
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.inter_op_num_threads = opts.intra_op_num_threads = 1
    model = Path(__file__).with_name("silero_vad.onnx")
    return ort.InferenceSession(str(model), opts, providers=["CPUExecutionProvider"])


def speech_window(audio, rate):
    from .transcribe import _downsample
    if not audio.size:
        return None
    session = speech_detector()
    state = np.zeros((2, 1, 128), dtype=np.float32)
    sr = np.array(16000, dtype=np.int64)
    context = np.zeros(64, dtype=np.float32)
    voiced = 0
    first = last = None
    count = 0
    index = 0
    # Keep pauses between words but crop long leading/trailing silence.
    for start in range(0, len(audio), rate * 8):
        chunk = audio[start:start + rate * 8]
        if chunk.ndim > 1:
            chunk = chunk.mean(axis=1)
        if rate != 16000:
            chunk = _downsample(chunk, rate, 16000)
        if not len(chunk):
            continue
        chunk = np.pad(chunk.astype(np.float32), (0, -len(chunk) % 512))
        for frame in chunk.reshape(-1, 512):
            samples = np.concatenate((context, frame))[None, :]
            prob, state = session.run(None, {"input": samples, "state": state, "sr": sr})
            context = frame[-64:]
            voiced = voiced + 1 if prob.item() >= 0.40 else 0
            index += 1
            if voiced >= 3:
                if first is None:
                    first = index - 3
                count += 3 if voiced == 3 else 1
                last = index
    if first is None:
        return None
    start = max(0, int((first * .032 - .35) * rate))
    stop = int((last * .032 + .35) * rate)
    return audio[start:stop], count * .032


def deadline(seconds):
    return min(240, max(5, 4 + seconds * 0.35))


def token_limit(seconds):
    return min(16384, int(32 + 22 * seconds))


class ExcessiveTranscript(ValueError):
    pass


def checked(text, seconds):
    if len(text) > 64 + 65 * seconds:
        raise ExcessiveTranscript("Unusually long transcription discarded")
    return text


class TakeResult:
    """Publish once, even if a request finishes after the deadline."""
    def __init__(self, queue, seconds, *, extra_time=0):
        self.queue = queue
        self.lock = threading.Lock()
        self.sent = False
        self.timer = threading.Timer(deadline(seconds) + extra_time, self.send,
            args=("transcription_error", "Transcription timed out"))
        self.timer.daemon = True
        self.timer.start()

    def send(self, kind, message):
        with self.lock:
            if self.sent:
                return
            self.sent = True
            self.timer.cancel()
            self.queue.put((kind, message))
