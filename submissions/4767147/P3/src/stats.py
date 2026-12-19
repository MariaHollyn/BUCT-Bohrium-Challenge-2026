#!/usr/bin/env python3
"""Dependency-free statistics for the analysis pipeline.

Pure standard library implementations of the descriptive statistics,
distribution functions and hypothesis tests the pipeline uses. scipy is
*optional*: when it is importable, `normality_shapiro` uses it and the result
records the method; when it is absent, normality is reported as not tested.
The caller chooses the test family explicitly.

Every test returns a dict with the statistic, the p-value, the sample sizes,
the effect size where one is standard, and the exact definition used. Tests
raise `StatsError` (never return NaN) when the input cannot support them.
"""
from __future__ import annotations

import math

EULER = 0.5772156649015329
Z_975 = 1.959963984540054  # two-sided 95% normal quantile


class StatsError(ValueError):
    """Raised when a test cannot be computed honestly on the given input."""


# --------------------------------------------------------------------------
# descriptive
# --------------------------------------------------------------------------
def as_floats(values) -> list[float]:
    out = []
    for v in values:
        if v is None or v == "":
            continue
        if isinstance(v, bool):
            out.append(1.0 if v else 0.0)
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise StatsError(f"non-numeric value in numeric column: {v!r}")
        if math.isnan(f) or math.isinf(f):
            raise StatsError(f"non-finite value in numeric column: {v!r}")
        out.append(f)
    return out


def mean(x) -> float:
    if not x:
        raise StatsError("mean() of empty data")
    return math.fsum(x) / len(x)


def variance(x, ddof: int = 1) -> float:
    n = len(x)
    if n - ddof <= 0:
        raise StatsError(f"variance() needs n > {ddof}, got n={n}")
    m = mean(x)
    return math.fsum((v - m) ** 2 for v in x) / (n - ddof)


def sd(x, ddof: int = 1) -> float:
    return math.sqrt(variance(x, ddof))


def sem(x) -> float:
    if len(x) < 2:
        raise StatsError("sem() needs n >= 2")
    return sd(x) / math.sqrt(len(x))


