"""College football team lookup and team game logs from ESPN box scores.

Kalshi's college football props are team props (points scored, rushing yards, ...), so a
"player" for those markets is a team: id "team-<espn id>", and its game log holds team stats.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from .http import get_json
from .stats import Game, Player, norm_name

ESPN = "https://site.api.espn.com/apis/site/v2/sports/football/college-football"

# Canonical team stat keys and labels (shared by stats.STATS['cfb']).
TEAM_STATS = {
    "team_pts": "Team points", "team_rush_yds": "Team rushing yards", "team_pass_yds": "Team passing yards",
    "team_yds": "Team total yards", "team_rush_att": "Team rushing attempts", "team_rec": "Team receptions",
    "team_td": "Team touchdowns", "team_rush_td": "Team rushing TDs", "team_rec_td": "Team receiving TDs",
    "team_fg": "Team field goals", "team_to": "Team turnovers", "team_def_int": "Team defensive interceptions",
}

_ALIAS = {  # Kalshi spellings that don't match an ESPN name field exactly
    "miami fl": "miami", "miami florida": "miami", "pitt": "pittsburgh", "fau": "florida atlantic",
}


def _key(s: str) -> str:
    return norm_name(s.replace("(", " ").replace(")", " ").replace("&", " and "))


def _teams() -> list[dict]:
    data = get_json(f"{ESPN}/teams", {"limit": 1000}, ttl=7 * 86400)
    return [t["team"] for t in data["sports"][0]["leagues"][0]["teams"]]


def find_team(name: str) -> Player | None:
    """Match a market's team name ("Texas", "Miami (FL)", "Navy") to an ESPN team."""
    target = _key(name)
    target = _ALIAS.get(target, target)
    teams = _teams()
    fields = ("location", "shortDisplayName", "nickname", "abbreviation", "displayName")
    for f in fields:  # exact match, most specific field first
        hits = [t for t in teams if _key(t.get(f, "")) == target]
        if len(hits) == 1:
            t = hits[0]
            return Player(id=f"team-{t['id']}", name=t.get("location") or t["displayName"], league="cfb")
    # "Ohio St." -> "Ohio State"
    if re.search(r"\bst\.?$", name.strip(), re.I):
        return find_team(re.sub(r"\bst\.?$", "State", name.strip(), flags=re.I))
    # "Miami (FL)" -> "miami": try without a parenthetical
    bare = _key(re.sub(r"\(.*?\)", "", name))
    if bare != target:
        hits = [t for t in teams if _key(t.get("location", "")) == bare]
        if len(hits) == 1:
            t = hits[0]
            return Player(id=f"team-{t['id']}", name=t.get("location") or t["displayName"], league="cfb")
    return None


def _num(v) -> float:
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return 0.0


def _box(event_id: str, team_id: str) -> dict | None:
    """Team stats for one finished game. Cached for 30 days (final box scores don't change)."""
    d = get_json(f"{ESPN}/summary", {"event": event_id}, ttl=30 * 86400)
    teams = (d.get("boxscore") or {}).get("teams") or []
    me = next((t for t in teams if str(t["team"]["id"]) == team_id), None)
    opp = next((t for t in teams if str(t["team"]["id"]) != team_id), None)
    if me is None or opp is None:
        return None
    st = {s["name"]: s.get("displayValue") for s in me.get("statistics", [])}
    ost = {s["name"]: s.get("displayValue") for s in opp.get("statistics", [])}
    comp, att = (st.get("completionAttempts") or "0/0").replace("-", "/").split("/")[:2]
    plays = [p for p in d.get("scoringPlays", []) if str((p.get("team") or {}).get("id")) == team_id]
    kinds = [(p.get("type") or {}).get("text", "") for p in plays]
    td = [k for k in kinds if "Touchdown" in k]
    line = {}
    pc = (d.get("pickcenter") or [None])[0]
    comps = ((d.get("header") or {}).get("competitions") or [{}])[0].get("competitors", [])
    home = next((c for c in comps if c.get("homeAway") == "home"), None)
    if pc and pc.get("overUnder") is not None and pc.get("spread") is not None and home:
        my_spread = float(pc["spread"]) if str(home["team"]["id"]) == team_id else -float(pc["spread"])
        margin = -my_spread
        # The closing line: what this team was expected to score, before the game.
        line = {"line_team_total": (float(pc["overUnder"]) + margin) / 2, "line_margin": margin}
    return {
        **line,
        "team_rush_yds": _num(st.get("rushingYards")), "team_rush_att": _num(st.get("rushingAttempts")),
        "team_pass_yds": _num(st.get("netPassingYards")), "team_yds": _num(st.get("totalYards")),
        "team_rec": _num(comp), "team_to": _num(st.get("turnovers")), "team_def_int": _num(ost.get("interceptions")),
        "team_td": float(len(td)), "team_rush_td": float(sum("Rushing" in k for k in td)),
        "team_rec_td": float(sum("Passing" in k or "Receiving" in k for k in td)),
        "team_fg": float(sum(k.startswith("Field Goal Good") for k in kinds)),
    }


def team_game_log(team_pid: str, season: int | None = None, ttl: float = 3 * 3600, workers: int = 6) -> list[Game]:
    """Every finished game this season (regular season and bowls), oldest first."""
    tid = team_pid.removeprefix("team-")
    events = []
    for stype in (2, 3):
        params = {"seasontype": stype}
        if season:
            params["season"] = season
        try:
            sched = get_json(f"{ESPN}/teams/{tid}/schedule", params, ttl=ttl)
        except RuntimeError:
            continue
        events += sched.get("events", [])

    done = []
    for e in events:
        c = (e.get("competitions") or [{}])[0]
        if not (c.get("status") or {}).get("type", {}).get("completed"):
            continue
        me = next((t for t in c.get("competitors", []) if str(t["team"]["id"]) == tid), None)
        op = next((t for t in c.get("competitors", []) if str(t["team"]["id"]) != tid), None)
        if me is None or op is None:
            continue
        done.append((e, me, op))

    def build(item):
        e, me, op = item
        try:
            box = _box(str(e["id"]), tid)
        except RuntimeError:
            box = None
        if box is None:
            return None
        pts = _num((me.get("score") or {}).get("value") if isinstance(me.get("score"), dict) else me.get("score"))
        opp_pts = _num((op.get("score") or {}).get("value") if isinstance(op.get("score"), dict) else op.get("score"))
        win = me.get("winner")
        return Game(
            event_id=str(e["id"]), date=datetime.fromisoformat(e["date"].replace("Z", "+00:00")),
            opponent=op["team"].get("abbreviation", "?"), home=me.get("homeAway") == "home",
            result="W" if win else ("L" if win is False else ""), season_type="regular",
            stats={"team_pts": pts, **box}, team_id=tid, team_abbr=me["team"].get("abbreviation", ""),
            team_pts=pts, opp_pts=opp_pts,
        )

    with ThreadPoolExecutor(max_workers=workers) as ex:
        games = [g for g in ex.map(build, done) if g is not None]
    return sorted(games, key=lambda g: g.date)
