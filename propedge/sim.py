"""Monte Carlo game simulation.

Rather than fitting one curve to a stat's game totals, each simulated game builds
the stat from its parts, the way it happens on the floor/field/ice:

  NBA   minutes  ->  per-minute rates  ->  2PM, 3PM, FTM, REB, AST, STL, BLK, TOV
        points = 2*2PM + 3*3PM + FTM; combos and double/triple-doubles come from the
        same simulated game, so their correlations are right. Blowouts cut a
        starter's minutes (and add to a reserve's).
  NFL   volume (pass attempts, carries, targets) -> completions / catches ->
        yards per catch (one draw per catch, so longest reception falls out too)
        -> TDs per opportunity. Game script moves volume: a team expected to lead
        runs more and throws less.
  NHL   ice time -> shots -> goals via shooting % ; assists per minute.
        Goalies: shots faced -> saves via save %.

Uncertainty is layered the way it really is:
  * parameter uncertainty: rates are drawn from Bayesian (Gamma / Beta) posteriors
    built from recency-weighted games, so a 6-game sample is less sure than a 25-game one;
  * game-to-game form: extra (over-Poisson) variance, measured from the player's own log;
  * game context: the betting line's implied team total scales production up or
    down, and the spread drives blowout / game-script effects.

Without a betting line the context is neutral and the simulation reproduces the
player's own season profile. Effect sizes marked ASSUMPTION are reasonable
league-wide defaults, not fitted per player.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .context import MARGIN_SD, Context
from .model import P_MAX, P_MIN

# ASSUMPTION: elasticity of each per-opportunity rate to the implied team total
# (1.0 = scales one-for-one with expected team scoring, 0 = unaffected).
NBA_ELASTICITY = {"fg2": 0.7, "fg3": 0.7, "ftm": 0.7, "ast": 0.7, "reb": 0.3, "stl": 0.2, "blk": 0.1, "tov": 0.3}
NFL_VOLUME_ELASTICITY = 0.3      # plays run vs implied team total
NFL_YPC_ELASTICITY = 0.2         # yards per catch / carry
NFL_TD_ELASTICITY = 1.0          # TD rates scale with expected scoring
NFL_PASS_PER_PT = -0.008         # pass attempts change per point of final margin (leading -> fewer)
NFL_RUSH_PER_PT = 0.015          # carries per point of margin (leading -> more)
NHL_SOG_ELASTICITY = 0.4
NHL_AST_ELASTICITY = 0.9
NHL_SA_ELASTICITY = 0.5          # goalie shots faced vs opponent implied goals
# College football team props. ASSUMPTION: league-wide defaults, like the ones above.
CFB_YDS_ELASTICITY = 0.5         # yards vs implied team total
CFB_TD_ELASTICITY = 1.0          # touchdowns vs implied team total
CFB_FG_ELASTICITY = 0.5
CFB_RUSH_PER_PT = 0.008          # rushing volume per point of final margin (leading -> run more)
CFB_PASS_PER_PT = -0.006
CFB_PTS_SD = 10.5                # SD of a team's points around its implied total (at ~28 points)
CFB_SD_MULT = 1.0                # widening the yardage spread tested worse on settled markets, so 1.0
CFB_SHRINK = 0.5                 # pull a team's per-game averages halfway to the FBS average (fitted, see README)
CFB_AVG = {"team_rush_yds": 160.0, "team_pass_yds": 230.0, "team_yds": 390.0, "team_rush_att": 38.0, "team_rec": 19.0}


@dataclass
class SimResult:
    samples: dict           # stat -> np.ndarray of simulated values
    n_sims: int
    context: Context
    scale: float            # implied team total / player's usual team score (1 = neutral)
    notes: list

    def has(self, stat: str) -> bool:
        return stat in self.samples

    def prob_over(self, stat: str, line: float) -> tuple[float, float]:
        x = self.samples[stat]
        p_over = float(np.mean(x > line))
        p_push = float(np.mean(x == line)) if abs(line - round(line)) < 1e-9 else 0.0
        return min(max(p_over, P_MIN), P_MAX), p_push

    def summary(self, stat: str) -> dict:
        x = self.samples[stat]
        q = np.percentile(x, [10, 25, 50, 75, 90])
        return {"mean": float(x.mean()), "p10": q[0], "p25": q[1], "p50": q[2], "p75": q[3], "p90": q[4]}


# ----------------------------------------------------------------- helpers

def _w(n: int, half_life: float) -> np.ndarray:
    if half_life <= 0:
        return np.ones(n)
    return 0.5 ** ((n - 1 - np.arange(n)) / half_life)


def _col(games, key) -> np.ndarray:
    return np.array([float(g.stats.get(key) or 0.0) for g in games])


def _rate_post(rng, x, expo, w, n, prior_rate=None, prior_expo=1.0, scale=1.0):
    """Draw n per-exposure rates from a Gamma posterior (recency-weighted Poisson counts)."""
    if prior_rate is None:
        prior_rate = x.sum() / max(expo.sum(), 1e-9)
    a = (w * x).sum() + prior_rate * prior_expo
    b = (w * expo).sum() + prior_expo
    if a <= 0:
        return np.zeros(n)
    return rng.gamma(a, 1.0 / b, n) * scale


def _own_rate(x, expo, league_rate, league_n) -> float:
    """Player's season rate, lightly shrunk toward a league rate (worth league_n exposures)."""
    return float((x.sum() + league_rate * league_n) / (expo.sum() + league_n))


