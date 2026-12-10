"""Offline tests for the simulation and game-context parsing."""
import unittest
from datetime import datetime, timedelta

import numpy as np

from propedge import context, sim
from propedge.context import Context
from propedge.stats import Game


def _games(league, rows, team_pts=110.0, opp_pts=108.0):
    t0 = datetime(2026, 10, 20)
    return [Game(event_id=str(i), date=t0 + timedelta(days=2 * i), opponent="OPP", home=i % 2 == 0,
                 result="W", season_type="regular", stats=r, team_id="1", team_pts=team_pts, opp_pts=opp_pts)
            for i, r in enumerate(rows)]


def _nba_rows(n=20, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for _ in range(n):
        m = float(rng.normal(34, 3))
        fg3 = float(rng.poisson(2.5))
        fg2 = float(rng.poisson(7))
        ftm = float(rng.poisson(5))
        reb, ast, stl, blk = (float(rng.poisson(x)) for x in (7, 6, 1, 0.5))
        rows.append({"min": m, "pts": 2 * fg2 + 3 * fg3 + ftm, "fgm": fg2 + fg3, "threes": fg3, "ftm": ftm,
                     "reb": reb, "ast": ast, "stl": stl, "blk": blk, "tov": 2.0})
    return rows


class SimTests(unittest.TestCase):
    def test_nba_neutral_matches_season(self):
        g = _games("nba", _nba_rows())
        r = sim.simulate(g, "nba", None, n_sims=20000, half_life=0)
        season = np.mean([x.stats["pts"] for x in g])
        self.assertAlmostEqual(r.samples["pts"].mean(), season, delta=0.08 * season)
        np.testing.assert_array_equal(r.samples["pra"], r.samples["pts"] + r.samples["reb"] + r.samples["ast"])

    def test_nba_context_moves_projection(self):
        g = _games("nba", _nba_rows())
        hi = Context(has_line=True, team_total=126.5, opp_total=104.5, exp_margin=22, total=231)
        lo = Context(has_line=True, team_total=99.0, opp_total=101.0, exp_margin=-2, total=200)
        r_hi = sim.simulate(g, "nba", hi, n_sims=20000)
        r_lo = sim.simulate(g, "nba", lo, n_sims=20000)
        self.assertGreater(r_hi.scale, 1.1)
        self.assertLess(r_lo.scale, 0.95)
        # high-total game: more scoring per minute, but a +22 blowout costs a starter minutes
        self.assertLess(r_hi.samples["min"].mean(), r_lo.samples["min"].mean())

    def test_nfl_receiver_consistency(self):
        rows = [{"targets": 9.0, "rec": 6.0, "rec_yds": 80.0, "rec_td": float(i % 3 == 0), "long_rec": 25.0,
                 "rush_att": 0.0, "rush_yds": 0.0, "rush_td": 0.0} for i in range(12)]
        r = sim.simulate(_games("nfl", rows, 24, 20), "nfl", None, n_sims=5000)
        s = r.samples
        self.assertTrue(np.all(s["rec"] <= s["targets"]))
        self.assertTrue(np.all(s["long_rec"] <= s["rec_yds"] + 1))
        np.testing.assert_array_equal(s["tds"], s["rush_td"] + s["rec_td"])
        self.assertAlmostEqual(s["rec_yds"].mean(), 80, delta=10)

    def test_nhl_goals_from_shots_and_goalie(self):
        rows = [{"toi": 20.0, "sog": 3.0, "goals": float(i % 3 == 0), "ast": 1.0} for i in range(20)]
        s = sim.simulate(_games("nhl", rows, 3, 3), "nhl", None, n_sims=5000).samples
        self.assertTrue(np.all(s["goals"] <= s["sog"]))
        rows = [{"sa": 30.0, "saves": 27.0, "ga": 3.0, "toi": 60.0} for _ in range(15)]
        s = sim.simulate(_games("nhl", rows, 3, 3), "nhl", None, n_sims=5000).samples
        self.assertTrue(np.all(s["saves"] <= s["sa"]))
        self.assertAlmostEqual(s["saves"].mean(), 27, delta=2)

    def test_prob_over_monotone(self):
        r = sim.simulate(_games("nba", _nba_rows()), "nba", None, n_sims=10000)
        ps = [r.prob_over("pts", x)[0] for x in (10.5, 20.5, 30.5, 45.5)]
        self.assertEqual(ps, sorted(ps, reverse=True))


class ContextTests(unittest.TestCase):
    def _comp(self, details, spread, ou, home_id="30", away_id="18"):
        return {"competitors": [
            {"homeAway": "home", "team": {"id": home_id, "abbreviation": "CHA"}},
            {"homeAway": "away", "team": {"id": away_id, "abbreviation": "NY"}}],
            "odds": [{"details": details, "spread": spread, "overUnder": ou, "provider": {"name": "DK"}}]}

    def test_nba_spread_is_home_relative(self):
        comp = self._comp("NY -4.5", 4.5, 208.5)
        away = context._parse("nba", comp, "18", None)
        home = context._parse("nba", comp, "30", None)
        self.assertAlmostEqual(away.exp_margin, 4.5)
        self.assertAlmostEqual(away.team_total, 106.5)
        self.assertAlmostEqual(home.team_total, 102.0)
        self.assertFalse(home.home is False)

    def test_nhl_moneyline_margin(self):
        comp = self._comp("NY -150", -1.5, 6.5)
        fav = context._parse("nhl", comp, "18", None)
        dog = context._parse("nhl", comp, "30", None)
        self.assertGreater(fav.exp_margin, 0)
        self.assertAlmostEqual(fav.exp_margin, -dog.exp_margin)
        self.assertAlmostEqual(fav.team_total + fav.opp_total, 6.5)

    def test_no_odds(self):
        comp = self._comp("", None, None)
        comp["odds"] = []
        c = context._parse("nba", comp, "18", None)
        self.assertFalse(c.has_line)
        self.assertEqual(c.opponent, "CHA")


if __name__ == "__main__":
    unittest.main()
