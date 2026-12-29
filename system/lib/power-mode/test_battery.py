from pathlib import Path
import runpy
import tempfile
import unittest

script = Path(__file__).resolve().parents[3] / "dotfiles/default/waybar/scripts/battery.py"
budget = runpy.run_path(str(script))["budget"]


class BudgetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "bias-current").write_text("auto|gpu|Graphics load | CPU 3.1 cores | GPU 99% | 24.5 W (88%)")
        self.limits(28, 30)

    def limits(self, sustained, burst):
        for i, watts in enumerate((sustained, burst)):
            (self.root / f"constraint_{i}_power_limit_uw").write_text(str(watts * 1000000))

    def display(self):
        title, lines = budget("0", 70, self.root, self.root)
        return title, "\n".join(lines)

    def test_pause_explains_recovery(self):
        (self.root / "boost-paused").write_text("CPU throttled")
        title, tip = self.display()
        self.assertEqual(title, "L0 · Auto GPU · 28W cap")
        for text in ("CPU throttled", "every second", "29 W under load", "3.5 W spare", "30 W burst", "GPU 99%"):
            self.assertIn(text, tip)

    def test_derated_boost_uses_live_limits(self):
        (self.root / "boost-active").touch()
        self.limits(31, 34)
        title, tip = self.display()
        self.assertIn("31W cap", title)
        for text in ("28 W base + 3 W Boost", "34 W burst", "79% used", "Next step after 30 seconds"):
            self.assertIn(text, tip)

    def test_no_invented_readings(self):
        self.limits(0, 0)
        (self.root / "bias-current").write_text("gpu|gpu|Selected manually")
        (self.root / "boost-mode").write_text("off")
        title, tip = self.display()
        self.assertEqual(title, "L0 · GPU")
        self.assertIn("budget unavailable", tip)
        self.assertIn("Disabled manually", tip)