def _prop_post(rng, succ, tries, w, n, prior_p, prior_n):
    """Draw n success probabilities from a Beta posterior."""
    a = (w * succ).sum() + prior_p * prior_n
    b = (w * np.maximum(tries - succ, 0)).sum() + (1 - prior_p) * prior_n
    return rng.beta(max(a, 1e-3), max(b, 1e-3), n)


def _excess(x, mu, w, var_model=None) -> float:
    """Over-Poisson variance as a squared coefficient of variation of a Gamma mixing factor."""
    v = mu if var_model is None else var_model
    num = (w * ((x - mu) ** 2 - v)).sum()
    den = (w * mu ** 2).sum()
    if den <= 0:
        return 0.0
    return float(np.clip(num / den, 0.0, 1.0))


def _mix(rng, cv2: float, n: int) -> np.ndarray:
    if cv2 < 1e-4:
        return np.ones(n)
    k = 1.0 / cv2
    return rng.gamma(k, 1.0 / k, n)


def _mix_z(rng, cv2: float, n: int, z=None, rho: float = 0.0) -> np.ndarray:
    """Mean-1 gamma-like mixing factor driven by a normal (Wilson-Hilferty), so it can be correlated
    with a shared game-level normal `z` while keeping the same distribution for this player."""
    if cv2 < 1e-4:
        return np.ones(n)
    if z is None:
        return _mix(rng, cv2, n)
    k = 1.0 / cv2
    zz = rho * z + np.sqrt(1 - rho ** 2) * rng.standard_normal(n)
    return np.maximum(1 - 1 / (9 * k) + zz / (3 * np.sqrt(k)), 0) ** 3


def _volume(rng, x, w, n, mult, z=None, rho: float = 0.0) -> np.ndarray:
    """Gamma-Poisson (negative binomial) draws for a volume stat, mean scaled by mult.
    With `z`, the over-dispersion is correlated with a shared game factor (same-game parlays)."""
    sw = w.sum()
    mu = (w * x).sum() / sw
    if mu <= 0:
        return np.zeros(n)
    var = (w * (x - mu) ** 2).sum() / sw
    cv2 = max(var - mu, 0.0) / mu ** 2
    return rng.poisson(mu * mult * _mix_z(rng, min(cv2, 1.0), n, z, rho))


def _bootstrap(rng, x, w, n, jitter, lo, hi) -> np.ndarray:
    """Resample a playing-time column with recency weights plus a little noise."""
    idx = rng.choice(len(x), size=n, p=w / w.sum())
    return np.clip(x[idx] + rng.normal(0, jitter, n), lo, hi)


