"""One recording at a time, with popups that say what is on and how to end it.

Upstream switches takes when another profile's shortcut fires mid-recording. The
new take could then not be stopped while the old one was still transcribing, and
the two shared one popup. Here every shortcut ends the current recording.
"""

STOP_HINT = "Press any Phonetic shortcut to stop. Ctrl+Alt+Esc to discard."


def handled(app, ref: str, busy: bool) -> bool:
    """Handle a trigger that must not start a recording. Return True if done."""
    if ref == "cancel":
        cancel(app)
        return True
    if app._rec.is_recording:
        app._stop_recording_and_transcribe(app._recording_profile_id)
        return True
    if busy:
        app._notify("Still transcribing the last one. Wait for it, then try again.",
                    "low", persist=True, replace=True)
    return busy


def cancel(app) -> None:
    """Stop recording and drop the audio without transcribing it."""
    if not app._rec.is_recording:
        return
    app._rec_generation += 1  # Silence ticks for this take become inert.
    app._silence = None
    live, app._live = getattr(app, "_live", None), None
    app._frame = app._take_profile = None
    try:
        app._rec.stop()
    finally:
        if live:
            live.cancel()
        app._recording_profile_id = ""
        if app._tray:
            app._tray.set_state(False)
    print("Recording discarded.")
    app._notify("Recording discarded", "low", replace=True)


def label(profile) -> str:
    # The old engine's only profile carries an internal migration name.
    return "Dictation" if profile.name == "Migrated" else profile.name


def started(profile, screen=None) -> str:
    return f"● Recording: {label(profile)}{' + screenshot' if screen else ''}\n{STOP_HINT}"
