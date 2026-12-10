"""Offline tests for pick logging and the results archive."""
import unittest
from datetime import datetime, timezone

from propedge import history
from propedge.stats import Game

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def row(pid="1", stat="pts", line=20.5, side="YES", date="2026-12-06", cost=0.5):
    return {"league": "nba", "player": f"P{pid}", "player_id": pid, "stat": stat, "line": line, "side": side,
            "venue": "kalshi", "cost": cost, "p_adj": 0.6, "p_mkt": 0.55, "date": date, "start_time": None,
            "game": "g", "url": "u"}


def fetch_factory(values):
    """values: {(player_id, us_date): {stat: v}}"""
    def fetch(league, pid):
        return [Game(event_id=d, date=datetime.fromisoformat(d).replace(tzinfo=timezone.utc, hour=23),
                     opponent="X", home=True, result="W", season_type="regular", stats=s)
                for (p, d), s in values.items() if p == pid]
    return fetch


class HistoryTests(unittest.TestCase):
    def test_picks_graded_from_results(self):
        h = history.load(None)
        picks = [row(side="YES"), row(side="NO", line=30.5), row(pid="2", date="2026-12-01"), row(date="2026-12-10")]
        for i, r in enumerate(picks):
            r["line"] = r["line"] + i * 0.001  # distinct ids
        history.log_picks(h, picks, NOW)
        history.watch_results(h, picks)
        history.grade(h, NOW, fetch_factory({("1", "2026-12-06"): {"pts": 25}}))
        self.assertEqual([p["status"] for p in h["picks"]], ["win", "win", "void", "pending"])
        self.assertEqual(h["picks"][0]["actual"], 25)
        self.assertEqual(h["results"]["nba|1|2026-12-06"], {"start": None, "want": ["pts"], "status": "final", "s": {"pts": 25}})

    def test_results_keep_every_wanted_stat_and_prune(self):
        h = history.load(None)
        history.watch_results(h, [row(stat="pts"), row(stat="reb"), row(pid="3", date="2026-10-01")])
        history.grade(h, NOW, fetch_factory({("1", "2026-12-06"): {"pts": 25, "reb": 9, "ast": 4}}))
        self.assertEqual(h["results"]["nba|1|2026-12-06"]["s"], {"pts": 25, "reb": 9})
        self.assertNotIn("nba|3|2026-10-01", h["results"])   # older than RESULTS_DAYS

    def test_failed_fetch_stays_pending(self):
        h = history.load(None)
        history.watch_results(h, [row()])
        def boom(lg, pid):
            raise RuntimeError("down")
        history.grade(h, NOW, boom)
        self.assertEqual(h["results"]["nba|1|2026-12-06"]["status"], "pending")

    def test_log_picks_dedupes_and_v1_parlays_dropped(self):
        import json, os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "h.json")
        with open(path, "w") as f:
            json.dump({"started": "x", "picks": [], "parlays": [{"old": 1}]}, f)
        h = history.load(path)
        self.assertNotIn("parlays", h)
        history.log_picks(h, [row()], NOW)
        history.log_picks(h, [row()], NOW)
        self.assertEqual(len(h["picks"]), 1)

    def test_summary_profit(self):
        h = history.load(None)
        h["picks"] = [dict(row(cost=0.4), id="a", status="win"), dict(row(cost=0.6), id="b", status="loss")]
        s = history.with_summaries(h)["summary"]["picks"]
        self.assertEqual((s["wins"], s["losses"]), (1, 1))
        self.assertAlmostEqual(s["profit"], 10 * 0.6 / 0.4 - 10)


if __name__ == "__main__":
    unittest.main()
