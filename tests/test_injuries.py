"""Offline tests for injury flags and the teammate-out weighting."""
import unittest
from datetime import datetime, timedelta
from unittest import mock

from propedge import injuries
from propedge.stats import Game


def g(eid, mins=30.0, team="7"):
    return Game(event_id=eid, date=datetime(2026, 11, 1) + timedelta(days=int(eid)), opponent="X", home=True,
                result="W", season_type="regular", stats={"min": mins, "pts": 20.0}, team_id=team)


class InjuryTests(unittest.TestCase):
    def test_status_classes(self):
        self.assertEqual(injuries.status_class("Out"), "out")
        self.assertEqual(injuries.status_class("Injured Reserve"), "out")
        self.assertEqual(injuries.status_class("Doubtful"), "out")
        self.assertEqual(injuries.status_class("Questionable"), "q")
        self.assertEqual(injuries.status_class("Day-To-Day"), "q")
        self.assertIsNone(injuries.status_class("Active"))

    def test_teammate_weights(self):
        me = [g(str(i)) for i in range(10)]
        star = [g(str(i), mins=34) for i in range(10) if i not in (3, 4, 8)]   # missed games 3, 4, 8
        inj = {"99": {"name": "Star", "status": "Out", "class": "out", "team_id": "7"},
               "55": {"name": "Other team", "status": "Out", "class": "out", "team_id": "8"}}
        with mock.patch.object(injuries, "game_log", side_effect=lambda pid, lg: star if pid == "99" else []):
            w, notes = injuries.teammate_weights("nba", me, inj, "1")
        self.assertEqual(w, [2.0 if i in (3, 4, 8) else 1.0 for i in range(10)])
        self.assertIn("Star", notes[0])

    def test_bench_teammate_ignored(self):
        me = [g(str(i)) for i in range(10)]
        bench = [g(str(i), mins=8) for i in range(10) if i != 3]
        inj = {"99": {"name": "Bench", "status": "Out", "class": "out", "team_id": "7"}}
        with mock.patch.object(injuries, "game_log", return_value=bench):
            self.assertEqual(injuries.teammate_weights("nba", me, inj, "1"), (None, []))


if __name__ == "__main__":
    unittest.main()
