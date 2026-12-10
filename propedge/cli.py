"""Command-line interface.

  python -m propedge player "Nikola Jokic" --league nba --stat pts --line 27.5 --price 0.55
  python -m propedge scan --league nba --venue kalshi --min-edge 0.05
  python -m propedge backtest --league nba --players "Nikola Jokic,Jalen Brunson" --stat pts
"""
from __future__ import annotations

import argparse
import csv
import math
import signal
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor

from datetime import date

from . import model, stats
from .context import game_context
from .sim import shared_draws, simulate
from .picks import adj_prob, build_parlays, conservative_edge, money_makers, side_mid, side_prob
from .markets import fetch_markets

LEAGUE_CHOICES = list(stats.LEAGUES)


# ---------------------------------------------------------------- helpers

def proj_s(x) -> str:
    return f"{x:6.1f}" if x is not None else "     -"


def scale_s(x) -> str:
    return f"×{x:4.2f}" if x is not None else "    -"


def pct(x: float | None) -> str:
    return "  -  " if x is None else f"{100 * x:4.0f}%"


def cents(x: float | None) -> str:
    return "  - " if x is None else f"{100 * x:3.0f}¢"


def fmt_num(x: float) -> str:
    return f"{x:.0f}" if abs(x - round(x)) < 1e-9 else f"{x:.1f}"


def parse_price(s: str | None) -> float | None:
    """Accept 0.55, 55, 55c or American odds like -120 / +150."""
    if s is None:
        return None
    t = s.strip().lower().rstrip("¢").rstrip("c")
    if t.startswith(("+", "-")) and abs(float(t)) >= 100:
        return model.american_to_prob(float(t))
    v = float(t)
    return v / 100 if v > 1 else v


def is_team_stat(stat: str | None) -> bool:
    return bool(stat) and stat.startswith("team_")


def load_player(name: str, league: str, season: int | None, playoffs: bool, team: bool = False):
    """(Player, games) for a player, or for a college football team when team=True."""
    if team:
        from . import teams
        t = teams.find_team(name)
        if t is None:
            return None, []
        try:
            return t, teams.team_game_log(t.id, season=season)
        except RuntimeError:
            return t, []
    p = stats.find_player(name, league)
    if p is None:
        return None, []
    try:
        if season:
            return p, stats.game_log(p.id, league, season=season, include_postseason=playoffs)
        # Early in a season, borrow the end of last season so small samples don't swing the model.
        return p, stats.game_log_with_fallback(p.id, league, include_postseason=playoffs)
    except RuntimeError:
        return p, []  # ESPN has no game log for this player (e.g. hasn't played this season)


def role_change(games, league: str) -> float | None:
    """Last-5 playing time / usage divided by season average.

    NBA minutes, NHL time on ice, NFL opportunities (pass attempts + carries + targets).
    """
    if league in ("nfl", "cfb"):
        xs = [g.stats.get("pass_att", 0) + g.stats.get("rush_att", 0) + g.stats.get("targets", 0) for g in games]
        xs = [x for x in xs if x > 0]
        if len(xs) < 6:
            return None
        season = statistics.mean(xs)
        return statistics.mean(xs[-5:]) / season if season else None
    key = {"nba": "min", "nhl": "toi"}.get(league)
    if not key:
        return None
    xs = [g.stats[key] for g in games if g.stats.get(key)]
    if len(xs) < 8:
        return None
    season = statistics.mean(xs)
    return statistics.mean(xs[-5:]) / season if season else None


def context_line(ctx, sr) -> str:
    when = f"{ctx.game_date:%m/%d} " if ctx.game_date else ""
    where = "" if ctx.home is None else ("vs " if ctx.home else "@ ")
    if not ctx.has_line:
        found = f"{when}{where}{ctx.opponent}" if ctx.opponent != "?" else "next game not found"
        return f"{found} — no betting line yet, so the simulation uses a neutral game context"
    return (f"{when}{where}{ctx.opponent} — {ctx.details}; implied team total {ctx.team_total:.1f}"
            f" (×{sr.scale:.2f} vs this player's usual games), expected margin {ctx.exp_margin:+.1f}")


def parse_date(s: str | None):
    return date.fromisoformat(s) if s else None


def stat_values(games, stat):
    return [g.stats[stat] for g in games if stat in g.stats]


# ---------------------------------------------------------------- player

