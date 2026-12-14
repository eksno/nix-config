"""Device-selection and graph-configuration checks without changing live audio."""
import importlib.util
from pathlib import Path
import unittest
import tempfile
import io
import json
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

    def test_volume_update_preserves_live_eq_selection(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(karaoke.os.environ, {"XDG_STATE_HOME": directory}):
            karaoke.save_settings({"source": "C920", "sink": "speakers", "volume": 60, "latency": 10, "eq": "vocal"})
            karaoke.update_settings({"eq": "megaphone"})
            karaoke.update_settings({"volume": 70})
            self.assertEqual(karaoke.load_settings()["eq"], "megaphone")
            self.assertEqual(karaoke.load_settings()["volume"], 70)

    def test_invalid_saved_settings_have_a_recovery_message(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(karaoke.os.environ, {"XDG_STATE_HOME": directory}):
            karaoke.save_settings({"volume": "bad"})
            with self.assertRaisesRegex(RuntimeError, "Remove the file to reset"):
                karaoke.load_settings()


class HardwareLevelTests(unittest.TestCase):
    def test_tested_devices_restore_exact_channels_after_mixer_changes(self):
        source = next(iter(karaoke.HARDWARE_LEVELS))
        sink = "alsa_output.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__Speaker__sink"
        devices = [("source", {"name": source, "volume": {"left": {"value": 26000}, "right": {"value": 27000}}}),
                   ("sink", {"name": sink, "volume": {"left": {"value": 85000}, "right": {"value": 86000}}})]
        live = {d["name"]: tuple(str(v["value"]) for v in d["volume"].values()) for _, d in devices}
        before = live.copy()
        def pulse(command, name, *values):
            live[name] = values
        restore = []
        with patch.object(karaoke, "pulse", side_effect=pulse):
            karaoke.apply_hardware_levels(devices, restore)
            self.assertEqual(live, {source: ("30%",), sink: before[sink]})
            live[source] = ("50%",)
            live[sink] = ("90%",)
            karaoke.restore_hardware_levels(restore)
        self.assertEqual(live[source], before[source])
        self.assertEqual(live[sink], ("90%",), "Shutdown changed the user-adjusted master volume")

    def test_other_hardware_keeps_its_gain(self):
        with patch.object(karaoke, "pulse") as pulse:
            restore = []
            karaoke.apply_hardware_levels([("source", {"name": "other-mic"})], restore)
            self.assertEqual(restore, [])
            pulse.assert_not_called()

    def test_disconnected_device_does_not_prevent_other_volume_restoration(self):
        with patch.object(karaoke, "pulse", side_effect=[RuntimeError("disconnected"), ""]) as pulse, redirect_stderr(io.StringIO()):
            karaoke.restore_hardware_levels([("set-sink-volume", "speaker", ("65536",)),
                                             ("set-source-volume", "missing-mic", ("20000",))])
            self.assertEqual(pulse.call_count, 2)
            pulse.assert_called_with("set-sink-volume", "speaker", "65536")


class LiveEqTests(unittest.TestCase):
    def test_startup_uses_the_selected_microphones_ringing_cut(self):
        profiles = {
            "alsa_input.usb-046d_HD_Pro_Webcam_C920-02.analog-stereo": (545, -6),
            "alsa_input.usb-Shenzhen_Hollyland_Technology_Co._Ltd_Wireless_microphone_24822523QJ2-01.analog-stereo": (1340, -9),
        }
        for source, (frequency, gain) in profiles.items():
            for preset in ("vocal-notch", "radio", "megaphone", "vocal", "flat"):
                with self.subTest(source=source, preset=preset):
                    config = karaoke.eq_config("speakers", 10, preset, source=source)
                    ring = next(n for n in config["filter.graph"]["nodes"] if n["name"] == "ring")
                    self.assertEqual(ring["control"], {
                        "Freq": frequency, "Q": 10,
                        "Gain": gain if preset in ("vocal-notch", "radio", "megaphone") else 0,
                    })

    def test_live_switch_keeps_hollyland_cut(self):
        source = "alsa_input.usb-Shenzhen_Hollyland_Technology_Co._Ltd_Wireless_microphone_24822523QJ2-01.analog-stereo"
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(karaoke, "runtime_dir", return_value=Path(directory)), \
             patch.object(karaoke, "run", return_value="active") as run, \
             patch.object(karaoke, "update_settings"):
            state = Path(directory) / "state.json"
            state.write_text(json.dumps({"source": source, "eq_node": 123, "eq": "vocal-notch"}))
            self.assertTrue(karaoke.switch_live_eq("radio"))
            args = run.call_args.args
            self.assertEqual(args[:4], ("pw-cli", "set-param", 123, "Props"))
            params = json.loads(args[4])["params"]
            controls = dict(zip(params[::2], params[1::2]))
            self.assertEqual(controls["ring:Freq"], 1340)
            self.assertEqual(controls["ring:Gain"], -9)
            self.assertEqual(json.loads(state.read_text())["eq"], "radio")

    def test_shortcut_does_not_start_karaoke_when_off(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(sys, "argv", ["karaoke", "eq", "radio", "--live"]), \
             patch.object(karaoke, "runtime_dir", return_value=Path(directory)), \
             patch.object(karaoke, "run", side_effect=AssertionError("Shortcut started audio while off")):
            karaoke.main()


class DebugTests(unittest.TestCase):
    def test_debug_requires_terminal_before_any_audio_changes(self):
        with patch.object(sys, "argv", ["karaoke", "--debug"]), patch.object(sys.stdin, "isatty", return_value=False), \
             patch.object(karaoke, "run", side_effect=AssertionError("Touched audio before checking terminal")), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                karaoke.main()
            self.assertEqual(error.exception.code, 2)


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