def _team_scale(games, w, ctx: Context, league: str) -> tuple[float, float]:
    """(team multiplier, opponent multiplier) = implied totals / player's usual game scores."""
    if not ctx.has_line:
        return 1.0, 1.0
    # College teams carry each game's closing line: compare the upcoming implied total with the
    # totals they were expected to score before (less noisy than the points they happened to score).
    lt = np.array([g.stats.get("line_team_total", np.nan) for g in games], dtype=float)
    if (~np.isnan(lt)).sum() >= 3:
        okl = ~np.isnan(lt)
        base = (w[okl] * lt[okl]).sum() / w[okl].sum()
        s = ctx.team_total / base if base > 0 else 1.0
        return float(np.clip(s, 0.6, 1.6)), 1.0
    tp = np.array([g.team_pts if g.team_pts is not None else np.nan for g in games])
    op = np.array([g.opp_pts if g.opp_pts is not None else np.nan for g in games])
    ok = ~np.isnan(tp)
    if ok.sum() < 3:
        return 1.0, 1.0
    t_avg = (w[ok] * tp[ok]).sum() / w[ok].sum()
    o_avg = (w[ok] * op[ok]).sum() / w[ok].sum()
    s = ctx.team_total / t_avg if t_avg > 0 else 1.0
    so = ctx.opp_total / o_avg if o_avg > 0 else 1.0
    # keep a single odd line from producing silly scale factors
    return float(np.clip(s, 0.6, 1.6)), float(np.clip(so, 0.6, 1.6))


# ----------------------------------------------------------------- leagues

def _sim_nba(rng, games, w, n, s, margin, notes, adj):
    J = lambda k: adj.get(k, 1.0)  # noqa: E731
    M = _col(games, "min")
    Mh = _bootstrap(rng, M, w, n, jitter=1.5, lo=0, hi=53)
    mu_m = (w * M).sum() / w.sum()
    # Blowouts: ASSUMPTION ~1.2% of a starter's minutes lost per point beyond 12, reserves gain.
    excess = np.maximum(np.abs(margin) - 12, 0)
    if mu_m >= 28:
        g = np.maximum(1 - 0.012 * excess, 0.7)
    elif mu_m < 18:
        g = np.minimum(1 + 0.012 * excess, 1.4)
    else:
        g = np.ones(n)
    base = np.abs(np.random.default_rng(7).normal(0, MARGIN_SD["nba"], 20000))  # neutral-line reference
    ref = (np.maximum(1 - 0.012 * np.maximum(base - 12, 0), 0.7).mean() if mu_m >= 28 else
           np.minimum(1 + 0.012 * np.maximum(base - 12, 0), 1.4).mean() if mu_m < 18 else 1.0)
    Mh = np.clip(Mh * g / ref * J("min"), 0, 53)

    cols = {"fg2": _col(games, "fgm") - _col(games, "threes"), "fg3": _col(games, "threes"),
            "ftm": _col(games, "ftm"), "reb": _col(games, "reb"), "ast": _col(games, "ast"),
            "stl": _col(games, "stl"), "blk": _col(games, "blk"), "tov": _col(games, "tov")}
    cols["fg2"] = np.maximum(cols["fg2"], 0)
    r_hat = {k: (w * v).sum() / max((w * M).sum(), 1e-9) for k, v in cols.items()}

    # points: one shared "scoring form" factor across 2s, 3s and FTs, sized from the points spread
    mu_parts = {k: r_hat[k] * M for k in ("fg2", "fg3", "ftm")}
    mu_pts = 2 * mu_parts["fg2"] + 3 * mu_parts["fg3"] + mu_parts["ftm"]
    var_pts = 4 * mu_parts["fg2"] + 9 * mu_parts["fg3"] + mu_parts["ftm"]
    f_pts = _mix(rng, _excess(_col(games, "pts"), mu_pts, w, var_pts), n)

    out = {}
    for k, x in cols.items():
        rate = _rate_post(rng, x, M, w, n, prior_expo=60.0, scale=s ** NBA_ELASTICITY[k] * J(k))
        form = f_pts if k in ("fg2", "fg3", "ftm") else _mix(rng, _excess(x, r_hat[k] * M, w), n)
        out[k] = rng.poisson(rate * Mh * form)
    pts = 2 * out["fg2"] + 3 * out["fg3"] + out["ftm"]
    reb, ast, stl, blk = out["reb"], out["ast"], out["stl"], out["blk"]
    tens = (pts >= 10).astype(int) + (reb >= 10) + (ast >= 10) + (stl >= 10) + (blk >= 10)
    notes.append(f"minutes: season-weighted {mu_m:.1f}, simulated mean {Mh.mean():.1f}")
    return {
        "min": np.round(Mh), "pts": pts, "reb": reb, "ast": ast, "stl": stl, "blk": blk,
        "tov": out["tov"], "threes": out["fg3"], "ftm": out["ftm"],
        "pra": pts + reb + ast, "pr": pts + reb, "pa": pts + ast, "ra": reb + ast,
        "stocks": stl + blk, "dd": (tens >= 2).astype(float), "td": (tens >= 3).astype(float),
    }


