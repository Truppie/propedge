"""Player lookup and per-game stat logs from ESPN's public site API (NFL, NBA, NHL)."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime

from .http import get_json

LEAGUES = {
    "nba": ("basketball", "nba"),
    "nfl": ("football", "nfl"),
    "nhl": ("hockey", "nhl"),
    "cfb": ("football", "college-football"),
}

SEARCH_URL = "https://site.web.api.espn.com/apis/common/v3/search"
GAMELOG_URL = "https://site.web.api.espn.com/apis/common/v3/sports/{sport}/{league}/athletes/{pid}/gamelog"

# Canonical stat keys per league, with a human label. These are what lines are evaluated against.
STATS = {
    "nba": {
        "pts": "Points", "reb": "Rebounds", "ast": "Assists", "threes": "3-pointers made",
        "stl": "Steals", "blk": "Blocks", "tov": "Turnovers", "ftm": "Free throws made",
        "pra": "Pts+Reb+Ast", "pr": "Pts+Reb", "pa": "Pts+Ast", "ra": "Reb+Ast",
        "stocks": "Steals+Blocks", "dd": "Double-double (1/0)", "td": "Triple-double (1/0)",
        "min": "Minutes",
    },
    "nfl": {
        "pass_yds": "Passing yards", "pass_td": "Passing TDs", "pass_att": "Pass attempts",
        "pass_cmp": "Completions", "ints": "Interceptions thrown",
        "rush_yds": "Rushing yards", "rush_att": "Rush attempts", "rush_td": "Rushing TDs",
        "rec": "Receptions", "targets": "Targets", "rec_yds": "Receiving yards", "rec_td": "Receiving TDs",
        "rr_yds": "Rush+Rec yards", "tds": "Rush+Rec TDs (anytime TD)", "long_rec": "Longest reception",
    },
    "nhl": {
        "goals": "Goals", "ast": "Assists", "pts": "Points", "sog": "Shots on goal",
        "ppp": "Power-play points", "toi": "Time on ice (min)",
        "saves": "Saves (goalie)", "ga": "Goals against (goalie)", "sa": "Shots against (goalie)",
    },
}

# College football: Kalshi lists team props (see teams.py); player props use the NFL stat set.
STATS["cfb"] = {
    "team_pts": "Team points", "team_rush_yds": "Team rushing yards", "team_pass_yds": "Team passing yards",
    "team_yds": "Team total yards", "team_rush_att": "Team rushing attempts", "team_rec": "Team receptions",
    "team_td": "Team touchdowns", "team_rush_td": "Team rushing TDs", "team_rec_td": "Team receiving TDs",
    "team_fg": "Team field goals", "team_to": "Team turnovers", "team_def_int": "Team defensive interceptions",
    **STATS["nfl"],
}

# Friendly names a user (or a market title) might use -> canonical key, per league.
ALIASES = {
    "nba": {
        "points": "pts", "pts": "pts", "rebounds": "reb", "reb": "reb", "assists": "ast", "ast": "ast",
        "threes": "threes", "3pt": "threes", "3pm": "threes", "3-pointers made": "threes", "3-pointers": "threes",
        "steals": "stl", "stl": "stl", "blocks": "blk", "blk": "blk", "turnovers": "tov", "tov": "tov",
        "free throws made": "ftm", "ftm": "ftm",
        "pra": "pra", "pts+reb+ast": "pra", "points rebounds assists": "pra",
        "combined points, rebounds, and assists": "pra", "pr": "pr", "pts+reb": "pr", "pa": "pa",
        "pts+ast": "pa", "ra": "ra", "reb+ast": "ra", "stocks": "stocks", "steals+blocks": "stocks",
        "combined steals and blocks": "stocks", "double double": "dd", "dd": "dd",
        "triple double": "td", "td": "td", "minutes": "min", "min": "min",
    },
    "nfl": {
        "passing yards": "pass_yds", "pass_yds": "pass_yds", "pass yds": "pass_yds",
        "passing touchdowns": "pass_td", "pass_td": "pass_td", "passing tds": "pass_td",
        "passing attempts": "pass_att", "pass_att": "pass_att", "completions": "pass_cmp", "pass_cmp": "pass_cmp",
        "interceptions": "ints", "ints": "ints",
        "rushing yards": "rush_yds", "rush_yds": "rush_yds", "rushing attempts": "rush_att", "rush_att": "rush_att",
        "rushing touchdowns": "rush_td", "rush_td": "rush_td",
        "receptions": "rec", "rec": "rec", "targets": "targets",
        "receiving yards": "rec_yds", "rec_yds": "rec_yds", "receiving touchdowns": "rec_td", "rec_td": "rec_td",
        "rushing + receiving yards": "rr_yds", "rush+rec yards": "rr_yds", "rr_yds": "rr_yds",
        "touchdowns": "tds", "tds": "tds", "anytime td": "tds", "anytime touchdown": "tds",
        "longest reception": "long_rec", "long_rec": "long_rec",
    },
    "nhl": {
        "goals": "goals", "g": "goals", "assists": "ast", "ast": "ast", "a": "ast", "points": "pts", "pts": "pts",
        "shots": "sog", "shots on goal": "sog", "sog": "sog", "power play points": "ppp", "ppp": "ppp",
        "saves": "saves", "goalie saves": "saves", "goals against": "ga", "ga": "ga", "shots against": "sa",
        "toi": "toi", "time on ice": "toi",
    },
}


ALIASES["cfb"] = {
    **ALIASES["nfl"],
    "team points": "team_pts", "points scored": "team_pts", "team rushing yards": "team_rush_yds",
    "team passing yards": "team_pass_yds", "team receiving yards": "team_pass_yds", "team total yards": "team_yds",
    "team rushing attempts": "team_rush_att", "team receptions": "team_rec", "team touchdowns": "team_td",
    "team rushing touchdowns": "team_rush_td", "team receiving touchdowns": "team_rec_td",
    "team field goals": "team_fg", "team turnovers": "team_to", "team interceptions": "team_def_int",
}


def resolve_stat(league: str, name: str) -> str | None:
    n = name.strip().lower()
    if n in STATS[league]:
        return n
    return ALIASES[league].get(n)


@dataclass
class Player:
    id: str
    name: str
    league: str


@dataclass
class Game:
    event_id: str
    date: datetime
    opponent: str
    home: bool
    result: str
    season_type: str
    stats: dict = field(default_factory=dict)
    team_id: str = ""
    team_abbr: str = ""
    team_pts: float | None = None   # this player's team score in the game
    opp_pts: float | None = None


_SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv|v)\b\.?")


def norm_name(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = s.replace(".", "").replace("'", "").replace("’", "")
    s = _SUFFIX.sub("", s)
    s = re.sub(r"[^a-z ]+", " ", s)
    return " ".join(s.split())


def search_players(name: str, league: str) -> list[Player]:
    sport, lg = LEAGUES[league]
    data = get_json(SEARCH_URL, {"query": name, "limit": 10, "type": "player", "sport": sport},
                    ttl=7 * 86400)
    out = []
    for it in data.get("items", []):
        if it.get("league") == lg and it.get("type") == "player":
            out.append(Player(id=str(it["id"]), name=it["displayName"], league=league))
    return out


def find_player(name: str, league: str) -> Player | None:
    """Best ESPN match for a name, or None if no confident match."""
    target = norm_name(name)
    cands = search_players(name, league)
    if not cands:
        # Retry without suffixes / punctuation (e.g. "Aaron Jones Sr." -> "aaron jones").
        if target and target != name.lower():
            cands = search_players(target, league)
    if not cands:
        return None
    for c in cands:
        if norm_name(c.name) == target:
            return c
    # Same last name and first initial is good enough (e.g. "Cam" vs "Cameron").
    tparts = target.split()
    for c in cands:
        cparts = norm_name(c.name).split()
        if tparts and cparts and tparts[-1] == cparts[-1] and tparts[0][:1] == cparts[0][:1]:
            return c
    # A bare last name typed by the user ("Vasilevskiy") matches if it is unambiguous.
    if len(tparts) == 1:
        hits = [c for c in cands if norm_name(c.name).split()[-1:] == tparts]
        if len(hits) == 1:
            return hits[0]
    return None


def _num(v: str):
    if v is None:
        return None
    v = str(v).strip()
    if v in ("", "-", "--"):
        return None
    if ":" in v:  # mm:ss
        m, s = v.split(":", 1)
        try:
            return int(m) + int(s) / 60
        except ValueError:
            return None
    try:
        return float(v)
    except ValueError:
        return None


def _raw_stats(names: list[str], values: list[str]) -> dict:
    out = {}
    for n, v in zip(names, values):
        if "-" in n and isinstance(v, str) and "-" in v.lstrip("-"):
            # compound column such as "fieldGoalsMade-fieldGoalsAttempted" = "12-23"
            a, b = n.split("-", 1)
            va, vb = v.split("-", 1)
            out[a], out[b] = _num(va), _num(vb)
        else:
            out[n] = _num(v)
    return out


def _derive(league: str, r: dict) -> dict | None:
    """Map ESPN column names to canonical stat keys. Returns None for a game to ignore (DNP)."""
    g = lambda k: r.get(k) or 0.0  # noqa: E731
    if league == "nba":
        if not r.get("minutes"):
            return None
        pts, reb, ast, stl, blk = g("points"), g("totalRebounds"), g("assists"), g("steals"), g("blocks")
        tens = sum(1 for x in (pts, reb, ast, stl, blk) if x >= 10)
        return {
            "min": g("minutes"), "pts": pts, "reb": reb, "ast": ast, "stl": stl, "blk": blk,
            "tov": g("turnovers"), "threes": g("threePointFieldGoalsMade"), "ftm": g("freeThrowsMade"),
            "fgm": g("fieldGoalsMade"), "fga": g("fieldGoalsAttempted"),
            "pra": pts + reb + ast, "pr": pts + reb, "pa": pts + ast, "ra": reb + ast,
            "stocks": stl + blk, "dd": 1.0 if tens >= 2 else 0.0, "td": 1.0 if tens >= 3 else 0.0,
        }
    if league in ("nfl", "cfb"):
        d = {
            "pass_cmp": g("completions"), "pass_att": g("passingAttempts"), "pass_yds": g("passingYards"),
            "pass_td": g("passingTouchdowns"), "ints": g("interceptions"),
            "rush_att": g("rushingAttempts"), "rush_yds": g("rushingYards"), "rush_td": g("rushingTouchdowns"),
            "rec": g("receptions"), "targets": g("receivingTargets"), "rec_yds": g("receivingYards"),
            "rec_td": g("receivingTouchdowns"), "long_rec": g("longReception"),
        }
        d["rr_yds"] = d["rush_yds"] + d["rec_yds"]
        d["tds"] = d["rush_td"] + d["rec_td"]
        return d
    if league == "nhl":
        if "saves" in r or "goalsAgainst" in r:  # goalie log
            if r.get("gameStarted") == 0:
                return None  # relief appearance: props are priced for starters
            return {"saves": g("saves"), "ga": g("goalsAgainst"), "sa": g("shotsAgainst"),
                    "toi": g("timeOnIcePerGame")}
        return {
            "goals": g("goals"), "ast": g("assists"), "pts": g("points"), "sog": g("shotsTotal"),
            "ppp": g("powerPlayGoals") + g("powerPlayAssists"), "toi": g("timeOnIcePerGame"),
        }
    raise ValueError(league)


def game_log(player_id: str, league: str, season: int | None = None,
             include_postseason: bool = False, ttl: float = 3 * 3600) -> list[Game]:
    """All regular-season (and optionally postseason) games for a season, oldest first.

    season=None means ESPN's current season for that league.
    """
    sport, lg = LEAGUES[league]
    params = {"season": season} if season else None
    data = get_json(GAMELOG_URL.format(sport=sport, league=lg, pid=player_id), params, ttl=ttl)
    names = data.get("names") or []
    meta = data.get("events") or {}
    games: dict[str, Game] = {}
    for st in data.get("seasonTypes", []):
        label = st.get("displayName", "")
        if "Regular Season" in label:
            stype = "regular"
        elif "Postseason" in label and include_postseason:
            stype = "post"
        else:
            continue
        for cat in st.get("categories", []):
            for ev in cat.get("events", []):
                eid = str(ev.get("eventId"))
                if eid in games:
                    continue
                derived = _derive(league, _raw_stats(names, ev.get("stats", [])))
                if derived is None:
                    continue
                m = meta.get(eid, {})
                try:
                    dt = datetime.fromisoformat(m.get("gameDate", "").replace("Z", "+00:00"))
                except ValueError:
                    continue
                home = m.get("atVs") == "vs"
                hs, as_ = _num(m.get("homeTeamScore")), _num(m.get("awayTeamScore"))
                games[eid] = Game(
                    event_id=eid, date=dt,
                    opponent=(m.get("opponent") or {}).get("abbreviation", "?"),
                    home=home, result=m.get("gameResult", ""),
                    season_type=stype, stats=derived,
                    team_id=str((m.get("team") or {}).get("id", "")),
                    team_abbr=(m.get("team") or {}).get("abbreviation", ""),
                    team_pts=hs if home else as_, opp_pts=as_ if home else hs,
                )
    return sorted(games.values(), key=lambda x: x.date)



def current_season(player_id: str, league: str, ttl: float = 3 * 3600) -> int | None:
    """ESPN's current season number for this player's league (from the game log's season filter)."""
    sport, lg = LEAGUES[league]
    data = get_json(GAMELOG_URL.format(sport=sport, league=lg, pid=player_id), None, ttl=ttl)
    for f in data.get("filters", []):
        if f.get("name") == "season":
            try:
                return int(f.get("value"))
            except (TypeError, ValueError):
                return None
    return None


MIN_CURRENT = 10   # below this many games this season, borrow the end of last season


def game_log_with_fallback(player_id: str, league: str, include_postseason: bool = False,
                           min_games: int = MIN_CURRENT) -> list[Game]:
    """This season's games; early in a season, preceded by the last games of the previous season.

    Borrowed games are marked season_type="prev". They sit at the old end of the log, so recency
    weighting fades them out as this season's games arrive.
    """
    games = game_log(player_id, league, include_postseason=include_postseason)
    if len(games) >= min_games:
        return games
    season = current_season(player_id, league)
    if not season:
        return games
    try:
        prev = game_log(player_id, league, season=season - 1, include_postseason=False, ttl=7 * 86400)
    except RuntimeError:
        return games
    need = max(min_games + 5 - len(games), 0)
    borrowed = prev[-need:] if need else []
    for g in borrowed:
        g.season_type = "prev"
    return borrowed + games
