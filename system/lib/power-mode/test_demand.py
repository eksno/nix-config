import unittest
from demand import Selector


class DemandTest(unittest.TestCase):
    def setUp(self):
        self.selector = Selector()

    def feed(self, seconds, cpu, gpu, pressure=.95):
        for _ in range(seconds):
            pick, reason = self.selector.update((1, cpu, gpu, pressure * 28, pressure))
        self.assertIn("GPU", reason)
        return pick

    def test_short_spike_then_sustained_work_and_release(self):
        self.assertEqual(self.feed(12, .3, .03, .3), "balanced")
        self.assertEqual(self.feed(3, 5, .05), "balanced")
        self.assertEqual(self.feed(18, 5, .05), "cpu")
        self.assertEqual(self.feed(4, 3, .98), "cpu")
        self.assertEqual(self.feed(16, 3, .98), "gpu")
        self.assertEqual(self.feed(30, 2, .54, .78), "gpu")
        self.assertEqual(self.feed(20, .1, .02, .18), "balanced")

    def test_four_second_half_life(self):
        self.feed(1, 0, 0, 0)
        self.feed(4, 4, 1, 1)
        self.assertAlmostEqual(self.selector.mean[0], 2)
        self.assertAlmostEqual(self.selector.mean[1], .5)

    def test_mixed_load_and_spare_budget_stay_balanced(self):
        self.assertEqual(self.feed(30, 4, .45), "balanced")
        self.assertEqual(self.feed(30, 4, .95, .4), "balanced")
