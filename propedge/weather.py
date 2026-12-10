"""Game-time weather for outdoor NFL and college football games (Open-Meteo, free, no key).

The stadium comes from ESPN's scoreboard (city, state, indoor flag); its coordinates from
Open-Meteo's geocoder; the forecast is averaged over kickoff to three hours after.

Effects (ASSUMPTIONS, modest, in line with public NFL weather studies; not backtested because no
free source pairs past games with their weather; the model-vs-market log will show if they help):
  wind over 10 mph   passing yards per catch -0.8% per mph (max -15%), pass volume -0.4%/mph shifted
                     to the run (+0.4%/mph), field goals -1.5% per mph
  rain/snow          passing efficiency -4%, rushing attempts +3%, field goals -5%
  below 25 F         passing efficiency -3%
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .http import get_json

GEO = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}


def _coords(city: str, state: str | None) -> tuple[float, float] | None:
    try:
        res = get_json(GEO, {"name": city, "count": 10, "country_code": "US"}, ttl=30 * 86400).get("results") or []
    except RuntimeError:
        return None
    want = STATES.get((state or "").upper(), state or "")
    for r in res:
        if not want or r.get("admin1") == want:
            return r["latitude"], r["longitude"]
    return (res[0]["latitude"], res[0]["longitude"]) if res else None


def game_weather(city: str | None, state: str | None, start: datetime | None) -> dict | None:
    """{"wind", "gust", "precip", "temp"} averaged over the game window, or None."""
    if not city or start is None:
        return None
    c = _coords(city, state)
    if c is None:
        return None
    day = start.date().isoformat()
    end = (start + timedelta(hours=3)).date().isoformat()
    try:
        h = get_json(FORECAST, {"latitude": round(c[0], 3), "longitude": round(c[1], 3),
                                "hourly": "wind_speed_10m,wind_gusts_10m,precipitation,temperature_2m",
                                "wind_speed_unit": "mph", "temperature_unit": "fahrenheit", "precipitation_unit": "inch",
                                "timezone": "UTC", "start_date": day, "end_date": end}, ttl=3600).get("hourly") or {}
    except RuntimeError:
        return None
    t0 = start.replace(minute=0, second=0, microsecond=0, tzinfo=None)
    idx = [i for i, t in enumerate(h.get("time", []))
           if t0 <= datetime.fromisoformat(t) <= t0 + timedelta(hours=3)]
    if not idx:
        return None

    def avg(k):
        xs = [h[k][i] for i in idx if h.get(k) and h[k][i] is not None]
        return sum(xs) / len(xs) if xs else None

    return {"wind": avg("wind_speed_10m"), "gust": avg("wind_gusts_10m"), "precip": avg("precipitation"),
            "temp": avg("temperature_2m")}


def adjustments(league: str, wx: dict | None) -> tuple[dict, list[str]]:
    """Simulation-component multipliers (sim.simulate `adj`) and a short note."""
    if not wx or league not in ("nfl", "cfb"):
        return {}, []
    wind = max((wx.get("wind") or 0) - 10, 0)
    eff = max(1 - 0.008 * wind, 0.85)
    vol_p, vol_r = 1 - 0.004 * wind, 1 + 0.004 * wind
    fg = max(1 - 0.015 * wind, 0.7)
    notes = []
    if wind:
        notes.append(f"wind {wx['wind']:.0f} mph")
    if (wx.get("precip") or 0) >= 0.03:
        eff *= 0.96
        vol_r *= 1.03
        fg *= 0.95
        notes.append("rain/snow")
    if wx.get("temp") is not None and wx["temp"] < 25:
        eff *= 0.97
        notes.append(f"{wx['temp']:.0f}°F")
    if not notes:
        return {}, []
    adj = {"pass_ypc": eff, "rec_ypc": eff, "pass_att": vol_p, "targets": vol_p, "rush_att": vol_r,
           # college team props
           "team_pass_yds": eff * vol_p, "team_rec": vol_p, "team_rush_yds": vol_r, "team_rush_att": vol_r,
           "team_yds": (eff * vol_p + vol_r) / 2, "team_fg": fg}
    return adj, ["weather: " + ", ".join(notes)]
