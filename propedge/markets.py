"""Open player-prop markets from Kalshi and Polymarket, normalised to one shape.

Every market is expressed as: "Will <player>'s <stat> be OVER <line>?" with the
top-of-book bid/ask for the YES (over) side, in dollars per $1 contract.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from .http import get_json

KALSHI_API = "https://api.elections.kalshi.com/trade-api/v2"
POLY_API = "https://gamma-api.polymarket.com"

# Kalshi series ticker -> canonical stat key. Every market in these series is "Player: N+ stat".
KALSHI_SERIES = {
    "nba": {
        "KXNBAPTS": "pts", "KXNBAREB": "reb", "KXNBAAST": "ast", "KXNBA3PT": "threes",
        "KXNBAPRA": "pra", "KXNBAPR": "pr", "KXNBAPA": "pa", "KXNBARA": "ra",
        "KXNBASTL": "stl", "KXNBABLK": "blk", "KXNBASTOCK": "stocks", "KXNBAFTM": "ftm",
        "KXNBA2D": "dd", "KXNBA3D": "td",
    },
    "nfl": {
        "KXNFLPASSYDS": "pass_yds", "KXNFLPASSTDS": "pass_td", "KXNFLPASSATT": "pass_att",
        "KXNFLRSHYDS": "rush_yds", "KXNFLRSHATT": "rush_att", "KXNFLRECYDS": "rec_yds",
        "KXNFLREC": "rec", "KXNFLRRYDS": "rr_yds", "KXNFLTD": "tds",
    },
    "nhl": {
        "KXNHLPTS": "pts", "KXNHLGOAL": "goals", "KXNHLAST": "ast", "KXNHLSAVE": "saves",
        "KXNHLSOG": "sog",
    },
    # College football: Kalshi only lists team props ("Texas: 50+ rushing yards", "Navy over 6.5 points scored").
    "cfb": {
        "KXNCAAFTEAMTOTAL": "team_pts", "KXNCAAFTEAMRSHYDS": "team_rush_yds", "KXNCAAFTEAMRECYDS": "team_pass_yds",
        "KXNCAAFTEAMYDS": "team_yds", "KXNCAAFTEAMRSHATT": "team_rush_att", "KXNCAAFTEAMREC": "team_rec",
        "KXNCAAFTEAMTD": "team_td", "KXNCAAFTEAMRSHTD": "team_rush_td", "KXNCAAFTEAMRECTD": "team_rec_td",
        "KXNCAAFTEAMFG": "team_fg", "KXNCAAFTEAMTO": "team_to", "KXNCAAFTEAMINT": "team_def_int",
    },
}

POLY_SERIES = {"nba": 10345, "nfl": 12185, "nhl": 10346, "cfb": 12756}

# Polymarket sportsMarketType -> (canonical stat, fixed line or None to read the market's line)
POLY_TYPES = {
    "nba": {
        "points": ("pts", None), "rebounds": ("reb", None), "assists": ("ast", None),
        "threes": ("threes", None), "steals": ("stl", None), "blocks": ("blk", None),
        "points_rebounds_assists": ("pra", None), "pra": ("pra", None),
        "double_double": ("dd", 0.5), "triple_double": ("td", 0.5),
    },
    "nfl": {
        "passing_yards": ("pass_yds", None), "passing_touchdowns": ("pass_td", None),
        "passing_attempts": ("pass_att", None), "completions": ("pass_cmp", None),
        "interceptions": ("ints", None), "rushing_yards": ("rush_yds", None),
        "rushing_attempts": ("rush_att", None), "receiving_yards": ("rec_yds", None),
        "receptions": ("rec", None), "rushing_receiving_yards": ("rr_yds", None),
        "anytime_touchdowns": ("tds", 0.5), "two_plus_touchdowns": ("tds", 1.5),
        "longest_reception": ("long_rec", None),
    },
    "nhl": {
        "points": ("pts", None), "goals": ("goals", None), "assists": ("ast", None),
        "shots": ("sog", None), "shots_on_goal": ("sog", None), "saves": ("saves", None),
        "anytime_goal": ("goals", 0.5), "anytime_goalscorer": ("goals", 0.5),
        "power_play_points": ("ppp", None),
    },
}
# Polymarket college football has only game lines today; if it adds player props they use the NFL names.
POLY_TYPES["cfb"] = dict(POLY_TYPES["nfl"])

_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


@dataclass
class PropMarket:
    venue: str              # "kalshi" | "polymarket"
    league: str
    player: str
    stat: str               # canonical stat key
    line: float             # YES wins if stat > line
    yes_bid: float | None   # best bid for YES/OVER, dollars
    yes_ask: float | None   # best ask for YES/OVER, dollars
    last: float | None
    game: str
    game_date: date | None
    start_time: datetime | None
    market_id: str
    url: str
    title: str
    volume: float | None = None
    fee_rate: float = 0.0
    fee_exp: float = 1.0

    @property
    def mid(self) -> float | None:
        if self.yes_bid is not None and self.yes_ask is not None:
            return (self.yes_bid + self.yes_ask) / 2
        return self.yes_ask if self.yes_ask is not None else self.yes_bid


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v


def _today_us() -> date:
    # US sports dates: treat "today" as US Eastern-ish so late games still count as today's.
    return (datetime.now(timezone.utc) - timedelta(hours=5)).date()


# --- Kalshi -------------------------------------------------------------------

def _kalshi_game(event_ticker: str) -> tuple[date | None, str]:
    # e.g. KXNBAPTS-26DEC10DENGSW -> (2026-12-10, "DENGSW")
    m = re.search(r"-(\d{2})([A-Z]{3})(\d{2})([A-Z0-9]*)$", event_ticker)
    if not m:
        return None, ""
    yy, mon, dd, teams = m.groups()
    try:
        return date(2000 + int(yy), _MONTHS[mon], int(dd)), teams
    except (KeyError, ValueError):
        return None, teams


def kalshi_markets(league: str, series: list[str] | None = None, include_past: bool = False,
                   ttl: float = 120) -> list[PropMarket]:
    out = []
    today = _today_us()
    now = datetime.now(timezone.utc)
    for tick, stat in KALSHI_SERIES[league].items():
        if series and tick not in series:
            continue
        cursor = None
        for _ in range(25):  # safety cap on pages
            params = {"series_ticker": tick, "status": "open", "limit": 1000}
            if cursor:
                params["cursor"] = cursor
            data = get_json(f"{KALSHI_API}/markets", params, ttl=ttl)
            for m in data.get("markets", []):
                title = m.get("title") or ""
                if m.get("floor_strike") is None:
                    continue
                if ":" in title:
                    player = title.split(":", 1)[0].strip()          # "Texas: 50+ rushing yards"
                elif " over " in title:
                    player = title.split(" over ", 1)[0].strip()     # "Navy over 6.5 points scored"
                else:
                    continue
                if m.get("strike_type") not in (None, "greater"):
                    continue
                if " D/ST" in title or "/ST:" in title:
                    continue  # team defense/special-teams markets: no player log
                gdate, teams = _kalshi_game(m.get("event_ticker", ""))
                if not include_past and gdate and gdate < today - timedelta(days=1):
                    continue  # game long over; waiting to settle
                # Kalshi gives no start time; expected expiration is ~3h after the start.
                start = None
                exp = m.get("expected_expiration_time")
                if exp:
                    try:
                        start = datetime.fromisoformat(exp.replace("Z", "+00:00")) - timedelta(hours=3)
                    except ValueError:
                        start = None
                if not include_past and start and start < now:
                    continue  # (probably) already started
                bid = _f(m.get("yes_bid_dollars"))
                ask = _f(m.get("yes_ask_dollars"))
                out.append(PropMarket(
                    venue="kalshi", league=league, player=player, stat=stat,
                    line=float(m["floor_strike"]),
                    yes_bid=bid if bid and bid > 0 else None,
                    yes_ask=ask if ask and ask < 1 else None,
                    last=_f(m.get("last_price_dollars")),
                    game=teams, game_date=gdate, start_time=start,
                    market_id=m["ticker"],
                    url=f"https://kalshi.com/markets/{tick.lower()}",
                    title=title, volume=_f(m.get("volume_fp") or m.get("volume")),
                    fee_rate=0.07, fee_exp=1.0,
                ))
            cursor = data.get("cursor")
            if not cursor or not data.get("markets"):
                break
    return out


# --- Polymarket -----------------------------------------------------------------

_POLY_Q = re.compile(r"^(?P<player>.+?):\s*(?P<stat>.+?)\s+O/U\s+(?P<line>-?\d+(?:\.\d+)?)\s*$")
_POLY_YESNO = re.compile(r"^(?P<player>.+?):\s*(?P<stat>.+?)\s*$")


def _jl(x):
    if isinstance(x, str):
        try:
            return json.loads(x)
        except ValueError:
            return None
    return x


def polymarket_markets(league: str, include_past: bool = False, ttl: float = 120,
                       max_pages: int = 20) -> list[PropMarket]:
    out = []
    now = datetime.now(timezone.utc)
    types = POLY_TYPES[league]
    end_min = (now - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen = set()
    for page in range(max_pages):
        params = {"series_id": POLY_SERIES[league], "closed": "false", "limit": 50,
                  "offset": page * 50, "end_date_min": end_min, "order": "startDate", "ascending": "true"}
        events = get_json(f"{POLY_API}/events", params, ttl=ttl)
        if not isinstance(events, list) or not events:
            break
        for e in events:
            for m in e.get("markets") or []:
                smt = m.get("sportsMarketType")
                if smt not in types or m.get("closed") or not m.get("active", True):
                    continue
                if m.get("id") in seen:
                    continue
                seen.add(m.get("id"))
                stat, fixed_line = types[smt]
                q = (m.get("question") or "").strip()
                mt = _POLY_Q.match(q)
                if mt:
                    player = mt.group("player")
                    line = fixed_line if fixed_line is not None else float(mt.group("line"))
                else:
                    my = _POLY_YESNO.match(q)
                    if not my or fixed_line is None:
                        continue
                    player, line = my.group("player"), fixed_line
                if m.get("line") is not None and fixed_line is None:
                    line = float(m["line"])
                outcomes = _jl(m.get("outcomes")) or []
                if not outcomes or str(outcomes[0]).lower() not in ("over", "yes"):
                    continue  # bid/ask below are quoted for outcome[0]
                start = None
                gst = m.get("gameStartTime")
                if gst:
                    try:
                        start = datetime.fromisoformat(gst.replace(" ", "T").replace("+00", "+00:00"))
                    except ValueError:
                        start = None
                if not include_past and start and start < now:
                    continue  # already started
                bid, ask = _f(m.get("bestBid")), _f(m.get("bestAsk"))
                sched = m.get("feeSchedule") or {}
                if m.get("feesEnabled") is False:
                    fee_rate, fee_exp = 0.0, 1.0
                else:
                    fee_rate = _f(sched.get("rate"))
                    fee_rate = 0.05 if fee_rate is None else fee_rate
                    fee_exp = _f(sched.get("exponent")) or 1.0
                title = e.get("title") or ""
                out.append(PropMarket(
                    venue="polymarket", league=league, player=player.strip(), stat=stat, line=line,
                    yes_bid=bid if bid and bid > 0 else None,
                    yes_ask=ask if ask and ask < 1 else None,
                    last=_f(m.get("lastTradePrice")),
                    game=title.replace(" - Player Props", ""),
                    game_date=(start - timedelta(hours=5)).date() if start else None,  # US date
                    start_time=start,
                    market_id=str(m.get("id")),
                    url=f"https://polymarket.com/event/{e.get('slug')}",
                    title=q, volume=_f(m.get("volumeNum") or m.get("volume")),
                    fee_rate=fee_rate, fee_exp=fee_exp,
                ))
        if len(events) < 50:
            break
    return out


def fetch_markets(leagues: list[str], venues: list[str], include_past: bool = False) -> list[PropMarket]:
    """All open props. One venue/league failing (outage, blocked network) doesn't stop the rest."""
    import sys

    out = []
    for lg in leagues:
        for venue, fn in (("kalshi", kalshi_markets), ("polymarket", polymarket_markets)):
            if venue not in venues:
                continue
            try:
                out += fn(lg, include_past=include_past)
            except RuntimeError as e:
                print(f"warning: skipped {venue} {lg.upper()}: {e}", file=sys.stderr)
    return out
