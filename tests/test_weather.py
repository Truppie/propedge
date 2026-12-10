"""Offline tests for weather effects."""
import unittest

from propedge import weather


class WeatherTests(unittest.TestCase):
    def test_calm_dry_no_effect(self):
        self.assertEqual(weather.adjustments("nfl", {"wind": 6, "precip": 0, "temp": 50}), ({}, []))

    def test_windy_rainy(self):
        adj, notes = weather.adjustments("nfl", {"wind": 22, "precip": 0.1, "temp": 40})
        self.assertLess(adj["pass_ypc"], 0.9)
        self.assertGreater(adj["rush_att"], 1.0)
        self.assertLess(adj["team_fg"], 0.85)
        self.assertIn("wind 22 mph", notes[0])
        self.assertIn("rain", notes[0])

    def test_caps_and_leagues(self):
        adj, _ = weather.adjustments("nfl", {"wind": 60, "precip": 0, "temp": 50})
        self.assertGreaterEqual(adj["pass_ypc"], 0.85)
        self.assertEqual(weather.adjustments("nba", {"wind": 30}), ({}, []))


if __name__ == "__main__":
    unittest.main()
