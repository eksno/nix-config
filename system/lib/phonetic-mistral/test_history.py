"""Exercise the packaged Phonetic modules in a temporary home with a test display."""

import os
from pathlib import Path
import queue
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf
from phonetic import history, history_ui, rescue


class VoiceHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, HOME=tmp.name, MISTRAL_API_KEY="fake"))
        self.enterContext(patch.object(history, "ROOT", Path(tmp.name) / "state/history"))
        self.audio = np.zeros(16000, dtype=np.float32)

    def test_failed_and_successful_takes(self):
        q = queue.Queue()
        first = history.RecordingQueue(q, self.audio, 16000, "Raw Dictation")
        second = history.RecordingQueue(q, self.audio, 16000, "Ask")
        second.put(("transcription_done", "Answer"))
        first.put(("transcription_error", "timeout"))
        self.assertEqual(q.qsize(), 2)
        clips = {c.profile: c for c in history.recordings()}
        self.assertEqual(clips["Ask"].text, "Answer")
        self.assertEqual(clips["Raw Dictation"].status, "Failed")
        self.assertEqual(first.clip.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(sf.info(first.clip.path).frames, 16000)
        with patch.object(history, "MAX_COUNT", 1):
            history.prune()
        self.assertEqual(len(history.recordings()), 1)
        with patch.object(history, "MAX_AGE", -1):
            history.prune()
        self.assertFalse(history.recordings())

    def test_worker_failure_and_realtime(self):
        from phonetic import app
        from phonetic.config import Config, Profile
        from unittest.mock import Mock

        worker = app.App.__new__(app.App)
        worker._msg_queue = queue.Queue()
        worker._cfg = Config("", 16000, 1, None)
        profile = Profile(
            id="",
            name="Raw Dictation",
            hotkey="<ctrl>+<alt>+f",
            asr_model="realtime:test",
            format_model="raw",
        )
        live = Mock()
        with patch.object(app, "speech_window", return_value=(self.audio, 1)):
            live.finish.side_effect = TimeoutError()
            worker._transcribe_worker(self.audio, 16000, profile.name, profile, live)
            self.assertEqual(worker._msg_queue.get_nowait()[0], "transcription_error")
            self.assertEqual(history.recordings()[0].status, "Failed")
            live.finish.side_effect = None
            live.finish.return_value = "Hello"
            worker._transcribe_worker(self.audio, 16000, profile.name, profile, live)
            self.assertEqual(worker._msg_queue.get_nowait(), ("transcription_done", "Hello"))
            self.assertEqual(history.recordings()[0].text, "Hello")

    def test_provider(self):
        clip = history.save(self.audio, 16000, "Ask")
        with patch.object(rescue.httpx, "Client") as client:
            post = client.return_value.__enter__.return_value.post
            post.return_value.raise_for_status.return_value.json.return_value = {"text": "question"}
            self.assertEqual(rescue.recover(clip.path, "Ask"), "question")
            self.assertTrue(post.call_args.args[0].endswith("/audio/transcriptions"))
            self.assertEqual(post.call_args.kwargs["files"]["file"][1][:4], b"RIFF")

    @unittest.skipUnless(os.getenv("DISPLAY"), "requires Xvfb")
    def test_browser(self):
        saved = Path.home() / "phonetic-rescue"
        saved.mkdir()
        sf.write(saved / "old.wav", self.audio, 16000)
        clip = history.save(self.audio, 16000, "Clean Dictation")
        clip.update("Ready", "Find this sentence")
        root = history_ui.tk.Tk()
        view = history_ui.History(root)
        self.addCleanup(view.close)
        root.update()
        self.assertEqual(len(view.visible), 2)
        view.query.set("sentence")
        root.update()
        self.assertEqual(view.current.path, clip.path)
        with patch.object(history_ui.subprocess, "Popen") as player:
            view.play()
            player.assert_called_once_with(["pw-play", str(clip.path)])
            view.stop()
            player.return_value.terminate.assert_called_once()
        with patch.object(history_ui, "recover", return_value="Recovered"), patch.object(
            history_ui, "copy_to_clipboard"
        ) as copy:
            view.rescue()
            until = time.monotonic() + 3
            while view.busy and time.monotonic() < until:
                root.update()
                time.sleep(0.02)
            copy.assert_called_once_with("Recovered")
            self.assertEqual(history.recordings(False)[0].text, "Recovered")
        view.query.set("Clean Dictation")
        with patch.object(history_ui.messagebox, "askyesno", return_value=True):
            view.delete()
        self.assertFalse(history.recordings(False))
        self.assertTrue((saved / "old.wav").exists())


if __name__ == "__main__":
    unittest.main()
