"""Track record: MONEY MAKERS picks, plus a results archive that grades tracked parlays.

The history is one JSON file. On GitHub it lives on the `history` branch (see the workflow);
locally it is site/data/history.json. It holds:

  picks    every MONEY MAKERS pick, logged the first time it appears, at the price shown then.
  results  final stat lines for every player who had a market, keyed "league|player_id|date"
           and kept RESULTS_DAYS days. The site grades the parlays you mark with "Track this
           parlay" in your own browser against these (tracked parlays live in your browser,
           not here), and picks are graded from them too.

Grading rules
  * A game is looked up once it is at least 4 hours past its start.
  * No game for the player 48 hours after the start (didn't play, postponed): void.
  * A leg wins when the player's stat is on the picked side of the line.
  * Parlays (graded in the browser): any losing leg loses it; void legs drop out and the
    payout shrinks to the remaining legs (the usual sportsbook rule); all legs void -> void.
"""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import stats

STAKE = 10.0          # $ per pick in the P&L figures
RESULTS_DAYS = 21     # how long finished stat lines are kept for grading tracked parlays


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _us_day(dt: datetime) -> str:
    return (dt - timedelta(hours=5)).date().isoformat()


def load(path: str | None) -> dict:
    h = None
    if path and os.path.exists(path):
        try:
            with open(path) as f:
                h = json.load(f)
        except (OSError, ValueError):
            h = None
    if not isinstance(h, dict):
        h = {"version": 2, "started": _now().isoformat(timespec="seconds")}
    h.setdefault("started", _now().isoformat(timespec="seconds"))
    h.setdefault("picks", [])
    h.setdefault("results", {})
    h.pop("parlays", None)     # v1 auto-logged parlays; parlays are now tracked by the user
    h.pop("summary", None)
    h["version"] = 2
    return h


def result_key(league: str, player_id, date: str) -> str:
    return f"{league}|{player_id}|{date}"


def _start(start_time: str | None, date: str) -> datetime:
    if start_time:
        try:
            return datetime.fromisoformat(start_time)
        except ValueError:
            pass
    # Fall back to 8pm US Eastern on the game date.
    return datetime.fromisoformat(date).replace(tzinfo=timezone.utc) + timedelta(hours=25)


def _pick_id(r: dict) -> str:
    return "|".join(str(r.get(k)) for k in ("league", "player_id", "stat", "line", "side", "date", "venue"))


def log_picks(h: dict, money_makers: list[dict], now: datetime | None = None) -> list[dict]:
    """Add MONEY MAKERS not seen before. Returns the newly added picks (for alerts)."""
    stamp = (now or _now()).isoformat(timespec="seconds")
    seen = {p["id"] for p in h["picks"]}
    added = []
    for r in money_makers:
        pid = _pick_id(r)
        if pid in seen:
            continue
        h["picks"].append({
            "id": pid, "logged_at": stamp, "league": r["league"], "player": r["player"],
            "player_id": r.get("player_id"), "stat": r["stat"], "line": r["line"], "side": r["side"],
            "venue": r["venue"], "cost": round(r["cost"], 4),
            "p_adj": round(r["p_adj"], 4) if r.get("p_adj") is not None else None,
            "p_mkt": round(r["p_mkt"], 4) if r.get("p_mkt") is not None else None,
            "date": r.get("date"), "start_time": r.get("start_time"), "game": r.get("game"),
            "url": r.get("url"), "status": "pending", "actual": None,
        })
        seen.add(pid)
        added.append(r)
    return added


def watch_results(h: dict, rows: list[dict]) -> int:
    """Make sure every player-game on the board gets its final stat line recorded later."""
    res = h["results"]
    added = 0
    for r in rows:
        if not r.get("player_id") or not r.get("date"):
            continue
        k = result_key(r["league"], r["player_id"], r["date"])
        e = res.get(k)
        if e is None:
            e = res[k] = {"start": r.get("start_time"), "want": [], "status": "pending"}
            added += 1
        if r["stat"] not in e["want"]:
            e["want"].append(r["stat"])
            if e["status"] == "final":
                e["status"] = "pending"   # a new stat to fill in for an already-finished game
    return added


def grade(h: dict, now: datetime | None = None, fetch=None, workers: int = 8) -> int:
    """Fill in finished games, then grade pending picks from them. Returns items newly settled."""
    now = now or _now()
    res = h["results"]
    due = [k for k, e in res.items()
           if e["status"] == "pending" and now >= _start(e.get("start"), k.split("|")[2]) + timedelta(hours=4)]
    def _default_fetch(lg, pid):
        if str(pid).startswith("team-"):          # college football team props
            from .teams import team_game_log
            return team_game_log(pid, ttl=1800)
        return stats.game_log(pid, lg, ttl=1800)

    fetch = fetch or _default_fetch

    def get(key_pair):
        lg, pid = key_pair
        try:
            return key_pair, fetch(lg, pid)
        except Exception:  # noqa: BLE001 - one bad fetch shouldn't stop grading; retried next run
            return key_pair, None

    logs = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for kp, games in ex.map(get, sorted({tuple(k.split("|")[:2]) for k in due})):
            logs[kp] = games

    settled = 0
    for k in due:
        lg, pid, date = k.split("|")
        e = res[k]
        games = logs.get((lg, pid))
        if games is None:
            continue
        game = next((g for g in games if _us_day(g.date) == date), None)
        if game is None:
            if now > _start(e.get("start"), date) + timedelta(hours=48):
                e["status"] = "void"
                settled += 1
            continue
        e["s"] = {st: game.stats.get(st) for st in e["want"] if st in game.stats}
        e["status"] = "final"
        settled += 1

    for p in h["picks"]:
        if p["status"] != "pending":
            continue
        e = res.get(result_key(p["league"], p["player_id"], p["date"]))
        if not e or e["status"] == "pending":
            continue
        if e["status"] == "void" or p["stat"] not in e.get("s", {}):
            p["status"] = "void"
        else:
            v = e["s"][p["stat"]]
            p["actual"] = v
            p["status"] = "win" if (v > p["line"]) == (p["side"] == "YES") else "loss"
        p["graded_at"] = now.isoformat(timespec="seconds")
        settled += 1

    # Keep the archive small: drop finished games older than RESULTS_DAYS.
    cutoff = (now - timedelta(days=RESULTS_DAYS)).date().isoformat()
    for k in [k for k in res if k.split("|")[2] < cutoff]:
        del res[k]
    return settled


# --------------------------------------------------------------------- summaries

def pick_profit(p: dict) -> float | None:
    if p["status"] == "win":
        return STAKE * (1 - p["cost"]) / p["cost"]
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
    return {**h, "stake": STAKE, "summary": {"picks": summary(h["picks"], pick_profit, "p_adj")}}


def save(h: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(h, f, separators=(",", ":"))
    os.replace(tmp, path)
