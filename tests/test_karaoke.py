"""Device-selection and graph-configuration checks without changing live audio."""
import importlib.util
from pathlib import Path
import unittest
import tempfile
import io
from contextlib import redirect_stderr
from unittest.mock import patch
from types import SimpleNamespace
import sys
sys.path.insert(0, str(Path(__file__).parents[1] / "system/lib/karaoke"))

spec = importlib.util.spec_from_file_location("karaoke", Path(__file__).parents[1] / "system/lib/karaoke/karaoke.py")
karaoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(karaoke)


def device(name, description, kind="Mic", bus="pci", available="availability unknown", priority=100):
    return {"name": name, "description": description,
            "properties": {"device.api": "alsa", "device.bus": bus},
            "ports": [{"name": description, "description": description, "type": kind,
                       "availability": available, "priority": priority}]}


class SelectionTests(unittest.TestCase):
    def test_digital_mic_beats_unplugged_headset_and_usb(self):
        internal = device("dmic", "Digital Microphone")
        devices = [device("usb", "USB Microphone", bus="usb"),
                   device("headset", "Stereo Microphone", available="not available", priority=200), internal]
        self.assertEqual(karaoke.select_device(devices, "source")[0], internal)

    def test_speaker_beats_hdmi_and_headphones(self):
        speaker = device("internal", "Speaker", "Speaker")
        devices = [device("hdmi", "HDMI", "HDMI"), device("phones", "Headphones", "Headphones"), speaker]
        self.assertEqual(karaoke.select_device(devices, "sink")[0], speaker)

    def test_missing_internal_device_does_not_fall_back(self):
        with self.assertRaises(RuntimeError):
            karaoke.select_device([device("usb", "USB microphone", bus="usb")], "source")

    def test_explicit_usb_override(self):
        usb = device("usb", "USB microphone", bus="usb")
        self.assertEqual(karaoke.select_device([usb], "source", "usb")[0], usb)

    def test_unique_description_selects_webcam(self):
        webcam = device("usb-logitech", "C920 PRO HD Webcam", bus="usb")
        self.assertEqual(karaoke.select_device([webcam], "source", "c920")[0], webcam)

    def test_ambiguous_description_requires_exact_name(self):
        with self.assertRaises(RuntimeError):
            karaoke.select_device([device("a", "USB Mic"), device("b", "USB Mic")], "source", "USB")

    def test_monitor_cannot_be_a_microphone(self):
        with self.assertRaises(RuntimeError):
            karaoke.select_device([device("speaker.monitor", "Digital Microphone")], "source", "speaker.monitor")

    def test_reference_follows_selected_speaker_not_default(self):
        config = karaoke.echo_config("internal-mic", "internal-speaker")
        self.assertTrue(config["monitor.mode"])
        self.assertEqual(config["sink.props"]["target.object"], "internal-speaker")
        self.assertEqual(config["capture.props"]["target.object"], "internal-mic")
        self.assertFalse(config["aec.args"]["webrtc.gain_control"])
        self.assertFalse(config["aec.args"]["webrtc.noise_suppression"])


class SettingsTests(unittest.TestCase):
    def test_invalid_preset_reports_specific_error_before_help_hint(self):
        for arguments in (["eq", "voice"], ["--eq", "voice"]):
            output = io.StringIO()
            with patch.object(sys, "argv", ["karaoke", *arguments]), redirect_stderr(output):
                with self.assertRaises(SystemExit) as error:
                    karaoke.main()
            self.assertEqual(error.exception.code, 2)
            self.assertTrue(output.getvalue().startswith("karaoke:"))
            self.assertIn("vocal", output.getvalue())
            self.assertNotIn("usage: karaoke", output.getvalue())

    def test_settings_survive_runtime_session_cleanup(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(karaoke.os.environ, {"XDG_STATE_HOME": directory}):
            self.assertEqual(karaoke.load_settings(), {})
            expected = {"source": "C920", "sink": "speakers", "volume": 60, "latency": 10}
            karaoke.save_settings(expected)
            self.assertEqual(karaoke.load_settings(), expected)

    def test_invalid_saved_settings_have_a_recovery_message(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(karaoke.os.environ, {"XDG_STATE_HOME": directory}):
            karaoke.save_settings({"volume": "bad"})
            with self.assertRaisesRegex(RuntimeError, "Remove the file to reset"):
                karaoke.load_settings()


class PickerTests(unittest.TestCase):
    def test_picker_hides_monitors_own_source_and_unplugged_inputs(self):
        mic = device("mic", "Digital Microphone")
        usb = {"name": "usb", "description": "USB microphone", "ports": []}
        devices = [mic, usb, device("headset", "Headset", available="not available"),
                   device("speakers.monitor", "Speaker monitor"),
                   device("karaoke.microphone", "Processed microphone")]
        self.assertEqual(karaoke.available_microphones(devices), [mic, usb])

    def test_picker_returns_device_name_from_friendly_row(self):
        mic = device("alsa_input.long-name", "Digital Microphone")
        result = SimpleNamespace(returncode=0, stdout="alsa_input.long-name\tDigital Microphone (built-in / wired)\n")
        with patch.object(sys.stdin, "isatty", return_value=True), patch.object(karaoke.subprocess, "run", return_value=result):
            self.assertEqual(karaoke.pick_microphone([mic]), mic["name"])

    def test_cancelling_picker_does_not_take_lock_or_change_session(self):
        result = SimpleNamespace(returncode=130, stdout="")
        with patch.object(sys, "argv", ["karaoke", "mic"]), patch.object(sys.stdin, "isatty", return_value=True), \
             patch.object(karaoke, "items", return_value=[device("mic", "Digital Microphone")]), \
             patch.object(karaoke.subprocess, "run", return_value=result), \
             patch.object(karaoke, "runtime_dir", side_effect=AssertionError("Picker cancellation touched session state")), \
             patch.object(karaoke, "run", side_effect=AssertionError("Picker cancellation ran an audio command")):
            karaoke.main()


if __name__ == "__main__":
    unittest.main()
