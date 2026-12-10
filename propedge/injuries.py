"""Injury reports (ESPN) and the "teammate is out" adjustment.

* A player listed Out / Doubtful / on IR / suspended gets the `out` flag; Questionable or
  Day-To-Day gets `inj?`. Flagged rows are kept out of MONEY MAKERS and the parlay builder.
* When a key teammate is out, the player's past games WITHOUT that teammate count TEAMMATE_WEIGHT
  times in the simulation, so the projection leans on how he played in that situation.
  Walk-forward test (games where a key teammate sat; lower Brier is better):
      weight   NBA      NFL
      x1       0.2268   0.2149
      x2       0.2267   0.2123   <- used
      x3       0.2272   0.2127
      x5       0.2295   0.2171
  NHL had no markets to test on, so it's off there.
"""
from __future__ import annotations

import re
import statistics

from .http import get_json
from .stats import LEAGUES, game_log

URL = "https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/injuries"
TEAMMATE_WEIGHT = {"nba": 2.0, "nfl": 2.0}
OUT = ("out", "doubtful", "injured reserve", "suspension", "suspended", "physically unable")
QUESTIONABLE = ("questionable", "day-to-day", "probable")


def status_class(status: str | None) -> str | None:
    s = (status or "").lower()
    if any(k in s for k in OUT):
        return "out"
    if any(k in s for k in QUESTIONABLE):
        return "q"
    return None


def fetch(league: str) -> dict:
    """{athlete_id: {"name", "status", "class", "team_id"}} for a league (cached 15 minutes)."""
    if league not in ("nba", "nfl", "nhl"):
        return {}
    sport, lg = LEAGUES[league]
    try:
        data = get_json(URL.format(sport=sport, league=lg), ttl=900)
    except RuntimeError:
        return {}
    out = {}
    for team in data.get("injuries", []):
        for i in team.get("injuries", []):
            a = i.get("athlete") or {}
            pid = a.get("id")
            if not pid:
                m = re.search(r"/id/(\d+)", " ".join(l.get("href", "") for l in a.get("links", [])))
                pid = m.group(1) if m else None
            cls = status_class(i.get("status"))
            if pid and cls:
                out[str(pid)] = {"name": a.get("displayName", ""), "status": i.get("status"), "class": cls,
                                 "team_id": str(team.get("id"))}
    return out


def _key_role(league: str, games) -> bool:
    if len(games) < 3:
        return False
    m = lambda k: statistics.mean(g.stats.get(k, 0) for g in games)  # noqa: E731
    if league == "nba":
        return m("min") >= 24
    if league == "nfl":
        return m("targets") + m("rush_att") >= 7 or m("pass_att") >= 20
    return False


def teammate_weights(league: str, games, injuries: dict, player_id: str) -> tuple[list[float] | None, list[str]]:
    """Per-game weights for `games` given which key teammates are out now, and notes."""
    k = TEAMMATE_WEIGHT.get(league)
    if not k or not games:
        return None, []
    team = games[-1].team_id
    mates = [(pid, inf) for pid, inf in injuries.items()
             if inf["class"] == "out" and inf["team_id"] == team and pid != str(player_id)]
    absent, names = [], []
    for pid, inf in mates:
        try:
            tl = game_log(pid, league)
        except RuntimeError:
            continue
        played = {g.event_id for g in tl}
        # only teammates with a real role who played alongside him this season
        if _key_role(league, tl) and any(g.event_id in played for g in games):
            absent.append(played)
            names.append(inf["name"])
    if not absent:
        return None, []
    without = [all(g.event_id not in p for p in absent) for g in games]
    n_without = sum(without)
    note = f"without {', '.join(names)} (out)" + (f": {n_without} past games without, weighted ×{k:g}" if n_without else
                                                  ": no past games without them")
    if not n_without:
        return None, [note]
    return [k if x else 1.0 for x in without], [note]
