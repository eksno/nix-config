"""Synthetic audio tests. No microphone or speaker access."""
import sys
from pathlib import Path
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / "system/lib/karaoke"))
from feedback import Detector, RATE, HOP, filter_config


def feed(detector, signal):
    events = []
    for offset in range(0, len(signal) - HOP + 1, HOP):
        event = detector.process(signal[offset:offset + HOP])
        if event:
            events.append((offset / RATE, *event))
    return events


def tone(frequency, seconds, amplitude):
    t = np.arange(int(seconds * RATE)) / RATE
    return amplitude * np.sin(2 * np.pi * frequency * t)


class FeedbackTests(unittest.TestCase):
    def test_silence_and_broadband_noise_do_not_trigger(self):
        rng = np.random.default_rng(7)
        self.assertEqual(feed(Detector(), np.zeros(RATE)), [])
        self.assertEqual(feed(Detector(), rng.normal(0, 0.07, RATE * 3)), [])

    def test_sustained_harmonic_vowels_do_not_trigger(self):
        t = np.arange(RATE * 2) / RATE
        for fundamental in (130, 220, 440, 700):
            voice = sum(np.sin(2 * np.pi * fundamental * harmonic * t) / harmonic
                        for harmonic in range(1, 7)) * .05
            self.assertEqual(feed(Detector(), voice), [], fundamental)

    def test_short_high_note_attack_does_not_trigger(self):
        signal = np.zeros(RATE)
        signal[3200:3840] = tone(1800, .04, .1)
        self.assertEqual(feed(Detector(), signal), [])

    def test_growing_feedback_gets_a_narrow_filter(self):
        t = np.arange(RATE) / RATE
        ramp = 10 ** ((-60 + 35 * t) / 20)
        events = feed(Detector(), ramp * np.sin(2 * np.pi * 2400 * t))
        self.assertTrue(events)
        self.assertEqual(events[0][1], "notch")
        self.assertAlmostEqual(events[0][2], 2400, delta=20)
        self.assertLess(events[0][0], .65)

    def test_loud_ring_stops_within_two_tenths_of_a_second(self):
        events = feed(Detector(), tone(2400, .5, .8))
        self.assertEqual(events[0][1], "stop")
        self.assertLess(events[0][0], .2)

    def test_persistent_feedback_stops_after_filter(self):
        t = np.arange(RATE * 2) / RATE
        ramp = np.minimum(.5, 10 ** ((-60 + 40 * t) / 20))
        events = feed(Detector(), ramp * np.sin(2 * np.pi * 2400 * t))
        self.assertEqual(events[0][1], "notch")
        self.assertTrue(any(e[1] == "stop" for e in events))

    def test_invalid_audio_stops(self):
        self.assertEqual(Detector().process(np.full(HOP, np.nan))[0], "stop")

    def test_initial_filters_are_transparent(self):
        graph = filter_config("mic", "speakers", 10)
        self.assertTrue(all(n["control"]["Gain"] == 0 for n in graph["filter.graph"]["nodes"]))
        self.assertEqual(graph["audio.position"], ["MONO"])


if __name__ == "__main__":
    unittest.main()
