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
