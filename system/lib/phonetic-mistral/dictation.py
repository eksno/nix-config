"""Keep model commentary and rewrites out of the clipboard."""
from dataclasses import replace
import re

from .speech_guard import checked, ExcessiveTranscript
from .transcribe import transcribe

_intro = re.compile(
    r"^(?:here(?:['’]s| is) (?:the |your )?(?:cleaned[- ]up |formatted |edited )?"
    r"(?:version of (?:your |the )?)?(?:dictation|transcript|message|text)|"
    r"(?:cleaned[- ]up )?(?:transcript|chat message)):\s*\n+", re.I)
_reply = re.compile(r"^(?:I(?:['’]m| am) (?:afraid|sorry)[, ]+I |I (?:don't|don’t|do not) "
                    r"have access to |As an AI\b|Sure[,!] here|Here(?:['’]s| is) (?:a|the) answer)", re.I)


def strip_intro(text):
    return _intro.sub("", text.strip(), count=1).strip()


def dictate(cfg, audio, rate):
    try:
        text = strip_intro(transcribe(cfg, audio, rate))
        if text and not _reply.match(text):
            return checked(text, cfg.speech_seconds)
    except ExcessiveTranscript:
        pass
    print("Dictation output rejected, retrying once with literal ASR")
    literal = replace(cfg, asr_model="voxtral-small-transcribe-3-1", format_model="raw")
    return transcribe(literal, audio, rate).strip()


def spelling_hints(terms):
    terms = [term.strip(" \t-*•`'\"") for term in re.split(r"[,;\n]", terms)]
    unique = {}
    for term in terms:
        if term.upper() == "NONE" or not re.fullmatch(r"[\w.'’ -]{2,48}", term):
            continue
        key = term.casefold()
        if key not in unique or (unique[key].islower() and not term.islower()):
            unique[key] = term
    return list(unique.values())[:20]


def restore_case(text, hints):
    for hint in hints:
        text = re.sub(r"(?<!\w)" + re.escape(hint) + r"(?!\w)", lambda _: hint, text, flags=re.I)
    return text

def clean_live(text):
    # Restrict local edits to isolated hesitation sounds.
    return re.sub(r"(?i)(?<!\w)(?:um+|uh+|erm+)(?:,?\s+|$)", "", text).strip()


def _sound_key(word):
    # A loose consonant match only nominates a second listen. It never edits text.
    word = word.casefold().replace("ph", "f").replace("ck", "k")
    return re.sub(r"(.)\1+", r"\1", re.sub("[aeiouy]", "", word))


def check_screen_name(cfg, audio, rate, text):
    """Accept a narrow ASR retry only if the sole change is a matching screen name."""
    if len(cfg.screen_terms) < 2 or cfg.speech_seconds > 4 or re.search(r"\d", text):
        return text
    words = list(re.finditer(r"[^\W\d_]+", text))
    seen = {m.group().casefold() for m in words}
    candidates = {}
    for hint in cfg.screen_terms:
        if not hint.isalpha() or len(hint) < 4 or hint.casefold() in seen:
            continue
        key = _sound_key(hint)
        if len(key) < 2:
            continue
        for i, match in enumerate(words):
            word = match.group()
            if len(word) >= 4 and abs(len(word)-len(hint)) <= 2 and _sound_key(word) == key:
                candidates.setdefault(i, []).append(hint)
    if len(candidates) != 1:
        return text
    i, hints = next(iter(candidates.items()))
    if len(hints) != 1:
        return text
    hint = hints[0]
    literal = replace(cfg, asr_model="voxtral-small-transcribe-3-1", format_model="raw",
                      screen_terms=(hint,))
    try:
        heard = transcribe(literal, audio, rate)
    except Exception as exc:
        print(f"[screen] Name check unavailable ({type(exc).__name__})")
        return text
    expected = [m.group().casefold() for m in words]
    expected[i] = hint.casefold()
    if re.findall(r"\w+", heard.casefold()) != expected:
        return text
    print("[screen] Confirmed one name by replaying audio")
    return text[:words[i].start()] + hint + text[words[i].end():]