def cmd_player(a) -> int:
    stat = stats.resolve_stat(a.league, a.stat)
    if not stat:
        print(f"Unknown stat '{a.stat}' for {a.league.upper()}. Options: {', '.join(stats.STATS[a.league])}")
        return 2
    p, games = load_player(a.name, a.league, a.season, a.playoffs, team=is_team_stat(stat))
    if p is None:
        print(f"No {a.league.upper()} {'team' if is_team_stat(stat) else 'player'} found matching '{a.name}'.")
        return 1
    games = [g for g in games if stat in g.stats]
    if not games:
        print(f"{p.name}: no games with '{stat}' this season.")
        return 1
    vals = stat_values(games, stat)
    line = a.line
    over = lambda v: v > line  # noqa: E731

    def hr(gs):
        if not gs:
            return "  -  "
        h = sum(1 for g in gs if over(g.stats[stat]))
        return f"{h}/{len(gs)} ({100 * h / len(gs):.0f}%)"

    est = model.estimate(vals, line, stat, half_life=a.half_life, prior_games=a.prior)
    label = stats.STATS[a.league][stat]
    print(f"\n{p.name}  ·  {a.league.upper()}  ·  {len(games)} games ({games[0].date:%b %d} – {games[-1].date:%b %d})")
    print(f"{label}  vs line {fmt_num(line)}  (over = {fmt_num(int(line) + 1)}+)\n")
    print(f"  Season avg {statistics.mean(vals):.1f}   median {fmt_num(statistics.median(vals))}"
          f"   L10 avg {statistics.mean(vals[-10:]):.1f}   L5 avg {statistics.mean(vals[-5:]):.1f}"
          f"   sd {statistics.pstdev(vals):.1f}   min/max {fmt_num(min(vals))}/{fmt_num(max(vals))}")
    print(f"  Hit rate   season {hr(games)}   L10 {hr(games[-10:])}   L5 {hr(games[-5:])}")
    print(f"             home {hr([g for g in games if g.home])}   away {hr([g for g in games if not g.home])}")
    if a.opp:
        vs = [g for g in games if g.opponent.upper() == a.opp.upper()]
        print(f"             vs {a.opp.upper()} {hr(vs)}")
    streak = 0
    for v in reversed(vals):
        if over(v) == over(vals[-1]):
            streak += 1
        else:
            break
    print(f"  Streak     {'over' if over(vals[-1]) else 'under'} in last {streak}")
    print("\n  Recent games (newest first):")
    for g in list(reversed(games))[: a.show]:
        v = g.stats[stat]
        mark = "✓" if over(v) else ("=" if v == line else "·")
        print(f"    {g.date:%m/%d}  {'vs' if g.home else ' @'} {g.opponent:<4} {g.result:<2} {fmt_num(v):>6}  {mark}")

    print(f"\n  Stat model ({est.dist}, half-life {a.half_life:g} games, weighted mean {est.mean:.1f}, sd {est.sd:.1f})")
    print(f"    P(over)  {100 * est.p_over:.1f}%     parametric {100 * est.p_model:.1f}%   "
          f"weighted hit rate {100 * est.p_emp:.1f}%")
    p_over, p_push = est.p_over, est.p_push

    ctx = game_context(a.league, games[-1].team_id, parse_date(a.date))
    sr = simulate(games, a.league, ctx, n_sims=a.sims, half_life=a.half_life)
    if sr is not None and sr.has(stat):
        sp, spush = sr.prob_over(stat, line)
        sm = sr.summary(stat)
        print(f"\n  Simulation ({a.sims:,} games)  {context_line(ctx, sr)}")
        print(f"    projection mean {sm['mean']:.1f}   10th–90th pct {fmt_num(sm['p10'])}–{fmt_num(sm['p90'])}"
              f"   median {fmt_num(sm['p50'])}")
        print(f"    P(over)  {100 * sp:.1f}%")
        if a.model == "sim":
            p_over, p_push = sp, spush
    elif a.model == "sim":
        print("\n  (simulation unavailable for this stat; using the stat model)")

    used = "simulation" if (a.model == "sim" and sr is not None and sr.has(stat)) else "stat model"
    if p_push > 0:
        print(f"    P(push)  {100 * p_push:.1f}%")
    p_under = 1 - p_over - p_push
    print(f"\n  Fair ({used})  OVER/YES {p_over:.2f} ({model.prob_to_american(p_over)})   "
          f"UNDER/NO {p_under:.2f} ({model.prob_to_american(p_under)})")
    price = parse_price(a.price)
    if price is not None:
        rate = {"kalshi": model.KALSHI_FEE_RATE, "polymarket": model.POLY_SPORTS_FEE_RATE}.get(a.venue, 0.0)
        fee = lambda c: rate * c * (1 - c)  # noqa: E731
        cost_yes, cost_no = price + fee(price), (1 - price) + fee(1 - price)
        e_yes, e_no = p_over - cost_yes, p_under - cost_no
        print(f"\n  Market YES price {price:.2f}" + (f" (+{a.venue} taker fee)" if rate else ""))
        print(f"    Buy YES: edge {100 * e_yes:+.1f}¢ per $1 contract  (ROI {100 * e_yes / cost_yes:+.1f}%)")
        print(f"    Buy NO : edge {100 * e_no:+.1f}¢ per $1 contract  (ROI {100 * e_no / cost_no:+.1f}%)"
              "   [NO price assumed = 1 − YES]")
    print()
    return 0


# ---------------------------------------------------------------- sim

SIM_ORDER = {
    "nba": ["min", "pts", "reb", "ast", "threes", "stl", "blk", "tov", "pra", "pr", "pa", "ra", "stocks", "dd", "td"],
    "nfl": ["pass_att", "pass_cmp", "pass_yds", "pass_td", "ints", "rush_att", "rush_yds", "rush_td",
            "targets", "rec", "rec_yds", "long_rec", "rec_td", "rr_yds", "tds"],
    "nhl": ["toi", "sog", "goals", "ast", "pts", "sa", "saves", "ga"],
}
SIM_ORDER["cfb"] = ["team_pts", "team_yds", "team_rush_yds", "team_rush_att", "team_pass_yds", "team_rec",
                    "team_td", "team_rush_td", "team_rec_td", "team_fg", "team_to", "team_def_int"] + SIM_ORDER["nfl"]


