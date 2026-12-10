"""Track record: log MONEY MAKERS picks and builder parlays, then grade them from ESPN box scores.

The history is one JSON file. On GitHub it lives on the `history` branch (see the workflow);
locally it is site/data/history.json. Nothing is ever re-priced: each entry keeps the price
and win chance it had when it was first shown.

Grading rules
  * A leg wins when the player's stat in that game is on the picked side of the line.
  * Graded once the game is in the player's ESPN game log and at least 4 hours after the start.
  * No game for the player 48 hours after the start (didn't play, postponed): void.
  * Parlays: any losing leg loses it; void legs drop out and the payout shrinks to the
    remaining legs (the usual sportsbook rule); all legs void -> void.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timedelta, timezone

from . import stats

PARLAY_TARGETS = [2.0, 2.7, 4.0, 6.0]   # logged once per day each, using the builder's defaults
PARLAY_MAX_LEGS = 4
PARLAY_VENUES = ["kalshi"]
PARLAY_TOL = 0.03                       # the builder's default "within ±3%"
STAKE = 10.0                            # $ per pick / parlay in the P&L figures


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _us_day(dt: datetime) -> str:
    return (dt - timedelta(hours=5)).date().isoformat()


def load(path: str | None) -> dict:
    if path and os.path.exists(path):
        try:
            with open(path) as f:
                h = json.load(f)
            if isinstance(h, dict):
                h.setdefault("picks", [])
                h.setdefault("parlays", [])
                h.setdefault("started", h.get("started") or _now().isoformat(timespec="seconds"))
                return h
        except (OSError, ValueError):
            pass
    return {"version": 1, "started": _now().isoformat(timespec="seconds"), "picks": [], "parlays": []}


def _leg(r: dict) -> dict:
    return {
        "league": r["league"], "player": r["player"], "player_id": r.get("player_id"), "stat": r["stat"],
        "line": r["line"], "side": r["side"], "venue": r["venue"], "cost": round(r["cost"], 4),
        "p_adj": round(r["p_adj"], 4) if r.get("p_adj") is not None else None,
        "p_mkt": round(r["p_mkt"], 4) if r.get("p_mkt") is not None else None,
        "date": r.get("date"), "start_time": r.get("start_time"), "game": r.get("game"), "url": r.get("url"),
        "status": "pending", "actual": None,
    }


def _pick_id(r: dict) -> str:
    return "|".join(str(r.get(k)) for k in ("league", "player_id", "stat", "line", "side", "date", "venue"))


def log_new(h: dict, money_makers: list[dict], rows: list[dict], now: datetime | None = None) -> tuple[int, int]:
    """Add MONEY MAKERS not seen before, and today's builder parlays. Returns (new picks, new parlays)."""
    from .picks import adj_prob, build_parlays, side_mid

    now = now or _now()
    stamp = now.isoformat(timespec="seconds")
    seen = {p["id"] for p in h["picks"]}
    new_picks = 0
    for r in money_makers:
        pid = _pick_id(r)
        if pid in seen:
            continue
        h["picks"].append({"id": pid, "logged_at": stamp, **_leg(r)})
        seen.add(pid)
        new_picks += 1

    day = _us_day(now)
    have = {(p["day"], p["target"]) for p in h["parlays"]}
    new_parlays = 0
    for t in PARLAY_TARGETS:
        if (day, t) in have:
            continue
        ps = build_parlays(rows, t, max_legs=PARLAY_MAX_LEGS, venues=PARLAY_VENUES, tol=PARLAY_TOL, k=1)
        if not ps:
            continue
        p = ps[0]
        legs = []
        for l in p["legs"]:
            leg = _leg({**l, "p_adj": adj_prob(l), "p_mkt": side_mid(l)})
            legs.append(leg)
        h["parlays"].append({
            "id": f"{day}|{t}", "day": day, "target": t, "logged_at": stamp,
            "payout": round(p["payout"], 4), "p_hit": round(p["p_hit"], 4), "implied": round(p["implied"], 4),
            "legs": legs, "status": "pending", "payout_settled": None,
        })
        new_parlays += 1
    return new_picks, new_parlays


# --------------------------------------------------------------------- grading

def _start(leg: dict) -> datetime:
    if leg.get("start_time"):
        try:
            return datetime.fromisoformat(leg["start_time"])
        except ValueError:
            pass
    # Fall back to 8pm US Eastern on the game date.
    d = datetime.fromisoformat(leg["date"]).replace(tzinfo=timezone.utc)
    return d + timedelta(hours=25)


