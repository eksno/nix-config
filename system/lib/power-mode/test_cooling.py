import runpy
import unittest
from pathlib import Path

script = Path(__file__).resolve().parents[3] / "dotfiles/default/waybar/scripts/cooling.py"
Cooling = runpy.run_path(str(script))["Cooling"]


class CoolingTest(unittest.TestCase):
    def setUp(self):
        self.meter = Cooling()

    def summary(self, now=0, **overrides):
        data = dict(cpu=64000, fan=3000, disk=42000, disk_max=86850,
                    disk_alarm=0, trips=17, gpu=False)
        return self.meter.summary(now, **(data | overrides))

    def test_one_normal_reading_and_no_stale_throttle_alarm(self):
        self.assertEqual(self.summary()["text"], "✓ 64°C")
        self.assertIn("throttled", self.summary(2, trips=18)["text"])
        self.assertEqual(self.summary(32, trips=18)["class"], "normal")

    def test_simultaneous_problems(self):
        row = self.summary(cpu=92000, fan=500, disk=87000, gpu=True)
        self.assertEqual(row["class"], "critical")
        for message in ("CPU hot", "Fan below", "GPU thermal", "SSD temperature"):
            self.assertIn(message, row["tooltip"])

    def test_missing_reading_is_never_shown_as_healthy(self):
        for key in ("cpu", "fan", "disk", "trips", "gpu"):
            self.assertEqual(self.summary(**{key: None})["class"], "warning")
