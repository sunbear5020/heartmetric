"""Random-intercept linear mixed models for repeated-measures field studies.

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
  few subjects they are anti-conservative; a parametric bootstrap is the honest
  small-sample alternative and is not implemented here.
* A random-intercept model assumes one stable offset per person. A condition
  effect that differs between people (random slope) or a carry-over between
  conditions is not modelled; with a crossover design the condition term is a
  within-subject contrast, not a causal claim.
* If every subject contributes a single row, between- and within-subject
  variance cannot be separated; the model is reported as not applicable rather
  than fitted silently.

References: Laird, N. M. & Ware, J. H. (1982). Random-effects models for
longitudinal data. Biometrics 38(4):963–974. Nakagawa, S. & Schielzeth, H.
(2013). A general and simple method for obtaining R² from generalized linear
mixed-effects models. Methods in Ecology and Evolution 4(2):133–142. Bates, D.,
Mächler, M., Bolker, B. & Walker, S. (2015). Fitting linear mixed-effects models
using lme4. Journal of Statistical Software 67(1):1–48.

License: MIT · Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Sequence

import numpy as np
import pandas as pd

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
    }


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
) -> Dict[str, Any]:
    """Fit one ``outcome ~ predictor + (1 | subject)`` model.

    A text/object predictor is treated as a factor and compared against
    ``reference`` (default: the alphabetically last level, so ``urban`` is the
    reference in a ``forest``/``urban`` table). A numeric predictor is used as a
    continuous fixed slope with a single 1-unit coefficient.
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
        "method": "random-intercept LMM (REML): outcome ~ predictor + (1 | subject_id)",
        "subject_column": subject_column,
        "models": [],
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
        "method": "random-intercept LMM (REML): outcome ~ predictor + (1 | subject_id)",
        "subject_column": subject_column,
        "condition_column": condition_column,
        "reference": group_b,
        "n_obs": int(len(frame)),
        "n_subjects": subjects,
        "primary": primary,
        "models": models,
        "skipped": skipped,
        "notes": [
            "ICC = σ²_subject / (σ²_subject + σ²_resid); 0이면 OLS와 같고, 클수록 개인차가 큽니다.",
            "R² marginal은 고정효과만, conditional은 랜덤 절편까지 포함한 Nakagawa & Schielzeth (2013) 정의입니다.",
            "p는 추정된 분산성분을 조건으로 한 Wald z입니다. 소표본에서는 모수 부트스트랩이 더 정직합니다.",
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
) -> Dict[str, Any]:
    """Per-subject OLS slope of ``outcome`` on a continuous exposure.

    A subject needs at least ``min_n`` complete pairs and a predictor with
    non-zero variance. The slope describes how that one person's outcome moved
    with exposure across their own observations; it is an exploratory
    sensitivity view, not a test of a between-person effect. A median split of
    the slopes labels the steeper half ``high`` and the flatter half ``low`` and
    is stated as a descriptive cut, not a group definition.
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
        rows.append(
            {
                "subject_id": subject,
                "n": int(len(x)),
                "slope": slope,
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
    return {
        "available": True,
        "outcome": outcome,
        "predictor": predictor,
        "min_n": int(min_n),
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
            "definition": "high = slope above the cross-subject median; low = at or below it (descriptive cut)",
        },
        "boundary": "한 사람 안의 기울기입니다. 사람 사이 차이(랜덤 절편)를 제거한 탐색 지표이며, "
        "노출을 늘리면 그 사람의 결과가 얼마나 변하는지를 인과적으로 말하지 않습니다.",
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
