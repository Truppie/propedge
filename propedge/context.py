"""Pregame context for one team's game: opponent, home/away and the betting line.

From ESPN's public scoreboard, which carries a sportsbook (DraftKings) total and
spread for upcoming games. The line gives the simulation an implied team total
(how much this team is expected to score) and an expected margin (game script,
blowout risk), which a season stat log cannot know.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import NormalDist

from .http import get_json
from .stats import LEAGUES

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard"

# Typical SD of the final margin around the closing spread (points / goals).
MARGIN_SD = {"nba": 12.0, "nfl": 13.5, "nhl": 2.3, "cfb": 15.5}


@dataclass
class Context:
    has_line: bool
    opponent: str = "?"
    home: bool | None = None
    game_date: date | None = None
    team_total: float | None = None      # implied points/goals for the player's team
    opp_total: float | None = None
    exp_margin: float = 0.0              # player's team minus opponent, expected
    total: float | None = None
    details: str = ""                    # e.g. "NY -4.5, O/U 208.5 (DraftKings)"
    city: str | None = None              # stadium (for weather)
    state: str | None = None
    indoor: bool | None = None
    start: object = None                 # kickoff (datetime, UTC)


def _scoreboard(league: str, d: date) -> list[dict]:
    sport, lg = LEAGUES[league]
    params = {"dates": d.strftime("%Y%m%d")}
    if league == "cfb":
        params.update(groups=80, limit=400)   # all FBS games, not just the featured ones
    data = get_json(SCOREBOARD.format(sport=sport, league=lg), params, ttl=600)
    return data.get("events", []) or []


def _parse(league: str, comp: dict, team_id: str, d: date) -> Context | None:
    teams = comp.get("competitors", [])
    me = next((t for t in teams if str(t.get("team", {}).get("id")) == team_id), None)
    if me is None:
        return None
    opp = next((t for t in teams if t is not me), {})
    ctx = Context(has_line=False, opponent=opp.get("team", {}).get("abbreviation", "?"),
                  home=me.get("homeAway") == "home", game_date=d)
    venue = comp.get("venue") or {}
    addr = venue.get("address") or {}
    ctx.city, ctx.state, ctx.indoor = addr.get("city"), addr.get("state"), venue.get("indoor")
    try:
        from datetime import datetime as _dt
        ctx.start = _dt.fromisoformat(str(comp.get("date", "")).replace("Z", "+00:00"))
    except ValueError:
        ctx.start = None
    odds = (comp.get("odds") or [None])[0]
    if not odds or odds.get("overUnder") is None:
        return ctx
    total = float(odds["overUnder"])
    details = str(odds.get("details") or "")
    provider = (odds.get("provider") or {}).get("name", "")
    if league in ("nba", "nfl", "cfb"):
        home_spread = odds.get("spread")
        if home_spread is None:
            return ctx
        my_spread = float(home_spread) if ctx.home else -float(home_spread)
        margin = -my_spread
    else:
        # NHL: details is the favourite's moneyline, e.g. "EDM -118". Convert win prob -> goal margin.
        m = re.match(r"^\s*(\S+)\s+([+-]\d+)\s*$", details)
        if not m:
            return ctx
        ml = float(m.group(2))
        p_fav = 100 / (ml + 100) if ml > 0 else -ml / (-ml + 100)
        fav_margin = NormalDist().inv_cdf(min(max(p_fav, 0.01), 0.99)) * MARGIN_SD["nhl"]
        my_abbr = me.get("team", {}).get("abbreviation", "")
        margin = fav_margin if m.group(1) == my_abbr else -fav_margin
    ctx.has_line = True
    ctx.total = total
    ctx.exp_margin = margin
    ctx.team_total = (total + margin) / 2
    ctx.opp_total = (total - margin) / 2
    ctx.details = f"{details}, O/U {total:g}" + (f" ({provider})" if provider else "")
    return ctx


def game_context(league: str, team_id: str, game_date: date | None = None, days_ahead: int = 7) -> Context:
    """Context for the team's game on game_date, or its next game within days_ahead days."""
    if not team_id:
        return Context(has_line=False)
    start = game_date or date.today()
    span = [start] if game_date else [start + timedelta(days=i) for i in range(days_ahead + 1)]
    for d in span:
        try:
            events = _scoreboard(league, d)
        except RuntimeError:
            continue
        for e in events:
            for comp in e.get("competitions", []):
                state = (comp.get("status") or {}).get("type", {}).get("state")
                if not game_date and state == "post":
                    continue
                ctx = _parse(league, comp, team_id, d)
                if ctx:
                    return ctx
    return Context(has_line=False, game_date=game_date)
