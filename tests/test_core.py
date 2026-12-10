"""Offline tests (no network): python -m unittest discover -s tests"""
import math
import unittest
from datetime import date
from unittest import mock

from propedge import markets, model, stats


class ModelTests(unittest.TestCase):
    def test_nb_reduces_to_poisson(self):
        lam = 2.3
        want = sum(math.exp(-lam) * lam ** k / math.factorial(k) for k in range(4))
        self.assertAlmostEqual(model.nb_cdf(3, lam, lam), want, places=9)

    def test_nb_overdispersed_is_valid_cdf(self):
        vals = [model.nb_cdf(k, 10, 30) for k in range(80)]
        self.assertTrue(all(b >= a for a, b in zip(vals, vals[1:])))
        self.assertAlmostEqual(vals[-1], 1.0, places=6)

    def test_gamma_shape1_is_exponential(self):
        for x in (0.5, 3, 12, 40):
            self.assertAlmostEqual(model.gamma_cdf(x, 1.0, 8.0), 1 - math.exp(-x / 8), places=8)

    def test_estimate_basic_and_bounds(self):
        vals = [20, 25, 30, 22, 28, 31, 19, 26, 27, 24]
        lo = model.estimate(vals, 15.5, "pts")
        mid = model.estimate(vals, 25.5, "pts")
        hi = model.estimate(vals, 40.5, "pts")
        self.assertGreater(lo.p_over, mid.p_over)
        self.assertGreater(mid.p_over, hi.p_over)
        self.assertGreaterEqual(hi.p_over, model.P_MIN)
        self.assertLessEqual(lo.p_over, model.P_MAX)

    def test_never_scored_still_has_a_chance(self):
        e = model.estimate([0.0] * 12, 0.5, "tds")
        self.assertGreater(e.p_model, 0.0)
        self.assertGreaterEqual(e.p_over, model.P_MIN)

    def test_push_on_whole_line(self):
        e = model.estimate([3, 3, 4, 2, 3, 5, 3, 1], 3, "reb")
        self.assertGreater(e.p_push, 0.1)
        self.assertLess(e.p_over + e.p_push, 1.0)

    def test_evaluate_picks_side_and_charges_fee(self):
        pk = model.evaluate(0.70, 0.50, 0.52, fee_rate=0.07)
        self.assertEqual(pk.side, "YES")
        self.assertAlmostEqual(pk.cost, 0.52 + 0.07 * 0.52 * 0.48)
        pk = model.evaluate(0.20, 0.50, 0.52, fee_rate=0.0)
        self.assertEqual(pk.side, "NO")
        self.assertAlmostEqual(pk.cost, 0.50)
        self.assertIsNone(model.evaluate(0.5, None, None))

    def test_american_odds(self):
        self.assertAlmostEqual(model.american_to_prob(-110), 110 / 210)
        self.assertAlmostEqual(model.american_to_prob(150), 0.4)


class StatsTests(unittest.TestCase):
    def test_compound_and_clock_columns(self):
        r = stats._raw_stats(["minutes", "fieldGoalsMade-fieldGoalsAttempted", "timeOnIcePerGame"],
                             ["35", "12-23", "21:30"])
        self.assertEqual(r["fieldGoalsMade"], 12)
        self.assertEqual(r["fieldGoalsAttempted"], 23)
        self.assertAlmostEqual(r["timeOnIcePerGame"], 21.5)

    def test_nba_derived(self):
        d = stats._derive("nba", {"minutes": 34, "points": 30, "totalRebounds": 13, "assists": 10,
                                  "steals": 1, "blocks": 1, "threePointFieldGoalsMade": 2})
        self.assertEqual(d["pra"], 53)
        self.assertEqual(d["td"], 1.0)
        self.assertEqual(d["dd"], 1.0)
        self.assertIsNone(stats._derive("nba", {"minutes": 0}))

    def test_nfl_anytime_td_excludes_passing(self):
        d = stats._derive("nfl", {"passingTouchdowns": 3, "rushingTouchdowns": 1})
        self.assertEqual(d["tds"], 1)

    def test_norm_name(self):
        self.assertEqual(stats.norm_name("Aaron Jones Sr."), "aaron jones")
        self.assertEqual(stats.norm_name("Luka Dončić"), "luka doncic")
        self.assertEqual(stats.norm_name("Kel'el Ware"), "kelel ware")

    def test_resolve_stat(self):
        self.assertEqual(stats.resolve_stat("nba", "3-Pointers Made"), "threes")
        self.assertEqual(stats.resolve_stat("nfl", "anytime td"), "tds")
        self.assertIsNone(stats.resolve_stat("nhl", "rebounds"))


class MarketTests(unittest.TestCase):
    def test_kalshi_ticker_date(self):
        self.assertEqual(markets._kalshi_game("KXNBAPTS-26DEC10DENGSW"), (date(2026, 12, 10), "DENGSW"))

    def test_kalshi_parse(self):
        page = {"markets": [{
            "ticker": "KXNBAPTS-99DEC10DENGSW-DENNJOKIC15-28", "event_ticker": "KXNBAPTS-99DEC10DENGSW",
            "title": "Nikola Jokic: 28+ points", "floor_strike": 27.5, "strike_type": "greater",
            "yes_bid_dollars": "0.4500", "yes_ask_dollars": "0.4800", "last_price_dollars": "0.46",
            "expected_expiration_time": "2099-12-11T06:00:00Z",
        }], "cursor": ""}
        with mock.patch.object(markets, "get_json", side_effect=lambda *a, **k: page):
            ms = markets.kalshi_markets("nba", series=["KXNBAPTS"])
        self.assertEqual(len(ms), 1)
        m = ms[0]
        self.assertEqual((m.player, m.stat, m.line, m.yes_bid, m.yes_ask), ("Nikola Jokic", "pts", 27.5, 0.45, 0.48))
        self.assertAlmostEqual(m.fee_rate, 0.07)

    def test_polymarket_parse(self):
        ev = [{"title": "Knicks vs. Hornets", "slug": "nba-nyk-cha", "markets": [
            {"id": "1", "sportsMarketType": "points", "question": "Jalen Brunson: Points O/U 25.5",
             "line": 25.5, "outcomes": '["Yes", "No"]', "bestBid": 0.56, "bestAsk": 0.63,
             "gameStartTime": "2099-12-11 00:00:00+00", "active": True, "closed": False,
             "feesEnabled": True, "feeSchedule": {"rate": 0.05, "exponent": 1}},
            {"id": "2", "sportsMarketType": "totals", "question": "Knicks vs. Hornets: O/U 206.5"},
        ]}]
        with mock.patch.object(markets, "get_json", side_effect=lambda *a, **k: ev):
            ms = markets.polymarket_markets("nba", max_pages=1)
        self.assertEqual(len(ms), 1)
        m = ms[0]
        self.assertEqual((m.player, m.stat, m.line, m.yes_bid, m.yes_ask), ("Jalen Brunson", "pts", 25.5, 0.56, 0.63))
        self.assertAlmostEqual(m.fee_rate, 0.05)


if __name__ == "__main__":
    unittest.main()
