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

    # ---- state carried between runs (history.json, market snapshots, graded-market log)
    from . import history, picks as picks_mod, tracker
    state = getattr(a, "state", None) or ".state"
    hist_path = os.path.join(state, "history.json")
    if not os.path.exists(hist_path) and os.path.exists(os.path.join(out, "history.json")):
        hist_path = os.path.join(out, "history.json")          # first run after upgrading
    h = history.load(hist_path)
    st = tracker.load(state)
    check = tracker.model_check(st, trust_default=picks_mod.TRUST)
    picks_mod.TRUST = check["trust"]                            # fitted once there's enough history
    tracker.update(st, rows)
    for r in rows:
        mv_first, mv_6h = tracker.movement(st, r)
        r["move_first"], r["move_6h"] = mv_first, mv_6h
        if tracker.moved_against(r, mv_6h):
            r["flags"] = (r.get("flags", "") + " moved").strip()

    # ---- same-game parlays: how strongly the best legs in each game move together (from shared sims)
    pairs = same_game_pairs(rows, sims)

    keep = ["venue", "league", "date", "game", "player", "player_id", "stat", "line", "yes_bid", "yes_ask",
            "p_over", "p_stat_model", "proj", "team_scale", "hit_l10", "avg", "avg_l5", "games",
            "side", "cost", "edge", "kelly", "flags", "url", "start_time", "team", "opp", "game_key",
            "move_first", "move_6h", "market_id", "notes"]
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
        "money_makers": mm, "trust": picks_mod.TRUST, "pairs": pairs, "mm_rules": {k: list(v) if isinstance(v, tuple) else v for k, v in MM_RULES.items()},
    }
    with open(os.path.join(out, "props.json"), "w") as f:
        json.dump({"meta": meta, "rows": rows}, f, separators=(",", ":"))

    # Track record: log new picks, grade finished games, log every finished market, publish.
    new_picks = history.log_picks(h, mm)
    n_picks = len(new_picks)
    from . import alerts
    if alerts.send(new_picks, labels):
        print(f"Sent an alert for {n_picks} new MONEY MAKER(s)")
    n_watch = history.watch_results(h, rows)
    n_graded = history.grade(h)
    n_logged = tracker.settle(st, h["results"])
    h["model_check"] = tracker.model_check(st, trust_default=0.5)
    published = history.with_summaries(h)
    history.save(published, os.path.join(out, "history.json"))
    history.save(published, os.path.join(state, "history.json"))
    tracker.save(st, state)
    finals = sum(e["status"] == "final" for e in h["results"].values())
    print(f"History: {n_picks} new picks, {n_graded} newly settled, {n_watch} new player-games watched "
          f"({len(h['picks'])} picks, {finals}/{len(h['results'])} player-games with final stats)")
    print(f"Markets: {len(st['open'])} open, {n_logged} newly graded, {len(st['log'])} in the log; "
          f"trust {picks_mod.TRUST:.2f} (fitted {h['model_check'].get('trust_fitted')}, n={h['model_check']['n']})")
    print(f"Wrote {len(rows)} markets and {len(fresh)} player files to {out}")
    return 0



def same_game_pairs(rows: list[dict], sims: dict, per_game: int = 15, min_abs: float = 0.03) -> dict:
    """{"legA~legB": phi}: correlation between two legs' outcomes in the same game, from the
    simulation (players in one game share draws). Only for each game's best parlay candidates."""
    import math as _m
    from collections import defaultdict

    import numpy as np

    from .picks import leg_id, parlay_candidates
    by_game = defaultdict(list)
    for c in parlay_candidates(rows):
        by_game[c["g"]].append(c)
    out = {}
    for legs in by_game.values():
        best = {}
        for c in legs:                      # one leg per player (the builder never pairs a player with himself)
            if c["pl"] not in best or c["e"] > best[c["pl"]]["e"]:
                best[c["pl"]] = c
        top = sorted(best.values(), key=lambda c: c["e"], reverse=True)[:per_game]
        ind = {}
        for c in top:
            sr = sims.get(c.get("_sim"))
            if sr is None or not sr.has(c["stat"]):
                continue
            x = sr.samples[c["stat"]] > c["line"]
            ind[c["id"]] = x if c["side"] == "YES" else ~x
        ids = sorted(ind)
        for i, a_id in enumerate(ids):
            xa = ind[a_id].astype(float)
            for b_id in ids[i + 1:]:
                xb = ind[b_id].astype(float)
                if len(xa) != len(xb) or xa.std() == 0 or xb.std() == 0:
                    continue
                phi = float(np.corrcoef(xa, xb)[0, 1])
                if abs(phi) >= min_abs and not _m.isnan(phi):
                    out[f"{a_id}~{b_id}"] = round(phi, 3)
    return out
