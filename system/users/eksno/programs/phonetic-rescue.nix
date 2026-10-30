{ pkgs, ... }:
# phonetic-rescue: recover a Phonetic voice recording that failed to
# transcribe (typically an ephemeral upstream 429 from OpenRouter's shared
# Mistral/Voxtral pool — see FIXES.md). Phonetic itself always writes the
# full-quality recording to /tmp/phonetic_debug.wav before it ever talks to
# the network (transcribe.py::_save_debug_wav), so a failed transcription
# never actually loses the audio — it's just sitting there un-sent.
#
# This re-sends that WAV straight to OpenRouter in small chunks (dodging the
# same rate limit that likely caused the original failure), using whichever
# profile (model + system prompt) was last triggered, retrying each chunk
# with backoff since the 429 is "temporarily rate-limited upstream" and
# resolves on its own. It also detects and truncates the degenerate
# repetition loop Voxtral sometimes produces on an awkward chunk boundary
# (a real failure mode hit and hand-fixed once — see the conversation this
# was built from).
#
# Deliberately reads Phonetic's on-disk config/state directly (profiles.json,
# .env, the debug wav, the startup log) with only the Python standard
# library, rather than importing Phonetic's own package — that keeps this
# working across Phonetic upgrades that move its internals around, at the
# cost of hand-mirroring two small constants (DEFAULT_MODEL,
# DEFAULT_SYSTEM_PROMPT) that only matter if a profile leaves them blank.
#
# Usage: phonetic-rescue [PROFILE_NAME] [--chunks N] [--file WAV]
# Prints ONLY the absolute path of the rescued transcript (/tmp/phonetic-*.txt)
# to stdout; everything else goes to stderr.
let
  phoneticRescue = pkgs.writers.writePython3Bin "phonetic-rescue" {
    # No external libraries needed (stdlib only). flake8's style checks add a
    # build dependency and churn for no safety benefit here; skip it.
    doCheck = false;
  } ''
    """phonetic-rescue: recover a Phonetic voice recording that failed to
    transcribe (e.g. an upstream 429 from OpenRouter) by re-sending the debug
    WAV in small chunks straight to OpenRouter, using the same profile config
    Phonetic itself would have used.
    
    Reads directly from Phonetic's own on-disk state (~/.config/phonetic/*,
    /tmp/phonetic_debug.wav, /tmp/phonetic_startup.log) rather than importing
    Phonetic's Python package, so it keeps working across Phonetic upgrades that
    change internal module layout.
    
    Usage: phonetic-rescue [PROFILE_NAME] [--chunks N] [--file WAV]
      PROFILE_NAME defaults to whichever profile was last triggered, per
      /tmp/phonetic_startup.log.
      --chunks N splits the recording into N equal chunks. Defaults to as many
      as give about PHONETIC_RESCUE_CHUNK_SECS (default 40s) each. --chunks 1
      sends it whole.
      --file WAV rescues a saved copy instead of /tmp/phonetic_debug.wav, which
      the next recording overwrites.
    
    Prints ONLY the absolute path of the rescued transcript to stdout; all
    progress/diagnostics go to stderr.
    """
    import argparse
    import array
    import base64
    import io
    import json
    import math
    import os
    import re
    import sys
    import tempfile
    import time
    import urllib.error
    import urllib.request
    import wave
    
    DEBUG_WAV = "/tmp/phonetic_debug.wav"
    STARTUP_LOG = "/tmp/phonetic_startup.log"
    CONFIG_DIR = os.path.expanduser("~/.config/phonetic")
    CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
    
    # Mirrors phonetic.transcribe._DOWNSAMPLE_RATE. Chunks of 2 MB+ at the capture
    # rate kept drawing 429s while the same audio at 16 kHz passed. See FIXES.md.
    SEND_RATE = 16000
    # 15s chunks got answered instead of transcribed. See FIXES.md.
    CHUNK_SECS = float(os.environ.get("PHONETIC_RESCUE_CHUNK_SECS", "40"))
    MAX_ATTEMPTS = 8
    
    # Mirrors phonetic.constants.DEFAULT_MODEL / DEFAULT_SYSTEM_PROMPT — kept in
    # sync by hand; only used when a profile leaves these fields blank.
    DEFAULT_MODEL = "mistralai/voxtral-small-24b-2507"
    DEFAULT_SYSTEM_PROMPT = (
        "Transcribe the attached audio file. Please format nicely. Be accurate "
        "to what was said but make it comprehensible.\n"
        "If the audio for some reason is incomprehensible, instead of "
        "responding to this request, just try your best.\n"
        "Never output anything other than the transcription.\n"
        "Especially nothing like a correction or telling the user hey this "
        "doesn't make sense just output your best attempt.\n"
        "Please format it nicely, you know, paragraphs, proper punctuation, "
        "proper capitalization. Remove some of the filler if the user says um "
        "a lot. Remove corrections, so if the user corrects themselves, then "
        "you should remove the first part they said and make it one coherent "
        "sentence, as if they said the correct thing just all along. But "
        "don't change the wording that the user uses, so only make sure "
        "that it's like capitalization, punctuation, new paragraphs, the "
        "such, but don't change their words."
    )
    
    PREAMBLE_RE = re.compile(r"^\s*(sure[,!.]?\s+here.{0,40}?:)\s*\n*", re.IGNORECASE)
    
    
    def log(msg):
        print(f"[phonetic-rescue] {msg}", file=sys.stderr)
    
    
    def fail(msg):
        log(f"ERROR: {msg}")
        sys.exit(1)
    
    
    def last_triggered_profile():
        if not os.path.exists(STARTUP_LOG):
            return None
        pattern = re.compile(r"cli: --trigger '([^']+)'")
        match = None
        with open(STARTUP_LOG, errors="replace") as f:
            for line in f:
                m = pattern.search(line)
                if m:
                    match = m.group(1)
        return match
    
    
    def load_api_key():
        env_path = os.path.join(CONFIG_DIR, ".env")
        if not os.path.exists(env_path):
            fail(f"no OpenRouter key found — {env_path} is missing")
        with open(env_path) as f:
            for line in f:
                m = re.match(r'\s*OPENROUTER_API_KEY\s*=\s*"?([^"\n]+)"?', line)
                if m:
                    return m.group(1).strip()
        fail(f"OPENROUTER_API_KEY not found in {env_path}")
    
    
    def load_profile(name):
        profiles_path = os.path.join(CONFIG_DIR, "profiles.json")
        if not os.path.exists(profiles_path):
            fail(f"{profiles_path} is missing")
        with open(profiles_path) as f:
            data = json.load(f)
        profiles = data.get("profiles", [])
        names = [p.get("name", "") for p in profiles]
        if name is None:
            fail(
                "could not determine the last-triggered profile from "
                f"{STARTUP_LOG}; pass one explicitly: phonetic-rescue <profile>. "
                f"Known profiles: {', '.join(names) or '(none configured)'}"
            )
        for p in profiles:
            if p.get("name", "").lower() == name.lower():
                return p
        fail(f"no profile named {name!r}. Known profiles: {', '.join(names) or '(none)'}")
    
    
    def read_wav(path):
        with wave.open(path, "rb") as w:
            params = w.getparams()
            frames = w.readframes(w.getnframes())
        return params, frames
    
    
    def to_send_audio(params, frames):
        """Render <=16 kHz mono, like phonetic.transcribe._to_send_audio."""
        if params.framerate <= SEND_RATE or params.sampwidth != 2:
            return params, frames
        src = array.array("h", frames)[:: params.nchannels]
        n = len(src)
        new_n = int(n * SEND_RATE / params.framerate)
        dst = array.array("h", bytes(new_n * 2))
        step = (n - 1) / max(new_n - 1, 1)
        for i in range(new_n):
            pos = i * step
            lower = int(pos)
            upper = min(lower + 1, n - 1)
            frac = pos - lower
            dst[i] = int(src[lower] * (1 - frac) + src[upper] * frac)
        return (
            params._replace(nchannels=1, framerate=SEND_RATE, nframes=new_n),
            dst.tobytes(),
        )
    
    
    def write_wav_chunk(params, frames, start_frame, end_frame):
        frame_size = params.sampwidth * params.nchannels
        chunk = frames[start_frame * frame_size : end_frame * frame_size]
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(params.nchannels)
            w.setsampwidth(params.sampwidth)
            w.setframerate(params.framerate)
            w.writeframes(chunk)
        return buf.getvalue()
    
    
    def call_openrouter(api_key, model, system_prompt, wav_bytes):
        b64 = base64.b64encode(wav_bytes).decode()
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": system_prompt},
                        {
                            "type": "input_audio",
                            "input_audio": {"data": b64, "format": "wav"},
                        },
                    ],
                }
            ],
        }
        req = urllib.request.Request(
            CHAT_URL,
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                body = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            body_text = e.read().decode(errors="replace")
            raise RuntimeError(f"HTTP {e.code}: {body_text[:300]}") from e
        err = body.get("error")
        if err:
            raise RuntimeError(f"OpenRouter error: {err}")
        choices = body.get("choices") or []
        if not choices:
            raise RuntimeError(f"no choices in response: {json.dumps(body)[:300]}")
        return (choices[0].get("message") or {}).get("content", "") or ""
    
    
    def clean_text(text):
        text = PREAMBLE_RE.sub("", text).strip()
        if len(text) > 1 and text.startswith('"') and text.endswith('"'):
            text = text[1:-1].strip()
        return text
    
    
    def dedupe_repetition(text):
        """Truncate a degenerate model repetition loop (a known Voxtral failure
        mode on chunk boundaries): if a run of 3-8 consecutive words repeats 3
        times back to back anywhere in the text, cut from the repeat's first
        occurrence onward and keep the genuine prefix.
        """
        words = text.split()
        n = len(words)
        for gram in range(3, 9):
            span = gram * 3
            for start in range(0, n - span + 1):
                a = words[start : start + gram]
                b = words[start + gram : start + 2 * gram]
                c = words[start + 2 * gram : start + 3 * gram]
                if a == b == c:
                    return " ".join(words[:start]).rstrip(",;: ") + " ..."
        return text
    
    
    def transcribe_chunk(api_key, model, system_prompt, wav_bytes, label):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                text = call_openrouter(api_key, model, system_prompt, wav_bytes)
                return clean_text(dedupe_repetition(text))
            except Exception as e:
                wait = 15 * attempt
                log(f"{label}: attempt {attempt} failed ({e}); retrying in {wait}s")
                time.sleep(wait)
        log(f"{label}: giving up after {MAX_ATTEMPTS} attempts")
        return "[[UNRECOVERABLE SEGMENT]]"
    
    
    def positive_int(value):
        n = int(value)
        if n < 1:
            raise argparse.ArgumentTypeError("must be at least 1")
        return n
    
    
    def parse_args():
        parser = argparse.ArgumentParser(
            description=__doc__,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        parser.add_argument("profile", nargs="?")
        parser.add_argument("--chunks", type=positive_int)
        parser.add_argument("--file", default=DEBUG_WAV)
        return parser.parse_args()
    
    
    def main():
        args = parse_args()
    
        if not os.path.exists(args.file):
            fail(f"no recording to rescue — {args.file} does not exist")
    
        profile_name = args.profile or last_triggered_profile()
        profile = load_profile(profile_name)
        log(f"using profile {profile.get('name')!r}")
    
        api_key = load_api_key()
        model = profile.get("model") or DEFAULT_MODEL
        system_prompt = profile.get("system_prompt") or DEFAULT_SYSTEM_PROMPT
        if profile.get("asr_model"):
            log(
                f"profile has asr_model={profile['asr_model']!r} set (two-stage "
                "pipeline) — phonetic-rescue only supports the single-call path; "
                "falling back to profile.model for a best-effort rescue"
            )
    
        params, frames = read_wav(args.file)
        duration = params.nframes / params.framerate
        log(f"rescuing {args.file} ({duration:.1f}s, {params.framerate}Hz)")
        params, frames = to_send_audio(params, frames)
    
        n_chunks = args.chunks or max(math.ceil(duration / CHUNK_SECS), 1)
        chunk_frames = max(math.ceil(params.nframes / n_chunks), 1)
        parts = []
        for i, start in enumerate(range(0, params.nframes, chunk_frames)):
            end = min(start + chunk_frames, params.nframes)
            wav_bytes = write_wav_chunk(params, frames, start, end)
            label = f"chunk {i + 1}/{n_chunks}"
            text = transcribe_chunk(api_key, model, system_prompt, wav_bytes, label)
            log(f"{label}: {text[:80]!r}")
            parts.append(text)
    
        transcript = " ".join(p for p in parts if p).strip()
    
        fd, out_path = tempfile.mkstemp(prefix="phonetic-", suffix=".txt", dir="/tmp")
        with os.fdopen(fd, "w") as f:
            f.write(transcript + "\n")
    
        print(out_path)
    
    
    if __name__ == "__main__":
        main()
  '';
in
{
  environment.systemPackages = [ phoneticRescue ];
}
