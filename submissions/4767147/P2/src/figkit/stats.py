"""Small statistics core (stdlib only).

Everything here is deterministic and documented so the numbers in a figure
can be recomputed by hand or in another language.  Nothing is ever
substituted when data are missing: callers get ``None`` and must decide.
"""
from __future__ import annotations

import math

from .util import quantile


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return quantile(xs, 0.5)


def variance(xs, ddof=1):
    xs = [x for x in xs if x is not None]
    n = len(xs)
    if n - ddof <= 0:
        return None
    m = sum(xs) / n
    return sum((x - m) ** 2 for x in xs) / (n - ddof)


def stdev(xs, ddof=1):
    v = variance(xs, ddof)
    return math.sqrt(v) if v is not None else None


def sem(xs):
    """Standard error of the mean = sd(ddof=1)/sqrt(n)."""
    n = len([x for x in xs if x is not None])
    s = stdev(xs)
    return s / math.sqrt(n) if s is not None and n > 0 else None


# ---------------------------------------------------------------- t distribution
def _betacf(a, b, x, max_iter=200, eps=3e-14):
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > 1e-30 else 1e-30)
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-30 else 1e-30)
        c = 1.0 + aa / c
        c = c if abs(c) > 1e-30 else 1e-30
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-30 else 1e-30)
        c = 1.0 + aa / c
        c = c if abs(c) > 1e-30 else 1e-30
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def betainc(a, b, x):
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1 - x) / b


def t_cdf(t, df):
    """P(T <= t) for Student t with df degrees of freedom."""
    if df <= 0:
        return None
    x = df / (df + t * t)
    tail = 0.5 * betainc(df / 2.0, 0.5, x)
    return 1.0 - tail if t > 0 else tail


def t_ppf(p, df, lo=-40.0, hi=40.0):
    """Quantile of Student t via bisection on t_cdf (monotone in t)."""
    if not 0 < p < 1 or df <= 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        c = t_cdf(mid, df)
        if c is None:
            return None
        if c < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def ci95(xs):
    """Half-width of the 95% t confidence interval of the mean."""
    xs = [x for x in xs if x is not None]
    n = len(xs)
    if n < 2:
        return None
    s = sem(xs)
    q = t_ppf(0.975, n - 1)
    return s * q if s is not None and q is not None else None


def welch_ttest(a, b):
    """Welch t-test; returns dict with t, df, p, n_a, n_b, mean_a, mean_b."""
    a = [x for x in a if x is not None]
    b = [x for x in b if x is not None]
    if len(a) < 2 or len(b) < 2:
        return {"ok": False, "reason": "need at least 2 observations per group"}
    ma, mb = mean(a), mean(b)
    va, vb = variance(a), variance(b)
    se = math.sqrt(va / len(a) + vb / len(b))
    if se == 0:
        return {"ok": False, "reason": "zero variance in both groups"}
    t = (ma - mb) / se
    df = (va / len(a) + vb / len(b)) ** 2 / (
        (va / len(a)) ** 2 / (len(a) - 1) + (vb / len(b)) ** 2 / (len(b) - 1))
    p = 2 * (1 - t_cdf(abs(t), df))
    return {"ok": True, "test": "Welch t-test", "t": t, "df": df, "p": p,
            "mean_a": ma, "mean_b": mb, "n_a": len(a), "n_b": len(b)}


def _rank(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    ties = []
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j + 2) / 2.0  # 1-based average rank
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        if j > i:
            ties.append(j - i + 1)
        i = j + 1
    return ranks, ties


def mann_whitney(a, b):
    """Mann-Whitney U, normal approximation with tie and continuity correction."""
    a = [x for x in a if x is not None]
    b = [x for x in b if x is not None]
    n1, n2 = len(a), len(b)
    if n1 < 3 or n2 < 3:
        return {"ok": False, "reason": "need at least 3 observations per group"}
    ranks, ties = _rank(a + b)
    r1 = sum(ranks[:n1])
    u1 = r1 - n1 * (n1 + 1) / 2.0
    mu = n1 * n2 / 2.0
    n = n1 + n2
    tie_term = sum(t ** 3 - t for t in ties) / (n * (n - 1)) if n > 1 else 0
    sigma = math.sqrt(n1 * n2 / 12.0 * ((n + 1) - tie_term))
    if sigma == 0:
        return {"ok": False, "reason": "zero variance of ranks"}
    z = (u1 - mu - 0.5 * (1 if u1 > mu else -1)) / sigma
    p = 2 * (1 - 0.5 * (1 + math.erf(abs(z) / math.sqrt(2))))
    return {"ok": True, "test": "Mann-Whitney U", "U": u1, "z": z, "p": p,
            "n_a": n1, "n_b": n2, "ties_corrected": bool(ties)}


# ---------------------------------------------------------------- association
def pearson(xs, ys):
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pairs)
    if n < 3:
        return None
    mx = sum(p[0] for p in pairs) / n
    my = sum(p[1] for p in pairs) / n
    sxy = sum((x - mx) * (y - my) for x, y in pairs)
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    syy = sum((y - my) ** 2 for _, y in pairs)
    if sxx == 0 or syy == 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def spearman(xs, ys):
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    if len(pairs) < 3:
        return None
    rx, _ = _rank([p[0] for p in pairs])
    ry, _ = _rank([p[1] for p in pairs])
    return pearson(rx, ry)


def ols(xs, ys):
    """Ordinary least squares y = a + b x, with R^2 and n."""
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pairs)
    if n < 3:
        return None
    mx = sum(p[0] for p in pairs) / n
    my = sum(p[1] for p in pairs) / n
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    if sxx == 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in pairs)
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for _, y in pairs)
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in pairs)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else None
    return {"slope": slope, "intercept": intercept, "r2": r2, "n": n}


# ---------------------------------------------------------------- distribution helpers
def iqr_bounds(xs, k=1.5):
    xs = sorted(x for x in xs if x is not None)
    if len(xs) < 4:
        return None
    q1 = quantile(xs, 0.25)
    q3 = quantile(xs, 0.75)
    iqr = q3 - q1
    return {"q1": q1, "q3": q3, "iqr": iqr, "low": q1 - k * iqr, "high": q3 + k * iqr,
            "n_outliers": sum(1 for x in xs if x < q1 - k * iqr or x > q3 + k * iqr)}


def fd_bins(xs):
    """Freedman-Diaconis bin count; Sturges fallback when IQR == 0."""
    xs = [x for x in xs if x is not None]
    n = len(xs)
    if n < 2:
        return 1
    b = iqr_bounds(xs)
    span = max(xs) - min(xs)
    if span == 0:
        return 1
    width = None
    if b and b["iqr"] > 0:
        width = 2 * b["iqr"] / (n ** (1 / 3))
    if not width or width <= 0:
        return max(1, min(60, math.ceil(math.log2(n) + 1)))
    return max(1, min(60, int(math.ceil(span / width))))


def ecdf(values):
    xs = sorted(v for v in values if v is not None)
    n = len(xs)
    return [(x, (i + 1) / n) for i, x in enumerate(xs)] if n else []


def normal_cdf(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def stars_for_p(p):
    """Conventional star scale; returns None when p is unknown."""
    if p is None:
        return None
    if p <= 1e-4:
        return "****"
    if p <= 1e-3:
        return "***"
    if p <= 1e-2:
        return "**"
    if p <= 5e-2:
        return "*"
    return "ns"
