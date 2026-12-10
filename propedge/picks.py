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
from datetime import datetime, timezone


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


def leg_id(r: dict) -> str:
    """Stable id for a market side (used to lock / exclude legs)."""
    return "|".join(str(r.get(k)) for k in ("league", "player_id", "stat", "line", "side", "venue"))


def _started(r: dict, now: datetime) -> bool:
    st = r.get("start_time")
    if not st:
        return False
    try:
        return datetime.fromisoformat(st) <= now
    except ValueError:
        return False


def _cand(r: dict) -> dict:
    p = adj_prob(r)
    return {**r, "id": leg_id(r), "p_side": side_prob(r), "p_adj": p,
            "w": -math.log(r["cost"]), "e": math.log(p / r["cost"]),
            "g": r.get("game_key") or f"{r['league']}|{r.get('date')}|{r.get('game')}",
            "pl": f"{r['league']}|{r.get('player_id')}"}


def parlay_candidates(rows: list[dict], leagues=None, venues=None, rules: dict = PARLAY_RULES,
                      min_leg_win: float = 0.0, dates=None, now: datetime | None = None,
                      excluded=()) -> list[dict]:
    """Legs that may go in a parlay: un-flagged, liquid, +EV on the market-anchored win chance,
    game not started, and inside the user's filters."""
    now = now or datetime.now(timezone.utc)
    excluded = set(excluded)
    out = []
    lo, hi = rules["cost_range"]
    for r in rows:
        if leagues and r["league"] not in leagues:
            continue
        if venues and r["venue"] not in venues:
            continue
        if dates and r.get("date") not in dates:
            continue
        if r.get("flags") or r.get("yes_bid") is None or r.get("yes_ask") is None:
            continue
        if r["yes_ask"] - r["yes_bid"] > rules["max_spread"]:
            continue
        if not lo <= r["cost"] <= hi or (r.get("games") or 0) < rules["min_games"]:
            continue
        if side_prob(r) is None or disagreement(r) > MAX_DISAGREE:
            continue
        if conservative_edge(r) <= rules["min_cons_edge"] or adj_prob(r) < min_leg_win:
            continue
        if _started(r, now) or leg_id(r) in excluded:
            continue
        out.append(_cand(r))
    return out