# How strongly a QB's attempts and his receivers' targets share one "passing game" factor.
# Tuned so simulated QB passing yards vs. WR receiving yards correlate like the data (about +0.20).
NFL_PASS_RHO = 0.6


def _sim_nfl(rng, games, w, n, s, margin, notes, adj, shared=None):
    zp = (shared or {}).get("z_pass")
    J = lambda k: adj.get(k, 1.0)  # noqa: E731
    out = {}
    vol = s ** NFL_VOLUME_ELASTICITY
    pass_mult = np.exp(NFL_PASS_PER_PT * margin) / np.exp(0.5 * (NFL_PASS_PER_PT * MARGIN_SD["nfl"]) ** 2)
    rush_mult = np.exp(NFL_RUSH_PER_PT * margin) / np.exp(0.5 * (NFL_RUSH_PER_PT * MARGIN_SD["nfl"]) ** 2)
    eff = s ** NFL_YPC_ELASTICITY
    tdm = s ** NFL_TD_ELASTICITY

    def shrink_cv2(est, k, default, nobs):
        return float(np.clip((est * nobs + default * k) / (nobs + k), 0.2, 4.0))

    # --- passing
    att = _col(games, "pass_att")
    if att.sum() >= 20:
        cmp_ = _col(games, "pass_cmp")
        yds = _col(games, "pass_yds")
        A = _volume(rng, att, w, n, vol * pass_mult * J("pass_att"), z=zp, rho=NFL_PASS_RHO)
        p_c = _prop_post(rng, cmp_, att, w, n, prior_p=0.65, prior_n=60)
        C = rng.binomial(A, p_c)
        ypc_hat = (w * yds).sum() / max((w * cmp_).sum(), 1)
        cv2 = (w * (yds - ypc_hat * cmp_) ** 2).sum() / max((w * cmp_ * ypc_hat ** 2).sum(), 1e-9)
        cv2 = shrink_cv2(cv2, 5, 0.8, len(games))
        ypc = ypc_hat * eff * J("pass_ypc") * rng.gamma(200, 1 / 200, n)  # small parameter uncertainty
        Y = np.where(C > 0, rng.gamma(np.maximum(C, 1) / cv2, ypc * cv2), 0.0)
        ptd, pint = _col(games, "pass_td"), _col(games, "ints")
        td_rate = _rate_post(rng, ptd, att, w, n, prior_rate=_own_rate(ptd, att, 0.045, 100),
                             prior_expo=120, scale=tdm * J("pass_td"))
        int_rate = _rate_post(rng, pint, att, w, n, prior_rate=_own_rate(pint, att, 0.025, 100), prior_expo=120)
        out.update(pass_att=A, pass_cmp=C, pass_yds=np.round(Y), pass_td=rng.poisson(td_rate * A),
                   ints=rng.poisson(int_rate * A))

    # --- rushing
    ratt = _col(games, "rush_att")
    if ratt.sum() > 0:
        ryds = _col(games, "rush_yds")
        R = _volume(rng, ratt, w, n, vol * rush_mult * J("rush_att"))
        ypc_hat = (w * ryds).sum() / max((w * ratt).sum(), 1)
        var_c = (w * (ryds - ypc_hat * ratt) ** 2).sum() / max((w * ratt).sum(), 1e-9)
        var_c = (var_c * len(games) + 36.0 * 5) / (len(games) + 5)  # ASSUMPTION default sd 6 yds/carry
        Y = rng.normal(R * ypc_hat * eff * J("rush_ypc"), np.sqrt(np.maximum(R, 0) * var_c))
        Y = np.where(R > 0, np.maximum(Y, -10), 0)
        rtd = _col(games, "rush_td")
        td_rate = _rate_post(rng, rtd, ratt, w, n, prior_rate=_own_rate(rtd, ratt, 0.03, 100),
                             prior_expo=60, scale=tdm * J("rush_td"))
        out.update(rush_att=R, rush_yds=np.round(Y), rush_td=rng.poisson(td_rate * R))
    else:
        out.update(rush_att=np.zeros(n), rush_yds=np.zeros(n), rush_td=np.zeros(n))

    # --- receiving (one draw per catch, so the longest reception is simulated too)
    tgt = _col(games, "targets")
    rec = _col(games, "rec")
    if tgt.sum() > 0 or rec.sum() > 0:
        if tgt.sum() < rec.sum():
            tgt = np.maximum(tgt, rec)
        ryds = _col(games, "rec_yds")
        T = _volume(rng, tgt, w, n, vol * pass_mult * J("targets"), z=zp, rho=NFL_PASS_RHO)
        p_c = _prop_post(rng, rec, tgt, w, n, prior_p=0.65, prior_n=30)
        C = np.minimum(rng.binomial(T, p_c), 25)
        ypc_hat = (w * ryds).sum() / max((w * rec).sum(), 1)
        cv2 = (w * (ryds - ypc_hat * rec) ** 2).sum() / max((w * rec * ypc_hat ** 2).sum(), 1e-9)
        cv2 = shrink_cv2(cv2, 5, 0.9, len(games))
        ypc = np.maximum(ypc_hat * eff * J("rec_ypc") * rng.gamma(100, 1 / 100, n), 0.5)
        k = 1.0 / cv2
        per_catch = rng.gamma(k, 1.0, (n, 25)) * (ypc / k)[:, None]
        mask = np.arange(25)[None, :] < C[:, None]
        per_catch = np.where(mask, per_catch, 0.0)
        ctd = _col(games, "rec_td")
        td_rate = _rate_post(rng, ctd, rec, w, n, prior_rate=_own_rate(ctd, rec, 0.07, 60),
                             prior_expo=30, scale=tdm * J("rec_td"))
        out.update(targets=T, rec=C, rec_yds=np.round(per_catch.sum(1)), long_rec=np.round(per_catch.max(1)),
                   rec_td=rng.poisson(td_rate * C))
    else:
        out.update(targets=np.zeros(n), rec=np.zeros(n), rec_yds=np.zeros(n), long_rec=np.zeros(n),
                   rec_td=np.zeros(n))

    out["rr_yds"] = out["rush_yds"] + out["rec_yds"]
    out["tds"] = out["rush_td"] + out["rec_td"]
    return out


