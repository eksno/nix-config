import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gaming


class GamingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = {key: root / key for key in
                 ("ACTIVE", "BLOCKED", "LEVEL", "AC", "CPU", "PL1", "PL2", "GROUPS")}
        replacements = patch.multiple(gaming, **paths)
        replacements.start()
        self.addCleanup(replacements.stop)
        self.original_health = gaming.health
        sensor = patch.object(gaming, "health", return_value=(75, 5000, 1))
        self.health = sensor.start()
        self.addCleanup(sensor.stop)
        self.events = gaming.GROUPS / "user-1000.slice/user@1000.service/app.slice/app-steam-app1384160-123.scope/cgroup.events"
        self.events.parent.mkdir(parents=True)
        self.events.write_text("populated 1\nfrozen 0\n")
        self.caps = []
        for i, freq in enumerate((4500000, 3800000, 2500000)):
            policy = gaming.CPU / "cpufreq" / f"policy{i}"
            policy.mkdir(parents=True)
            (policy / "cpuinfo_max_freq").write_text(str(freq))
            cap = policy / "scaling_max_freq"
            cap.write_text(str(freq))
            self.caps.append(cap)
        (gaming.CPU / "cpu0").mkdir()
        (gaming.CPU / "cpu0/cpufreq").symlink_to(self.caps[0].parent)
        gaming.LEVEL.write_text("0")
        gaming.AC.write_text("1")
        gaming.PL1.write_text("28000000")
        gaming.PL2.write_text("30000000")
        self.monitor = gaming.Monitor()

    def check(self, active):
        self.assertEqual(gaming.ACTIVE.exists(), active)
        self.assertEqual([gaming.number(p) for p in [gaming.PL1, gaming.PL2, *self.caps]],
                         [32000000, 40000000, 3200000, 3200000, 2500000] if active else
                         [28000000, 30000000, 4500000, 3800000, 2500000])

    def test_plug_and_exit(self):
        for ac in (0, 1, 0, 1):
            gaming.AC.write_text(str(ac))
            self.monitor.tick()
            self.check(bool(ac))
        self.events.write_text("populated 0\n")
        self.monitor.tick()
        self.check(False)

    def test_level_change(self):
        self.monitor.tick()
        gaming.restore()
        self.check(False)
        for level in range(1, 10):
            gaming.LEVEL.write_text(str(level))
            self.monitor.tick()
            self.check(False)

    def test_sensor_failure_and_rearm(self):
        self.monitor.tick()
        self.health.side_effect = OSError("sensor unavailable")
        self.monitor.tick()
        self.check(False)
        self.health.side_effect = None
        self.monitor.tick()
        self.check(False)
        self.events.write_text("populated 0")
        self.monitor.tick()
        self.events.write_text("populated 1")
        self.monitor.tick()
        self.check(True)

    def test_thermal_throttling(self):
        self.monitor.tick()
        self.health.return_value = (80, 5000, 2)
        self.monitor.tick()
        self.check(False)
        self.assertTrue(gaming.BLOCKED.exists())

    def test_partial_write_rolls_back(self):
        write = gaming.write

        def reject(path, value):
            if value == 32000000:
                raise OSError("firmware rejected PL1")
            write(path, value)

        with patch.object(gaming, "write", reject):
            self.monitor.tick()
        self.check(False)
        self.assertTrue(gaming.BLOCKED.exists())

    def test_wait_for_fan_then_detect_cap_change(self):
        self.health.return_value = (48, 0, 1)
        self.monitor.tick()
        self.check(False)
        self.health.return_value = (66, 3500, 1)
        self.monitor.tick()
        self.check(True)
        self.caps[0].write_text("4500000")
        self.monitor.tick()
        self.check(False)
        self.assertTrue(gaming.BLOCKED.exists())

    def test_temperature_and_fan_limits(self):
        with patch.object(gaming, "number", return_value=0), \
             patch.object(Path, "glob", side_effect=lambda _: iter([Path("gt0")])):
            for temp, rpm in [(92000, 5000), (72000, 0)]:
                gaming.ACTIVE.touch()
                with patch.object(gaming, "sensor", side_effect=[temp, rpm]):
                    with self.assertRaises(OSError):
                        self.original_health()

    def sample(self, temp, count=1):
        self.health.return_value = (temp, 5000, 1)
        for _ in range(count):
            self.monitor.tick()
        return tuple(gaming.number(path) // 1_000_000 for path in [gaming.PL1, gaming.PL2])

    @patch.object(gaming, "notice")
    def test_power_steps_and_hysteresis(self, notify):
        self.assertEqual(self.sample(75), (32, 40))
        self.assertIn("on", notify.call_args.args[0])
        self.assertEqual(self.sample(85, 2), (32, 40))
        self.assertEqual(self.sample(86), (32, 36))
        self.assertEqual(self.sample(88), (31, 34))
        self.assertEqual(self.sample(90), (30, 32))
        self.assertEqual(notify.call_args.args[-1], "critical")
        self.assertIn("92°C", notify.call_args.args[1])
        self.assertEqual(self.sample(89, 10), (30, 32))
        self.assertEqual(self.sample(85, 29), (30, 32))
        self.sample(86)
        self.assertEqual(notify.call_count, 4)
        self.assertEqual(self.sample(85, 30), (31, 34))
        self.assertEqual(self.sample(85, 30), (32, 36))
        self.assertEqual(self.sample(80, 30), (32, 40))
        self.assertEqual(notify.call_count, 7)
        self.check(True)

    @patch.object(gaming, "notice")
    def test_hot_start_and_emergency_pause(self, notify):
        self.assertEqual(self.sample(90), (30, 32))
        self.assertEqual(notify.call_count, 1)
        self.health.side_effect = gaming.SafetyPause("CPU reached 92°C.")
        self.monitor.tick()
        self.check(False)
        self.assertIn("92°C", gaming.BLOCKED.read_text())
        self.assertEqual(notify.call_args.args[0], "Gaming mode paused")
        self.monitor.tick()
        self.assertEqual(notify.call_count, 2)

    @patch.object(gaming, "notice")
    def test_exit_and_unplug_explain_the_reason_once(self, notify):
        self.sample(70)
        self.sample(90)
        gaming.AC.write_text("0")
        self.monitor.tick()
        self.monitor.tick()
        self.assertEqual(notify.call_count, 3)
        self.assertIn("battery", notify.call_args.args[1])
        self.check(False)
        gaming.AC.write_text("1")
        self.sample(76)
        self.events.write_text("populated 0")
        self.monitor.tick()
        self.assertIn("closed", notify.call_args.args[1])
        self.check(False)

    def test_cooling_write_failure_pauses_and_restores(self):
        self.sample(75)
        write = gaming.write

        def reject(path, value):
            if value == 34000000:
                raise OSError("burst failed")
            write(path, value)

        with patch.object(gaming, "write", reject):
            self.assertEqual(self.sample(88), (28, 30))
        self.assertTrue(gaming.BLOCKED.exists())
        self.check(False)
