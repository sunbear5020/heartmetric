"""Linear mixed models for repeated-measures field studies.

v0.6.0 adds the question a random-intercept model cannot answer: does the
exposure effect itself differ between people?

* ``fit_random_slope`` — random-slope model ``outcome ~ predictor + (1 + predictor
  | subject_id)`` with an unstructured 2×2 random-effect covariance (intercept
  variance, slope variance, intercept–slope covariance) by REML;
* ``compare_random_slope`` — random intercept vs random slope on the same rows:
  AIC, BIC and a REML likelihood-ratio test (2Δℓ), with the boundary caveat stated;
* ``subject_slopes`` now carries each person's slope standard error and a t(n−2)
  confidence interval, so a forest plot can show how wide one person's line is;
* ``parametric_bootstrap`` — the small-sample alternative to the Wald z promised in
  v0.4: refit the model on data simulated from the fitted (and from the null)
distribution, seed 5020.

A forest-healing or urban-street protocol almost always measures the *same*
people several times. Treating those rows as independent observations
(pseudoreplication) shrinks the standard errors and inflates significance,
because a person whose resting pressure is 8 mmHg higher than everyone else
contributes that offset to every one of their rows.

This module fits the smallest model that accounts for it: a random intercept
per subject,

A forest-healing or urban-street protocol almost always measures the *same*
people several times. Treating those rows as independent observations
(pseudoreplication) shrinks the standard errors and inflates significance,
because a person whose resting pressure is 8 mmHg higher than everyone else
contributes that offset to every one of their rows.

This module fits the smallest model that accounts for it: a random intercept
per subject,

    outcome_ij = x_ij' β + u_i + e_ij,
    u_i ~ N(0, σ²_subject),  e_ij ~ N(0, σ²_resid)

The fixed effects (condition, or a continuous exposure such as ``env_load`` or
``pm25``) are estimated by generalized least squares for a given variance ratio,
and the two variance components are estimated by **restricted maximum
likelihood (REML)**. The variance-ratio profile is one-dimensional, so it is
minimized on a log grid and then refined by golden-section search — no
compiled dependency, no vendor SDK.

Reported beyond the coefficients:

* **ICC** = σ²_subject / (σ²_subject + σ²_resid) — the share of variance that is
  between subjects. At 0 the model collapses to OLS; at 1 nearly all variation
  is a stable person-level offset.
* **Nakagawa & Schielzeth (2013) R²** — marginal (fixed effects only) and
  conditional (fixed + random intercept).

Honest boundaries, also carried in ``provenance.py``:

* p-values are Wald z from the GLS covariance **conditional on the estimated
  variance components** (the same convention as ``statsmodels`` MixedLM). With
  few subjects they are anti-conservative; :func:`parametric_bootstrap` is the
  small-sample alternative and is offered as an option, not applied silently.
* A random-intercept model assumes one stable offset per person. A condition
  effect that differs between people (random slope) or a carry-over between
  conditions is not modelled; with a crossover design the condition term is a
  within-subject contrast, not a causal claim.
* If every subject contributes a single row, between- and within-subject
  variance cannot be separated; the model is reported as not applicable rather
  than fitted silently.
* The random-slope model needs at least three subjects with repeated exposure
  values and an optimization over three covariance parameters. It is fitted by
  Nelder–Mead from several starts, so a fit that is flat or lands on the
  boundary (slope variance → 0, |correlation| → 1) is reported as ``singular``
  and the random-intercept model is kept as the answer.
* The likelihood-ratio p-value between the two models is a **boundary test**: the
  null puts the slope variance on the edge of the parameter space, so 2Δℓ is
  compared with a 50:50 mixture of χ²₁ and χ²₂ (Self & Liang 1987; Stram & Lee
  1994). The naive χ²₂ p is reported beside it, and neither is exact at small k.

References: Laird, N. M. & Ware, J. H. (1982). Random-effects models for
longitudinal data. Biometrics 38(4):963–974. Nakagawa, S. & Schielzeth, H.
(2013). A general and simple method for obtaining R² from generalized linear
mixed-effects models. Methods in Ecology and Evolution 4(2):133–142. Bates, D.,
Mächler, M., Bolker, B. & Walker, S. (2015). Fitting linear mixed-effects models
using lme4. Journal of Statistical Software 67(1):1–48. Pinheiro, J. C. & Bates,
D. M. (2000). Mixed-Effects Models in S and S-PLUS. Springer. Self, S. G. &
Liang, K.-Y. (1987). Asymptotic properties of maximum likelihood estimators and
likelihood ratio tests under nonstandard conditions. JASA 82(398):605–610.
Stram, D. O. & Lee, J. W. (1994). Variance components testing in the longitudinal
mixed effects model. Biometrics 50(4):1171–1177. Efron, B. & Tibshirani, R. J.
(1993). An Introduction to the Bootstrap. Chapman & Hall.

License: MIT · Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Sequence

import numpy as np
import pandas as pd

from .stats import t_ppf, t_sf

#: Outcomes the pipeline fits a condition model for (derived indices are skipped
#: because they are deterministic functions of SBP/DBP).
CONDITION_OUTCOMES: tuple[str, ...] = ("sbp", "dbp", "rmssd", "sdnn")

#: Continuous exposure predictors tried against the cardiovascular outcomes.
CONTINUOUS_PREDICTORS: tuple[str, ...] = ("env_load", "pm25", "temp_c", "green_index")

#: Outcome × exposure pairs fitted when both columns exist.
CONTINUOUS_PAIRS: tuple[tuple[str, str], ...] = (
    ("env_load", "sbp"),
    ("env_load", "rmssd"),
    ("pm25", "sbp"),
    ("pm25", "rmssd"),
    ("temp_c", "hr"),
    ("green_index", "sbp"),
)

BOUNDARY = (
    "랜덤 절편 모형은 사람마다 하나의 안정된 오프셋을 가정합니다. 조건 효과가 사람마다 "
    "다르거나(랜덤 기울기) 조건 간 이월효과가 있으면 이 모형이 담지 못합니다. p는 추정된 "
    "분산성분을 조건으로 한 Wald z이며(피험자 수가 적으면 반보수적), 소표본에서는 "
    "모수 부트스트랩이 정직한 대안입니다."
)


# --------------------------------------------------------------- linear algebra


def _inv(matrix: np.ndarray) -> np.ndarray | None:
    """Inverse of a small symmetric positive-definite matrix (None if singular)."""
    try:
        return np.linalg.inv(matrix)
    except np.linalg.LinAlgError:
        return None


def _golden_minimize(func, low: float, high: float, *, tol: float = 1e-9, max_iter: int = 240) -> tuple[float, float]:
    """Golden-section minimization of a unimodal function on [low, high]."""
    ratio = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = low, high
    c = b - ratio * (b - a)
    d = a + ratio * (b - a)
    fc, fd = func(c), func(d)
    for _ in range(max_iter):
        if abs(b - a) < tol:
            break
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - ratio * (b - a)
            fc = func(c)
        else:
            a, c, fc = c, d, fd
            d = a + ratio * (b - a)
            fd = func(d)
    x = 0.5 * (a + b)
    return x, func(x)


# ------------------------------------------------------------------ estimation


def _prepare(
    frame: pd.DataFrame,
    outcome: str,
    predictor: str,
    subject_column: str,
) -> Dict[str, Any]:
    """Clean rows of one model and say why it cannot be fitted, if so."""
    if frame is None or frame.empty:
        return {"available": False, "reason": "empty table"}
    for column in (outcome, predictor, subject_column):
        if column not in frame.columns:
            return {"available": False, "reason": f"column '{column}' not present"}
    working = frame[[outcome, predictor, subject_column]].copy()
    working[outcome] = pd.to_numeric(working[outcome], errors="coerce")
    working = working.dropna(subset=[outcome, predictor, subject_column])
    working = working[working[subject_column].map(lambda v: str(v).strip() != "")]
    if working.empty:
        return {"available": False, "reason": "no complete rows for this model"}
    return {"available": True, "frame": working}


def fit_random_intercept(
    y: np.ndarray,
    X: np.ndarray,
    groups: np.ndarray,
) -> Dict[str, Any]:
    """Fit ``y ~ X·β + (1 | group)`` by REML; returns coefficients and variances.

    ``X`` must already include its intercept column. The profile REML criterion
    is evaluated analytically per variance ratio λ = σ²_group/σ²_resid:
    with ``V_i = I + λ J`` per group, ``V_i⁻¹ = I − λ/(1+λ·m_i) J``, which makes
    ``|V|``, ``XᵀV⁻¹X`` and the residual quadratic forms cheap group sums.
    """
    n, p = X.shape
    uniq, inverse = np.unique(groups, return_inverse=True)
    k = int(uniq.size)
    m = np.bincount(inverse, minlength=k).astype(float)
    if n <= p or k < 2:
        return {"converged": False, "reason": f"needs > {p} rows and ≥ 2 subjects (n={n}, k={k})"}

    # Group sums, reused at every λ.
    group_x = np.zeros((k, p))
    group_y = np.zeros(k)
    for g in range(k):
        mask = inverse == g
        group_x[g] = X[mask].sum(axis=0)
        group_y[g] = float(y[mask].sum())
    xtx = X.T @ X
    xty = X.T @ y
    yty = float(y @ y)

    def components(log_lambda: float) -> Dict[str, Any]:
        lam = math.exp(log_lambda)
        c = lam / (1.0 + lam * m)  # per-group scalar for V⁻¹
        xtvx = xtx.copy()
        for g in range(k):
            xtvx -= c[g] * np.outer(group_x[g], group_x[g])
        xtvy = xty.copy()
        for g in range(k):
            xtvy -= c[g] * group_x[g] * group_y[g]
        ytvy = yty
        for g in range(k):
            ytvy -= c[g] * group_y[g] * group_y[g]
        logdet_v = float(np.sum(np.log1p(lam * m)))
        inv = _inv(xtvx)
        if inv is None:
            return {"ok": False}
        beta = inv @ xtvy
        resid = y - X @ beta
        group_r = np.zeros(k)
        for g in range(k):
            group_r[g] = float(resid[inverse == g].sum())
        rtv = float(resid @ resid)
        for g in range(k):
            rtv -= c[g] * group_r[g] * group_r[g]
        rtv = max(rtv, 1e-300)
        sign, logdet_xtvx = np.linalg.slogdet(xtvx)
        if sign <= 0 or not math.isfinite(logdet_xtvx):
            return {"ok": False}
        sigma2_e = rtv / (n - p)
        # Profile REML criterion (constants that do not depend on λ are dropped).
        criterion = logdet_v + logdet_xtvx + (n - p) * math.log(sigma2_e)
        return {
            "ok": True,
            "criterion": float(criterion),
            "lambda": lam,
            "beta": beta,
            "cov": inv * sigma2_e,
            "sigma2_e": float(sigma2_e),
            "sigma2_u": float(lam * sigma2_e),
            "logdet_v": logdet_v,
            "logdet_xtvx": float(logdet_xtvx),
        }

    log_bounds = (math.log(1e-9), math.log(1e5))
    grid = [log_bounds[0] + (log_bounds[1] - log_bounds[0]) * i / 60.0 for i in range(61)]
    values = []
    for point in grid:
        comp = components(point)
        values.append(comp["criterion"] if comp.get("ok") else math.inf)
    if not any(math.isfinite(v) for v in values):
        return {"converged": False, "reason": "no finite REML criterion (singular design)"}
    best_index = int(np.argmin(values))
    low = grid[max(0, best_index - 1)]
    high = grid[min(len(grid) - 1, best_index + 1)]
    if high <= low:
        high = low + 1e-6
    def objective(value: float) -> float:
        comp = components(value)
        return comp["criterion"] if comp.get("ok") else math.inf

    log_lambda, _ = _golden_minimize(objective, low, high)
    final = components(log_lambda)
    if not final.get("ok"):
        return {"converged": False, "reason": "REML optimum could not be evaluated"}

    beta = final["beta"]
    cov = final["cov"]
    se = np.sqrt(np.clip(np.diag(cov), 0.0, None))
    fitted = X @ beta
    sigma2_f = float(np.var(fitted, ddof=1)) if n > 1 else 0.0
    total = sigma2_f + final["sigma2_u"] + final["sigma2_e"]
    icc = final["sigma2_u"] / max(final["sigma2_u"] + final["sigma2_e"], 1e-300)
    singular = bool(log_lambda <= log_bounds[0] + 1e-6)
    return {
        "converged": True,
        "singular": singular,
        "lambda": final["lambda"],
        "beta": beta,
        "se": se,
        "cov": cov,
        "sigma2_subject": final["sigma2_u"],
        "sigma2_resid": final["sigma2_e"],
        "sigma2_fixed": sigma2_f,
        "icc": float(min(max(icc, 0.0), 1.0)),
        "r2_marginal": float(min(max(sigma2_f / total, 0.0), 1.0)),
        "r2_conditional": float(min(max((sigma2_f + final["sigma2_u"]) / total, 0.0), 1.0)),
        "n_obs": int(n),
        "n_subjects": int(k),
        "n_fixed": int(p),
        "reml_criterion": final["criterion"],
        "reml_loglik": float(
            -0.5
            * (
                (n - p) * math.log(2.0 * math.pi)
                + (n - p) * math.log(final["sigma2_e"])
                + final["logdet_v"]
                + final["logdet_xtvx"]
                + (n - p)
            )
        ),
    }


# ------------------------------------------------------- random-slope model


def _nelder_mead(func, start: Sequence[float], *, step: float = 0.6, max_iter: int = 600, tol: float = 1e-10):
    """Deterministic Nelder–Mead simplex (no SciPy), used for the 3-parameter profile."""
    size = len(start)
    simplex = [np.array(start, dtype=float)]
    for index in range(size):
        point = np.array(start, dtype=float)
        point[index] += step
        simplex.append(point)
    values = [func(point) for point in simplex]
    for _ in range(max_iter):
        order = np.argsort(values)
        simplex = [simplex[i] for i in order]
        values = [values[i] for i in order]
        if abs(values[-1] - values[0]) <= tol * (abs(values[0]) + 1.0):
            break
        centroid = np.mean(simplex[:-1], axis=0)
        worst = simplex[-1]
        reflected = centroid + (centroid - worst)
        f_reflected = func(reflected)
        if f_reflected < values[0]:
            expanded = centroid + 2.0 * (centroid - worst)
            f_expanded = func(expanded)
            if f_expanded < f_reflected:
                simplex[-1], values[-1] = expanded, f_expanded
            else:
                simplex[-1], values[-1] = reflected, f_reflected
        elif f_reflected < values[-2]:
            simplex[-1], values[-1] = reflected, f_reflected
        else:
            contracted = centroid + 0.5 * (worst - centroid)
            f_contracted = func(contracted)
            if f_contracted < values[-1]:
                simplex[-1], values[-1] = contracted, f_contracted
            else:
                best = simplex[0]
                simplex = [best] + [best + 0.5 * (point - best) for point in simplex[1:]]
                values = [func(point) for point in simplex]
    best = int(np.argmin(values))
    return simplex[best], values[best]


def _group_sums(index: np.ndarray, groups: int, blocks: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """Sum per-row vectors and outer products into one array per subject."""
    out: Dict[str, np.ndarray] = {}
    for name, array in blocks.items():
        if array.ndim == 1:
            out[name] = np.bincount(index, weights=array, minlength=groups)
        else:
            flat = array.reshape(len(array), -1)
            summed = np.stack(
                [np.bincount(index, weights=flat[:, j], minlength=groups) for j in range(flat.shape[1])],
                axis=1,
            )
            out[name] = summed.reshape((groups,) + array.shape[1:])
    return out


def fit_random_slope(
    y: np.ndarray,
    X: np.ndarray,
    Z: np.ndarray,
    groups: np.ndarray,
    *,
    starts: Sequence[Sequence[float]] | None = None,
) -> Dict[str, Any]:
    """Fit ``y ~ X·β + Z·u_i + e`` with ``u_i ~ N(0, D)`` (2×2) by REML.

    ``X`` carries the fixed effects (with intercept); ``Z`` the random effects
    (intercept and the slope variable). ``D`` is parametrized by its Cholesky
    factor (log diagonal, free off-diagonal) so every candidate is a valid
    covariance matrix, and the REML criterion is profiled over ``σ²_e``:

    * ``V_i = σ²_e (I + Z_i D* Z_i')`` with ``D* = D/σ²_e``,
    * ``V_i⁻¹ = I − Z_i (D*⁻¹ + Z_i'Z_i)⁻¹ Z_i'`` (Woodbury, 2×2 inverse),
    * ``log|V_i| = m_i log σ²_e + log|D*| + log|D*⁻¹ + Z_i'Z_i|``,

    so one criterion evaluation costs O(subjects) small matrix operations.
    Returns ``available: false`` with a reason when the design cannot identify a
    slope variance (fewer than 3 subjects, no within-subject exposure
    variation, no finite optimum).
    """
    y = np.asarray(y, dtype=float)
    X = np.asarray(X, dtype=float)
    Z = np.asarray(Z, dtype=float)
    n, p = X.shape
    uniq, inverse = np.unique(np.asarray(groups).astype(str), return_inverse=True)
    inverse = np.asarray(inverse).astype(int)
    k = int(uniq.size)
    q = Z.shape[1]
    if q != 2:
        return {"converged": False, "reason": "random-slope design needs exactly two random terms (intercept, slope)"}
    if k < 3:
        return {"converged": False, "reason": f"needs at least 3 subjects to estimate a slope variance (k={k})"}
    if n <= p + k:
        return {"converged": False, "reason": f"not enough rows (n={n}, p={p}, k={k})"}
    acc = _group_sums(
        inverse,
        k,
        {
            "ZtZ": Z[:, :, None] * Z[:, None, :],
            "ZtX": Z[:, :, None] * X[:, None, :],
            "XtX": X[:, :, None] * X[:, None, :],
            "Zty": Z * y[:, None],
            "Xty": X * y[:, None],
        },
    )
    ZtZ, ZtX, XtX = acc["ZtZ"], acc["ZtX"], acc["XtX"]
    Zty, Xty = acc["Zty"], acc["Xty"]
    xtx_total = XtX.sum(axis=0)
    xty_total = Xty.sum(axis=0)
    yty = float(y @ y)

    def components(theta: np.ndarray) -> Dict[str, Any] | None:
        l11 = math.exp(float(theta[0]))
        l21 = float(theta[1])
        l22 = math.exp(float(theta[2]))
        # D = L L' with L = [[l11, 0], [l21, l22]]
        D = np.array([[l11 * l11, l11 * l21], [l11 * l21, l21 * l21 + l22 * l22]])
        try:
            Dinv = np.linalg.inv(D)
            core_inv = np.linalg.inv(Dinv + ZtZ)
        except np.linalg.LinAlgError:
            return None
        signs, logdets = np.linalg.slogdet(Dinv + ZtZ)
        if np.any(signs <= 0) or not np.all(np.isfinite(logdets)):
            return None
        logdet_dim = 2.0 * (float(theta[0]) + float(theta[2]))
        xtvx = xtx_total - np.einsum("kai,kab,kbj->ij", ZtX, core_inv, ZtX)
        xtvy = xty_total - np.einsum("kai,kab,kb->i", ZtX, core_inv, Zty)
        try:
            inv = np.linalg.inv(xtvx)
        except np.linalg.LinAlgError:
            return None
        sign_x, logdet_x = np.linalg.slogdet(xtvx)
        if sign_x <= 0 or not math.isfinite(float(logdet_x)):
            return None
        beta = inv @ xtvy
        resid = y - X @ beta
        Zr = _group_sums(inverse, k, {"Zr": Z * resid[:, None]})["Zr"]
        rtv = float(resid @ resid) - float(np.einsum("ka,kab,kb->", Zr, core_inv, Zr))
        rtv = max(rtv, 1e-300)
        sigma2e = rtv / (n - p)
        logdet_v = k * logdet_dim + float(logdets.sum())
        criterion = logdet_v + float(logdet_x) + (n - p) * math.log(sigma2e)
        reml_loglik = -0.5 * (
            (n - p) * math.log(2.0 * math.pi)
            + (n - p) * math.log(sigma2e)
            + logdet_v
            + float(logdet_x)
            + (n - p)
        )
        return {
            "criterion": float(criterion),
            "reml_loglik": float(reml_loglik),
            "D": D,
            "sigma2e": float(sigma2e),
            "beta": beta,
            "cov": inv * sigma2e,
            "logdet_v": logdet_v,
            "logdet_xtvx": float(logdet_x),
        }

    def objective(theta) -> float:
        comp = components(theta)
        return comp["criterion"] if comp else math.inf

    candidates = tuple(starts) if starts is not None else (
        (0.0, 0.0, -1.0),
        (0.5, 0.0, 0.5),
        (-0.5, 0.0, 1.5),
    )
    best: tuple[np.ndarray, float] | None = None
    for start in candidates:
        point, value = _nelder_mead(objective, start, step=0.6, max_iter=600)
        point, value = _nelder_mead(objective, point, step=0.03, max_iter=400)
        if math.isfinite(value) and (best is None or value < best[1]):
            best = (point, value)
    if best is None:
        return {"converged": False, "reason": "no finite REML criterion (singular or degenerate design)"}
    final = components(best[0])
    if final is None:
        return {"converged": False, "reason": "REML optimum could not be evaluated"}
    D = final["D"]
    var_intercept = float(D[0, 0])
    var_slope = float(D[1, 1])
    cov_term = float(D[0, 1])
    corr = cov_term / math.sqrt(var_intercept * var_slope) if var_intercept > 0 and var_slope > 0 else float("nan")
    singular = bool(var_slope < 1e-6 or (math.isfinite(corr) and abs(corr) > 0.9999))
    beta = final["beta"]
    cov = final["cov"]
    return {
        "converged": True,
        "singular": singular,
        "beta": beta,
        "se": np.sqrt(np.clip(np.diag(cov), 0.0, None)),
        "cov": cov,
        "D": D,
        "cov_re": D * final["sigma2e"],
        "sigma2e": final["sigma2e"],
        "var_intercept": var_intercept * final["sigma2e"],
        "var_slope": var_slope * final["sigma2e"],
        "cov_intercept_slope": cov_term * final["sigma2e"],
        "corr_intercept_slope": corr if math.isfinite(corr) else None,
        "reml_loglik": final["reml_loglik"],
        "reml_criterion": final["criterion"],
        "n_obs": int(n),
        "n_subjects": int(k),
        "n_fixed": int(p),
        "theta": [float(value) for value in best[0]],
    }


def chi2_sf(statistic: float, df: int) -> float:
    """Upper-tail χ² probability for df = 1 or 2 (closed forms, no SciPy)."""
    if not math.isfinite(statistic) or statistic <= 0:
        return 1.0
    if df == 1:
        return math.erfc(math.sqrt(statistic / 2.0))
    if df == 2:
        return math.exp(-statistic / 2.0)
    raise ValueError("only df 1 and 2 are used by this module")


def compare_random_slope(
    frame: pd.DataFrame,
    outcome: str,
    predictor: str,
    *,
    subject_column: str = "subject_id",
) -> Dict[str, Any]:
    """Random intercept vs random slope for one continuous exposure.

    Both models are fitted to the same rows, with the same fixed effects, by
    REML. Reported:

    * ``lrt`` — 2Δℓ and its p, under the boundary mixture ½χ²₁ + ½χ²₂,
      beside the naive χ²₂ p (the slope variance sits on the edge of the
      parameter space under the null, so the naive p is conservative);
    * ``aic`` / ``bic`` of both models from the REML likelihood (same fixed
      effects, so the comparison is valid) with the parameter count stated;
    * the random-slope fixed effect, the 2×2 covariance and its correlation.

    A random-slope model that cannot be identified is returned with
    ``available: false`` and its reason; the random-intercept model stands.
    """
    empty = {
        "outcome": outcome,
        "predictor": predictor,
        "available": False,
        "reason": None,
    }
    prepared = _prepare(frame, outcome, predictor, subject_column)
    if not prepared.get("available"):
        empty["reason"] = prepared.get("reason")
        return empty
    working = prepared["frame"]
    numeric = pd.to_numeric(working[predictor], errors="coerce")
    if numeric.isna().any() or numeric.nunique() < 3:
        empty["reason"] = "random slope needs a continuous predictor with more than two values"
        return empty
    groups = working[subject_column].astype(str).to_numpy()
    y = pd.to_numeric(working[outcome], errors="coerce").to_numpy(dtype=float)
    x = numeric.to_numpy(dtype=float)
    X = np.column_stack([np.ones(len(x)), x])
    Z = np.column_stack([np.ones(len(x)), x])
    repeated = working.groupby(subject_column).size()
    if int((repeated >= 2).sum()) < 3:
        empty["reason"] = "fewer than 3 subjects with repeated rows — a slope variance is not identifiable"
        return empty
    variation = working.groupby(subject_column)[predictor].nunique()
    if int((variation >= 2).sum()) < 3:
        empty["reason"] = "fewer than 3 subjects whose exposure takes more than one value"
        return empty

    intercept_fit = fit_random_intercept(y, X, groups)
    if not intercept_fit.get("converged"):
        empty["reason"] = intercept_fit.get("reason", "random-intercept model did not converge")
        return empty
    slope_fit = fit_random_slope(y, X, Z, groups)
    if not slope_fit.get("converged"):
        empty["reason"] = slope_fit.get("reason", "random-slope model did not converge")
        empty["random_intercept"] = _model_brief(intercept_fit, names=["(Intercept)", predictor], k_params=2)
        return empty

    n_obs = int(intercept_fit["n_obs"])
    n_subjects = int(intercept_fit["n_subjects"])
    n_resid = n_obs - int(intercept_fit["n_fixed"])
    rm = _model_brief(intercept_fit, names=["(Intercept)", predictor], k_params=2, n_resid=n_resid)
    rs = _model_brief(slope_fit, names=["(Intercept)", predictor], k_params=4, n_resid=n_resid)
    statistic = 2.0 * (slope_fit["reml_loglik"] - intercept_fit["reml_loglik"])
    improved = statistic > 0
    statistic = max(statistic, 0.0)
    p_mixture = float(min(max(0.5 * chi2_sf(statistic, 1) + 0.5 * chi2_sf(statistic, 2), 0.0), 1.0))
    p_naive = float(min(max(chi2_sf(statistic, 2), 0.0), 1.0))
    correlation = slope_fit.get("corr_intercept_slope")
    notes: List[str] = []
    if not improved:
        notes.append(
            "랜덤 기울기 모형의 REML 우도가 랜덤 절편 모형보다 좋아지지 않았습니다(2Δℓ ≤ 0). "
            "이 경우 기울기 분산 추정이 경계에 붙었을 가능성이 큽니다."
        )
    if slope_fit.get("singular"):
        notes.append(
            "특이점: 기울기 분산이 0에 붙었거나 절편–기울기 상관이 ±1에 가깝습니다. "
            "랜덤 기울기를 채택하지 말고 랜덤 절편 모형을 쓰세요."
        )
    return {
        "outcome": outcome,
        "predictor": predictor,
        "available": True,
        "reason": None,
        "method": "REML: (1 | subject_id) vs (1 + predictor | subject_id)",
        "n_obs": n_obs,
        "n_subjects": n_subjects,
        "random_intercept": rm,
        "random_slope": rs,
        "lrt": {
            "statistic": float(statistic),
            "df": 2,
            "p_value": p_mixture,
            "p_value_naive_df2": p_naive,
            "test": "mixture_chi2_1_2",
            "improved": bool(improved),
            "note": "경계 검정입니다: H0에서 기울기 분산이 모수 공간의 경계에 있으므로 ½χ²₁ + ½χ²₂ 혼합분포로 계산했고, "
            "x²₂ 기준 p도 함께 적었습니다. 피험자 수가 적으면 어느 쪽도 정확하지 않습니다.",
        },
        "aic": {"random_intercept": rm["aic"], "random_slope": rs["aic"], "delta": rs["aic"] - rm["aic"]},
        "bic": {"random_intercept": rm["bic"], "random_slope": rs["bic"], "delta": rs["bic"] - rm["bic"]},
        "preferred": (
            "random_slope"
            if (improved and not slope_fit.get("singular") and rs["aic"] < rm["aic"])
            else "random_intercept"
        ),
        "covariance": {
            "var_intercept": slope_fit["var_intercept"],
            "cov_intercept_slope": slope_fit["cov_intercept_slope"],
            "var_slope": slope_fit["var_slope"],
            "sd_intercept": math.sqrt(max(slope_fit["var_intercept"], 0.0)),
            "sd_slope": math.sqrt(max(slope_fit["var_slope"], 0.0)),
            "corr_intercept_slope": correlation,
            "sigma2_resid": slope_fit["sigma2e"],
        },
        "notes": notes,
        "boundary": SLOPE_BOUNDARY,
    }


def _model_brief(
    fit: Dict[str, Any],
    *,
    names: Sequence[str],
    k_params: int,
    n_resid: int | None = None,
) -> Dict[str, Any]:
    """One model's fixed effects, information criteria and variance components."""
    loglik = float(fit["reml_loglik"])
    aic = -2.0 * loglik + 2.0 * k_params
    residual_rows = int(n_resid if n_resid is not None else fit["n_obs"] - fit["n_fixed"])
    bic = -2.0 * loglik + k_params * math.log(max(residual_rows, 2))
    return {
        "terms": [
            _term(name, float(fit["beta"][index]), float(fit["se"][index]))
            for index, name in enumerate(names)
        ],
        "reml_loglik": loglik,
        "k_params": int(k_params),
        "aic": float(aic),
        "bic": float(bic),
        "variance": {
            "subject": float(fit.get("sigma2_subject", fit.get("var_intercept", float("nan")))),
            "residual": float(fit["sigma2_resid"] if "sigma2_resid" in fit else fit["sigma2e"]),
        },
    }


SLOPE_BOUNDARY = (
    "랜덤 기울기 모형은 피험자마다 노출 기울기가 다르다고 가정합니다. 기울기 분산·절편–기울기 상관은 "
    "소표본에서 불안정하고, 추정이 경계(0 또는 |r|=1)에 붙으면 '특이점'으로 보고합니다. 두 모형의 "
    "가능도비 검정은 경계 검정이라 ½χ²₁+½χ²₂ 혼합분포로 계산했고(보수적), AIC/BIC는 같은 고정효과를 "
    "가진 두 모형의 REML 우도로 계산했습니다. 선택은 통계적 유의성만이 아니라 설계(노출 변화 범위)와 "
    "표본 수를 함께 보고 판단해야 합니다."
)


def _normal_p(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2.0))


def _term(name: str, beta: float, se: float, alpha: float = 0.05) -> Dict[str, Any]:
    z = beta / se if se > 0 else float("nan")
    crit = 1.959963984540054  # two-sided 95% normal quantile
    return {
        "term": name,
        "beta": float(beta),
        "se": float(se),
        "ci_low": float(beta - crit * se),
        "ci_high": float(beta + crit * se),
        "z": float(z),
        "p_value": float(_normal_p(z)) if math.isfinite(z) else None,
    }


def fit_model(
    frame: pd.DataFrame,
    outcome: str,
    predictor: str,
    *,
    subject_column: str = "subject_id",
    reference: str | None = None,
    random_slope: bool = True,
) -> Dict[str, Any]:
    """Fit one ``outcome ~ predictor + (1 | subject)`` model.

    A text/object predictor is treated as a factor and compared against
    ``reference`` (default: the alphabetically last level, so ``urban`` is the
    reference in a ``forest``/``urban`` table). A numeric predictor is used as a
    continuous fixed slope with a single 1-unit coefficient; for a continuous
    predictor the random-slope model is fitted too (``random_slope=False``
    skips it) and its comparison with the random-intercept model is attached
    under ``random_slope``.
    """
    prepared = _prepare(frame, outcome, predictor, subject_column)
    if not prepared.get("available"):
        return {
            "outcome": outcome,
            "predictor": predictor,
            "available": False,
            "reason": prepared.get("reason"),
        }
    working = prepared["frame"]
    series = working[predictor]
    numeric = pd.to_numeric(series, errors="coerce")
    is_continuous = bool(numeric.notna().all()) and numeric.nunique() > 2
    y = pd.to_numeric(working[outcome], errors="coerce").to_numpy(dtype=float)
    groups = working[subject_column].astype(str).to_numpy()

    if is_continuous:
        x = numeric.to_numpy(dtype=float)
        if not np.all(np.isfinite(x)) or np.allclose(x, x[0]):
            return {
                "outcome": outcome,
                "predictor": predictor,
                "type": "continuous",
                "available": False,
                "reason": "predictor has no variation",
            }
        X = np.column_stack([np.ones(len(x)), x])
        names = ["(Intercept)", predictor]
        reference_level = None
        levels: list[str] = []
    else:
        labels = series.astype(str)
        counts = labels.value_counts()
        levels = sorted(counts.index.tolist())
        if len(levels) < 2:
            return {
                "outcome": outcome,
                "predictor": predictor,
                "type": "factor",
                "available": False,
                "reason": "predictor has fewer than two levels",
            }
        if reference is None:
            # The conventional baseline in this project is the built environment.
            reference_level = "urban" if "urban" in levels else levels[-1]
        else:
            reference_level = reference if reference in levels else None
        if reference_level is None:
            return {
                "outcome": outcome,
                "predictor": predictor,
                "type": "factor",
                "available": False,
                "reason": f"reference level '{reference}' not present",
            }
        dummies = [level for level in levels if level != reference_level]
        columns = [np.ones(len(labels))]
        names = ["(Intercept)"]
        for level in dummies:
            columns.append((labels == level).to_numpy(dtype=float))
            names.append(f"{predictor}[{level}]")
        X = np.column_stack(columns)

    n_subjects = int(pd.unique(groups).size)
    if n_subjects < 2:
        return {
            "outcome": outcome,
            "predictor": predictor,
            "available": False,
            "reason": "fewer than 2 subjects — a between-subject variance cannot be estimated; use the paired test instead",
        }
    repeated = working.groupby(subject_column).size()
    if int((repeated >= 2).sum()) == 0:
        return {
            "outcome": outcome,
            "predictor": predictor,
            "available": False,
            "reason": "every subject contributes one row — random intercept is not identifiable (use OLS)",
        }

    fit = fit_random_intercept(y, X, groups)
    if not fit.get("converged"):
        return {
            "outcome": outcome,
            "predictor": predictor,
            "available": False,
            "reason": fit.get("reason", "did not converge"),
        }

    terms = [
        _term(name, float(fit["beta"][index]), float(fit["se"][index]))
        for index, name in enumerate(names)
    ]
    subjects_in_both = None
    if not is_continuous:
        both = working.groupby(subject_column)[predictor].apply(
            lambda values: set(values.astype(str)) >= set(levels)
        )
        subjects_in_both = int(both.sum())
    slope_comparison = None
    if is_continuous and random_slope:
        slope_comparison = compare_random_slope(
            working, outcome, predictor, subject_column=subject_column
        )
    return {
        "outcome": outcome,
        "predictor": predictor,
        "type": "factor" if not is_continuous else "continuous",
        "reference": reference_level,
        "levels": levels if not is_continuous else None,
        "available": True,
        "converged": True,
        "singular": bool(fit["singular"]),
        "n_obs": fit["n_obs"],
        "n_subjects": fit["n_subjects"],
        "subjects_in_both": subjects_in_both,
        "terms": terms,
        "reml_loglik": float(fit.get("reml_loglik", float("nan"))),
        "random_slope": slope_comparison,
        "variance": {
            "subject": float(fit["sigma2_subject"]),
            "residual": float(fit["sigma2_resid"]),
        },
        "sd": {
            "subject": float(math.sqrt(max(fit["sigma2_subject"], 0.0))),
            "residual": float(math.sqrt(max(fit["sigma2_resid"], 0.0))),
        },
        "icc": fit["icc"],
        "r2_marginal": fit["r2_marginal"],
        "r2_conditional": fit["r2_conditional"],
        "df_method": "wald_z",
        "boundary": BOUNDARY,
    }


# ------------------------------------------------------------------- pipeline


def mixed_effects(
    frame: pd.DataFrame,
    *,
    subject_column: str = "subject_id",
    condition_column: str = "condition",
    group_a: str = "forest",
    group_b: str = "urban",
) -> Dict[str, Any]:
    """Fit the standard set of random-intercept models and summarize them.

    Condition models are fitted for SBP, DBP, RMSSD and SDNN; continuous
    exposure models for the pairs listed in :data:`CONTINUOUS_PAIRS`. A model
    that cannot be identified is listed with ``available: false`` and its
    reason — never silently dropped, never fitted on one row per subject.
    """
    empty = {
        "available": False,
        "method": "random-intercept LMM (REML): outcome ~ predictor + (1 | subject_id); random-slope comparison (1 + predictor | subject_id)",
        "subject_column": subject_column,
        "models": [],
        "random_slope": [],
        "skipped": {},
        "notes": [],
    }
    if frame is None or frame.empty or subject_column not in frame.columns:
        empty["reason"] = "no subject_id column — repeated measures cannot be separated"
        return empty
    subjects = int(frame[subject_column].dropna().astype(str).nunique())
    empty["n_subjects"] = subjects
    empty["n_obs"] = int(len(frame))
    if subjects < 2:
        empty["reason"] = f"fewer than 2 subjects (n={subjects})"
        return empty

    models: List[Dict[str, Any]] = []
    skipped: Dict[str, str] = {}

    def add(outcome: str, predictor: str, reference: str | None = None) -> None:
        key = f"{outcome} ~ {predictor}"
        model = fit_model(
            frame,
            outcome,
            predictor,
            subject_column=subject_column,
            reference=reference,
        )
        if model.get("available"):
            models.append(model)
        else:
            skipped[key] = str(model.get("reason"))

    if condition_column in frame.columns:
        levels = {
            str(value)
            for value in frame[condition_column].dropna().unique().tolist()
        }
        if len(levels) >= 2:
            for outcome in CONDITION_OUTCOMES:
                if outcome in frame.columns:
                    add(outcome, condition_column, group_b)
        else:
            skipped[f"* ~ {condition_column}"] = "fewer than two condition levels"

    for predictor, outcome in CONTINUOUS_PAIRS:
        if predictor in frame.columns and outcome in frame.columns:
            add(outcome, predictor)

    if not models:
        empty["reason"] = "no model could be identified"
        empty["skipped"] = skipped
        return empty

    comparisons = [
        model["random_slope"] for model in models if model.get("random_slope")
    ]
    available_comparisons = [item for item in comparisons if item.get("available")]
    preferred_slopes = [item for item in available_comparisons if item.get("preferred") == "random_slope"]

    primary = None
    for model in models:
        if model["outcome"] == "sbp" and model["predictor"] == condition_column:
            primary = f"{model['outcome']} ~ {model['predictor']}"
            break
    if primary is None:
        primary = f"{models[0]['outcome']} ~ {models[0]['predictor']}"
    return {
        "available": True,
        "reason": None,
        "method": "random-intercept LMM (REML): outcome ~ predictor + (1 | subject_id); random-slope comparison (1 + predictor | subject_id)",
        "subject_column": subject_column,
        "condition_column": condition_column,
        "reference": group_b,
        "n_obs": int(len(frame)),
        "n_subjects": subjects,
        "primary": primary,
        "models": models,
        "random_slope": available_comparisons,
        "random_slope_skipped": [
            {"outcome": item.get("outcome"), "predictor": item.get("predictor"), "reason": item.get("reason")}
            for item in comparisons
            if not item.get("available")
        ],
        "n_slope_preferred": len(preferred_slopes),
        "skipped": skipped,
        "notes": [
            "ICC = σ²_subject / (σ²_subject + σ²_resid); 0이면 OLS와 같고, 클수록 개인차가 큽니다.",
            "R² marginal은 고정효과만, conditional은 랜덤 절편까지 포함한 Nakagawa & Schielzeth (2013) 정의입니다.",
            "p는 추정된 분산성분을 조건으로 한 Wald z입니다. 소표본에서는 모수 부트스트랩이 더 정직합니다.",
            "랜덤 기울기 모형(1 + predictor | subject)은 연속 노출에만 적합하며, 가능도비 검정은 경계 검정입니다.",
        ],
    }


# ----------------------------------------------------- within-subject views


def _subject_key(value: Any) -> str:
    return str(value)


def within_subject_z(
    frame: pd.DataFrame,
    metrics: Sequence[str],
    *,
    subject_column: str = "subject_id",
    condition_column: str = "condition",
    baseline: str = "urban",
) -> Dict[str, Any]:
    """Within-subject standardization and change against a baseline condition.

    For every subject and metric the subject's own mean and SD are used:
    ``z = (x − mean_subject) / sd_subject``. ``Δ`` is the subject's mean under a
    condition minus their mean under ``baseline`` (the condition named, not the
    grand mean), so a person-level offset is removed rather than compared across
    people. Subjects with no SD (a single value) get ``z = null`` and are not
    averaged into the summary.
    """
    if frame is None or frame.empty or subject_column not in frame.columns:
        return {"available": False, "reason": "no subject column"}
    result: Dict[str, Any] = {
        "available": False,
        "reason": None,
        "baseline": baseline,
        "metrics": [],
        "subjects": [],
        "summary": {},
    }
    subjects = frame[subject_column].dropna().astype(str)
    if subjects.nunique() < 2:
        result["reason"] = "fewer than 2 subjects — within-subject standardization has nothing to remove"
        return result
    used_metrics = [metric for metric in metrics if metric in frame.columns]
    if not used_metrics:
        result["reason"] = "none of the requested metrics are present"
        return result
    has_condition = condition_column in frame.columns
    conditions = (
        sorted({str(v) for v in frame[condition_column].dropna().unique().tolist()})
        if has_condition
        else []
    )
    working = frame.copy()
    working["_subject"] = working[subject_column].astype(str)
    by_subject: List[Dict[str, Any]] = []
    flat: Dict[str, List[Dict[str, float]]] = {metric: [] for metric in used_metrics}
    for subject, group in working.groupby("_subject", sort=True):
        entry: Dict[str, Any] = {"subject_id": subject, "n": int(len(group)), "metrics": {}}
        for metric in used_metrics:
            values = pd.to_numeric(group[metric], errors="coerce").dropna()
            if values.empty:
                continue
            mean = float(values.mean())
            sd = float(values.std(ddof=1)) if len(values) > 1 else float("nan")
            baseline_mean = None
            delta = None
            z_change = None
            if has_condition and baseline in conditions:
                base_values = pd.to_numeric(
                    group.loc[group[condition_column].astype(str) == baseline, metric],
                    errors="coerce",
                ).dropna()
                if not base_values.empty:
                    baseline_mean = float(base_values.mean())
                    delta = mean - baseline_mean
                    z_change = delta / sd if math.isfinite(sd) and sd > 0 else None
            entry["metrics"][metric] = {
                "n": int(len(values)),
                "mean": mean,
                "sd": sd if math.isfinite(sd) else None,
                "baseline_mean": baseline_mean,
                "delta_vs_baseline": delta,
                "z": z_change,
            }
            flat[metric].append(
                {
                    "mean": mean,
                    "sd": sd,
                    "baseline": baseline_mean,
                    "delta": delta,
                    "z": z_change,
                }
            )
        by_subject.append(entry)

    summary: Dict[str, Any] = {}
    for metric, rows in flat.items():
        deltas = [row["delta"] for row in rows if row["delta"] is not None]
        zs = [row["z"] for row in rows if row["z"] is not None]
        sds = [row["sd"] for row in rows if row["sd"] is not None and math.isfinite(row["sd"])]
        summary[metric] = {
            "n_subjects": len(rows),
            "mean_within_sd": float(np.mean(sds)) if sds else None,
            "mean_delta": float(np.mean(deltas)) if deltas else None,
            "sd_delta": float(np.std(deltas, ddof=1)) if len(deltas) > 1 else None,
            "mean_abs_z": float(np.mean([abs(z) for z in zs])) if zs else None,
            "n_with_baseline": len(deltas),
        }
    result.update({"available": True, "metrics": used_metrics, "subjects": by_subject, "summary": summary})
    return result


def subject_slopes(
    frame: pd.DataFrame,
    outcome: str,
    predictor: str,
    *,
    subject_column: str = "subject_id",
    min_n: int = 3,
    alpha: float = 0.05,
) -> Dict[str, Any]:
    """Per-subject OLS slope of ``outcome`` on a continuous exposure.

    A subject needs at least ``min_n`` complete pairs and a predictor with
    non-zero variance. The slope describes how that one person's outcome moved
    with exposure across their own observations; it is an exploratory
    sensitivity view, not a test of a between-person effect. A median split of
    the slopes labels the steeper half ``high`` and the flatter half ``low`` and
    is stated as a descriptive cut, not a group definition.

    Since v0.6.0 each row also carries the slope's own standard error, t
    statistic, p-value and a t(n−2) confidence interval, so a forest plot can
    show how wide one person's own line is — a person with four readings has a
    much wider interval than one with twenty, and every interval is drawn as
    wide as it really is.
    """
    empty = {
        "available": False,
        "outcome": outcome,
        "predictor": predictor,
        "subjects": [],
        "summary": {},
    }
    if frame is None or frame.empty or subject_column not in frame.columns:
        empty["reason"] = "no subject column"
        return empty
    if outcome not in frame.columns or predictor not in frame.columns:
        empty["reason"] = "outcome or predictor column not present"
        return empty
    if frame[subject_column].dropna().astype(str).nunique() < 2:
        empty["reason"] = "fewer than 2 subjects — a cross-subject sensitivity view needs someone to compare against"
        return empty
    working = frame[[subject_column, outcome, predictor]].copy()
    working[outcome] = pd.to_numeric(working[outcome], errors="coerce")
    working[predictor] = pd.to_numeric(working[predictor], errors="coerce")
    working = working.dropna()
    rows: List[Dict[str, Any]] = []
    for subject, group in working.groupby(working[subject_column].astype(str), sort=True):  # noqa: B007
        x = group[predictor].to_numpy(dtype=float)
        y = group[outcome].to_numpy(dtype=float)
        if len(x) < min_n or float(np.var(x)) <= 0:
            continue
        x_mean, y_mean = float(x.mean()), float(y.mean())
        sxx = float(((x - x_mean) ** 2).sum())
        if sxx <= 0:
            continue
        slope = float(((x - x_mean) * (y - y_mean)).sum() / sxx)
        sx, sy = float(x.std(ddof=1)), float(y.std(ddof=1))
        r = float(np.corrcoef(x, y)[0, 1]) if sx > 0 and sy > 0 else float("nan")
        # The person's own line uncertainty: residuals about their fitted line.
        intercept = y_mean - slope * x_mean
        residuals = y - (intercept + slope * x)
        df = len(x) - 2
        sse = float((residuals**2).sum())
        slope_se = math.sqrt(sse / df / sxx) if df >= 1 and sse > 0 else float("nan")
        slope_t = slope / slope_se if math.isfinite(slope_se) and slope_se > 0 else float("nan")
        slope_p = 2.0 * t_sf(abs(slope_t), df) if math.isfinite(slope_t) else float("nan")
        if math.isfinite(slope_se) and df >= 1:
            critical = t_ppf(1.0 - alpha / 2.0, df)
            slope_ci_low = slope - critical * slope_se
            slope_ci_high = slope + critical * slope_se
        else:
            slope_ci_low = slope_ci_high = float("nan")
        rows.append(
            {
                "subject_id": subject,
                "n": int(len(x)),
                "slope": slope,
                "slope_se": slope_se if math.isfinite(slope_se) else None,
                "slope_t": slope_t if math.isfinite(slope_t) else None,
                "slope_p": slope_p if math.isfinite(slope_p) else None,
                "slope_ci_low": slope_ci_low if math.isfinite(slope_ci_low) else None,
                "slope_ci_high": slope_ci_high if math.isfinite(slope_ci_high) else None,
                "df": int(df),
                "r": r if math.isfinite(r) else None,
                "mean_outcome": y_mean,
                "mean_predictor": x_mean,
            }
        )
    if not rows:
        empty["reason"] = f"no subject has {min_n}+ complete pairs with predictor variation"
        return empty
    if len(rows) < 2:
        empty["reason"] = "fewer than 2 subjects with enough observations — a cross-subject sensitivity view needs someone to compare against"
        return empty
    slopes = np.array([row["slope"] for row in rows], dtype=float)
    median = float(np.median(slopes))
    for row in rows:
        row["sensitivity"] = "high" if row["slope"] > median else "low"
        row["above_median"] = bool(row["slope"] > median)
    ordered = sorted(rows, key=lambda row: row["slope"], reverse=True)
    excludes_zero = [
        row
        for row in rows
        if row["slope_ci_low"] is not None
        and row["slope_ci_high"] is not None
        and (row["slope_ci_low"] > 0 or row["slope_ci_high"] < 0)
    ]
    return {
        "available": True,
        "outcome": outcome,
        "predictor": predictor,
        "min_n": int(min_n),
        "alpha": float(alpha),
        "subjects": ordered,
        "summary": {
            "n_subjects": len(rows),
            "mean_slope": float(slopes.mean()),
            "sd_slope": float(slopes.std(ddof=1)) if len(slopes) > 1 else None,
            "median_slope": median,
            "min_slope": float(slopes.min()),
            "max_slope": float(slopes.max()),
            "n_high": int(sum(1 for row in rows if row["sensitivity"] == "high")),
            "n_low": int(sum(1 for row in rows if row["sensitivity"] == "low")),
            "n_ci_excludes_zero": int(len(excludes_zero)),
            "definition": "high = slope above the cross-subject median; low = at or below it (descriptive cut)",
            "ci_method": f"t(n−2) two-sided {int(round((1 - alpha) * 100))}% interval of each subject's own OLS slope",
        },
        "boundary": "한 사람 안의 기울기입니다. 사람 사이 차이(랜덤 절편)를 제거한 탐색 지표이며, "
        "노출을 늘리면 그 사람의 결과가 얼마나 변하는지를 인과적으로 말하지 않습니다. 구간은 그 사람 자신의 "
        "잔차에서 나온 것이라 관측이 적은 사람일수록 매우 넓습니다.",
    }


WSZ_METRICS: tuple[str, ...] = ("sbp", "dbp", "hr", "rmssd", "sdnn", "env_load")


def add_within_subject_z(
    frame: pd.DataFrame,
    metrics: Sequence[str] = WSZ_METRICS,
    *,
    subject_column: str = "subject_id",
) -> pd.DataFrame:
    """Return a copy with ``<metric>_wsz`` = (x − subject mean) / subject SD.

    Row-level within-subject z-scores keep the original rows untouched and add a
    column per metric; a subject with a single observation (SD undefined) gets
    NaN rather than a fabricated 0.
    """
    out = frame.copy()
    if out.empty or subject_column not in out.columns:
        return out
    used = [metric for metric in metrics if metric in out.columns]
    if not used:
        return out
    grouped = out.groupby(out[subject_column].astype(str))
    for metric in used:
        values = pd.to_numeric(out[metric], errors="coerce")
        mean = values.groupby(out[subject_column].astype(str)).transform("mean")
        sd = values.groupby(out[subject_column].astype(str)).transform("std")
        out[f"{metric}_wsz"] = (values - mean) / sd
    return out


def summarize_mixed(models: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compact one-row-per-model table used by the exporter and the CLI."""
    rows = []
    for model in models:
        terms = model.get("terms") or []
        main = terms[1] if len(terms) > 1 else (terms[0] if terms else {})
        rows.append(
            {
                "outcome": model.get("outcome"),
                "predictor": model.get("predictor"),
                "type": model.get("type"),
                "reference": model.get("reference"),
                "term": main.get("term"),
                "beta": main.get("beta"),
                "se": main.get("se"),
                "ci_low": main.get("ci_low"),
                "ci_high": main.get("ci_high"),
                "z": main.get("z"),
                "p_value": main.get("p_value"),
                "icc": model.get("icc"),
                "r2_marginal": model.get("r2_marginal"),
                "r2_conditional": model.get("r2_conditional"),
                "n_obs": model.get("n_obs"),
                "n_subjects": model.get("n_subjects"),
                "singular": model.get("singular"),
            }
        )
    return rows


# --------------------------------------------------- parametric bootstrap

BOOTSTRAP_BOUNDARY = (
    "모수 부트스트랩은 적합된 모형이 참이라는 가정 아래 데이터를 다시 만들어 β의 표집분포를 흉내냅니다. "
    "모형이 틀렸다면(비선형 관계·이월효과·누락 공변량) 구간도 틀리므로 Wald z를 대체하는 것이 아니라 "
    "함께 읽어야 합니다. p는 β=0으로 고정한 귀무 시뮬레이션과 관측 |β|를 비교한 몬테카를로 값이라, "
    "B가 작으면 해상도(≈1/(B+1))의 한계가 있습니다."
)


def _design(
    frame: pd.DataFrame,
    outcome: str,
    predictor: str,
    *,
    subject_column: str = "subject_id",
    reference: str | None = None,
) -> Dict[str, Any]:
    """Build the fixed-effect design of one model exactly as :func:`fit_model` does."""
    prepared = _prepare(frame, outcome, predictor, subject_column)
    if not prepared.get("available"):
        return {"available": False, "reason": prepared.get("reason")}
    working = prepared["frame"]
    series = working[predictor]
    numeric = pd.to_numeric(series, errors="coerce")
    is_continuous = bool(numeric.notna().all()) and numeric.nunique() > 2
    y = pd.to_numeric(working[outcome], errors="coerce").to_numpy(dtype=float)
    groups = working[subject_column].astype(str).to_numpy()
    if is_continuous:
        x = numeric.to_numpy(dtype=float)
        if not np.all(np.isfinite(x)) or np.allclose(x, x[0]):
            return {"available": False, "reason": "predictor has no variation"}
        X = np.column_stack([np.ones(len(x)), x])
        names = ["(Intercept)", predictor]
        return {
            "available": True, "working": working, "y": y, "X": X, "x": x,
            "groups": groups, "names": names, "is_continuous": True,
            "reference": None, "levels": [],
        }
    labels = series.astype(str)
    levels = sorted(labels.value_counts().index.tolist())
    if len(levels) < 2:
        return {"available": False, "reason": "predictor has fewer than two levels"}
    reference_level = reference if reference in levels else ("urban" if "urban" in levels else levels[-1])
    dummies = [level for level in levels if level != reference_level]
    columns = [np.ones(len(labels))]
    names = ["(Intercept)"]
    for level in dummies:
        columns.append((labels == level).to_numpy(dtype=float))
        names.append(f"{predictor}[{level}]")
    return {
        "available": True, "working": working, "y": y, "X": np.column_stack(columns),
        "x": None, "groups": groups, "names": names, "is_continuous": False,
        "reference": reference_level, "levels": levels,
    }


def parametric_bootstrap(
    frame: pd.DataFrame,
    outcome: str,
    predictor: str,
    *,
    subject_column: str = "subject_id",
    model: str = "random_intercept",
    n_boot: int = 500,
    seed: int = 5020,
    alpha: float = 0.05,
    reference: str | None = None,
) -> Dict[str, Any]:
    """Parametric bootstrap CI and p for the predictor's fixed effect.

    ``model='random_intercept'`` simulates from ``y* = Xβ̂ + u_i + e`` and refits
    the random-intercept model; ``model='random_slope'`` simulates from
    ``y* = Xβ̂ + u_i + v_i·x + e`` and refits the random-slope model (falling back
    to the random-intercept model when the slope variance is not identified).

    * the **interval** is the percentile interval of the refitted coefficient
      from data simulated at the fitted values (the model's own sampling
      distribution);
    * the **p-value** comes from simulations with that coefficient fixed at 0,
      compared with the observed |β| (a Monte Carlo test of H0: β = 0), so it is
      not the Wald z reported elsewhere.

    The seed is fixed (default 5020) so the same table gives the same interval
    twice, and the number of non-converged refits is reported rather than hidden.
    """
    design = _design(frame, outcome, predictor, subject_column=subject_column, reference=reference)
    if not design.get("available"):
        return {"available": False, "reason": design.get("reason"), "model": model, "n_boot": int(n_boot)}
    y = design["y"]
    X = design["X"]
    groups = design["groups"]
    x = design["x"]
    names = design["names"]
    if len(names) < 2:
        return {"available": False, "reason": "model has no predictor term to bootstrap", "model": model}
    term_index = 1
    term_name = names[term_index]
    uniq, inverse = np.unique(groups, return_inverse=True)
    k = int(uniq.size)
    if k < 3:
        return {"available": False, "reason": f"fewer than 3 subjects (k={k})", "model": model}

    use_slope = model == "random_slope" and design["is_continuous"]
    note = None
    if use_slope:
        observed_fit = fit_random_slope(y, X, np.column_stack([np.ones(len(y)), x]), groups)
        if not observed_fit.get("converged") or observed_fit.get("singular"):
            use_slope = False
            note = "랜덤 기울기 모형이 식별되지 않아 랜덤 절편 모형으로 부트스트랩했습니다."
    if not use_slope:
        observed_fit = fit_random_intercept(y, X, groups)
    if not observed_fit.get("converged"):
        return {
            "available": False,
            "reason": observed_fit.get("reason", "the observed model did not converge"),
            "model": model,
        }
    beta_hat = float(observed_fit["beta"][term_index])
    sigma2_e = float(observed_fit["sigma2e"] if use_slope else observed_fit["sigma2_resid"])
    if use_slope:
        cov_re = np.asarray(observed_fit["cov_re"], dtype=float)
        Z = np.column_stack([np.ones(len(y)), x])
    else:
        cov_re = np.array([[float(observed_fit["sigma2_subject"])]])
        Z = np.ones((len(y), 1))

    rng = np.random.default_rng(seed)
    n_boot = int(max(n_boot, 10))
    fitted = X @ observed_fit["beta"]
    null_beta = observed_fit["beta"].copy()
    null_beta[term_index] = 0.0
    fitted_null = X @ null_beta
    draws = np.empty(n_boot)
    draws_null = np.empty(n_boot)
    successes = 0
    null_successes = 0
    for index in range(n_boot):
        u = rng.multivariate_normal(np.zeros(cov_re.shape[0]), cov_re, size=k)[inverse]
        noise = rng.normal(0.0, math.sqrt(max(sigma2_e, 1e-12)), size=len(y))
        simulated = fitted + np.einsum("ij,ij->i", Z, u) + noise
        refit = (
            fit_random_slope(simulated, X, Z, groups)
            if use_slope
            else fit_random_intercept(simulated, X, groups)
        )
        if refit.get("converged"):
            draws[successes] = float(refit["beta"][term_index])
            successes += 1
        null_simulated = fitted_null + np.einsum("ij,ij->i", Z, u) + rng.normal(
            0.0, math.sqrt(max(sigma2_e, 1e-12)), size=len(y)
        )
        null_fit = (
            fit_random_slope(null_simulated, X, Z, groups)
            if use_slope
            else fit_random_intercept(null_simulated, X, groups)
        )
        if null_fit.get("converged"):
            draws_null[null_successes] = float(null_fit["beta"][term_index])
            null_successes += 1
    if successes < 10 or null_successes < 10:
        return {
            "available": False,
            "reason": f"only {successes}/{n_boot} bootstrap refits converged",
            "model": "random_slope" if use_slope else "random_intercept",
        }
    draws = draws[:successes]
    draws_null = draws_null[:null_successes]
    ci_low = float(np.percentile(draws, 100.0 * alpha / 2.0))
    ci_high = float(np.percentile(draws, 100.0 * (1.0 - alpha / 2.0)))
    p_value = float(
        (int((np.abs(draws_null) >= abs(beta_hat) - 1e-12).sum()) + 1) / (null_successes + 1)
    )
    return {
        "available": True,
        "reason": None,
        "model": "random_slope" if use_slope else "random_intercept",
        "outcome": outcome,
        "predictor": predictor,
        "term": term_name,
        "beta": beta_hat,
        "se_analytic": float(observed_fit["se"][term_index]),
        "ci_low": ci_low,
        "ci_high": ci_high,
        "p_value": p_value,
        "null_draw_sd": float(np.std(draws_null, ddof=1)),
        "n_boot": int(n_boot),
        "n_success": int(successes),
        "n_success_null": int(null_successes),
        "seed": int(seed),
        "alpha": float(alpha),
        "method": "parametric bootstrap · percentile CI · null-simulated Monte Carlo p",
        "note": note,
        "boundary": BOOTSTRAP_BOUNDARY,
    }