def _sim_nhl(rng, games, w, n, s, so, notes, adj):
    J = lambda k: adj.get(k, 1.0)  # noqa: E731
    if "saves" in games[-1].stats:  # goalie
        sa = _col(games, "sa")
        sv = _col(games, "saves")
        SA = _volume(rng, sa, w, n, so ** NHL_SA_ELASTICITY * J("sa"))
        p_sv = _prop_post(rng, sv, sa, w, n, prior_p=0.90, prior_n=300)
        S = rng.binomial(SA, p_sv)
        return {"sa": SA, "saves": S, "ga": SA - S}
    toi = _col(games, "toi")
    if toi.sum() <= 0:
        toi = np.full(len(games), 15.0)
    TOI = np.clip(_bootstrap(rng, toi, w, n, jitter=1.0, lo=0, hi=40) * J("toi"), 0, 40)
    sog, goals, ast = _col(games, "sog"), _col(games, "goals"), _col(games, "ast")
    r_sog = (w * sog).sum() / max((w * toi).sum(), 1e-9)
    rate_s = _rate_post(rng, sog, toi, w, n, prior_expo=60, scale=s ** NHL_SOG_ELASTICITY * J("sog"))
    SOG = rng.poisson(rate_s * TOI * _mix(rng, _excess(sog, r_sog * toi, w), n))
    p_sh = _prop_post(rng, goals, sog, w, n, prior_p=0.10, prior_n=40)
    G = rng.binomial(SOG, p_sh)
    r_ast = (w * ast).sum() / max((w * toi).sum(), 1e-9)
    # Assists are rare and streaky-looking; lean hard on the season rate (~12 games of ice time).
    rate_a = _rate_post(rng, ast, toi, w, n, prior_expo=240, scale=s ** NHL_AST_ELASTICITY * J("ast"))
    A = rng.poisson(rate_a * TOI)
    return {"toi": TOI, "sog": SOG, "goals": G, "ast": A, "pts": G + A}