def _grade_leg(leg: dict, logs: dict, now: datetime) -> None:
    if leg["status"] != "pending":
        return
    start = _start(leg)
    if now < start + timedelta(hours=4):
        return
    games = logs.get((leg["league"], leg["player_id"]))
    if games is None:
        return  # couldn't fetch this run; try again next time
    game = next((g for g in games if _us_day(g.date) == leg["date"]), None)
    if game is None or leg["stat"] not in game.stats:
        if now > start + timedelta(hours=48):
            leg["status"] = "void"
        return
    v = game.stats[leg["stat"]]
    leg["actual"] = v
    over = v > leg["line"]
    leg["status"] = "win" if over == (leg["side"] == "YES") else "loss"
    leg["graded_at"] = now.isoformat(timespec="seconds")


def grade(h: dict, now: datetime | None = None, fetch=None) -> int:
    """Grade pending picks and parlay legs. Returns how many items changed status."""
    now = now or _now()
    pending = [p for p in h["picks"] if p["status"] == "pending"]
    pending += [l for p in h["parlays"] if p["status"] == "pending" for l in p["legs"] if l["status"] == "pending"]
    if not pending:
        return 0
    fetch = fetch or (lambda lg, pid: stats.game_log(pid, lg, ttl=1800))
    logs = {}
    for lg, pid in {(l["league"], l["player_id"]) for l in pending if now >= _start(l) + timedelta(hours=4)}:
        try:
            logs[(lg, pid)] = fetch(lg, pid)
        except Exception:  # noqa: BLE001 - one bad fetch shouldn't stop grading
            pass

    changed = 0
    for p in h["picks"]:
        before = p["status"]
        _grade_leg(p, logs, now)
        changed += p["status"] != before
    for par in h["parlays"]:
        if par["status"] != "pending":
            continue
        for l in par["legs"]:
            _grade_leg(l, logs, now)
        st = [l["status"] for l in par["legs"]]
        if "loss" in st:
            par["status"] = "loss"
        elif "pending" in st:
            continue
        elif all(s == "void" for s in st):
            par["status"] = "void"
        else:
            par["status"] = "win"
            par["payout_settled"] = round(math.prod(1 / l["cost"] for l in par["legs"] if l["status"] == "win"), 4)
        if par["status"] != "pending":
            par["graded_at"] = now.isoformat(timespec="seconds")
            changed += 1
    return changed


# --------------------------------------------------------------------- summaries

def pick_profit(p: dict) -> float | None:
    if p["status"] == "win":
        return STAKE * (1 - p["cost"]) / p["cost"]
    if p["status"] == "loss":
        return -STAKE
    return 0.0 if p["status"] == "void" else None


def parlay_profit(p: dict) -> float | None:
    if p["status"] == "win":
        return STAKE * (p["payout_settled"] - 1)
    if p["status"] == "loss":
        return -STAKE
    return 0.0 if p["status"] == "void" else None


def summary(items: list[dict], profit_fn, prob_key: str) -> dict:
    done = [i for i in items if i["status"] in ("win", "loss")]
    wins = sum(i["status"] == "win" for i in done)
    profit = sum(profit_fn(i) for i in done)
    return {
        "n": len(items), "graded": len(done), "wins": wins, "losses": len(done) - wins,
        "voids": sum(i["status"] == "void" for i in items), "pending": sum(i["status"] == "pending" for i in items),
        "win_rate": wins / len(done) if done else None,
        "expected_win_rate": (sum(i[prob_key] for i in done if i.get(prob_key) is not None) / len(done)) if done else None,
        "profit": round(profit, 2), "roi": profit / (STAKE * len(done)) if done else None,
    }


def with_summaries(h: dict) -> dict:
    """The history plus precomputed summaries for the site."""
    by_target = {}
    for t in sorted({p["target"] for p in h["parlays"]}):
        by_target[str(t)] = summary([p for p in h["parlays"] if p["target"] == t], parlay_profit, "p_hit")
    return {
        **h, "stake": STAKE,
        "summary": {
            "picks": summary(h["picks"], pick_profit, "p_adj"),
            "parlays": summary(h["parlays"], parlay_profit, "p_hit"),
            "parlays_by_target": by_target,
        },
    }


def save(h: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(h, f, separators=(",", ":"))
    os.replace(tmp, path)