def cmd_sim(a) -> int:
    team = a.league == "cfb" and (a.team or any(is_team_stat(stats.resolve_stat("cfb", part.split("=")[0]) or "")
                                                for part in (a.lines or "").split(",") if "=" in part))
    p, games = load_player(a.name, a.league, a.season, a.playoffs, team=team)
    if p is None or not games:
        print(f"No {a.league.upper()} games found for '{a.name}'.")
        return 1
    lines = {}
    for part in (a.lines or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            key = stats.resolve_stat(a.league, k)
            if not key:
                print(f"Unknown stat '{k}'.")
                return 2
            lines[key] = float(v)
    ctx = game_context(a.league, games[-1].team_id, parse_date(a.date))
    sr = simulate(games, a.league, ctx, n_sims=a.sims, half_life=a.half_life)
    if sr is None:
        print("Not enough games to simulate.")
        return 1
    print(f"\n{p.name}  ·  {a.league.upper()}  ·  {len(games)} games this season  ·  {a.sims:,} simulations")
    print(f"Game: {context_line(ctx, sr)}\n")
    hdr = f"  {'stat':<9} {'season':>7} {'sim mean':>8} {'10%':>6} {'25%':>6} {'median':>6} {'75%':>6} {'90%':>6}"
    if lines:
        hdr += f"   {'line':>6} {'P(over)':>7} {'fair':>5}"
    print(hdr)
    print("  " + "-" * (len(hdr) - 2))
    for k in SIM_ORDER[a.league]:
        if not sr.has(k):
            continue
        season = statistics.mean([g.stats.get(k, 0.0) for g in games])
        if season == 0 and k not in lines:
            continue  # stats this player never records (e.g. a receiver's passing)
        sm = sr.summary(k)
        row = (f"  {k:<9} {season:7.1f} {sm['mean']:8.1f} {fmt_num(sm['p10']):>6} {fmt_num(sm['p25']):>6} "
               f"{fmt_num(sm['p50']):>6} {fmt_num(sm['p75']):>6} {fmt_num(sm['p90']):>6}")
        if k in lines:
            po, _ = sr.prob_over(k, lines[k])
            row += f"   {fmt_num(lines[k]):>6} {100 * po:6.1f}% {po:5.2f}"
        print(row)
    if any(k not in sr.samples for k in lines):
        print(f"  (not simulated: {', '.join(k for k in lines if k not in sr.samples)}; use `player` for those)")
    if a.league == "nba":
        print("\n  dd/td rows are probabilities of a double-/triple-double (mean = chance).")
    for note in sr.notes:
        print(f"  note: {note}")
    print()
    return 0


# ---------------------------------------------------------------- scan

def run_scan(a):
    """Fetch markets, load players, simulate, and evaluate. Returns (rows, unmatched, logs, sims).

    rows are sorted by edge (best first); nothing is filtered by edge here.
    """
    leagues = LEAGUE_CHOICES if a.league == "all" else [a.league]
    venues = ["kalshi", "polymarket"] if a.venue == "all" else [a.venue]
    print(f"Fetching open player-prop markets: {', '.join(l.upper() for l in leagues)} on {', '.join(venues)} …",
          file=sys.stderr)
    mkts = fetch_markets(leagues, venues)
    if a.player:
        want = stats.norm_name(a.player)
        mkts = [m for m in mkts if want in stats.norm_name(m.player)]
    if a.stat:
        mkts = [m for m in mkts if stats.resolve_stat(m.league, a.stat) == m.stat]
    if a.date:
        mkts = [m for m in mkts if m.game_date and m.game_date.isoformat() == a.date]
    if not mkts:
        return [], set(), {}, {}

    players = sorted({(m.league, m.player) for m in mkts})
    print(f"{len(mkts)} markets across {len(players)} players; loading game logs …", file=sys.stderr)

    team_keys = {(m.league, m.player) for m in mkts if is_team_stat(m.stat)}

    def load(key):
        lg, name = key
        try:
            return key, load_player(name, lg, None, False, team=key in team_keys)
        except Exception as e:  # network hiccup on one player shouldn't kill the scan
            return key, (None, str(e))

    logs = {}
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for key, res in ex.map(load, players):
            logs[key] = res

    # Situational adjustments learned from everyone on the board (see adjust.py for what's switched on).
    from . import adjust
    by_league = {}
    for (lg, _name), (p, games) in logs.items():
        if p is not None and not isinstance(games, str) and games and not str(p.id).startswith("team-"):
            by_league.setdefault(lg, []).append((games, None))
    rest_f = {lg: adjust.learn_rest(lv, lg) for lg, lv in by_league.items() if adjust.USE_REST.get(lg)}
    need_pos = any(adjust.USE_DEFENSE.get(lg) for lg in by_league)
    pos_of = {}
    if need_pos:
        keys = [(lg, p.id) for (lg, _n), (p, g) in logs.items() if p is not None and adjust.USE_DEFENSE.get(lg)]
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            for k, pos in zip(keys, ex.map(lambda k: adjust.position(k[1], k[0]), keys)):
                pos_of[k] = pos
        for lg in by_league:
            by_league[lg] = [(g, pos_of.get((lg, p.id))) for (lgx, _n), (p, g) in logs.items()
                             if lgx == lg and p is not None and not isinstance(g, str) and g]
    def_f = {lg: adjust.learn_defense(lv, lg) for lg, lv in by_league.items() if adjust.USE_DEFENSE.get(lg)}
    notes_of = {}
    from . import injuries as inj_mod
    injuries = {lg: inj_mod.fetch(lg) for lg in {m.league for m in mkts}}
    from . import weather
    wx_cache = {}

    sims = {}
    if a.model == "sim":
        jobs = sorted({(m.league, m.player, m.game_date) for m in mkts})
        print(f"Simulating {len(jobs)} player-games ({a.sims:,} sims each) with game lines from ESPN …",
              file=sys.stderr)

        def run(job):
            lg, name, gdate = job
            p, games = logs.get((lg, name), (None, []))
            if p is None or isinstance(games, str) or len(games) < a.min_games:
                return job, None
            try:
                ctx = game_context(lg, games[-1].team_id, gdate)
            except RuntimeError:
                ctx = None
            adj, notes = adjust.for_player(lg, games, pos_of.get((lg, p.id)), ctx.opponent if ctx else None,
                                           gdate, rest_f.get(lg), def_f.get(lg))
            gw, inj_notes = inj_mod.teammate_weights(lg, games, injuries.get(lg, {}), p.id)
            wx_notes = []
            if lg in ("nfl", "cfb") and ctx is not None and ctx.indoor is False:
                wkey = (ctx.city, ctx.state, ctx.start)
                if wkey not in wx_cache:
                    wx_cache[wkey] = weather.game_weather(ctx.city, ctx.state, ctx.start)
                wadj, wx_notes = weather.adjustments(lg, wx_cache[wkey])
                adj = adjust.combine(adj, wadj)
            notes_of[job] = notes + inj_notes + wx_notes
            shared = None
            team, opp = games[-1].team_abbr, (ctx.opponent if ctx else "?")
            if team and opp and opp != "?" and ctx is not None and ctx.home is not None:
                gk = f"{lg}|{gdate.isoformat() if gdate else ''}|{'-'.join(sorted([team, opp]))}"
                shared = shared_draws(gk, team, team if ctx.home else opp, a.sims)
            return job, simulate(games, lg, ctx, n_sims=a.sims, half_life=a.half_life, adj=adj, game_weights=gw,
                                 shared=shared)

        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            for job, res in ex.map(run, jobs):
                sims[job] = res

    rows, unmatched = [], set()
    for m in mkts:
        p, games = logs.get((m.league, m.player), (None, []))
        if p is None or isinstance(games, str):
            unmatched.add(f"{m.player} ({m.league.upper()})")
            continue
        vals = stat_values(games, m.stat)
        if len(vals) < a.min_games:
            continue
        cur = [g.stats[m.stat] for g in games if g.season_type != "prev" and m.stat in g.stats]
        shown = cur or vals   # season average / games played count only this season's games
        est = model.estimate(vals, m.line, m.stat, half_life=a.half_life, prior_games=a.prior)
        sr = sims.get((m.league, m.player, m.game_date))
        p_over, proj, scale = est.p_over, None, None
        if sr is not None and sr.has(m.stat):
            p_over, _ = sr.prob_over(m.stat, m.line)
            proj = float(sr.samples[m.stat].mean())
            scale = sr.scale if sr.context.has_line else None
        fee_rate = a.poly_fee if (m.venue == "polymarket" and a.poly_fee is not None) else m.fee_rate
        pick = model.evaluate(p_over, m.yes_bid, m.yes_ask, fee_rate, m.fee_exp)
        if pick is None:
            continue
        if a.max_spread is not None and m.yes_bid is not None and m.yes_ask is not None \
                and m.yes_ask - m.yes_bid > a.max_spread:
            continue
        l10 = vals[-10:]
        role = role_change(games, m.league)
        team = games[-1].team_abbr
        opp = sr.context.opponent if (sr is not None and sr.context.opponent != "?") else ""
        gdate = m.game_date.isoformat() if m.game_date else ""
        game_key = (f"{m.league}|{gdate}|{'-'.join(sorted([team, opp]))}" if team and opp
                    else f"{m.league}|{gdate}|{m.game}")
        flags = []
        if role is not None and abs(role - 1) >= a.role_threshold:
            flags.append(f"role{'+' if role > 1 else '-'}")
        if pick.edge >= a.news_edge:
            flags.append("news?")
        me = injuries.get(m.league, {}).get(str(p.id))
        if me:
            flags.append("out" if me["class"] == "out" else "inj?")
        rows.append({
            "venue": m.venue, "league": m.league, "date": m.game_date.isoformat() if m.game_date else "",
            "game": m.game, "player": p.name, "stat": m.stat, "line": m.line,
            "yes_bid": m.yes_bid, "yes_ask": m.yes_ask, "mid": m.mid,
            "p_over": p_over, "p_stat_model": est.p_over, "proj": proj, "team_scale": scale,
            "hit_season": est.p_emp,
            "hit_l10": sum(v > m.line for v in l10) / len(l10), "avg": statistics.mean(shown),
            "avg_l5": statistics.mean(vals[-5:]), "games": len(cur),
            "side": pick.side, "cost": pick.cost, "p_side": pick.prob, "edge": pick.edge, "roi": pick.roi,
            "kelly": pick.kelly, "role_l5": role, "flags": " ".join(flags),
            "market_id": m.market_id, "url": m.url, "player_id": p.id,
            "team": team, "opp": opp, "game_key": game_key, "_sim": (m.league, m.player, m.game_date),
            "notes": "; ".join(notes_of.get((m.league, m.player, m.game_date), [])
                               + ([f"listed {me['status']}"] if me else [])),
            "start_time": m.start_time.isoformat() if m.start_time else None,
        })

    rows.sort(key=lambda r: r["edge"], reverse=True)
    return rows, unmatched, logs, sims


def cmd_scan(a) -> int:
    rows, unmatched, _, _ = run_scan(a)
    if not rows and not unmatched:
        print("No matching open markets.")
        return 0
    shown = [r for r in rows if r["edge"] >= a.min_edge and not (a.hide_flagged and r["flags"])][: a.top]

    if a.csv:
        with open(a.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["empty"])
            w.writeheader()
            w.writerows(rows)
        print(f"Wrote {len(rows)} evaluated markets to {a.csv}", file=sys.stderr)

    hdr = (f"{'venue':<5} {'lg':<3} {'date':<5} {'player':<22} {'stat':<8} {'line':>6} "
           f"{'bid':>4} {'ask':>4} {'model':>5} {'L10':>5} {'avg':>6} {'proj':>6} {'game':>5} {'pick':<4} {'cost':>4} {'edge':>6} {'¼K':>5}  flags")
    print()
    print(hdr)
    print("-" * len(hdr))
    for r in shown:
        print(f"{r['venue'][:5]:<5} {r['league']:<3} {r['date'][5:]:<5} {r['player'][:22]:<22} {r['stat']:<8} "
              f"{fmt_num(r['line']):>6} {cents(r['yes_bid']):>4} {cents(r['yes_ask']):>4} {pct(r['p_over']):>5} "
              f"{pct(r['hit_l10']):>5} {r['avg']:6.1f} {proj_s(r['proj'])} {scale_s(r['team_scale'])} {r['side']:<4} {cents(r['cost']):>4} "
              f"{100 * r['edge']:+5.1f}¢ {100 * r['kelly'] / 4:4.1f}%  {r['flags']}")
    print()
    print(f"{len(shown)} shown (edge ≥ {100 * a.min_edge:.0f}¢) of {len(rows)} evaluated markets."
          f" bid/ask = YES(over) book; model = P(over) from the {'simulation' if a.model == 'sim' else 'stat model'};"
          " proj = simulated mean; game = implied team total vs the player's usual games (- = no line yet);"
          " cost includes taker fee;"
          f" ¼K = quarter-Kelly stake as % of bankroll.")
    print("flags: role+/role- = last-5 minutes (NBA), ice time (NHL) or touches (NFL) moved ≥"
          f"{100 * a.role_threshold:.0f}% vs season, so the season log may misstate this game;"
          f" news? = edge ≥ {100 * a.news_edge:.0f}¢, which usually means the market knows something"
          " (injury, lineup, minutes limit) that a stat log does not. Check before trading.")
    if unmatched:
        sample = ", ".join(sorted(unmatched)[:8])
        print(f"Could not match {len(unmatched)} player name(s) to ESPN: {sample}{' …' if len(unmatched) > 8 else ''}")
    return 0


# ---------------------------------------------------------------- picks / parlay

def _leg_line(r) -> str:
    side = "OVER" if r["side"] == "YES" else "UNDER"
    return (f"{r['player']:<22} {stats.STATS[r['league']].get(r['stat'], r['stat']):<22} {side:<5} {fmt_num(r['line']):>6}"
            f"   {r['venue']:<10} cost {cents(r['cost'])}  market {pct(side_mid(r))}  model {pct(side_prob(r))}"
            f"  win chance {pct(adj_prob(r))}  edge {100 * conservative_edge(r):+.1f}¢"
            f"   {r['league'].upper()} {r['date'][5:]} {r['game']}")


def cmd_picks(a) -> int:
    rows, *_ = run_scan(a)
    mm = money_makers(rows)
    print("\nMONEY MAKERS — strongest edges that pass every safety filter\n")
    if not mm:
        print("  Nothing qualifies right now. That's normal; it's a strict filter.")
    for i, r in enumerate(mm, 1):
        print(f"  {i}. {_leg_line(r)}")
        print(f"     {r['url']}")
    if 0 < len(mm) < 3:
        print("\n  Fewer than 3 picks qualify right now; the list isn't padded with weaker ones.")
    print("\n  win chance = model probability pulled halfway to the market price (markets are sharp); edge uses it."
          "\n  Filters: no flags; simulation AND stat model favour the side; model within 15 points of the market;"
          " last-10 form agrees; win chance ≥ 50%; edge ≥ 3¢ after fees; spread ≤ 6¢; price 25–85¢; ≥ 8 games; sportsbook line"
          " posted; one pick per player and per game.")
    return 0


def cmd_parlay(a) -> int:
    rows, *_ = run_scan(a)
    leagues = None if a.league == "all" else [a.league]
    venues = None if a.venue == "all" else [a.venue]
    ps = build_parlays(rows, a.target, max_legs=a.max_legs, min_legs=a.min_legs, tol=a.tol,
                       leagues=leagues, venues=venues, k=a.options, min_leg_win=a.min_leg_win,
                       dates=a.dates.split(",") if a.dates else None)
    print(f"\nParlays paying ~{a.target:g}x (±{100 * a.tol:.0f}%), ranked by how likely the model thinks they are\n")
    if not ps:
        print("  No combination of qualifying legs reaches that payout. Try another target, more legs, or 'all' venues.")
        return 0
    for i, p in enumerate(ps, 1):
        print(f"  Option {i}: {len(p['legs'])} legs, pays {p['payout']:.2f}x · win chance {100 * p['p_hit']:.1f}%"
              f" (market implies {100 * p['implied']:.1f}%) · EV {100 * p['ev']:+.1f}% per $1"
              f" · ¼ Kelly {100 * p['kelly'] / 4:.1f}% of bankroll")
        for r in p["legs"]:
            print(f"     • {_leg_line(r)}")
        print()
    print("  Assumes legs from different games are independent and the parlay costs the product of the leg"
          " prices. Kalshi combo quotes can differ; Polymarket has no parlay product, so there you'd buy each"
          " leg separately, which doesn't compound the same way.")
    return 0


# ---------------------------------------------------------------- adjust-check

def cmd_adjust_check(a) -> int:
    """Walk-forward test of the rest and opponent-defense adjustments on everyone on the board."""
    from . import adjust
    from .sim import simulate as _sim
    tests = {"nba": [("pts", None), ("reb", None)], "nhl": [("sog", "F"), ("sog", "D"), ("saves", "G")],
             "nfl": [("rec_yds", "WR"), ("rec_yds", "TE"), ("rush_yds", "RB"), ("pass_yds", "QB")]}[a.league]
    mk = fetch_markets([a.league], ["kalshi", "polymarket"])
    names = sorted({m.player for m in mk})
    if not names:
        print("No open markets in this league to take players from.")
        return 1
    with ThreadPoolExecutor(max_workers=8) as ex:
        loaded = list(ex.map(lambda n: load_player(n, a.league, None, False), names))
    data = [(p, g, adjust.position(p.id, a.league)) for p, g in loaded if p is not None and g]
    logs = [(g, pos) for _, g, pos in data]
    print(f"{len(data)} players; learning factors at each test date …", file=sys.stderr)
    cache, res = {}, {k: [] for k in ("none", "rest", "defense", "both")}
    for p, games, pos in data:
        for st, want in tests:
            if want and pos != want:
                continue
            gs = [g for g in games if st in g.stats and g.season_type != "prev"]
            for i in range(8, len(gs)):
                hist, g = gs[:i], gs[i]
                day = adjust._us(g.date)
                if day not in cache:
                    cache[day] = (adjust.learn_rest(logs, a.league, day), adjust.learn_defense(logs, a.league, day))
                rest, dfn = cache[day]
                base = statistics.mean(x.stats[st] for x in hist)
                if base <= 0:
                    continue
                for name, R, D in (("none", None, None), ("rest", rest, None), ("defense", None, dfn), ("both", rest, dfn)):
                    saved = (adjust.USE_REST.get(a.league), adjust.USE_DEFENSE.get(a.league))
                    adjust.USE_REST[a.league], adjust.USE_DEFENSE[a.league] = True, True
                    adj, _ = adjust.for_player(a.league, hist, pos, g.opponent, day, R, D)
                    adjust.USE_REST[a.league], adjust.USE_DEFENSE[a.league] = saved
                    r = _sim(hist, a.league, None, n_sims=2000, seed=i, adj=adj)
                    if not r or not r.has(st):
                        continue
                    for off in (-0.2, 0.0, 0.2):
                        line = max(0.5, round(base * (1 + off)) - 0.5)
                        res[name].append((r.prob_over(st, line)[0], 1.0 if g.stats[st] > line else 0.0))
    for k, v in res.items():
        if v:
            print(f"  {k:<8} n={len(v):6d}  Brier {sum((p - y) ** 2 for p, y in v) / len(v):.4f}")
    print(f"Currently on: rest={adjust.USE_REST.get(a.league)}, defense={adjust.USE_DEFENSE.get(a.league)}"
          " (switches in propedge/adjust.py; lower Brier is better)")
    return 0


# ---------------------------------------------------------------- export

def cmd_export(a) -> int:
    from .export import export
    return export(a, run_scan)


# ---------------------------------------------------------------- backtest

def cmd_backtest(a) -> int:
    """Walk-forward check of the model's calibration on this season's games.

    For each game after the first `warmup`, predict P(over) using only earlier games,
    at lines placed around the player's running average (no historical market lines
    are available for free), then compare predictions with what happened. The
    simulation runs with a neutral context here: ESPN keeps no historical betting
    lines, so the game-line adjustment itself cannot be backtested for free.
    """
    from . import sim as simmod

    stat = stats.resolve_stat(a.league, a.stat)
    if not stat:
        print(f"Unknown stat '{a.stat}'.")
        return 2
    rows = []  # (p_stat, p_sim, p_hit, outcome)
    for name in [n.strip() for n in a.players.split(",") if n.strip()]:
        p, games = load_player(name, a.league, a.season, False)
        games = [g for g in games if stat in g.stats]
        if p is None or not games:
            print(f"  skip: no games for {name}")
            continue
        vals = stat_values(games, stat)
        for i in range(a.warmup, len(vals)):
            hist = vals[:i]
            sr = simmod.simulate(games[:i], a.league, None, n_sims=a.sims, half_life=a.half_life, seed=i)
            if sr is None or not sr.has(stat):
                continue
            base = statistics.mean(hist)
            for off in (-0.25, 0.0, 0.25):
                line = max(0.5, round(base * (1 + off)) - 0.5)
                e = model.estimate(hist, line, stat, half_life=a.half_life, prior_games=a.prior)
                ps, _ = sr.prob_over(stat, line)
                naive = sum(v > line for v in hist) / len(hist)
                rows.append((e.p_over, ps, naive, 1.0 if vals[i] > line else 0.0))
        print(f"  {p.name}: {len(vals)} games")
    if not rows:
        print("No predictions.")
        return 1

    def brier(k):
        return sum((r[k] - r[3]) ** 2 for r in rows) / len(rows)

    def logloss(k):
        eps = 1e-3
        return -sum(math.log(min(max(r[k] if r[3] else 1 - r[k], eps), 1)) for r in rows) / len(rows)

    base_rate = sum(r[3] for r in rows) / len(rows)
    blend = [(0.5 * r[0] + 0.5 * r[1]) for r in rows]
    b_blend = sum((b - r[3]) ** 2 for b, r in zip(blend, rows)) / len(rows)
    b_const = sum((base_rate - r[3]) ** 2 for r in rows) / len(rows)
    print(f"\n{len(rows)} predictions  (Brier score: lower is better)")
    print(f"  simulation        {brier(1):.4f}   log-loss {logloss(1):.4f}")
    print(f"  stat model        {brier(0):.4f}   log-loss {logloss(0):.4f}")
    print(f"  50/50 blend       {b_blend:.4f}")
    print(f"  raw hit rate      {brier(2):.4f}")
    print(f"  constant {base_rate:.2f}     {b_const:.4f}   (uses hindsight: knows the overall hit rate)")
    k = 1 if a.model == "sim" else 0
    print(f"\nCalibration ({'simulation' if k else 'stat model'}):  predicted → actual")
    for lo in [i / 10 for i in range(10)]:
        hi = lo + 0.1
        b = [(r[k], r[3]) for r in rows if lo <= r[k] < hi or (hi >= 1.0 and r[k] >= 1.0)]
        if b:
            print(f"  {lo:.1f}–{hi:.1f}  n={len(b):4d}   avg pred {sum(p for p, _ in b) / len(b):.2f}"
                  f"   actual {sum(y for _, y in b) / len(b):.2f}")
    return 0


# ---------------------------------------------------------------- stats list

def cmd_stats(a) -> int:
    for lg in (LEAGUE_CHOICES if a.league == "all" else [a.league]):
        print(f"{lg.upper()}:")
        for k, v in stats.STATS[lg].items():
            print(f"  {k:<10} {v}")
    return 0


# ---------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="propedge",
                                 description="Season stats vs. Kalshi / Polymarket player-prop lines (NFL, NBA, NHL).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def model_args(p):
        p.add_argument("--half-life", type=float, default=10.0,
                       help="recency half-life in games (0 = weight all games equally; default 10)")
        p.add_argument("--prior", type=float, default=6.0,
                       help="games' worth of weight the parametric fit gets vs. the raw hit rate (default 6)")

    p = sub.add_parser("player", help="analyse one player against one line")
    p.add_argument("name")
    p.add_argument("--league", "-l", choices=LEAGUE_CHOICES, required=True)
    p.add_argument("--stat", "-s", required=True, help="e.g. pts, reb, threes, pass_yds, rec, sog, saves")
    p.add_argument("--line", type=float, required=True,
                   help="over means strictly above this; Kalshi '25+' = line 24.5")
    p.add_argument("--price", help="market YES price to compare: 0.55, 55c, or American odds like -120")
    p.add_argument("--venue", choices=["kalshi", "polymarket"], help="apply that venue's fee to --price")
    p.add_argument("--opp", help="opponent abbreviation, for a vs-opponent hit rate (e.g. BOS)")
    p.add_argument("--season", type=int, help="ESPN season year (default: current)")
    p.add_argument("--playoffs", action="store_true", help="include postseason games")
    p.add_argument("--show", type=int, default=10, help="recent games to list")
    p.add_argument("--date", help="game date YYYY-MM-DD for the betting-line context (default: next game)")
    p.add_argument("--model", choices=["sim", "stat"], default="sim", help="which probability drives fair price/edge")
    p.add_argument("--sims", type=int, default=20000)
    model_args(p)
    p.set_defaults(func=cmd_player)

    p = sub.add_parser("sim", help="simulate a player's next game: full stat projection")
    p.add_argument("name")
    p.add_argument("--team", action="store_true", help="college football: NAME is a team (team props)")
    p.add_argument("--league", "-l", choices=LEAGUE_CHOICES, required=True)
    p.add_argument("--lines", help='optional lines to price, e.g. "pts=27.5,reb=11.5,threes=2.5"')
    p.add_argument("--date", help="game date YYYY-MM-DD (default: next game)")
    p.add_argument("--sims", type=int, default=20000)
    p.add_argument("--season", type=int)
    p.add_argument("--playoffs", action="store_true")
    model_args(p)
    p.set_defaults(func=cmd_sim)

    p = sub.add_parser("scan", help="rank open Kalshi/Polymarket props by model edge")
    p.add_argument("--league", "-l", choices=LEAGUE_CHOICES + ["all"], default="all")
    p.add_argument("--venue", "-v", choices=["kalshi", "polymarket", "all"], default="all")
    p.add_argument("--player", help="only markets for this player (substring)")
    p.add_argument("--stat", help="only this stat")
    p.add_argument("--date", help="only games on this date (YYYY-MM-DD)")
    p.add_argument("--min-edge", type=float, default=0.03, help="minimum edge in dollars (default 0.03 = 3¢)")
    p.add_argument("--min-games", type=int, default=5, help="skip players with fewer games (default 5)")
    p.add_argument("--max-spread", type=float, default=0.15, help="skip markets with a wider bid/ask (default 0.15)")
    p.add_argument("--poly-fee", type=float, default=None,
                   help="override Polymarket's taker fee rate r (fee = r·p·(1−p)); default: each market's own")
    p.add_argument("--top", type=int, default=40)
    p.add_argument("--hide-flagged", action="store_true", help="drop rows with role-change or news? flags")
    p.add_argument("--role-threshold", type=float, default=0.2,
                   help="flag a role change when last-5 playing time moves this much (default 0.2 = 20%%)")
    p.add_argument("--news-edge", type=float, default=0.15,
                   help="flag edges at least this large as 'news?' (default 0.15)")
    p.add_argument("--csv", help="also write every evaluated market to this CSV")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--model", choices=["sim", "stat"], default="sim",
                   help="sim = Monte Carlo game simulation with betting-line context (default); stat = curve fit")
    p.add_argument("--sims", type=int, default=10000, help="simulations per player-game (default 10000)")
    model_args(p)
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("picks", help="MONEY MAKERS: the 3-5 strongest picks")
    p.add_argument("--league", "-l", choices=LEAGUE_CHOICES + ["all"], default="all")
    p.add_argument("--venue", "-v", choices=["kalshi", "polymarket", "all"], default="all")
    p.add_argument("--sims", type=int, default=10000)
    p.add_argument("--workers", type=int, default=8)
    model_args(p)
    p.set_defaults(func=cmd_picks, player=None, stat=None, date=None, max_spread=None, min_games=5, poly_fee=None,
                   role_threshold=0.2, news_edge=0.15, model="sim")

    p = sub.add_parser("parlay", help="build the most likely parlay for a target payout, e.g. --target 2.7")
    p.add_argument("--league", "-l", choices=LEAGUE_CHOICES + ["all"], default="all")
    p.add_argument("--venue", "-v", choices=["kalshi", "polymarket", "all"], default="all")
    p.add_argument("--target", type=float, required=True, help="payout multiplier, e.g. 2.7")
    p.add_argument("--max-legs", type=int, default=4)
    p.add_argument("--min-legs", type=int, default=2)
    p.add_argument("--tol", type=float, default=0.05, help="allowed payout miss, fraction (default 0.05)")
    p.add_argument("--options", type=int, default=3, help="how many alternative parlays to show")
    p.add_argument("--min-leg-win", type=float, default=0.0, help="each leg's win chance at least this, e.g. 0.65")
    p.add_argument("--dates", help="only games on these dates, comma-separated YYYY-MM-DD")
    p.add_argument("--sims", type=int, default=10000)
    p.add_argument("--workers", type=int, default=8)
    model_args(p)
    p.set_defaults(func=cmd_parlay, player=None, stat=None, date=None, max_spread=None, min_games=5, poly_fee=None,
                   role_threshold=0.2, news_edge=0.15, model="sim")

    p = sub.add_parser("export", help="write JSON data for the static website (site/)")
    p.add_argument("--out", default="site/data", help="output folder (default site/data)")
    p.add_argument("--state", default=".state",
                   help="folder holding history.json and market snapshots between runs (default .state)")
    p.add_argument("--league", "-l", choices=LEAGUE_CHOICES + ["all"], default="all")
    p.add_argument("--venue", "-v", choices=["kalshi", "polymarket", "all"], default="all")
    p.add_argument("--min-games", type=int, default=5)
    p.add_argument("--poly-fee", type=float, default=None)
    p.add_argument("--role-threshold", type=float, default=0.2)
    p.add_argument("--news-edge", type=float, default=0.15)
    p.add_argument("--model", choices=["sim", "stat"], default="sim")
    p.add_argument("--sims", type=int, default=10000)
    p.add_argument("--workers", type=int, default=8)
    model_args(p)
    p.set_defaults(func=cmd_export, player=None, stat=None, date=None, max_spread=None)

    p = sub.add_parser("backtest", help="walk-forward calibration check on this season's games")
    p.add_argument("--league", "-l", choices=LEAGUE_CHOICES, required=True)
    p.add_argument("--players", required=True, help="comma-separated names")
    p.add_argument("--stat", "-s", required=True)
    p.add_argument("--season", type=int)
    p.add_argument("--warmup", type=int, default=5)
    p.add_argument("--sims", type=int, default=4000, help="simulations per prediction (default 4000)")
    p.add_argument("--model", choices=["sim", "stat"], default="sim", help="which model's calibration table to show")
    model_args(p)
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("adjust-check", help="backtest the rest / opponent-defense adjustments for a league")
    p.add_argument("--league", "-l", choices=["nba", "nfl", "nhl"], required=True)
    p.set_defaults(func=cmd_adjust_check)

    p = sub.add_parser("stats", help="list stat keys per league")
    p.add_argument("--league", "-l", choices=LEAGUE_CHOICES + ["all"], default="all")
    p.set_defaults(func=cmd_stats)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # quiet exit when piped into head/less
    try:
        return a.func(a)
    except KeyboardInterrupt:
        return 130
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
