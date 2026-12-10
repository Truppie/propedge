"""Offline tests for pick/parlay logging and grading."""
import unittest
from datetime import datetime, timezone

from propedge import history
from propedge.stats import Game


def leg(stat="pts", line=20.5, side="YES", date="2026-12-06", pid="1", cost=0.5):
    return {"league": "nba", "player": f"P{pid}", "player_id": pid, "stat": stat, "line": line, "side": side,
            "venue": "kalshi", "cost": cost, "p_adj": 0.6, "date": date, "start_time": None,
            "status": "pending", "actual": None}


def fetch_factory(values):
    """values: {(player_id, us_date): pts}"""
    def fetch(league, pid):
        out = []
        for (p, d), v in values.items():
            if p == pid:
                dt = datetime.fromisoformat(d).replace(tzinfo=timezone.utc).replace(hour=23)  # 6pm ET
                out.append(Game(event_id=d, date=dt, opponent="X", home=True, result="W",
                                season_type="regular", stats={"pts": v}))
        return out
    return fetch


NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


class GradeTests(unittest.TestCase):
    def test_pick_win_loss_void_pending(self):
        h = history.load(None)
        h["picks"] = [dict(leg(side="YES"), id="w"), dict(leg(side="NO"), id="l"),
                      dict(leg(date="2026-12-01"), id="v"), dict(leg(date="2026-12-10"), id="p")]
        history.grade(h, NOW, fetch_factory({("1", "2026-12-06"): 25}))
        self.assertEqual([p["status"] for p in h["picks"]], ["win", "loss", "void", "pending"])
        self.assertEqual(h["picks"][0]["actual"], 25)

    def test_parlay_rules(self):
        h = history.load(None)
        mk = lambda legs: {"id": "x", "day": "d", "target": 2.0, "payout": 4.0, "p_hit": 0.3, "implied": 0.25,
                           "status": "pending", "payout_settled": None, "legs": legs}
        h["parlays"] = [
            mk([leg(pid="1"), leg(pid="2")]),                             # both win
            mk([leg(pid="1"), leg(pid="2", side="NO")]),                  # one loses
            mk([leg(pid="1"), leg(pid="3", date="2026-12-01")]),          # one void -> win, payout shrinks
            mk([leg(pid="2", side="NO"), leg(pid="1", date="2026-12-10")]),  # loss even with a leg pending
        ]
        history.grade(h, NOW, fetch_factory({("1", "2026-12-06"): 25, ("2", "2026-12-06"): 30}))
        self.assertEqual([p["status"] for p in h["parlays"]], ["win", "loss", "win", "loss"])
        self.assertAlmostEqual(h["parlays"][2]["payout_settled"], 2.0)
        self.assertAlmostEqual(h["parlays"][0]["payout_settled"], 4.0)

    def test_summary_profit(self):
        h = history.load(None)
        h["picks"] = [dict(leg(cost=0.4), id="a", status="win"), dict(leg(cost=0.6), id="b", status="loss")]
        s = history.with_summaries(h)["summary"]["picks"]
        self.assertEqual((s["wins"], s["losses"]), (1, 1))
        self.assertAlmostEqual(s["profit"], 10 * 0.6 / 0.4 - 10)

    def test_log_new_dedupes(self):
        h = history.load(None)
        r = {**leg(), "p_mkt": 0.55, "url": "u", "game": "g"}
        history.log_new(h, [r], [], NOW)
        history.log_new(h, [r], [], NOW)
        self.assertEqual(len(h["picks"]), 1)


if __name__ == "__main__":
    unittest.main()
