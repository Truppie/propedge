"""Situational adjustments learned from league-wide game logs: rest and opponent defense.

Both are learned each run from the game logs of every player on the board (hundreds per league),
as ratios to each player's own average, and shrunk toward 1 (no effect) when the sample is small.
They become multipliers on simulation components (see sim.simulate's `adj`).

Rest:     back-to-backs (NBA, NHL) and short weeks (NFL) vs. normal rest.
Defense:  how much an opponent allows to a position group (guards / wings / centres, QB / RB / WR / TE,
          forwards / defence / goalies) relative to those players' usual output.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from .http import get_json
from .stats import LEAGUES

ATHLETE_URL = "https://site.web.api.espn.com/apis/common/v3/sports/{sport}/{league}/athletes/{pid}"

POS_GROUP = {
    "nba": {"PG": "G", "SG": "G", "G": "G", "SF": "F", "PF": "F", "F": "F", "C": "C"},
    "nfl": {"QB": "QB", "RB": "RB", "FB": "RB", "WR": "WR", "TE": "TE"},
    "nhl": {"C": "F", "LW": "F", "RW": "F", "F": "F", "W": "F", "D": "D", "G": "G"},
}
STATS = {
    "nba": ["min", "pts", "reb", "ast", "threes"],
    "nfl": ["pass_att", "pass_yds", "rush_att", "rush_yds", "targets", "rec_yds"],
    "nhl": ["toi", "sog", "pts", "sa"],
}
REST_PRIOR = 150     # player-games of "no effect" mixed into each rest factor
DEF_PRIOR = 40       # player-games of "no effect" mixed into each opponent factor
CLIP = (0.8, 1.25)   # keep any single factor modest

# Switched on only where a walk-forward backtest improved (`python -m propedge adjust-check`):
#   rest     NBA 0.2299 -> 0.2297, NHL 0.2238 -> 0.2236 on non-normal-rest games; NFL got worse (0.2262 -> 0.2282)
#   defense  worse in every league (NBA 0.2293 -> 0.2301, NHL 0.2287 -> 0.2294, NFL neutral overall, worse on a subset)
USE_REST = {"nba": True, "nhl": True, "nfl": False}
USE_DEFENSE = {"nba": False, "nhl": False, "nfl": False}


def position(player_id: str, league: str) -> str | None:
    """Position group for a player (cached for a week)."""
    if league not in POS_GROUP or str(player_id).startswith("team-"):
        return None
    sport, lg = LEAGUES[league]
    try:
        a = get_json(ATHLETE_URL.format(sport=sport, league=lg, pid=player_id), ttl=7 * 86400).get("athlete", {})
    except RuntimeError:
        return None
    return POS_GROUP[league].get((a.get("position") or {}).get("abbreviation", ""))


def _us(dt) -> date:
    return (dt - timedelta(hours=5)).date()


def rest_bucket(league: str, days: int | None) -> str | None:
    if days is None:
        return None
    if league in ("nba", "nhl"):
        return "b2b" if days <= 1 else ("rested" if days >= 3 else "normal")
    if league == "nfl":
        return "short" if days <= 5 else ("long" if days >= 10 else "normal")
    return None


def _means(games, stats):
    out = {}
    for st in stats:
        xs = [g.stats[st] for g in games if st in g.stats and g.season_type != "prev"]
        m = sum(xs) / len(xs) if xs else 0.0
        if m > 0:
            out[st] = m
    return out


def _shrink(total, count, prior):
    f = (total + prior) / (count + prior)
    return min(max(f, CLIP[0]), CLIP[1])


def learn_rest(logs: list, league: str, cutoff: date | None = None) -> dict:
    """{bucket: {stat: factor}} from [(games, position)] for one league."""
    stats = STATS.get(league, [])
    acc = defaultdict(lambda: [0.0, 0])
    for games, _pos in logs:
        cur = [g for g in games if g.season_type != "prev" and (cutoff is None or _us(g.date) < cutoff)]
        means = _means(cur, stats)
        for prev, g in zip(cur, cur[1:]):
            b = rest_bucket(league, (_us(g.date) - _us(prev.date)).days)
            if b is None:
                continue
            for st, m in means.items():
                if st in g.stats:
                    a = acc[(b, st)]
                    a[0] += g.stats[st] / m
                    a[1] += 1
    out = defaultdict(dict)
    for (b, st), (tot, n) in acc.items():
        out[b][st] = _shrink(tot, n, REST_PRIOR)
    return dict(out)


def learn_defense(logs: list, league: str, cutoff: date | None = None) -> dict:
    """{(opponent, position group): {stat: factor}} from [(games, position)] for one league."""
    stats = STATS.get(league, [])
    acc = defaultdict(lambda: [0.0, 0])
    for games, pos in logs:
        if not pos:
            continue
        cur = [g for g in games if g.season_type != "prev" and (cutoff is None or _us(g.date) < cutoff)]
        means = _means(cur, stats)
        for g in cur:
            for st, m in means.items():
                if st in g.stats:
                    a = acc[(g.opponent, pos, st)]
                    a[0] += g.stats[st] / m
                    a[1] += 1
    out = defaultdict(dict)
    for (opp, pos, st), (tot, n) in acc.items():
        out[(opp, pos)][st] = _shrink(tot, n, DEF_PRIOR)
    return dict(out)


def components(league: str, f: dict) -> dict:
    """Turn stat-level factors into simulation-component multipliers."""
    g = lambda k: f.get(k, 1.0)  # noqa: E731
    if league == "nba":
        m = g("min")
        return {"min": m, "fg2": g("pts") / m, "ftm": g("pts") / m, "fg3": g("threes") / m,
                "reb": g("reb") / m, "ast": g("ast") / m}
    if league == "nhl":
        t = g("toi")
        return {"toi": t, "sog": g("sog") / t, "ast": g("pts") / t, "sa": g("sa")}
    if league == "nfl":
        return {"pass_att": g("pass_att"), "pass_ypc": g("pass_yds") / g("pass_att"),
                "rush_att": g("rush_att"), "rush_ypc": g("rush_yds") / g("rush_att"),
                "targets": g("targets"), "rec_ypc": g("rec_yds") / g("targets")}
    return {}


def combine(*adjs: dict) -> dict:
    out = {}
    for a in adjs:
        for k, v in (a or {}).items():
            out[k] = out.get(k, 1.0) * v
    return out


def for_player(league: str, games, pos: str | None, opponent: str | None, game_day: date | None,
               rest: dict | None, defense: dict | None) -> tuple[dict, list[str]]:
    """Component multipliers for a player's upcoming game, plus short notes on what applied."""
    adjs, notes = [], []
    if rest and USE_REST.get(league) and games and game_day:
        cur = [g for g in games if g.season_type != "prev"]
        if cur:
            b = rest_bucket(league, (game_day - _us(cur[-1].date)).days)
            if b and b != "normal" and b in rest:
                adjs.append(components(league, rest[b]))
                notes.append({"b2b": "back-to-back", "rested": "3+ days rest", "short": "short week",
                              "long": "extra rest"}[b])
    if defense and USE_DEFENSE.get(league) and pos and opponent and (opponent, pos) in defense:
        f = defense[(opponent, pos)]
        adjs.append(components(league, f))
        key = {"nba": "pts", "nfl": "rec_yds" if pos in ("WR", "TE") else ("rush_yds" if pos == "RB" else "pass_yds"),
               "nhl": "sa" if pos == "G" else "sog"}.get(league)
        if key in f and abs(f[key] - 1) >= 0.05:
            notes.append(f"{opponent} allows {100 * (f[key] - 1):+.0f}% {key.replace('_', ' ')} to {pos}s")
    return combine(*adjs), notes