def _sim_team(rng, games, w, n, s, ctx: Context, margin, notes, adj):
    J = lambda k: adj.get(k, 1.0)  # noqa: E731
    """College football team props: points, yards, attempts, receptions, TDs, field goals, turnovers."""
    sw = w.sum()

    def wstats(x):
        mu = (w * x).sum() / sw
        var = (w * (x - mu) ** 2).sum() / sw
        n_eff = sw * sw / (w * w).sum()
        if n_eff > 1:
            var *= n_eff / (n_eff - 1)
        return mu, var, n_eff

    sd_m = MARGIN_SD["cfb"]
    rush_m = np.exp(CFB_RUSH_PER_PT * margin) / np.exp(0.5 * (CFB_RUSH_PER_PT * sd_m) ** 2)
    pass_m = np.exp(CFB_PASS_PER_PT * margin) / np.exp(0.5 * (CFB_PASS_PER_PT * sd_m) ** 2)
    yd = s ** CFB_YDS_ELASTICITY
    out = {}

    # Points: the sportsbook's implied team total is the best available mean.
    mu, var, ne = wstats(_col(games, "team_pts"))
    if ctx.has_line and ctx.team_total:
        mean = ctx.team_total
        sd = float(np.clip(CFB_PTS_SD * np.sqrt(max(ctx.team_total, 3) / 28), 6, 14))
        notes.append(f"points centred on the implied team total {ctx.team_total:.1f} (season avg {mu:.1f})")
    else:
        mean = mu
        sd = float(np.sqrt((ne * var + 4 * CFB_PTS_SD ** 2) / (ne + 4)))
    out["team_pts"] = np.maximum(np.rint(rng.normal(mean * J("team_pts"), sd, n)), 0)

    # Yardage and volume: season profile, scaled by the line and shifted by game script.
    for key, mult, floor_sd, lo in (
        ("team_rush_yds", yd * rush_m, 25.0, -30), ("team_pass_yds", yd * pass_m, 25.0, 0),
        ("team_yds", yd * (0.5 * rush_m + 0.5 * pass_m), 35.0, 0),
        ("team_rush_att", s ** 0.2 * rush_m, 3.0, 0), ("team_rec", s ** 0.3 * pass_m, 2.5, 0),
    ):
        mu, var, ne = wstats(_col(games, key))
        mu = (1 - CFB_SHRINK) * mu + CFB_SHRINK * CFB_AVG[key]
        sd = max(float(np.sqrt(var * (1 + 1 / max(ne, 1)))), floor_sd) * CFB_SD_MULT
        out[key] = np.maximum(np.rint(rng.normal(mu * mult * J(key), sd)), lo)

    # Scoring counts (each a negative binomial around the scaled season rate), kept consistent:
    # team TDs = rushing TDs + receiving TDs + other (defense / special teams) TDs.
    td_m = s ** CFB_TD_ELASTICITY
    rtd = _volume(rng, _col(games, "team_rush_td"), w, n, td_m * rush_m)
    ctd = _volume(rng, _col(games, "team_rec_td"), w, n, td_m * pass_m)
    other = np.maximum(_col(games, "team_td") - _col(games, "team_rush_td") - _col(games, "team_rec_td"), 0)
    otd = _volume(rng, other, w, n, 1.0)
    out.update(team_rush_td=rtd, team_rec_td=ctd, team_td=rtd + ctd + otd,
               team_fg=_volume(rng, _col(games, "team_fg"), w, n, s ** CFB_FG_ELASTICITY),
               team_to=_volume(rng, _col(games, "team_to"), w, n, 1.0),
               team_def_int=_volume(rng, _col(games, "team_def_int"), w, n, 1.0))
    return out


