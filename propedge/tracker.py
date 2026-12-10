"""Every market's price over time, and how the model did against the market.

State lives next to history.json (on GitHub: the `history` branch):

  markets.json.gz    open markets: identity, model probabilities and recent YES-price snapshots
  market_log.csv.gz  finished markets: closing price, model probabilities and the outcome

From these come
  * price movement for each open market (since first seen, and over the last 6 hours), and a
    flag when the price has moved sharply against the side the model likes;
  * the model check: how the simulation, the stat model and the market-anchored blend score
    against the closing market price on every graded market, and the TRUST weight that
    would have scored best. Once there is enough data, that weight replaces the 0.5 default.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
import os
from datetime import datetime, timedelta, timezone

MAX_POINTS = 16            # price snapshots kept per open market (only on change)
LOG_DAYS = 60              # graded markets kept in the log
MOVE_HOURS = 6
MOVE_FLAG = 0.08           # an 8¢+ move against the model's side in 6h gets the "moved" flag
MIN_FIT = 1000             # graded markets needed before the fitted TRUST is used
LOG_FIELDS = ["date", "league", "venue", "stat", "line", "player_id", "bid", "ask", "p_sim", "p_stat", "outcome"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def market_key(r: dict) -> str:
    return "|".join(str(r.get(k)) for k in ("league", "player_id", "stat", "line", "venue", "date"))


# ------------------------------------------------------------------ state files

def load(state_dir: str | None) -> dict:
    st = {"open": {}, "log": []}
    if not state_dir:
        return st
    p = os.path.join(state_dir, "markets.json.gz")
    if os.path.exists(p):
        try:
            with gzip.open(p, "rt") as f:
                st["open"] = json.load(f)
        except (OSError, ValueError):
            pass
    p = os.path.join(state_dir, "market_log.csv.gz")
    if os.path.exists(p):
        try:
            with gzip.open(p, "rt", newline="") as f:
                st["log"] = list(csv.DictReader(f))
        except (OSError, ValueError, csv.Error):
            pass
    return st


def save(st: dict, state_dir: str) -> None:
    os.makedirs(state_dir, exist_ok=True)
    with gzip.open(os.path.join(state_dir, "markets.json.gz"), "wt") as f:
        json.dump(st["open"], f, separators=(",", ":"))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=LOG_FIELDS)
    w.writeheader()
    w.writerows(st["log"])
    with gzip.open(os.path.join(state_dir, "market_log.csv.gz"), "wt", newline="") as f:
        f.write(buf.getvalue())


# ------------------------------------------------------------------ snapshots and movement

def _c(x):
    return None if x is None else int(round(100 * x))


def update(st: dict, rows: list[dict], now: datetime | None = None) -> int:
    """Record the current price of every market on the board. Returns markets first seen now."""
    now = now or _now()
    t = int(now.timestamp() // 60)   # minutes since epoch
    new = 0
    for r in rows:
        k = market_key(r)
        e = st["open"].get(k)
        if e is None:
            e = st["open"][k] = {"league": r["league"], "venue": r["venue"], "stat": r["stat"], "line": r["line"],
                                 "player_id": r.get("player_id"), "date": r.get("date"),
                                 "start": r.get("start_time"), "first": t, "pts": []}
            new += 1
        bid, ask = _c(r.get("yes_bid")), _c(r.get("yes_ask"))
        if not e["pts"] or e["pts"][-1][1:] != [bid, ask]:
            e["pts"].append([t, bid, ask])
            e["pts"] = e["pts"][-MAX_POINTS:]
        e["p_sim"] = round(r["p_over"], 4) if r.get("p_over") is not None else None
        e["p_stat"] = round(r["p_stat_model"], 4) if r.get("p_stat_model") is not None else None
        e["start"] = r.get("start_time") or e.get("start")
    return new


def _mid(pt):
    _, b, a = pt
    if b is None and a is None:
        return None
    if b is None or a is None:
        return (b if b is not None else a) / 100
    return (b + a) / 200


def movement(st: dict, r: dict, now: datetime | None = None) -> tuple[float | None, float | None]:
    """(move since first seen, move over the last MOVE_HOURS) in YES-price dollars."""
    e = st["open"].get(market_key(r))
    if not e or not e["pts"]:
        return None, None
    now_mid = _mid(e["pts"][-1])
    if now_mid is None:
        return None, None
    first = next((m for m in (_mid(p) for p in e["pts"]) if m is not None), None)
    t_now = int((now or _now()).timestamp() // 60)
    cutoff = t_now - MOVE_HOURS * 60
    before = [p for p in e["pts"] if p[0] <= cutoff]
    ref = _mid(before[-1]) if before else first
    return (now_mid - first if first is not None else None,
            now_mid - ref if ref is not None else None)


def moved_against(r: dict, move_6h: float | None) -> bool:
    """The price moved sharply away from the side the model likes (often news)."""
    if move_6h is None:
        return False
    return (r["side"] == "YES" and move_6h <= -MOVE_FLAG) or (r["side"] == "NO" and move_6h >= MOVE_FLAG)


# ------------------------------------------------------------------ settle into the log

def settle(st: dict, results: dict, now: datetime | None = None) -> int:
    """Move finished markets into the log using the results archive. Returns how many were logged."""
    now = now or _now()
    done = 0
    for k in list(st["open"]):
        e = st["open"][k]
        rk = f"{e['league']}|{e['player_id']}|{e['date']}"
        res = results.get(rk)
        stale = False
        try:
            stale = now - datetime.fromisoformat(e["date"]).replace(tzinfo=timezone.utc) > timedelta(days=4)
        except (TypeError, ValueError):
            stale = True
        if res and res.get("status") == "final" and e["stat"] in res.get("s", {}):
            # closing price: the last snapshot taken before the start
            pts = e["pts"]
            if e.get("start"):
                try:
                    smin = int(datetime.fromisoformat(e["start"]).timestamp() // 60)
                    pts = [p for p in pts if p[0] <= smin] or pts[:1]
                except ValueError:
                    pass
            last = pts[-1] if pts else [0, None, None]
            st["log"].append({
                "date": e["date"], "league": e["league"], "venue": e["venue"], "stat": e["stat"], "line": e["line"],
                "player_id": e["player_id"], "bid": last[1], "ask": last[2], "p_sim": e.get("p_sim"),
                "p_stat": e.get("p_stat"), "outcome": 1 if res["s"][e["stat"]] > float(e["line"]) else 0,
            })
            del st["open"][k]
            done += 1
        elif (res and res.get("status") == "void") or stale:
            del st["open"][k]
    cutoff = (now - timedelta(days=LOG_DAYS)).date().isoformat()
    st["log"] = [x for x in st["log"] if str(x["date"]) >= cutoff]
    return done


# ------------------------------------------------------------------ model check

def _f(x):
    try:
        v = float(x)
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None


def _scores(pairs):
    eps = 1e-3
    n = len(pairs)
    if not n:
        return None
    brier = sum((p - y) ** 2 for p, y in pairs) / n
    ll = -sum(math.log(min(max(p if y else 1 - p, eps), 1)) for p, y in pairs) / n
    return {"brier": round(brier, 4), "log_loss": round(ll, 4)}


def model_check(st: dict, trust_default: float = 0.5) -> dict:
    """Score the simulation, stat model and blends against the closing market on graded markets."""
    rows = []
    for x in st["log"]:
        b, a, ps, pt, y = _f(x["bid"]), _f(x["ask"]), _f(x["p_sim"]), _f(x["p_stat"]), _f(x["outcome"])
        if b is None or a is None or ps is None or y is None:
            continue
        mid = (b + a) / 200
        if not 0.02 <= mid <= 0.98:
            continue   # one-sided or settled-looking books tell us nothing
        rows.append({"league": x["league"], "mid": mid, "bid": b / 100, "ask": a / 100, "sim": ps,
                     "stat": pt if pt is not None else ps, "y": y})
    out = {"n": len(rows), "trust_default": trust_default, "trust": trust_default, "trust_fitted": None}
    if not rows:
        return out

    def blend(r, t):   # YES-side version of picks.adj_prob (simulation pulled toward the market mid)
        return r["mid"] + t * (r["sim"] - r["mid"])

    out["scores"] = {
        "market": _scores([(r["mid"], r["y"]) for r in rows]),
        "simulation": _scores([(r["sim"], r["y"]) for r in rows]),
        "stat_model": _scores([(r["stat"], r["y"]) for r in rows]),
        "blend_default": _scores([(blend(r, trust_default), r["y"]) for r in rows]),
    }
    grid = [i / 20 for i in range(21)]
    ll = {t: _scores([(blend(r, t), r["y"]) for r in rows])["log_loss"] for t in grid}
    best = min(ll, key=ll.get)
    out["trust_curve"] = [[t, ll[t]] for t in grid]
    out["trust_fitted"] = best
    if len(rows) >= MIN_FIT:
        out["trust"] = min(max(best, 0.1), 0.9)

    # Would betting the model's edges at the closing price have paid? (taker fee approx 0.07·p·(1-p))
    bets = []
    for r in rows:
        p = blend(r, out["trust"])
        cy = r["ask"] + 0.07 * r["ask"] * (1 - r["ask"])
        cn = (1 - r["bid"]) + 0.07 * r["bid"] * (1 - r["bid"])
        if p - cy >= 0.03:
            bets.append((cy, r["y"]))
        elif (1 - p) - cn >= 0.03:
            bets.append((cn, 1 - r["y"]))
    if bets:
        profit = sum((1 - c) / c if y else -1 for c, y in bets)
        out["edge_bets"] = {"n": len(bets), "win_rate": round(sum(y for _, y in bets) / len(bets), 4),
                            "avg_price": round(sum(c for c, _ in bets) / len(bets), 4),
                            "roi": round(profit / len(bets), 4)}

    cal = []
    for lo in [i / 10 for i in range(10)]:
        b = [r for r in rows if lo <= r["sim"] < lo + 0.1 or (lo == 0.9 and r["sim"] == 1)]
        if b:
            cal.append([round(lo + 0.05, 2), round(sum(r["sim"] for r in b) / len(b), 3),
                        round(sum(r["mid"] for r in b) / len(b), 3), round(sum(r["y"] for r in b) / len(b), 3), len(b)])
    out["calibration"] = cal   # [bucket centre, avg sim, avg market, actual, n]
    by = {}
    for lg in sorted({r["league"] for r in rows}):
        rr = [r for r in rows if r["league"] == lg]
        by[lg] = {"n": len(rr), "market": _scores([(r["mid"], r["y"]) for r in rr]),
                  "simulation": _scores([(r["sim"], r["y"]) for r in rr])}
    out["by_league"] = by
    return out
