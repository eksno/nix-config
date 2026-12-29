import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import boost


class BoostTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = {key: root / key for key in
                 ("DISPLAY", "MODE", "BIAS", "BASE", "DRM", "ACTIVE", "BLOCKED", "LEVEL", "CPU", "PL1", "PL2", "GUARD")}
        replacements = patch.multiple(boost, **paths)
        replacements.start()
        self.addCleanup(replacements.stop)
        self.original_health = boost.health
        sensor = patch.object(boost, "health", return_value=(75, 5000, 1))
        self.health = sensor.start()
        self.addCleanup(sensor.stop)
        boost.MODE.write_text("on")
        self.caps = []
        for i, freq in enumerate((4500000, 3800000, 2500000)):
            policy = boost.CPU / "cpufreq" / f"policy{i}"
            policy.mkdir(parents=True)
            (policy / "cpuinfo_max_freq").write_text(str(freq))
            cap = policy / "scaling_max_freq"
            cap.write_text(str(freq))
            self.caps.append(cap)
        (boost.CPU / "cpu0").mkdir()
        (boost.CPU / "cpu0/cpufreq").symlink_to(self.caps[0].parent)
        boost.LEVEL.write_text("0")
        supply = patch.object(boost.policy, "POWER_SUPPLY", root)
        supply.start()
        self.addCleanup(supply.stop)
        self.ac = root / "AC0/online"
        self.capacity = root / "BAT0/capacity"
        for file, value in [(self.ac, "1"), (self.capacity, "26")]:
            file.parent.mkdir()
            file.write_text(value)
        boost.PL1.write_text("28000000")
        boost.PL2.write_text("30000000")
        self.monitor = boost.Monitor()

    def check(self, active):
        self.assertEqual(boost.ACTIVE.exists(), active)
        self.assertEqual([boost.number(p) for p in [boost.PL1, boost.PL2, *self.caps]],
                         [32000000, 40000000, 4500000, 3800000, 2500000] if active else
                         [28000000, 30000000, 4500000, 3800000, 2500000])

    def test_plug_and_exit(self):
        for ac in (0, 1, 0, 1):
            self.ac.write_text(str(ac))
            self.monitor.tick()
            self.check(True)
        boost.select("off")
        self.monitor.tick()
        self.check(False)

    def test_level_change(self):
        self.monitor.tick()
        boost.restore()
        self.check(False)
        for level in range(1, 10):
            boost.LEVEL.write_text(str(level))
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
        boost.select("off")
        self.monitor.tick()
        boost.select("on")
        self.monitor.tick()
        self.check(True)

    def test_thermal_throttling(self):
        self.monitor.tick()
        self.health.return_value = (80, 5000, 2)
        self.monitor.tick()
        self.check(False)
        self.assertTrue(boost.BLOCKED.exists())

    def test_partial_write_rolls_back(self):
        write = boost.write

        def reject(path, value):
            if value == 32000000:
                raise OSError("firmware rejected PL1")
            write(path, value)

        with patch.object(boost, "write", reject):
            self.monitor.tick()
        self.check(False)
        self.assertTrue(boost.BLOCKED.exists())

    def test_wait_for_fan_then_detect_cap_change(self):
        self.health.return_value = (48, 0, 1)
        self.monitor.tick()
        self.check(False)
        self.health.return_value = (66, 3500, 1)
        self.monitor.tick()
        self.check(True)
        boost.PL1.write_text("30000000")
        self.monitor.tick()
        self.check(False)
        self.assertTrue(boost.BLOCKED.exists())

    def test_temperature_and_fan_limits(self):
        with patch.object(boost, "number", return_value=0), \
             patch.object(Path, "glob", side_effect=lambda _: iter([Path("gt0")])):
            for temp, rpm in [(92000, 5000), (72000, 0)]:
                boost.ACTIVE.touch()
                with patch.object(boost, "sensor", side_effect=[temp, rpm]):
                    with self.assertRaises(OSError):
                        self.original_health()

    def sample(self, temp, count=1):
        self.health.return_value = (temp, 5000, 1)
        for _ in range(count):
            self.monitor.tick()
        return tuple(boost.number(path) // 1_000_000 for path in [boost.PL1, boost.PL2])

    @patch.object(boost, "notice")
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

    @patch.object(boost, "notice")
    def test_hot_start_and_emergency_pause(self, notify):
        self.assertEqual(self.sample(90), (30, 32))
        self.assertEqual(notify.call_count, 1)
        self.health.side_effect = boost.SafetyPause("CPU reached 92°C.")
        self.monitor.tick()
        self.check(False)
        self.assertIn("92°C", boost.BLOCKED.read_text())
        self.assertEqual(notify.call_args.args[0], "Boost paused")
        self.monitor.tick()
        self.assertEqual(notify.call_count, 2)

    @patch.object(boost, "notice")
    def test_low_battery_explains_the_reason_once(self, notify):
        self.sample(70)
        self.sample(90)
        self.capacity.write_text("25")
        self.ac.write_text("0")
        self.monitor.tick()
        self.monitor.tick()
        self.assertEqual(notify.call_count, 3)
        self.assertIn("battery", notify.call_args.args[1])
        self.check(False)
        self.ac.write_text("1")
        self.sample(76)
        boost.select("off")
        self.monitor.tick()
        self.assertIn("manually", notify.call_args.args[1])
        self.check(False)

    def test_cooling_write_failure_pauses_and_restores(self):
        self.sample(75)
        write = boost.write

        def reject(path, value):
            if value == 34000000:
                raise OSError("burst failed")
            write(path, value)

        with patch.object(boost, "write", reject):
            self.assertEqual(self.sample(88), (28, 30))
        self.assertTrue(boost.BLOCKED.exists())
        self.check(False)

    def test_bias_switches_independently_of_boost(self):
        gt = boost.DRM / "card1/gt/gt0"
        gt.mkdir(parents=True)
        maximum = gt / "rps_max_freq_mhz"
        maximum.write_text("2250")
        (gt / "rps_min_freq_mhz").write_text("800")
        boost.select("off")
        boost.configure_bias("gpu")
        self.assertEqual(boost.number(self.caps[0]), 3200000)
        self.assertEqual(boost.number(boost.PL1), 28000000)
        boost.select("toggle")
        self.assertEqual(self.sample(75), (32, 40))
        boost.configure_bias("cpu")
        self.assertEqual(boost.number(self.caps[0]), 4500000)
        self.assertEqual(boost.number(maximum), 1500)
        self.assertEqual(self.sample(88), (31, 34))
        boost.select("toggle")
        self.check(False)
        self.assertEqual(boost.number(maximum), 1500)
        boost.configure_bias("balanced")
        self.assertEqual(boost.number(maximum), 2250)
        self.assertEqual(boost.bias_choice(), "balanced")
        boost.configure_bias("auto")
        self.assertEqual(boost.bias_choice(), "auto")

    def test_manual_requests_require_valid_power_and_level(self):
        boost.select("off")
        boost.select("on")
        self.ac.write_text("0")
        self.capacity.unlink()
        self.monitor.tick()
        self.check(False)
        self.capacity.write_text("80")
        boost.LEVEL.write_text("5")
        self.monitor.tick()
        self.check(False)
        boost.LEVEL.write_text("0")
        self.monitor.tick()
        self.check(True)
        boost.select("auto")
        self.check(False)

    def test_bias_respects_each_level_and_the_clock_floor(self):
        for level in range(10):
            percent = level * 800 // 81
            for bias, maximum, minimum in (("gpu", 4500000, 800000), ("cpu", 2250, 800)):
                cap = maximum - percent * (maximum - minimum) // 100
                lower = boost.bias_ceiling(bias, cap, minimum)
                self.assertLessEqual(lower, cap)
                self.assertGreaterEqual(lower, minimum)
        self.assertEqual(boost.bias_ceiling("cpu", 800, 800), 800)

    def test_manual_selection_bypasses_automatic_sampling(self):
        boost.configure_bias("gpu")
        with patch.object(boost.demand, "Counters", side_effect=AssertionError("Unexpected counters")):
            boost.AutoBias().tick()
        self.assertEqual(boost.display()[:2], ["gpu", "gpu"])
        boost.configure_bias("auto")
        with patch.object(boost.demand, "Counters", side_effect=OSError("missing PMU")):
            boost.AutoBias().tick()
        self.assertEqual(boost.display()[:2], ["auto", "balanced"])
        self.check(False)

    def test_automatic_boost_under_load_and_release(self):
        self.ac.write_text("0")
        boost.select("auto")
        for _ in range(7):
            self.monitor.tick([3, .2, 27, .96])
        self.check(False)
        self.monitor.tick([3, .2, 27, .96])
        self.check(True)
        for _ in range(14):
            self.monitor.tick([.6, .05, 16, .5])
        self.check(True)
        self.monitor.tick([.6, .05, 16, .5])
        self.check(False)

    def test_auto_headroom_and_sensor_loss(self):
        boost.select("auto")
        load = [1, .92, 26, .93]
        self.health.return_value = (84, 3600, 1)
        for _ in range(12):
            self.monitor.tick(load)
        self.check(False)
        self.health.return_value = (76, 3600, 1)
        for _ in range(8):
            self.monitor.tick(load)
        self.check(True)
        self.monitor.tick(None)
        self.check(False)

    def test_auto_skips_trip_and_ramps_under_continuous_demand(self):
        boost.select("auto")
        load = [3, .2, 27, .96]
        for _ in range(8):
            self.monitor.tick(load)
        self.check(True)
        self.health.return_value = (81, 3600, 2)
        self.monitor.tick(load)
        self.check(False)
        self.assertTrue(boost.BLOCKED.exists())
        self.monitor.tick(load)
        self.assertFalse(boost.BLOCKED.exists())
        for pair in [(29, 30), (30, 32), (31, 34), (32, 36)]:
            for _ in range(30):
                self.assertEqual(tuple(boost.number(p) // 1000000 for p in (boost.PL1, boost.PL2)), pair)
                self.monitor.tick(load)
        self.check(True)

    def test_auto_rechecks_guards_before_retry(self):
        boost.select("auto")
        boost.BLOCKED.write_text("hot")
        load = [3, .2, 27, .96]
        for reading in [(84, 3600, 1), (78, 0, 1), (78, 3600, 2)]:
            self.health.return_value = reading
            self.monitor.tick(load)
            self.assertTrue(boost.BLOCKED.exists())
        boost.GUARD.write_text("2800000 0")
        for _ in range(10):
            self.monitor.tick(load)
        self.check(False)
        boost.GUARD.unlink()
        self.monitor.tick(load)
        self.assertEqual(boost.number(boost.PL1), 29000000)
        self.health.side_effect = boost.SafetyPause("CPU reached 92°C.")
        self.monitor.tick(load)
        self.check(False)
        self.assertTrue(boost.BLOCKED.exists())

    def test_component_caps_compose_and_release_independently(self):
        gt = boost.DRM / "card1/gt/gt0"
        gt.mkdir(parents=True)
        maximum = gt / "rps_max_freq_mhz"
        maximum.write_text("2250")
        (gt / "rps_min_freq_mhz").write_text("800")
        guard = boost.ThermalGuard()
        guard.sample(89, False, 0)
        boost.apply_bias("balanced")
        self.assertEqual(boost.number(self.caps[0]), 3200000)
        self.assertEqual(boost.number(maximum), 2250)
        guard.sample(92, True, 1)
        boost.apply_bias("cpu")
        self.assertEqual(boost.number(maximum), 1200)
        self.assertEqual(boost.number(self.caps[0]), 2800000)
        for _ in range(30):
            guard.sample(75, True, 1)
        boost.apply_bias("balanced")
        self.assertEqual(boost.number(maximum), 1200)
        self.assertEqual(boost.number(self.caps[0]), 4500000)
        for _ in range(30):
            guard.sample(75, False, 1)
        boost.apply_bias("balanced")
        self.assertEqual(boost.number(maximum), 2250)
        self.check(False)

    def test_ssd_alarm(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(boost, "HWMON", Path(tmp)):
            disk = Path(tmp) / "hwmon0"
            disk.mkdir()
            for key, val in [("name", "nvme"), ("temp1_input", "45000"),
                             ("temp1_max", "86850"), ("temp1_alarm", "0")]:
                (disk / key).write_text(val)
            boost.check_disk()
            (disk / "temp1_alarm").write_text("1")
            with self.assertRaisesRegex(boost.SafetyPause, "SSD"):
                boost.check_disk()