def quantile(values, q: float) -> float:
    """Linear-interpolation quantile, identical to numpy's default method."""
    vals = sorted(values)
    if not vals:
        raise StatsError("quantile() of empty data")
    if not 0.0 <= q <= 1.0:
        raise StatsError("quantile q must be in [0, 1]")
    if len(vals) == 1:
        return vals[0]
    pos = (len(vals) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return vals[lo]
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def median(x) -> float:
    return quantile(x, 0.5)


def skewness(x) -> float:
    n = len(x)
    if n < 3:
        raise StatsError("skewness needs n >= 3")
    m, s = mean(x), sd(x)
    if s == 0:
        return 0.0
    return math.fsum(((v - m) / s) ** 3 for v in x) * n / ((n - 1) * (n - 2))


def kurtosis_excess(x) -> float:
    n = len(x)
    if n < 4:
        raise StatsError("kurtosis needs n >= 4")
    m, s = mean(x), sd(x)
    if s == 0:
        return 0.0
    g2 = math.fsum(((v - m) / s) ** 4 for v in x) / n - 3.0
    return ((n - 1) * ((n + 1) * g2 + 6)) / ((n - 2) * (n - 3))


def describe(numbers, include_diagnostics: bool = True) -> dict:
    """Descriptive statistics with explicit n and denominator choices."""
    x = as_floats(numbers)
    n = len(x)
    if n == 0:
        raise StatsError("describe() needs at least one numeric value")
    out = {
        "n": n,
        "mean": mean(x),
        "sd": sd(x) if n >= 2 else None,
        "sem": sem(x) if n >= 2 else None,
        "median": median(x),
        "q1": quantile(x, 0.25),
        "q3": quantile(x, 0.75),
        "iqr": quantile(x, 0.75) - quantile(x, 0.25),
        "min": min(x),
        "max": max(x),
        "range": max(x) - min(x),
        "sd_ddof": 1,
        "quantile_method": "linear_interpolation",
    }
    if include_diagnostics:
        out["skewness"] = skewness(x) if n >= 3 else None
        out["kurtosis_excess"] = kurtosis_excess(x) if n >= 4 else None
    return out


def ci95_mean(numbers) -> dict:
    x = as_floats(numbers)
    n = len(x)
    if n < 2:
        raise StatsError("95% CI of the mean needs n >= 2")
    m, se = mean(x), sem(x)
    tcrit = t_ppf(0.975, n - 1)
    return {"mean": m, "se": se, "t_critical": tcrit, "df": n - 1,
            "lower": m - tcrit * se, "upper": m + tcrit * se}


def iqr_bounds(numbers, factor: float = 1.5) -> dict:
    x = as_floats(numbers)
    if not x:
        raise StatsError("iqr_bounds() of empty data")
    q1, q3 = quantile(x, 0.25), quantile(x, 0.75)
    iqr = q3 - q1
    return {"q1": q1, "q3": q3, "iqr": iqr,
            "lower": q1 - factor * iqr, "upper": q3 + factor * iqr,
            "factor": factor}


def mad_z(numbers) -> list[float]:
    """Modified z-scores (median/MAD, 0.6745 scaling)."""
    x = as_floats(numbers)
    if not x:
        raise StatsError("mad_z() of empty data")
    med = median(x)
    dev = sorted(abs(v - med) for v in x)
    mad = median(dev)
    if mad == 0:
        # Degenerate: fall back to the mean absolute deviation so the score stays
        # explainable instead of dividing by zero.
        mad = mean([abs(v - med) for v in x])
        if mad == 0:
            return [0.0 for _ in x]
    return [0.6745 * (v - med) / mad for v in x]


def wilson_interval(successes: int, total: int, z: float = Z_975) -> dict:
    if total <= 0:
        raise StatsError("wilson_interval() needs total > 0")
    if not 0 <= successes <= total:
        raise StatsError("successes must be between 0 and total")
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return {"p": p, "lower": max(0.0, centre - half), "upper": min(1.0, centre + half),
            "method": "wilson_score", "z": z}


# --------------------------------------------------------------------------
# distribution functions
# --------------------------------------------------------------------------
def norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def norm_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def _betacf(a: float, b: float, x: float, max_iter: int = 300, eps: float = 3e-14) -> float:
    """Continued fraction for the incomplete beta function (Lentz)."""
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < 1e-300:
        d = 1e-300
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-300:
            d = 1e-300
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-300:
            d = 1e-300
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta function I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    if a <= 0 or b <= 0:
        raise StatsError("betainc requires a > 0 and b > 0")
    lb = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    front = math.exp(lb)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def _gammainc_series(a: float, x: float, max_iter: int = 500, eps: float = 3e-14) -> float:
    ap = a
    term = 1.0 / a
    total = term
    for _ in range(max_iter):
        ap += 1.0
        term *= x / ap
        total += term
        if abs(term) < abs(total) * eps:
            break
    return total * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gammainc_cf(a: float, x: float, max_iter: int = 500, eps: float = 3e-14) -> float:
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b if b != 0 else 1.0 / tiny
    h = d
    for i in range(1, max_iter + 1):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def gammainc_q(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x)."""
    if x <= 0.0:
        return 1.0
    if x < a + 1.0:
        return 1.0 - _gammainc_series(a, x)
    return _gammainc_cf(a, x)


def chi2_sf(x: float, df: int) -> float:
    if df <= 0:
        raise StatsError("chi-square df must be positive")
    if x <= 0:
        return 1.0
    return gammainc_q(df / 2.0, x / 2.0)


def t_two_sided_p(t: float, df: float) -> float:
    if df <= 0:
        raise StatsError("t-test df must be positive")
    return betainc(df / 2.0, 0.5, df / (df + t * t))


def t_cdf(t: float, df: float) -> float:
    if df <= 0:
        raise StatsError("t-test df must be positive")
    if t >= 0:
        return 1.0 - 0.5 * betainc(df / 2.0, 0.5, df / (df + t * t))
    return 0.5 * betainc(df / 2.0, 0.5, df / (df + t * t))


def t_ppf(p: float, df: float) -> float:
    """Inverse t CDF by bisection (adequate to ~1e-9 for analysis reporting)."""
    if not 0.0 < p < 1.0:
        raise StatsError("t_ppf requires 0 < p < 1")
    lo, hi = -1.0, 1.0
    while t_cdf(lo, df) > p:
        lo *= 2.0
        if lo < -1e6:
            raise StatsError("t_ppf failed to bracket the lower bound")
    while t_cdf(hi, df) < p:
        hi *= 2.0
        if hi > 1e6:
            raise StatsError("t_ppf failed to bracket the upper bound")
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-10:
            break
    return (lo + hi) / 2.0


def f_sf(f: float, d1: float, d2: float) -> float:
    if d1 <= 0 or d2 <= 0:
        raise StatsError("F-test degrees of freedom must be positive")
    if f <= 0:
        return 1.0
    return betainc(d2 / 2.0, d1 / 2.0, d2 / (d2 + d1 * f))


# --------------------------------------------------------------------------
# tests
# --------------------------------------------------------------------------
def _check_two(a, b, name: str, min_n: int = 2):
    xa, xb = as_floats(a), as_floats(b)
    if len(xa) < min_n or len(xb) < min_n:
        raise StatsError(f"{name} needs n >= {min_n} in both groups "
                         f"(got {len(xa)} and {len(xb)})")
    return xa, xb


def welch_t(a, b) -> dict:
    xa, xb = _check_two(a, b, "welch_t")
    ma, mb = mean(xa), mean(xb)
    va, vb = variance(xa), variance(xb)
    na, nb = len(xa), len(xb)
    se2 = va / na + vb / nb
    if se2 == 0:
        raise StatsError("welch_t: both groups have zero variance; t is undefined")
    se = math.sqrt(se2)
    t = (ma - mb) / se
    df = se2 ** 2 / ((va / na) ** 2 / (na - 1) + (vb / nb) ** 2 / (nb - 1))
    p = t_two_sided_p(t, df)
    tcrit = t_ppf(0.975, df)
    return {
        "test": "welch_t", "t": t, "df": df, "p_value": p, "alpha": None,
        "mean_1": ma, "mean_2": mb, "n_1": na, "n_2": nb,
        "difference_of_means": ma - mb,
        "se_difference": se,
        "ci95_difference": [ma - mb - tcrit * se, ma - mb + tcrit * se],
        "cohens_d": (ma - mb) / math.sqrt(((na - 1) * va + (nb - 1) * vb) / (na + nb - 2)),
        "definition": "Welch (unequal-variance) two-sided t-test on the difference of means",
    }


def student_t(a, b) -> dict:
    xa, xb = _check_two(a, b, "student_t")
    ma, mb = mean(xa), mean(xb)
    va, vb = variance(xa), variance(xb)
    na, nb = len(xa), len(xb)
    pooled = ((na - 1) * va + (nb - 1) * vb) / (na + nb - 2)
    if pooled == 0:
        raise StatsError("student_t: pooled variance is zero; t is undefined")
    se = math.sqrt(pooled * (1 / na + 1 / nb))
    t = (ma - mb) / se
    df = na + nb - 2
    return {
        "test": "student_t", "t": t, "df": df, "p_value": t_two_sided_p(t, df),
        "mean_1": ma, "mean_2": mb, "n_1": na, "n_2": nb,
        "difference_of_means": ma - mb, "se_difference": se,
        "cohens_d": (ma - mb) / math.sqrt(pooled),
        "definition": "pooled-variance two-sample t-test (Student), two-sided",
    }


def _mw_distribution(n1: int, n2: int) -> list[int]:
    """Counts of rank arrangements by U statistic (no ties)."""
    # c(n,m,u) = c(n-1,m,u-m) + c(n,m-1,u), base cases 1 at u=0
    size = n1 * n2
    grid = [[[0] * (size + 1) for _ in range(n2 + 1)] for _ in range(n1 + 1)]
    for m in range(n2 + 1):
        grid[0][m][0] = 1
    for n in range(n1 + 1):
        grid[n][0][0] = 1
    for n in range(1, n1 + 1):
        for m in range(1, n2 + 1):
            row = grid[n][m]
            prev_n = grid[n - 1][m]
            prev_m = grid[n][m - 1]
            for u in range(size + 1):
                val = prev_m[u]
                if u - m >= 0:
                    val += prev_n[u - m]
                row[u] = val
    return grid[n1][n2]


def mann_whitney(a, b, alpha=None) -> dict:
    xa, xb = _check_two(a, b, "mann_whitney")
    na, nb = len(xa), len(xb)
    N = na + nb
    pooled = [(v, 0) for v in xa] + [(v, 1) for v in xb]
    pooled.sort(key=lambda p: p[0])
    ranks = [0.0] * N
    tie_groups: list[int] = []
    i = 0
    while i < N:
        j = i
        while j + 1 < N and pooled[j + 1][0] == pooled[i][0]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[k] = avg_rank
        if j > i:
            tie_groups.append(j - i + 1)
        i = j + 1
    rank_a = [ranks[k] for k in range(N) if pooled[k][1] == 0]
    rank_b = [ranks[k] for k in range(N) if pooled[k][1] == 1]
    u_a = math.fsum(rank_a) - na * (na + 1) / 2.0
    u_b = na * nb - u_a
    mu = na * nb / 2.0
    tie_term = math.fsum(t ** 3 - t for t in tie_groups)
    var = na * nb / 12.0 * ((N + 1) - tie_term / (N * (N - 1))) if N > 1 else 0.0
    if var <= 0:
        raise StatsError("mann_whitney: variance is zero (all values tied); test is undefined")
    # exact null distribution only when there are no ties and the sample is small
    exact = None
    if not tie_groups and na * nb <= 400:
        dist = _mw_distribution(na, nb)
        total = math.comb(N, na)
        u = int(round(min(u_a, u_b)))
        exact = math.fsum(dist[: u + 1]) + math.fsum(dist[na * nb - u:])
        exact = min(1.0, exact / total)
    z = (min(u_a, u_b) - mu) / math.sqrt(var)
    # continuity-corrected normal approximation (two-sided)
    p_norm = min(1.0, 2.0 * norm_sf((mu - min(u_a, u_b) - 0.5) / math.sqrt(var)))
    r_rb = 2.0 * u_a / (na * nb) - 1.0  # positive for larger values in group 1
    out = {
        "test": "mann_whitney_u",
        "u_1": u_a, "u_2": u_b, "u_min": min(u_a, u_b), "z": z,
        "p_value": exact if exact is not None else p_norm,
        "p_method": "exact_null_distribution_no_ties" if exact is not None
                    else "normal_approximation_with_continuity_and_tie_correction",
        "p_value_normal_approx": p_norm,
        "n_1": na, "n_2": nb, "median_1": median(xa), "median_2": median(xb),
        "rank_biserial": r_rb,
        "ties": sum(t - 1 for t in tie_groups),
        "definition": "two-sided Mann-Whitney U (Wilcoxon rank-sum); exact when no ties and n1*n2<=400",
    }
    return out


def anova_oneway(groups: dict) -> dict:
    names = [k for k, v in groups.items() if as_floats(v)]
    data = {k: as_floats(groups[k]) for k in names}
    k = len(data)
    if k < 2:
        raise StatsError("anova_oneway needs at least two non-empty groups")
    allv = [v for vs in data.values() for v in vs]
    N = len(allv)
    if N - k < 1:
        raise StatsError("anova_oneway needs residual degrees of freedom")
    grand = mean(allv)
    ss_between = math.fsum(len(vs) * (mean(vs) - grand) ** 2 for vs in data.values())
    ss_within = math.fsum(math.fsum((v - mean(vs)) ** 2 for v in vs) for vs in data.values())
    if ss_within == 0:
        raise StatsError("anova_oneway: within-group variance is zero; F is undefined")
    df1, df2 = k - 1, N - k
    F = (ss_between / df1) / (ss_within / df2)
    return {
        "test": "oneway_anova", "F": F, "df1": df1, "df2": df2,
        "p_value": f_sf(F, df1, df2),
        "ss_between": ss_between, "ss_within": ss_within,
        "group_n": {name: len(vs) for name, vs in data.items()},
        "group_means": {name: mean(vs) for name, vs in data.items()},
        "eta_squared": ss_between / (ss_between + ss_within) if (ss_between + ss_within) else None,
        "definition": "ordinary one-way ANOVA on raw (untransformed) values, two-sided F test",
    }


def welch_anova(groups: dict) -> dict:
    data = {k: as_floats(v) for k, v in groups.items() if as_floats(v)}
    k = len(data)
    if k < 2:
        raise StatsError("welch_anova needs at least two non-empty groups")
    for name, vs in data.items():
        if len(vs) < 2:
            raise StatsError(f"welch_anova needs n >= 2 per group (group {name!r} has n={len(vs)})")
    ns = {name: len(vs) for name, vs in data.items()}
    means = {name: mean(vs) for name, vs in data.items()}
    vars_ = {name: variance(vs) for name, vs in data.items()}
    if any(v == 0 for v in vars_.values()):
        raise StatsError("welch_anova: a group has zero variance; statistic undefined")
    ws = {name: ns[name] / vars_[name] for name in data}
    wsum = math.fsum(ws.values())
    weighted_mean = math.fsum(ws[n] * means[n] for n in data) / wsum
    a = math.fsum(ws[n] * (means[n] - weighted_mean) ** 2 for n in data) / (k - 1)
    b = 1 + (2 * (k - 2) / (k * k - 1)) * math.fsum(
        (1 - ws[n] / wsum) ** 2 / (ns[n] - 1) for n in data)
    F = a / b
    df2 = (k * k - 1) / (3 * math.fsum((1 - ws[n] / wsum) ** 2 / (ns[n] - 1) for n in data))
    return {
        "test": "welch_anova", "F": F, "df1": k - 1, "df2": df2,
        "p_value": f_sf(F, k - 1, df2), "group_n": ns, "group_means": means,
        "definition": "Welch (unequal-variance) one-way ANOVA, F with Welch-Satterthwaite df",
    }


def kruskal_wallis(groups: dict) -> dict:
    data = {k: as_floats(v) for k, v in groups.items() if as_floats(v)}
    k = len(data)
    if k < 2:
        raise StatsError("kruskal_wallis needs at least two non-empty groups")
    pooled = []
    for name, vs in data.items():
        pooled.extend((v, name) for v in vs)
    N = len(pooled)
    pooled.sort(key=lambda p: p[0])
    ranks = [0.0] * N
    tie_groups = []
    i = 0
    while i < N:
        j = i
        while j + 1 < N and pooled[j + 1][0] == pooled[i][0]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for kk in range(i, j + 1):
            ranks[kk] = avg
        if j > i:
            tie_groups.append(j - i + 1)
        i = j + 1
    rank_sum = {name: 0.0 for name in data}
    for (v, name), r in zip(pooled, ranks):
        rank_sum[name] += r
    H = (12.0 / (N * (N + 1.0))) * math.fsum(rank_sum[n] ** 2 / len(data[n]) for n in data) - 3.0 * (N + 1.0)
    if tie_groups:
        correction = 1.0 - math.fsum(t ** 3 - t for t in tie_groups) / (N ** 3 - N)
        if correction > 0:
            H /= correction
    return {
        "test": "kruskal_wallis", "H": H, "df": k - 1, "p_value": chi2_sf(H, k - 1),
        "group_n": {name: len(vs) for name, vs in data.items()},
        "group_mean_ranks": {name: rank_sum[name] / len(data[name]) for name in data},
        "ties": sum(t - 1 for t in tie_groups),
        "definition": "Kruskal-Wallis H with tie correction, chi-square approximation",
    }


def brown_forsythe(groups: dict) -> dict:
    data = {k: as_floats(v) for k, v in groups.items() if len(as_floats(v)) >= 1}
    k = len(data)
    if k < 2:
        raise StatsError("brown_forsythe needs at least two non-empty groups")
    dev = {name: [abs(v - median(vs)) for v in vs] for name, vs in data.items()}
    N = sum(len(vs) for vs in data.values())
    if N - k < 1:
        raise StatsError("brown_forsythe needs residual degrees of freedom")
    grand = mean([d for vs in dev.values() for d in vs])
    num = math.fsum(len(vs) * (mean(vs) - grand) ** 2 for vs in dev.values())
    den = math.fsum(math.fsum((d - mean(vs)) ** 2 for d in vs) for vs in dev.values())
    if den == 0:
        raise StatsError("brown_forsythe: within-group spread of deviations is zero; F undefined")
    df1, df2 = k - 1, N - k
    F = (num / df1) / (den / df2)
    return {
        "test": "brown_forsythe", "F": F, "df1": df1, "df2": df2,
        "p_value": f_sf(F, df1, df2),
        "definition": "Brown-Forsythe (median-centred Levene) test for equal variances",
    }


def normality_shapiro(values) -> dict:
    """Shapiro-Wilk when scipy is importable; otherwise an honest 'not tested'."""
    x = as_floats(values)
    n = len(x)
    if n < 3:
        return {"available": False, "tested": False, "method": "shapiro_wilk",
                "reason": "n < 3; normality cannot be assessed", "n": n}
    if min(x) == max(x) or n > 5000:
        return {"tested": False, "method": "shapiro_wilk", "n": n,
                "reason": "constant data or n > 5000; no reliable Shapiro p-value"}
    try:
        from scipy import stats as _sps  # type: ignore
    except Exception:
        return {"available": False, "tested": False, "method": "shapiro_wilk",
                "reason": "scipy not installed; normality not formally tested",
                "n": n}
    try:
        res = _sps.shapiro(x)
        return {"available": True, "tested": True, "method": "shapiro_wilk",
                "statistic": float(res.statistic), "p_value": float(res.pvalue), "n": n,
                "scipy_version": getattr(_sps, "__version__", "unknown")}
    except Exception as exc:  # pragma: no cover - defensive
        return {"available": True, "tested": False, "method": "shapiro_wilk",
                "reason": f"shapiro_wilk failed: {exc}", "n": n}


def pearson(x, y) -> dict:
    xa, ya = as_floats(x), as_floats(y)
    if len(xa) != len(ya):
        raise StatsError(f"pearson: length mismatch {len(xa)} vs {len(ya)}")
    n = len(xa)
    if n < 3:
        raise StatsError("pearson needs n >= 3")
    mx, my = mean(xa), mean(ya)
    sxy = math.fsum((a - mx) * (b - my) for a, b in zip(xa, ya))
    sxx = math.fsum((a - mx) ** 2 for a in xa)
    syy = math.fsum((b - my) ** 2 for b in ya)
    if sxx == 0 or syy == 0:
        raise StatsError("pearson: a variable has zero variance; correlation undefined")
    r = sxy / math.sqrt(sxx * syy)
    r = max(-1.0, min(1.0, r))
    if abs(r) >= 0.999999999:
        p = 0.0
    else:
        t = r * math.sqrt((n - 2) / (1 - r * r))
        p = t_two_sided_p(t, n - 2)
    return {"test": "pearson_r", "r": r, "n": n, "p_value": p,
            "definition": "Pearson correlation, two-sided t test with df = n-2"}


def _avg_ranks(values) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(x, y) -> dict:
    xa, ya = as_floats(x), as_floats(y)
    if len(xa) != len(ya):
        raise StatsError(f"spearman: length mismatch {len(xa)} vs {len(ya)}")
    n = len(xa)
    if n < 3:
        raise StatsError("spearman needs n >= 3")
    res = pearson(_avg_ranks(xa), _avg_ranks(ya))
    out = {"test": "spearman_rho", "rho": res["r"], "n": n, "p_value": res["p_value"],
           "definition": "Spearman rank correlation (average ranks for ties), two-sided t approximation"}
    return out


def ols_fit(x, y) -> dict:
    xa, ya = as_floats(x), as_floats(y)
    if len(xa) != len(ya):
        raise StatsError(f"ols_fit: length mismatch {len(xa)} vs {len(ya)}")
    n = len(xa)
    if n < 3:
        raise StatsError("ols_fit needs n >= 3")
    mx, my = mean(xa), mean(ya)
    sxx = math.fsum((a - mx) ** 2 for a in xa)
    if sxx == 0:
        raise StatsError("ols_fit: x has zero variance; slope undefined")
    sxy = math.fsum((a - mx) * (b - my) for a, b in zip(xa, ya))
    slope = sxy / sxx
    intercept = my - slope * mx
    resid = [b - (intercept + slope * a) for a, b in zip(xa, ya)]
    sse = math.fsum(r * r for r in resid)
    sst = math.fsum((b - my) ** 2 for b in ya)
    r2 = 1 - sse / sst if sst else None
    df = n - 2
    if df > 0 and sse > 0:
        se_slope = math.sqrt((sse / df) / sxx)
        se_intercept = math.sqrt((sse / df) * (1.0 / n + mx * mx / sxx))
        t = slope / se_slope
        p = t_two_sided_p(t, df)
    elif df > 0:
        se_slope = se_intercept = 0.0
        t = float("inf") if slope else 0.0
        p = 0.0 if slope else 1.0
    else:
        raise StatsError("ols_fit needs n >= 3")
    return {
        "test": "ordinary_least_squares", "n": n, "slope": slope, "intercept": intercept,
        "r2": r2, "sse": sse, "se_slope": se_slope, "se_intercept": se_intercept,
        "t_slope": t, "p_value": p, "df": df,
        "definition": "OLS slope with two-sided t test on H0: slope = 0, df = n-2",
    }


def chi2_contingency(table: list[list[float]]) -> dict:
    if len(table) < 2 or len(table[0]) < 2:
        raise StatsError("chi2_contingency needs at least a 2x2 table")
    rows = len(table)
    cols = len(table[0])
    for row in table:
        if len(row) != cols:
            raise StatsError("chi2_contingency: ragged table")
    totals_rows = [math.fsum(r) for r in table]
    totals_cols = [math.fsum(table[i][j] for i in range(rows)) for j in range(cols)]
    N = math.fsum(totals_rows)
    if N <= 0:
        raise StatsError("chi2_contingency: total count is zero")
    if any(t == 0 for t in totals_rows + totals_cols):
        raise StatsError("chi2_contingency: a row or column has zero total; statistic undefined")
    chi2 = 0.0
    expected_min = float("inf")
    below5 = 0
    for i in range(rows):
        for j in range(cols):
            e = totals_rows[i] * totals_cols[j] / N
            expected_min = min(expected_min, e)
            if e < 5:
                below5 += 1
            chi2 += (table[i][j] - e) ** 2 / e
    df = (rows - 1) * (cols - 1)
    return {
        "test": "chi2_contingency", "chi2": chi2, "df": df, "p_value": chi2_sf(chi2, df),
        "n": N, "expected_min": expected_min, "cells_expected_below_5": below5,
        "fewer_than_5_warning": below5 > 0,
        "definition": "Pearson chi-square test of independence on the observed counts, no continuity correction",
    }


def fisher_exact_2x2(table: list[list[float]], alpha: float | None = None) -> dict:
    if len(table) != 2 or len(table[0]) != 2 or len(table[1]) != 2:
        raise StatsError("fisher_exact_2x2 needs a 2x2 table")
    a, b = table[0]
    c, d = table[1]
    counts = [a, b, c, d]
    if any(v < 0 or abs(v - round(v)) > 1e-9 for v in counts):
        raise StatsError("fisher_exact_2x2 needs non-negative integer counts")
    a, b, c, d = (int(round(v)) for v in counts)
    n = a + b + c + d
    if n == 0:
        raise StatsError("fisher_exact_2x2: total count is zero")
    row1, col1 = a + b, a + c

    def log_p(x: int) -> float:
        return (math.lgamma(row1 + 1) + math.lgamma(n - row1 + 1)
                + math.lgamma(col1 + 1) + math.lgamma(n - col1 + 1)
                - math.lgamma(n + 1) - math.lgamma(x + 1) - math.lgamma(row1 - x + 1)
                - math.lgamma(col1 - x + 1) - math.lgamma(n - row1 - col1 + x + 1))

    lo = max(0, row1 + col1 - n)
    hi = min(row1, col1)
    observed = log_p(a)
    p_two = 0.0
    for x in range(lo, hi + 1):
        lp = log_p(x)
        if lp <= observed + 1e-9:
            p_two += math.exp(lp)
    p_two = min(1.0, p_two)
    return {
        "test": "fisher_exact", "table": [[a, b], [c, d]], "n": n,
        "odds_ratio": (a * d / (b * c)) if b * c else None,
        "p_value": p_two,
        "definition": "two-sided Fisher exact test: sum of hypergeometric probabilities not exceeding the observed table",
    }


def holm_adjust(p_values: list[float]) -> list[float]:
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, idx in enumerate(order):
        val = (m - rank) * p_values[idx]
        running = max(running, val)
        adjusted[idx] = min(1.0, running)
    return adjusted


def bonferroni_adjust(p_values: list[float]) -> list[float]:
    m = len(p_values)
    return [min(1.0, p * m) for p in p_values]