def build_parlays(rows: list[dict], target: float, max_legs: int = 4, min_legs: int = 2, tol: float = 0.05,
                  leagues=None, venues=None, k: int = 3, beam: int | None = None, min_leg_win: float = 0.0,
                  dates=None, now: datetime | None = None, locked=(), excluded=(), max_shared: int = 1,
                  same_game: bool = False, pairs: dict | None = None) -> list[dict]:
    """Parlays whose payout is within ±tol of `target`, ranked by win chance at that payout.

    Beam search over legs (one per game, one per player). `locked` leg ids are always included;
    `excluded` ids never are. Returns up to k parlays; alternatives share at most `max_shared`
    legs with each better option (locked legs don't count), so they're real alternatives.
    """
    if target <= 1:
        return []
    now = now or datetime.now(timezone.utc)
    cands = parlay_candidates(rows, leagues, venues, min_leg_win=min_leg_win, dates=dates, now=now,
                              excluded=excluded)
    # Best leg per (player, stat, side) only, so the search isn't flooded with ladder rungs.
    best = {}
    for c in cands:
        key = (c["league"], c.get("player_id"), c["stat"], c["side"])
        if key not in best or c["e"] > best[key]["e"]:
            best[key] = c
    locked = list(dict.fromkeys(locked))
    lock_legs = []
    by_id = {leg_id(r): r for r in rows}
    for lid in locked:
        r = by_id.get(lid)
        if r is None or side_mid(r) is None or _started(r, now):
            continue  # gone from the board (or started): drop the lock
        lock_legs.append(_cand(r))
    lock_ids = {l["id"] for l in lock_legs}
    lock_g = {l["g"] for l in lock_legs}
    lock_p = {l["pl"] for l in lock_legs}

    lt = math.log(target)
    lo, hi = math.log(target * (1 - tol)), math.log(target * (1 + tol))
    base_e = sum(l["e"] for l in lock_legs)
    base_w = sum(l["w"] for l in lock_legs)
    if base_w > hi or len(lock_legs) > max_legs:
        return []

    per_game = 2 if same_game else 1
    pairs = pairs or {}

    def joint(pa, pb, phi):
        j = pa * pb + phi * math.sqrt(max(pa * (1 - pa) * pb * (1 - pb), 0))
        return min(max(j, max(0.0, pa + pb - 1) + 1e-6), min(pa, pb))

    def add(state, j):
        """Add candidate j; returns the new state or None. A second leg from a game uses the pair's
        correlation for the win chance, and prices the payout as a correlation-aware combo would."""
        se, sw, idx, gl, ps = state
        c = cands[j]
        if c["pl"] in ps:
            return None
        here = [i for (g, i) in gl if g == c["g"]]
        if len(here) >= per_game:
            return None
        if not here:
            return (se + c["e"], sw + c["w"], idx + (j,), gl | {(c["g"], j)}, ps | {c["pl"]})
        a_ = lock_by_idx.get(here[0]) or cands[here[0]]
        key = "~".join(sorted([a_["id"], c["id"]]))
        phi = pairs.get(key, 0.0)
        pa, pc = a_["p_adj"], c["p_adj"]
        ma, mc = side_mid(a_), side_mid(c)
        P, Pm = joint(pa, pc, phi), joint(ma, mc, phi)
        dw = c["w"] + math.log(ma * mc / Pm)
        de = math.log(P / pa) + dw
        return (se + de, sw + dw, idx + (j,), gl | {(c["g"], j)}, ps | {c["pl"]})

    # locked legs are pre-placed with negative indexes so add() can find them
    lock_by_idx = {-(i + 1): l for i, l in enumerate(lock_legs)}
    gl0 = frozenset((l["g"], -(i + 1)) for i, l in enumerate(lock_legs))
    state0 = (base_e, base_w, (), gl0, frozenset(lock_p))
    if same_game:   # locked legs' games may take one more leg
        lock_g = set()
    cands = [c for c in sorted(best.values(), key=lambda c: c["e"], reverse=True)
             if c["id"] not in lock_ids and (same_game or c["g"] not in lock_g) and c["pl"] not in lock_p][:400]
    w_min = min((c["w"] for c in cands), default=0.0)
    w_max = max((c["w"] for c in cands), default=0.0)
    states = [state0]
    finals = []
    if len(lock_legs) >= min_legs and lo <= base_w <= hi:
        finals.append(state0)
    for depth in range(len(lock_legs) + 1, max_legs + 1):
        need = max(min_legs - depth, 0)      # legs still required after this one
        room = max_legs - depth              # legs still allowed after this one
        nxt = []
        for st in states:
            idx = st[2]
            start = idx[-1] + 1 if idx else 0
            for j in range(start, len(cands)):
                if st[1] + cands[j]["w"] > hi + 0.5:
                    continue
                ns = add(st, j)
                if ns is None:
                    continue
                w = ns[1]
                # prune partial parlays that can no longer land in the payout window
                if w > hi or w + need * w_min > hi or w + room * w_max < lo:
                    continue
                nxt.append(ns)
                if depth >= min_legs and lo <= w <= hi:
                    finals.append(ns)
        # keep states most likely to finish well: high edge, and on pace for the target
        pace = lt * depth / min_legs if depth < min_legs else lt
        nxt.sort(key=lambda s: s[0] - 0.02 * abs(pace - s[1]), reverse=True)
        states = nxt[:beam or (2500 if max_legs <= 6 else 1000)]
        if not states:
            break

    finals.sort(key=lambda s: s[0], reverse=True)
    picked = []
    for se, sw, idx, _, _ in finals:
        if any(len(set(idx) & set(q["_idx"])) > max_shared for q in picked):
            continue
        legs = lock_legs + [cands[j] for j in idx]
        payout = math.exp(sw)
        p_hit = math.exp(se - sw)                    # = product of win chances, with same-game pairs joint
        picked.append({
            "_idx": idx, "legs": legs, "payout": payout, "p_hit": p_hit,
            "implied": 1 / payout, "ev": p_hit * payout - 1,
            "kelly": max(0.0, (p_hit * payout - 1) / (payout - 1)),
            "same_game": len({l["g"] for l in legs}) < len(legs),
        })
        if len(picked) >= k:
            break
    for p in picked:
        p.pop("_idx")
    return picked
