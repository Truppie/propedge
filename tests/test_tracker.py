"""Offline tests for market snapshots, movement, settling and the model check."""
import random
import unittest
from datetime import datetime, timedelta, timezone

from propedge import tracker

T0 = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def row(bid, ask, side="YES", p=0.6, line=20.5, pid="1", date="2026-12-11"):
    return {"league": "nba", "venue": "kalshi", "stat": "pts", "line": line, "player_id": pid, "date": date,
            "start_time": "2026-12-12T00:00:00+00:00", "yes_bid": bid, "yes_ask": ask, "p_over": p,
            "p_stat_model": p, "side": side}


class TrackerTests(unittest.TestCase):
    def test_snapshots_only_on_change_and_movement(self):
        st = tracker.load(None)
        tracker.update(st, [row(0.50, 0.52)], T0)
        tracker.update(st, [row(0.50, 0.52)], T0 + timedelta(hours=1))     # unchanged: no new point
        tracker.update(st, [row(0.40, 0.42)], T0 + timedelta(hours=8))
        e = st["open"][tracker.market_key(row(0, 0))]
        self.assertEqual(len(e["pts"]), 2)
        first, six = tracker.movement(st, row(0, 0), T0 + timedelta(hours=8))
        self.assertAlmostEqual(first, -0.10)
        self.assertAlmostEqual(six, -0.10)
        self.assertTrue(tracker.moved_against(row(0, 0, side="YES"), six))
        self.assertFalse(tracker.moved_against(row(0, 0, side="NO"), six))

    def test_settle_uses_closing_price_and_outcome(self):
        st = tracker.load(None)
        tracker.update(st, [row(0.50, 0.52)], T0)
        tracker.update(st, [row(0.55, 0.57)], datetime(2026, 12, 11, 23, tzinfo=timezone.utc))   # before start
        tracker.update(st, [row(0.95, 0.99)], datetime(2026, 12, 12, 1, tzinfo=timezone.utc))    # in-game
        results = {"nba|1|2026-12-11": {"status": "final", "s": {"pts": 25}}}
        n = tracker.settle(st, results, datetime(2026, 12, 12, 8, tzinfo=timezone.utc))
        self.assertEqual(n, 1)
        self.assertEqual(st["open"], {})
        x = st["log"][0]
        self.assertEqual((x["bid"], x["ask"], x["outcome"]), (55, 57, 1))

    def test_model_check_fits_trust(self):
        rnd = random.Random(1)
        st = {"open": {}, "log": []}
        for i in range(1500):
            truth = rnd.uniform(0.2, 0.8)
            mid = min(max(truth + rnd.gauss(0, 0.03), 0.05), 0.95)      # sharp market
            sim = min(max(truth + rnd.gauss(0, 0.15), 0.01), 0.99)      # noisy model
            st["log"].append({"date": "2026-12-01", "league": "nba", "venue": "kalshi", "stat": "pts", "line": 1,
                              "player_id": i, "bid": round(100 * mid) - 1, "ask": round(100 * mid) + 1,
                              "p_sim": sim, "p_stat": sim, "outcome": int(rnd.random() < truth)})
        c = tracker.model_check(st)
        self.assertEqual(c["n"], 1500)
        self.assertLess(c["trust_fitted"], 0.5)          # a noisy model should get little weight
        self.assertLess(c["scores"]["market"]["brier"], c["scores"]["simulation"]["brier"])
        self.assertEqual(c["trust"], max(c["trust_fitted"], 0.1))

    def test_save_load_roundtrip(self):
        import tempfile
        d = tempfile.mkdtemp()
        st = tracker.load(None)
        tracker.update(st, [row(0.5, 0.52)], T0)
        st["log"].append({k: 1 for k in tracker.LOG_FIELDS})
        tracker.save(st, d)
        st2 = tracker.load(d)
        self.assertEqual(st2["open"], st["open"])
        self.assertEqual(len(st2["log"]), 1)


if __name__ == "__main__":
    unittest.main()
