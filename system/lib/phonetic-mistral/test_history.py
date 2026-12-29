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
from phonetic import costs, history, history_ui, rescue


class VoiceHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(
            patch.dict(
                os.environ, HOME=tmp.name, XDG_CONFIG_HOME=tmp.name + "/config", MISTRAL_API_KEY="fake"
            )
        )
        self.enterContext(patch.object(history, "ROOT", Path(tmp.name) / "state/history"))
        self.audio = np.zeros(16000, dtype=np.float32)

    def test_cost_windows_and_reruns(self):
        now = 40 * costs.DAY
        clip = history.save(self.audio, 16000, "Ask")
        costs.begin(clip.path)
        with patch("time.time", return_value=now):
            costs.track({}, "voxtral-small-transcribe-3-1", 60)
            costs.track(
                {"usage": {"prompt_tokens": 1000, "completion_tokens": 500}}, "mistral-small-2603"
            )
            costs.begin(clip.path, rerun=True)
            costs.track({"usage": {"cost": 0.002}})
        for days in (2, 8, 31):
            with patch("time.time", return_value=now - days * costs.DAY):
                costs.begin(Path(f"old-{days}"))
                costs.track({}, "voxtral-mini-transcribe-realtime-3-1", 60)
        clip.delete()
        totals, clips = costs.summary(now)
        for actual, expected in zip(totals, [0.00645, 0.01445, 0.02245]):
            self.assertAlmostEqual(actual, expected)
        runs = clips[costs.identity(clip.path)]
        self.assertEqual(len(runs), 2)
        self.assertAlmostEqual(runs["original"], 0.00445)
        with patch.object(history, "ROOT", Path(os.environ["HOME"]) / "other/history"):
            self.assertEqual(costs.summary(now), ([0, 0, 0], {}))

    def test_import_once(self):
        import json

        usage = {
            "model": "voxtral-small-2507",
            "usage": {"prompt_audio_seconds": 60, "completion_tokens": 100},
        }
        row = json.dumps(
            {
                "__REALTIME_TIMESTAMP": str(int(time.time() * 1e6)),
                "MESSAGE": "[transcribe] Response meta: " + json.dumps(usage),
            }
        )
        with patch.object(costs.subprocess, "run") as run:
            run.return_value.stdout = row.encode()
            run.return_value.returncode = 0
            costs.backfill()
            costs.backfill()
            run.assert_called_once()
        self.assertAlmostEqual(costs.summary()[0][0], 0.00403)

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

    @unittest.skipUnless(os.getenv("DISPLAY"), "requires Xvfb")
    def test_edit_profile(self):
        from phonetic import profile_editor, profile_settings, config
        import json

        folder = config._config_dir()
        folder.mkdir(parents=True)
        (folder / "profiles.json").write_text(Path("profiles.json").read_text())
        root = history_ui.tk.Tk()
        self.addCleanup(root.destroy)
        root.update()
        editor = profile_editor.Editor(root)
        root.update()
        editor.prompt.focus_force()
        root.update()
        editor.prompt.event_generate("<Control-Key-4>")
        root.update()
        self.assertEqual(editor.index, 3)
        editor.prompt.delete("1.0", "end")
        editor.prompt.insert("1.0", "Use short sentences.")
        editor.words.insert("1.0", "Voxtral, Hyprland")
        editor.shared.insert("1.0", "Phonetic, voxtral")
        editor.prompt.event_generate("<Control-s>")
        root.update()
        profile, words = profile_settings.effective(config._load_profiles()[3])
        self.assertEqual(profile.system_prompt, "Use short sentences.")
        self.assertEqual(words, ["Voxtral", "Hyprland", "Phonetic"])
        self.assertEqual(
            profile_settings.effective(config._load_profiles()[0])[1], ["Phonetic", "voxtral"]
        )
        editor.prompt.event_generate("<Escape>")
        root.update()
        self.assertFalse(editor.window.winfo_exists())
        clip = history.save(self.audio, 16000, profile.name)
        with patch.object(rescue.httpx, "Client") as client:
            post = client.return_value.__enter__.return_value.post
            post.return_value.raise_for_status.return_value.json.return_value = {
                "text": "hello",
                "choices": [{"message": {"content": "Hello"}}],
            }
            self.assertEqual(rescue.recover(clip.path, profile.name, note="Include a date"), "Hello")
            self.assertEqual(post.call_count, 2)
            prompt = post.call_args.kwargs["json"]["messages"][0]["content"]
            for phrase in ["Use short sentences.", "Include a date", "Hyprland"]:
                self.assertIn(phrase, prompt)
            self.assertNotIn("Include a date", json.dumps(profile_settings.read()))

    def test_window_toggle(self):
        import socket

        with patch.dict(os.environ, WAYLAND_DISPLAY=f"test-{os.getpid()}"):
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as first:
                self.assertTrue(history_ui.claim_window(first))
                with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as second:
                    self.assertFalse(history_ui.claim_window(second))
                first.settimeout(1)
                self.assertEqual(first.recv(16), b"toggle")
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as third:
                self.assertTrue(history_ui.claim_window(third))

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
        costs.begin(clip.path)
        costs.track({}, "voxtral-small-transcribe-3-1", 60)
        root = history_ui.tk.Tk()
        view = history_ui.History(root)
        self.assertIn("30d  $0.00400", view.totals.get())
        self.assertIn("$0.00400", view.list.item(view.list.focus(), "values"))
        self.addCleanup(view.close)
        root.update()
        self.assertEqual(len(view.visible), 2)
        view.query.set("sentence")
        root.update()
        self.assertEqual(view.current.path, clip.path)
        with patch.object(history_ui.subprocess, "Popen") as player:
            player.return_value.poll.return_value = None
            view.list.focus_force()
            root.update()

            def key(sequence):
                root.focus_get().event_generate(sequence)
                root.update()

            key("<space>")
            self.assertEqual(player.call_args.args[0][-1], str(clip.path))
            key("<space>")
            player.return_value.terminate.assert_called_once()
            key("<Right>")
            self.assertIn("--start=0.750", player.call_args.args[0])
            key("<Left>")
            self.assertIn("--start=0.000", player.call_args.args[0])
            key("<Escape>")
            self.assertEqual(len(view.visible), 2)
            key("<Down>")
            self.assertFalse(view.current.managed)
            key("<Up>")
            self.assertEqual(view.current.path, clip.path)
            key("<KeyPress-s>")
            self.assertEqual(view.query.get(), "s")
            key("<Control-f>")
            self.assertEqual(root.focus_get(), view.entry)
            key("<Down>")
            self.assertEqual(root.focus_get(), view.list)
            key("<Escape>")
            key("<Tab>")
            self.assertEqual(root.focus_get(), view.play_btn)
            view.list.focus_force()
            root.update()
        with patch.object(history_ui, "recover", return_value="Recovered"), patch.object(
            history_ui, "copy_to_clipboard"
        ) as copy:
            with patch.object(history_ui, "recover", return_value="Revised") as call:
                key("<Control-Return>")
                self.assertIsInstance(root.focus_get(), history_ui.tk.Entry)
                root.focus_get().insert(0, "spell it Phonetic")
                key("<Escape>")
                call.assert_not_called()
                key("<Control-Return>")
                root.focus_get().insert(0, "spell it Phonetic")
                key("<Return>")
                until = time.monotonic() + 3
                while view.busy and time.monotonic() < until:
                    root.update()
                    time.sleep(0.02)
                call.assert_called_once_with(
                    clip.path, clip.profile, note="spell it Phonetic", rerun=True
                )
                self.assertNotIn("spell it Phonetic", clip.path.with_suffix(".json").read_text())
                copy.assert_called_once_with("Revised")
                copy.reset_mock()
                key("<Control-c>")
                copy.assert_called_once_with("Revised")
                copy.reset_mock()
            key("<Return>")
            until = time.monotonic() + 3
            while view.busy and time.monotonic() < until:
                root.update()
                time.sleep(0.02)
            copy.assert_called_once_with("Recovered")
            reloaded = history.recordings(False)[0]
            self.assertEqual(reloaded.text, "Find this sentence")
            self.assertEqual(reloaded.rerun, "Recovered")
            view.clips = history.recordings()
            view.populate()
            root.update()
            copy.reset_mock()
            key("<Control-t>")
            key("<Control-c>")
            copy.assert_called_once_with("Find this sentence")
            key("<Control-t>")
            self.assertEqual(view.shown_text(), "Recovered")
        view.query.set("Clean Dictation")
        with patch.object(history_ui.messagebox, "askyesno", return_value=True):
            key("<Delete>")
        self.assertFalse(history.recordings(False))
        self.assertTrue((saved / "old.wav").exists())


if __name__ == "__main__":
    unittest.main()
