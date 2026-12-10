"""MONEY MAKERS (the strongest single picks) and the parlay builder.

Both work on the evaluated market rows from cli.run_scan (or data/props.json).

A row's chosen side has a model probability `p` and a cost `c` per $1 contract
(price + taker fee). Its payout multiplier if it wins is 1/c.

Parlay math: legs from different games are treated as independent, so
    payout  = prod(1/c_i)
    P(hit)  = prod(p_i)
    EV/$1   = P(hit) * payout - 1 = prod(p_i / c_i) - 1
At a fixed target payout, the most likely parlay is the one with the largest
sum of log(p_i / c_i), i.e. the most combined edge. That is what the search maximises.

Trusting the market: prop markets are fairly sharp, and the biggest disagreements
with them are usually things a box-score model can't see (injuries, lineups). So
picks and parlays use an adjusted probability, pulled toward the market:
    p_adj = mid + TRUST * (p_model - mid)
where p_model is the lower of the simulation's and the stat model's probability for the side,
and legs where the model and the market disagree by more than MAX_DISAGREE are left out.
TRUST and MAX_DISAGREE are judgment calls (no free history of market prices to fit them on).
The site's JavaScript (site/app.js) mirrors this file; keep them in step.
"""
from __future__ import annotations

import math


def side_prob(r: dict, key: str = "p_over") -> float | None:
    p = r.get(key)
    if p is None:
        return None
    return p if r["side"] == "YES" else 1 - p


TRUST = 0.5           # weight on the model vs. the market mid
MAX_DISAGREE = 0.15   # max |model - market| for a pick or parlay leg


def side_mid(r: dict) -> float | None:
    if r.get("yes_bid") is None or r.get("yes_ask") is None:
        return None
    m = (r["yes_bid"] + r["yes_ask"]) / 2
    return m if r["side"] == "YES" else 1 - m


def model_prob(r: dict) -> float:
    """Lower of the simulation's and the stat model's probability for the chosen side."""
    ps = [x for x in (side_prob(r), side_prob(r, "p_stat_model")) if x is not None]
    return min(ps)


def adj_prob(r: dict) -> float | None:
    m = side_mid(r)
    if m is None:
        return None
    return m + TRUST * (model_prob(r) - m)


def disagreement(r: dict) -> float:
    m = side_mid(r)
    return abs(model_prob(r) - m) if m is not None else 1.0


def conservative_edge(r: dict) -> float:
    """Adjusted (market-anchored, both-models) probability minus cost."""
    p = adj_prob(r)
    return (p - r["cost"]) if p is not None else -1.0


def form_agrees(r: dict) -> bool:
    """Last-10 hit rate on this side is at least the market's implied probability."""
    h = r.get("hit_l10")
    m = side_mid(r)
    if h is None or m is None:
        return False
    return (h if r["side"] == "YES" else 1 - h) >= m


# -------------------------------------------------------------- MONEY MAKERS

MM_RULES = {
    "min_edge": 0.03,        # adjusted edge of at least 3¢ per $1 after fees
    "max_spread": 0.06,      # tight, two-sided book
    "cost_range": (0.25, 0.85),  # skip long shots and near-locks
    "min_win": 0.50,         # adjusted win chance: a money maker should be more likely to win than lose
    "min_games": 8,
    "need_line": True,       # the game has a sportsbook line (full simulation context)
}


def mm_eligible(r: dict, rules: dict = MM_RULES) -> bool:
    if r.get("flags"):
        return False
    if r.get("yes_bid") is None or r.get("yes_ask") is None:
        return False
    if r["yes_ask"] - r["yes_bid"] > rules["max_spread"]:
        return False
    lo, hi = rules["cost_range"]
    if not lo <= r["cost"] <= hi:
        return False
    if (r.get("games") or 0) < rules["min_games"]:
        return False
    if rules["need_line"] and r.get("team_scale") is None:
        return False
    if disagreement(r) > MAX_DISAGREE or not form_agrees(r):
        return False
    if (adj_prob(r) or 0) < rules["min_win"]:
        return False
    return conservative_edge(r) >= rules["min_edge"]