# ----------------------------------------------------------------- entry point

def simulate(games, league: str, ctx: Context | None = None, n_sims: int = 20000,
             half_life: float = 10.0, seed: int | None = 12345, adj: dict | None = None,
             game_weights=None, shared: dict | None = None) -> SimResult | None:
    """adj: multipliers on simulation components (rest, matchup, injuries, weather), e.g.
    {"min": 0.97, "fg2": 1.04} (NBA), {"targets": 1.1, "pass_ypc": 0.95} (NFL), {"toi": 1.02, "sog": 0.96} (NHL),
    {"team_pass_yds": 0.9} (college teams). Missing keys mean 1."""
    """Simulate the player's next game n_sims times. games are oldest-first."""
    if len(games) < 3:
        return None
    ctx = ctx or Context(has_line=False)
    adj = adj or {}
    rng = np.random.default_rng(seed)
    w = _w(len(games), half_life)
    if game_weights is not None:   # e.g. games without an injured teammate count extra
        w = w * np.asarray(game_weights, dtype=float)
    s, so = _team_scale(games, w, ctx, league)
    m0 = ctx.exp_margin if ctx.has_line else 0.0
    if shared is not None and len(shared.get("e", ())) == n_sims:
        # Same-game simulations: one shared final margin for the game (from this team's side).
        margin = m0 + MARGIN_SD[league] * shared["sign"] * shared["e"]
    else:
        margin = rng.normal(m0, MARGIN_SD[league], n_sims)
    notes = []
    if league == "nba":
        samples = _sim_nba(rng, games, w, n_sims, s, margin, notes, adj)
    elif league == "nfl" or (league == "cfb" and "team_pts" not in games[-1].stats):
        samples = _sim_nfl(rng, games, w, n_sims, s, margin, notes, adj, shared)
    elif league == "cfb":
        samples = _sim_team(rng, games, w, n_sims, s, ctx, margin, notes, adj)
    else:
        samples = _sim_nhl(rng, games, w, n_sims, s, so, notes, adj)
    return SimResult(samples=samples, n_sims=n_sims, context=ctx, scale=s, notes=notes)


def shared_draws(game_key: str, team: str, home_team: str, n_sims: int) -> dict:
    """Common random numbers for one game, so every player's simulation of it lines up sim-by-sim:
    a shared margin normal (with a sign per team) and a per-team passing-game factor."""
    import zlib
    g = np.random.default_rng(zlib.crc32(game_key.encode()))
    e = g.standard_normal(n_sims)
    t = np.random.default_rng(zlib.crc32((game_key + "|" + team).encode()))
    return {"e": e, "sign": 1.0 if team == home_team else -1.0, "z_pass": t.standard_normal(n_sims)}
