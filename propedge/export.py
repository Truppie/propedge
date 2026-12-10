"""Write the scan results as static JSON for the website in site/.

  data/props.json                    every evaluated market + run metadata
  data/players/<league>-<id>.json    per player: season game log, game context, and the
                                     simulated distribution of each stat (value -> count),
                                     so the page can price any line in the browser.
"""
from __future__ import annotations

import json
import math
import os
import statistics
from collections import Counter
from datetime import datetime, timezone

from . import __version__, stats
from .sim import SimResult

# Stats worth showing per league on a player page (in this order).
SHOW = {
    "nba": ["pts", "reb", "ast", "threes", "pra", "pr", "pa", "ra", "stl", "blk", "stocks", "tov", "dd", "td", "min"],
    "nfl": ["pass_yds", "pass_td", "pass_att", "pass_cmp", "ints", "rush_yds", "rush_att", "rush_td",
            "rec", "targets", "rec_yds", "long_rec", "rec_td", "rr_yds", "tds"],
    "nhl": ["sog", "goals", "ast", "pts", "saves", "sa", "ga", "toi"],
}
SHOW["cfb"] = ["team_pts", "team_rush_yds", "team_pass_yds", "team_yds", "team_rush_att", "team_rec", "team_td",
               "team_rush_td", "team_rec_td", "team_fg", "team_to", "team_def_int"] + SHOW["nfl"]


def _clean(x):
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return None
        return round(x, 4)
    return x


def _hist(samples) -> dict:
    c = Counter(int(round(float(v))) for v in samples)
    vals = sorted(c)
    return {"v": vals, "c": [c[v] for v in vals]}


def _player_payload(league, player, games, sims_by_date: dict[str, SimResult], market_stats: set) -> dict:
    keys = [k for k in SHOW[league]
            if k in market_stats or any(g.stats.get(k) for g in games)]
    log = [{
        "d": g.date.strftime("%Y-%m-%d"), "opp": g.opponent, "home": g.home, "res": g.result,
        "s": {k: g.stats.get(k) for k in keys if k in g.stats},
    } for g in games]
    out_sims = {}
    for d, sr in sims_by_date.items():
        if sr is None:
            continue
        ctx = sr.context
        out_sims[d] = {
            "n": sr.n_sims,
            "context": {
                "has_line": ctx.has_line, "opponent": ctx.opponent, "home": ctx.home,
                "date": ctx.game_date.isoformat() if ctx.game_date else None,
                "details": ctx.details, "team_total": _clean(ctx.team_total), "total": _clean(ctx.total),
                "exp_margin": _clean(ctx.exp_margin), "scale": _clean(sr.scale),
            },
            "dist": {k: _hist(sr.samples[k]) for k in keys if sr.has(k)},
        }
    return {
        "id": player.id, "name": player.name, "league": league,
        "labels": {k: stats.STATS[league][k] for k in keys},
        "season_avg": {k: _clean(statistics.mean([g.stats.get(k) or 0.0 for g in games])) for k in keys},
        "games": log, "sims": out_sims,
    }


def export(a, run_scan) -> int:
    out = a.out
    os.makedirs(os.path.join(out, "players"), exist_ok=True)
    rows, unmatched, logs, sims = run_scan(a)

    # per-player files
    by_player: dict = {}
    for r in rows:
        key = (r["league"], r["player_id"])
        by_player.setdefault(key, {"stats": set(), "dates": set(), "name_key": None})
        by_player[key]["stats"].add(r["stat"])
        by_player[key]["dates"].add(r["date"])
    name_keys = {}
    for (lg, name), (p, games) in logs.items():
        if p is not None and not isinstance(games, str):
            name_keys[(lg, p.id)] = (name, p, games)

    fresh = set()
    for (lg, pid), info in by_player.items():
        if (lg, pid) not in name_keys:
            continue
        name, p, games = name_keys[(lg, pid)]
        sims_by_date = {}
        for (slg, sname, gdate), sr in sims.items():
            if slg == lg and sname == name and sr is not None:
                sims_by_date[gdate.isoformat() if gdate else ""] = sr
        payload = _player_payload(lg, p, games, sims_by_date, info["stats"])
        fn = f"{lg}-{pid}.json"
        with open(os.path.join(out, "players", fn), "w") as f:
            json.dump(payload, f, separators=(",", ":"))
        fresh.add(fn)
    for fn in os.listdir(os.path.join(out, "players")):
        if fn not in fresh:
            os.remove(os.path.join(out, "players", fn))

    keep = ["venue", "league", "date", "game", "player", "player_id", "stat", "line", "yes_bid", "yes_ask",
            "p_over", "p_stat_model", "proj", "team_scale", "hit_l10", "avg", "avg_l5", "games",
            "side", "cost", "edge", "kelly", "flags", "url", "start_time", "team", "opp", "game_key"]
    rows = [{k: (round(r[k], 3) if isinstance(r[k], float) else r[k]) for k in keep} for r in rows]
    for r in rows:
        for k, v in list(r.items()):
            r[k] = _clean(v)
    labels = {lg: stats.STATS[lg] for lg in stats.STATS}
    from .picks import MM_RULES, money_makers
    mm = money_makers(rows)
    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": __version__, "model": a.model, "sims": a.sims, "half_life": a.half_life,
        "news_edge": a.news_edge, "role_threshold": a.role_threshold,
        "markets": len(rows), "players": len(fresh),
        "unmatched": sorted(unmatched)[:200], "labels": labels,
        "money_makers": mm, "mm_rules": {k: list(v) if isinstance(v, tuple) else v for k, v in MM_RULES.items()},
    }
    with open(os.path.join(out, "props.json"), "w") as f:
        json.dump({"meta": meta, "rows": rows}, f, separators=(",", ":"))

    # Track record: log new picks/parlays, grade finished games, publish for the site.
    from . import history
    hist_in = getattr(a, "history", None) or os.path.join(out, "history.json")
    h = history.load(hist_in)
    n_picks = history.log_picks(h, mm)
    n_watch = history.watch_results(h, rows)
    n_graded = history.grade(h)
    history.save(history.with_summaries(h), os.path.join(out, "history.json"))
    finals = sum(e["status"] == "final" for e in h["results"].values())
    print(f"History: {n_picks} new picks, {n_graded} newly settled, {n_watch} new player-games watched "
          f"({len(h['picks'])} picks, {finals}/{len(h['results'])} player-games with final stats)")
    print(f"Wrote {len(rows)} markets and {len(fresh)} player files to {out}")
    return 0

