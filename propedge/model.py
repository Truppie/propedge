"""Probability that a player's stat clears a line, from this season's game log.

Method (kept deliberately simple and transparent):
  1. Recency weights: game i of n gets weight 0.5 ** ((n-1-i) / half_life).
  2. Parametric fit on the weighted mean/variance:
       - count stats (points, rebounds, goals, TDs, ...): negative binomial
         (Poisson when the data are not over-dispersed)
       - yardage / minutes: normal with a continuity correction
     The variance is inflated by (1 + 1/n_eff) to reflect small-sample uncertainty.
  3. The weighted empirical hit rate is smoothed toward the parametric probability
     (a Beta prior worth `prior_games` games). That blend is the final estimate.

It does not know about injuries, lineups, opponent strength, pace, weather or game
script. Treat the output as a baseline to compare against the market, not a verdict.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

NORMAL_STATS = {"pass_yds", "rush_yds", "min", "toi",
                "team_pts", "team_rush_yds", "team_pass_yds", "team_yds", "team_rush_att", "team_rec"}
# Non-negative and right-skewed (a few big games): gamma fits the tail far better than a normal.
GAMMA_STATS = {"rec_yds", "rr_yds", "long_rec"}
P_MIN, P_MAX = 0.01, 0.99   # never claim certainty from a season of box scores


@dataclass
class Estimate:
    p_over: float          # final blended P(stat > line)
    p_push: float          # P(stat == line); non-zero only for whole-number lines
    p_model: float         # parametric only
    p_emp: float           # recency-weighted empirical hit rate (unsmoothed)
    dist: str
    mean: float            # recency-weighted mean
    sd: float
    n: int
    n_eff: float


def recency_weights(n: int, half_life: float) -> list[float]:
    if half_life <= 0:
        return [1.0] * n
    return [0.5 ** ((n - 1 - i) / half_life) for i in range(n)]


def weighted_moments(xs: list[float], ws: list[float]) -> tuple[float, float, float]:
    sw = sum(ws)
    mean = sum(w * x for w, x in zip(ws, xs)) / sw
    var = sum(w * (x - mean) ** 2 for w, x in zip(ws, xs)) / sw
    n_eff = sw * sw / sum(w * w for w in ws)
    if n_eff > 1:
        var *= n_eff / (n_eff - 1)  # unbiased-ish
    return mean, var, n_eff


def normal_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def gamma_cdf(x: float, shape: float, scale: float) -> float:
    """Regularized lower incomplete gamma P(shape, x/scale) (series / continued fraction)."""
    if x <= 0:
        return 0.0
    a, z = shape, x / scale
    gln = math.lgamma(a)
    if z < a + 1:
        term = total = 1.0 / a
        ap = a
        for _ in range(500):
            ap += 1
            term *= z / ap
            total += term
            if abs(term) < abs(total) * 1e-12:
                break
        return min(1.0, total * math.exp(-z + a * math.log(z) - gln))
    # continued fraction for the upper tail (Lentz)
    b = z + 1 - a
    c, d = 1e300, 1 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-12:
            break
    return max(0.0, 1.0 - math.exp(-z + a * math.log(z) - gln) * h)


def nb_cdf(k: int, mean: float, var: float) -> float:
    """P(X <= k) for a negative binomial with the given mean/variance (Poisson if var <= mean)."""
    if k < 0:
        return 0.0
    mean = max(mean, 1e-3)
    if var <= mean * 1.0001:
        # Poisson
        term = math.exp(-mean)
        total = term
        for i in range(1, k + 1):
            term *= mean / i
            total += term
        return min(total, 1.0)
    r = mean * mean / (var - mean)
    p = r / (r + mean)
    log_p, log_q = math.log(p), math.log1p(-p)
    total = 0.0
    for i in range(k + 1):
        total += math.exp(math.lgamma(i + r) - math.lgamma(r) - math.lgamma(i + 1) + r * log_p + i * log_q)
    return min(total, 1.0)


def estimate(values: list[float], line: float, stat: str, half_life: float = 10.0,
             prior_games: float = 6.0) -> Estimate | None:
    """P(value > line) for the next game. `values` are oldest-first."""
    n = len(values)
    if n == 0:
        return None
    ws = recency_weights(n, half_life)
    mean, var, n_eff = weighted_moments(values, ws)
    var_pred = var * (1 + 1 / max(n_eff, 1.0))

    whole = abs(line - round(line)) < 1e-9
    thresh = math.floor(line)  # over means value >= thresh + 1
    if stat in NORMAL_STATS:
        sd = math.sqrt(max(var_pred, 1e-6))
        if sd < 1e-6:
            sd = max(abs(mean) * 0.25, 1.0)
        p_le = normal_cdf((thresh + 0.5 - mean) / sd)
        p_lt = normal_cdf((thresh - 0.5 - mean) / sd) if whole else p_le
        dist = "normal"
    elif stat in GAMMA_STATS:
        m = max(mean, 0.5)
        v = max(var_pred, m)
        shape, scale = m * m / v, v / m
        p_le = gamma_cdf(thresh + 0.5, shape, scale)
        p_lt = gamma_cdf(thresh - 0.5, shape, scale) if whole else p_le
        dist, sd = "gamma", math.sqrt(v)
    else:
        # A stat the player hasn't recorded yet (e.g. 0 TDs in 12 games) still has a small chance:
        # floor the rate at half an event over the sample (Jeffreys prior on a Poisson rate).
        mean = max(mean, 0.5 / sum(ws))
        var_c = max(var_pred, mean * 1.0)  # never under-dispersed
        p_le = nb_cdf(int(thresh), mean, var_c)
        p_lt = nb_cdf(int(thresh) - 1, mean, var_c) if whole else p_le
        dist = "poisson" if var_c <= mean * 1.0001 else "neg-binomial"
        sd = math.sqrt(var_c)
    p_model = 1 - p_le
    p_push_model = (p_le - p_lt) if whole else 0.0

    sw = sum(ws)
    hits = sum(w for w, v in zip(ws, values) if v > line)
    p_emp = hits / sw
    p_over = (hits + prior_games * p_model) / (sw + prior_games)
    if whole:
        pushes = sum(w for w, v in zip(ws, values) if v == line)
        p_push = (pushes + prior_games * p_push_model) / (sw + prior_games)
    else:
        p_push = 0.0
    p_over = min(max(p_over, P_MIN), P_MAX)
    return Estimate(p_over=p_over, p_push=p_push, p_model=p_model, p_emp=p_emp, dist=dist,
                    mean=mean, sd=sd, n=n, n_eff=n_eff)


# --- pricing ---------------------------------------------------------------

KALSHI_FEE_RATE = 0.07      # Kalshi taker fee: 0.07 * P * (1 - P) per contract, rounded up per order
POLY_SPORTS_FEE_RATE = 0.05  # Polymarket sports taker fee rate when a market doesn't say


def kalshi_fee(price: float) -> float:
    return KALSHI_FEE_RATE * price * (1 - price)


@dataclass
class Pick:
    side: str          # "YES"/"OVER" or "NO"/"UNDER"
    cost: float        # price paid per $1 contract, fees included
    prob: float        # model probability this side wins
    edge: float        # prob - cost  (expected profit per $1 contract)
    roi: float         # edge / cost
    kelly: float       # full-Kelly fraction of bankroll


def evaluate(p_yes: float, yes_bid: float | None, yes_ask: float | None,
             fee_rate: float = 0.0, fee_exp: float = 1.0) -> Pick | None:
    """Best side to take, given model P(yes) and the current order book top.

    Taker fee per $1 contract bought at price c is fee_rate * (c * (1 - c)) ** fee_exp:
    Kalshi uses rate 0.07; Polymarket sports markets publish theirs (0.05 at the time of writing).
    """
    def fee(c: float) -> float:
        return fee_rate * (c * (1 - c)) ** fee_exp

    picks = []
    if yes_ask is not None and 0 < yes_ask < 1:
        picks.append(("YES", yes_ask + fee(yes_ask), p_yes))
    if yes_bid is not None and 0 < yes_bid < 1:
        no_price = 1 - yes_bid
        picks.append(("NO", no_price + fee(no_price), 1 - p_yes))
    if not picks:
        return None
    best = None
    for side, cost, prob in picks:
        edge = prob - cost
        kelly = max(0.0, (prob - cost) / (1 - cost)) if cost < 1 else 0.0
        pk = Pick(side=side, cost=cost, prob=prob, edge=edge, roi=edge / cost, kelly=kelly)
        if best is None or pk.edge > best.edge:
            best = pk
    return best


def american_to_prob(odds: float) -> float:
    return 100 / (odds + 100) if odds > 0 else -odds / (-odds + 100)


def prob_to_american(p: float) -> str:
    if p <= 0 or p >= 1:
        return "n/a"
    return f"{-100 * p / (1 - p):+.0f}" if p >= 0.5 else f"+{100 * (1 - p) / p:.0f}"
