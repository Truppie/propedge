"""Offline tests for college football team props."""
import unittest
from datetime import datetime, timedelta
from unittest import mock

import numpy as np

from propedge import markets, sim, teams
from propedge.context import Context
from propedge.stats import Game, resolve_stat


def team_games(n=10, pts=30.0, rush=180.0):
    t0 = datetime(2026, 9, 5)
    rng = np.random.default_rng(1)
    out = []
    for i in range(n):
        rtd, ctd = float(rng.poisson(2)), float(rng.poisson(1.5))
        out.append(Game(event_id=str(i), date=t0 + timedelta(days=7 * i), opponent="OPP", home=i % 2 == 0,
                        result="W", season_type="regular", team_id="99", team_abbr="ME", team_pts=pts, opp_pts=20.0,
                        stats={"team_pts": pts + rng.normal(0, 8), "team_rush_yds": rush + rng.normal(0, 60),
                               "team_pass_yds": 220.0, "team_yds": 400.0, "team_rush_att": 38.0, "team_rec": 19.0,
                               "team_td": rtd + ctd + (1.0 if i == 3 else 0.0), "team_rush_td": rtd, "team_rec_td": ctd,
                               "team_fg": 1.0, "team_to": 1.0, "team_def_int": 0.5, "line_team_total": pts}))
    return out


class CfbTests(unittest.TestCase):
    def test_kalshi_team_titles(self):
        page = {"markets": [
            {"ticker": "A", "event_ticker": "KXNCAAFTEAMTOTAL-99DEC12NAVYARMY", "title": "Navy over 6.5 points scored",
             "floor_strike": 6.5, "strike_type": "greater", "yes_bid_dollars": "0.91", "yes_ask_dollars": "0.96",
             "expected_expiration_time": "2099-12-12T23:00:00Z"},
            {"ticker": "B", "event_ticker": "KXNCAAFTEAMRSHYDS-99DEC05TEXUGA", "title": "Texas: 50+ rushing yards",
             "floor_strike": 49.5, "strike_type": "greater", "yes_bid_dollars": "0.80", "yes_ask_dollars": "0.84",
             "expected_expiration_time": "2099-12-06T00:00:00Z"}], "cursor": ""}
        with mock.patch.object(markets, "get_json", side_effect=lambda *a, **k: page):
            ms = markets.kalshi_markets("cfb", series=["KXNCAAFTEAMTOTAL"])
        self.assertEqual([(m.player, m.stat, m.line) for m in ms], [("Navy", "team_pts", 6.5), ("Texas", "team_pts", 49.5)])

    def test_team_sim_consistent_and_follows_line(self):
        g = team_games()
        hi = sim.simulate(g, "cfb", Context(has_line=True, team_total=38.0, opp_total=17.0, exp_margin=21.0, total=55.0))
        lo = sim.simulate(g, "cfb", Context(has_line=True, team_total=20.0, opp_total=24.0, exp_margin=-4.0, total=44.0))
        s = hi.samples
        self.assertAlmostEqual(s["team_pts"].mean(), 38.0, delta=0.5)        # points centred on the implied total
        self.assertTrue(np.all(s["team_td"] >= s["team_rush_td"] + s["team_rec_td"]))
        self.assertGreater(s["team_rush_yds"].mean(), lo.samples["team_rush_yds"].mean())  # bigger favourite runs more
        self.assertGreater(hi.scale, 1.2)

    def test_stat_names(self):
        self.assertEqual(resolve_stat("cfb", "points scored"), "team_pts")
        self.assertEqual(resolve_stat("cfb", "receiving yards"), "rec_yds")   # player props use NFL names

    def test_find_team_variants(self):
        fake = [{"id": "194", "location": "Ohio State", "displayName": "Ohio State Buckeyes", "shortDisplayName": "Ohio State",
                 "nickname": "Ohio State", "abbreviation": "OSU"},
                {"id": "2390", "location": "Miami", "displayName": "Miami Hurricanes", "shortDisplayName": "Miami",
                 "nickname": "Miami", "abbreviation": "MIA"},
                {"id": "193", "location": "Miami (OH)", "displayName": "Miami (OH) RedHawks", "shortDisplayName": "Miami (OH)",
                 "nickname": "Miami (OH)", "abbreviation": "M-OH"}]
        with mock.patch.object(teams, "_teams", return_value=fake):
            self.assertEqual(teams.find_team("Ohio St.").id, "team-194")
            self.assertEqual(teams.find_team("Miami (FL)").id, "team-2390")
            self.assertEqual(teams.find_team("Miami (OH)").id, "team-193")
            self.assertIsNone(teams.find_team("Nowhere Tech"))


if __name__ == "__main__":
    unittest.main()
