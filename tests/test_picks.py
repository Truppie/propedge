"""Offline tests for MONEY MAKERS and the parlay builder."""
import math
import unittest

from propedge import picks


def row(player, side="YES", p=0.74, p_stat=0.76, bid=0.60, ask=0.62, game=None, **kw):
    cost = (ask if side == "YES" else 1 - bid) + 0.07 * 0.4 * 0.6
    r = {"venue": "kalshi", "league": "nba", "date": "2026-12-10", "game": game or f"G-{player}",
         "game_key": game or f"G-{player}", "player": player, "player_id": player, "stat": "pts", "line": 20.5,
         "yes_bid": bid, "yes_ask": ask, "p_over": p, "p_stat_model": p_stat, "side": side, "cost": cost,
         "edge": (p if side == "YES" else 1 - p) - cost, "games": 15, "flags": "", "team_scale": 1.0,
         "hit_l10": 0.8, "url": "u"}
    r.update(kw)
    return r


class MoneyMakerTests(unittest.TestCase):
    def test_adjusted_prob_is_halfway_to_market(self):
        r = row("a", p=0.75, p_stat=0.80)
        self.assertAlmostEqual(picks.adj_prob(r), 0.61 + 0.5 * (0.75 - 0.61))

    def test_filters(self):
        good = row("good")
        self.assertTrue(picks.mm_eligible(good))
        self.assertFalse(picks.mm_eligible(row("f", flags="news?")))
        self.assertFalse(picks.mm_eligible(row("s", p_stat=0.55)))          # stat model disagrees
        self.assertFalse(picks.mm_eligible(row("w", bid=0.50, ask=0.62)))   # wide spread
        self.assertFalse(picks.mm_eligible(row("d", p=0.95, p_stat=0.95)))  # too far from market
        self.assertFalse(picks.mm_eligible(row("h", hit_l10=0.3)))          # recent form disagrees
        self.assertFalse(picks.mm_eligible(row("n", team_scale=None)))      # no sportsbook line
        self.assertFalse(picks.mm_eligible(row("l", p=0.40, p_stat=0.40, bid=0.25, ask=0.27, hit_l10=0.5)))  # < 50%

    def test_at_most_five_and_one_per_game(self):
        rows = [row(f"p{i}", game="same" if i < 3 else None) for i in range(10)]
        mm = picks.money_makers(rows)
        self.assertLessEqual(len(mm), 5)
        self.assertEqual(sum(1 for r in mm if r["game_key"] == "same"), 1)

    def test_none_rather_than_weak(self):
        self.assertEqual(picks.money_makers([row("x", p=0.62, p_stat=0.62)]), [])


class ParlayTests(unittest.TestCase):
    def test_hits_target_and_prefers_likelier(self):
        rows = [row(f"p{i}", p=a + 0.08 + 0.01 * (i % 3), p_stat=0.95, bid=a - 0.02, ask=a)
                for i, a in enumerate([0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.42, 0.52, 0.62])]
        ps = picks.build_parlays(rows, 2.7, max_legs=4)
        self.assertTrue(ps)
        for p in ps:
            self.assertLessEqual(abs(p["payout"] / 2.7 - 1), 0.05 + 1e-9)
            self.assertAlmostEqual(p["p_hit"], math.prod(l["p_adj"] for l in p["legs"]))
            self.assertEqual(len({l["game_key"] for l in p["legs"]}), len(p["legs"]))
        self.assertGreaterEqual(ps[0]["ev"], ps[-1]["ev"] - 1e-9)

    def test_excludes_negative_and_flagged_legs(self):
        rows = [row("bad", p=0.55, p_stat=0.55), row("flag", flags="news?")] + [row(f"g{i}") for i in range(4)]
        for p in picks.build_parlays(rows, 2.7, max_legs=4):
            names = {l["player"] for l in p["legs"]}
            self.assertFalse(names & {"bad", "flag"})

    def _rows(self):
        return [row(f"p{i}", p=a + 0.08 + 0.01 * (i % 3), p_stat=0.95, bid=a - 0.02, ask=a)
                for i, a in enumerate([0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.42, 0.52, 0.62])]

    def test_locked_leg_always_included(self):
        rows = self._rows()
        lid = picks.leg_id(rows[8])
        for p in picks.build_parlays(rows, 2.7, max_legs=4, locked=[lid]):
            self.assertIn(lid, [l["id"] for l in p["legs"]])
            self.assertLessEqual(abs(p["payout"] / 2.7 - 1), 0.05 + 1e-9)

    def test_excluded_started_and_min_win(self):
        rows = self._rows()
        rows[0]["start_time"] = "2000-01-01T00:00:00+00:00"   # already started
        ex = picks.leg_id(rows[1])
        ps = picks.build_parlays(rows, 2.7, max_legs=4, excluded=[ex], min_leg_win=0.55)
        self.assertTrue(ps)
        for p in ps:
            ids = [l["id"] for l in p["legs"]]
            self.assertNotIn(picks.leg_id(rows[0]), ids)
            self.assertNotIn(ex, ids)
            self.assertTrue(all(l["p_adj"] >= 0.55 for l in p["legs"]))

    def test_alternatives_are_distinct(self):
        ps = picks.build_parlays(self._rows(), 2.7, max_legs=4, k=3)
        for i in range(len(ps)):
            for j in range(i):
                a = {l["id"] for l in ps[i]["legs"]}
                b = {l["id"] for l in ps[j]["legs"]}
                self.assertLessEqual(len(a & b), 1)

    def test_date_filter(self):
        rows = self._rows()
        for i, r in enumerate(rows):
            r["date"] = "2026-12-10" if i % 2 else "2026-12-11"
        for p in picks.build_parlays(rows, 2.7, max_legs=4, dates=["2026-12-10"]):
            self.assertTrue(all(l["date"] == "2026-12-10" for l in p["legs"]))

    def test_twelve_legs(self):
        rows = [row(f"p{i}", p=0.90, p_stat=0.95, bid=0.78, ask=0.80) for i in range(16)]
        ps = picks.build_parlays(rows, 1 / 0.8168 ** 12, max_legs=12, min_legs=12, tol=0.03)
        self.assertTrue(ps)
        self.assertEqual(len(ps[0]["legs"]), 12)

    def test_same_game_pair_uses_correlation(self):
        a = row("qb", p=0.74, p_stat=0.76, bid=0.60, ask=0.62, game="G1")
        b = row("wr", p=0.74, p_stat=0.76, bid=0.60, ask=0.62, game="G1")
        target = 1 / (a["cost"] * b["cost"])
        indep = picks.build_parlays([a, b], target, max_legs=2, tol=0.2, same_game=True, pairs={})
        key = "~".join(sorted([picks.leg_id(a), picks.leg_id(b)]))
        corr = picks.build_parlays([a, b], target, max_legs=2, tol=0.2, same_game=True, pairs={key: 0.3})
        self.assertTrue(indep and corr)
        self.assertGreater(corr[0]["p_hit"], indep[0]["p_hit"])      # positively linked legs hit together more
        self.assertLess(corr[0]["payout"], indep[0]["payout"])       # and a correlation-aware combo pays less
        self.assertTrue(corr[0]["same_game"])
        self.assertEqual(picks.build_parlays([a, b], target, max_legs=2, tol=0.2), [])  # off by default

    def test_impossible_target(self):
        self.assertEqual(picks.build_parlays([row("a"), row("b")], 50.0, max_legs=2), [])


if __name__ == "__main__":
    unittest.main()