def money_makers(rows: list[dict], n_max: int = 5, rules: dict = MM_RULES) -> list[dict]:
    """Up to n_max picks, best conservative edge first, at most one per player and per game.

    Returns fewer than 3 (even none) rather than padding with weaker picks.
    """
    out, players, games = [], set(), set()
    for r in sorted((r for r in rows if mm_eligible(r, rules)), key=conservative_edge, reverse=True):
        pk = (r["league"], r.get("player_id") or r["player"])
        gk = r.get("game_key") or (r["league"], r.get("date"), r.get("game"))
        if pk in players or gk in games:
            continue
        out.append({**r, "cons_edge": round(conservative_edge(r), 4), "p_side": round(side_prob(r), 4),
                    "p_adj": round(adj_prob(r), 4), "p_mkt": round(side_mid(r), 4)})
        players.add(pk)
        games.add(gk)
        if len(out) >= n_max:
            break
    return out


# -------------------------------------------------------------- parlays

PARLAY_RULES = {
    "max_spread": 0.10,
    "min_games": 6,
    "cost_range": (0.20, 0.92),
    "min_cons_edge": 0.005,  # each leg must be +EV on the adjusted probability
}


def parlay_candidates(rows: list[dict], leagues=None, venues=None, rules: dict = PARLAY_RULES) -> list[dict]:
    out = []
    lo, hi = rules["cost_range"]
    for r in rows:
        if leagues and r["league"] not in leagues:
            continue
        if venues and r["venue"] not in venues:
            continue
        if r.get("flags") or r.get("yes_bid") is None or r.get("yes_ask") is None:
            continue
        if r["yes_ask"] - r["yes_bid"] > rules["max_spread"]:
            continue
        if not lo <= r["cost"] <= hi or (r.get("games") or 0) < rules["min_games"]:
            continue
        if side_prob(r) is None or disagreement(r) > MAX_DISAGREE:
            continue
        if conservative_edge(r) <= rules["min_cons_edge"]:
            continue
        p = adj_prob(r)
        out.append({**r, "p_side": side_prob(r), "p_adj": p, "w": -math.log(r["cost"]), "e": math.log(p / r["cost"])})
    return out


def build_parlays(rows: list[dict], target: float, max_legs: int = 4, min_legs: int = 2, tol: float = 0.05,
                  leagues=None, venues=None, k: int = 3, beam: int = 3000) -> list[dict]:
    """Parlays whose payout is within ±tol of `target`, ranked by model hit probability.

    Beam search over legs (one per game, one per player). Returns up to k distinct parlays
    (no two share more than half their legs).
    """
    if target <= 1:
        return []
    cands = parlay_candidates(rows, leagues, venues)
    # Best leg per (player, stat, side) only, so the search isn't flooded with ladder rungs.
    best = {}
    for c in cands:
        key = (c["league"], c.get("player_id"), c["stat"], c["side"])
        if key not in best or c["e"] > best[key]["e"]:
            best[key] = c
    cands = sorted(best.values(), key=lambda c: c["e"], reverse=True)[:400]
    lt = math.log(target)
    lo, hi = math.log(target * (1 - tol)), math.log(target * (1 + tol))

    # state: (sum_e, sum_w, idx_tuple, games, players)
    states = [(0.0, 0.0, (), frozenset(), frozenset())]
    finals = []
    for depth in range(1, max_legs + 1):
        nxt = []
        for se, sw, idx, gs, ps in states:
            start = idx[-1] + 1 if idx else 0
            for j in range(start, len(cands)):
                c = cands[j]
                w = sw + c["w"]
                if w > hi:
                    continue
                g = c.get("game_key") or (c["league"], c.get("date"), c.get("game"))
                pl = (c["league"], c.get("player_id"))
                if g in gs or pl in ps:
                    continue
                st = (se + c["e"], w, idx + (j,), gs | {g}, ps | {pl})
                nxt.append(st)
                if depth >= min_legs and lo <= w <= hi:
                    finals.append(st)
        # keep states most likely to finish well: high edge, and still room to reach the target
        nxt.sort(key=lambda s: s[0] - 0.02 * abs(lt - s[1]), reverse=True)
        states = nxt[:beam]
        if not states:
            break

    finals.sort(key=lambda s: s[0], reverse=True)
    picked = []
    for se, sw, idx, _, _ in finals:
        if any(len(set(idx) & set(p)) * 2 > len(idx) for p in (q["_idx"] for q in picked)):
            continue
        legs = [cands[j] for j in idx]
        payout = math.exp(sw)
        p_hit = math.prod(l["p_adj"] for l in legs)
        picked.append({
            "_idx": idx, "legs": legs, "payout": payout, "p_hit": p_hit,
            "implied": 1 / payout, "ev": p_hit * payout - 1,
        })
        if len(picked) >= k:
            break
    for p in picked:
        p.pop("_idx")
    return picked
