"""v0.4.0 — random-intercept mixed models, ICC, R² and per-subject sensitivity.

The numerical checks compare this module's REML fit with statsmodels'
``MixedLM`` (REML) on the same rows; statsmodels is a test-only dependency and
is skipped when it is not installed.
"""

from __future__ import annotations

import io
import json
import pathlib

import numpy as np
import pandas as pd
import pytest

from heartmetric_core import SCHEMA_VERSION, __version__, exporter, load_file, mixed, pipeline, provenance, synthetic

HERE = pathlib.Path(__file__).resolve().parent
COHORT = HERE.parent / "examples" / "demo_cohort_6x6.csv"

try:  # statsmodels is optional; the module itself must run without it
    import statsmodels.formula.api as smf

    HAVE_SM = True
except Exception:  # noqa: BLE001
    HAVE_SM = False


@pytest.fixture(scope="module")
def cohort():
    frame = load_file(str(COHORT)).frame
    from heartmetric_core import metrics

    return metrics.add_derived(frame)


@pytest.fixture(scope="module")
def bundle(cohort):
    return pipeline.analyze(cohort, paired=True)


def test_version_and_schema_bumped():
    assert __version__ == "0.4.0"
    assert SCHEMA_VERSION == "0.4.0"


def test_provenance_lists_the_v04_indicators():
    for key in ("lmm_random_intercept", "icc", "nakagawa_r2", "within_subject_z", "subject_slopes"):
        record = provenance.indicator(key)
        assert record, key
        assert record["kind"] == "derived" or record["kind"] == "exploratory"
        assert record["formula"]
        assert record["boundary"]
    refs = provenance.methodology()["references"]
    assert "10.2307/2529876" in refs["laird_ware"]                 # Laird & Ware 1982
    assert "10.1111/j.2041-210x.2012.00261.x" in refs["nakagawa_schielzeth"]
    assert "10.18637/jss.v067.i01" in refs["bates_lme4"]


def test_condition_model_matches_statsmodels(cohort):
    model = mixed.fit_model(cohort, "sbp", "condition")
    assert model["available"] and model["converged"]
    forest = model["terms"][1]
    assert forest["term"] == "condition[forest]"
    assert forest["beta"] < 0  # this generator lowers SBP in the forest arm
    assert model["icc"] > 0
    if not HAVE_SM:
        pytest.skip("statsmodels not installed")
    fit = smf.mixedlm(
        'sbp ~ C(condition, Treatment("urban"))', cohort.dropna(subset=["sbp"]), groups=cohort.dropna(subset=["sbp"])["subject_id"]
    ).fit(reml=True)
    assert forest["beta"] == pytest.approx(fit.params.iloc[1], rel=1e-6, abs=1e-8)
    assert forest["se"] == pytest.approx(fit.bse.iloc[1], rel=1e-4, abs=1e-6)
    assert model["variance"]["residual"] == pytest.approx(fit.scale, rel=1e-5)
    assert model["variance"]["subject"] == pytest.approx(fit.cov_re.iloc[0, 0], rel=1e-3)
    # Wald z from the GLS covariance, as statsmodels reports it
    assert forest["p_value"] == pytest.approx(float(fit.pvalues.iloc[1]), rel=1e-4, abs=1e-12)


def test_continuous_model_matches_statsmodels(cohort):
    model = mixed.fit_model(cohort, "sbp", "pm25")
    assert model["available"] and model["type"] == "continuous"
    slope = model["terms"][1]
    assert slope["term"] == "pm25"
    if not HAVE_SM:
        pytest.skip("statsmodels not installed")
    data = cohort.dropna(subset=["sbp", "pm25"])
    fit = smf.mixedlm("sbp ~ pm25", data, groups=data["subject_id"]).fit(reml=True)
    assert slope["beta"] == pytest.approx(fit.params.iloc[1], rel=1e-6, abs=1e-8)
    assert slope["se"] == pytest.approx(fit.bse.iloc[1], rel=1e-3, abs=1e-6)


def test_icc_r2_definitions(cohort):
    model = mixed.fit_model(cohort, "rmssd", "condition")
    variances = model["variance"]
    icc = variances["subject"] / (variances["subject"] + variances["residual"])
    assert model["icc"] == pytest.approx(icc, rel=1e-12)
    assert 0 <= model["r2_marginal"] <= model["r2_conditional"] <= 1


def test_pseudoreplication_widens_the_standard_error():
    """With strong person offsets the mixed SE must exceed the naive OLS SE."""
    from heartmetric_core import stats

    rng = np.random.default_rng(7)
    rows = []
    for subject in range(6):
        offset = rng.normal(0, 9.0)
        condition = "forest" if subject >= 3 else "urban"  # each person walks only one arm
        for day in range(20):
            sbp = 130 + offset + (-5.0 if condition == "forest" else 0) + rng.normal(0, 3)
            rows.append({"subject_id": f"S-{subject:02d}", "condition": condition, "sbp": sbp})
    frame = pd.DataFrame(rows)
    ols = stats.linear_regression((frame["condition"] == "forest").astype(float), frame["sbp"])
    model = mixed.fit_model(frame, "sbp", "condition")
    assert model["available"]
    assert model["icc"] > 0.6
    # The naive OLS treats 120 rows as 120 people. With the condition confounded
    # with the person, the random-intercept SE is several times larger.
    assert model["terms"][1]["se"] > ols["se_slope"] * 2


def test_single_subject_and_one_row_per_subject_are_refused():
    one = synthetic.generate(days=8, include_anomalies=False)
    block = mixed.mixed_effects(one)
    assert block["available"] is False
    assert "2 subjects" in block["reason"] or "fewer than 2" in block["reason"]

    wide = pd.DataFrame(
        {
            "subject_id": ["A", "B", "C", "D"],
            "condition": ["urban", "forest", "urban", "forest"],
            "sbp": [131.0, 124.0, 129.0, 126.0],
        }
    )
    model = mixed.fit_model(wide, "sbp", "condition")
    assert model["available"] is False
    assert "one row" in model["reason"]


def test_within_subject_z_removes_the_person_offset(cohort):
    block = mixed.within_subject_z(cohort, ["sbp"], baseline="urban")
    assert block["available"]
    by_subject = {row["subject_id"]: row["metrics"]["sbp"] for row in block["subjects"]}
    assert set(by_subject) == set(cohort["subject_id"].astype(str).unique())
    assert block["summary"]["sbp"]["n_with_baseline"] == cohort["subject_id"].nunique()
    for subject, values in by_subject.items():
        rows = cohort[cohort["subject_id"].astype(str) == subject]
        assert values["mean"] == pytest.approx(float(rows["sbp"].mean()), rel=1e-9)
        assert values["baseline_mean"] == pytest.approx(
            float(rows.loc[rows["condition"] == "urban", "sbp"].mean()), rel=1e-9
        )
        assert values["delta_vs_baseline"] == pytest.approx(values["mean"] - values["baseline_mean"], rel=1e-9)
        assert values["z"] == pytest.approx(values["delta_vs_baseline"] / values["sd"], rel=1e-9)
    # a subject-wise standardized column has mean ~0 inside each subject
    with_z = mixed.add_within_subject_z(cohort, ["sbp"])
    assert "sbp_wsz" in with_z.columns
    for _, rows in with_z.groupby(with_z["subject_id"].astype(str)):
        assert float(rows["sbp_wsz"].mean()) == pytest.approx(0.0, abs=1e-12)


def test_within_subject_z_single_observation_has_no_z():
    frame = pd.DataFrame(
        {
            "subject_id": ["A", "A", "B"],
            "condition": ["urban", "forest", "urban"],
            "sbp": [130.0, 120.0, 128.0],
        }
    )
    block = mixed.within_subject_z(frame, ["sbp"], baseline="urban")
    subject_b = next(row for row in block["subjects"] if row["subject_id"] == "B")
    assert subject_b["metrics"]["sbp"]["sd"] is None
    assert subject_b["metrics"]["sbp"]["z"] is None


def test_subject_slopes_recover_known_lines(cohort):
    # env_load rises with the urban arm in this generator, so a per-subject line
    # of sbp on env_load must be positive for every subject.
    block = mixed.subject_slopes(cohort, "sbp", "env_load")
    assert block["available"]
    assert block["summary"]["n_subjects"] == cohort["subject_id"].nunique()
    assert all(row["slope"] > 0 for row in block["subjects"])
    for row in block["subjects"]:
        rows = cohort[cohort["subject_id"].astype(str) == row["subject_id"]]
        assert row["slope"] == pytest.approx(
            float(np.polyfit(rows["env_load"], rows["sbp"], 1)[0]), rel=1e-9
        )
        assert row["r"] is not None and -1 <= row["r"] <= 1
    assert block["summary"]["n_high"] + block["summary"]["n_low"] == block["summary"]["n_subjects"]


def test_subject_slopes_need_three_points():
    frame = pd.DataFrame(
        {
            "subject_id": ["A", "A", "A", "B", "B", "C", "C", "C"],
            "env_load": [0.1, 0.2, 0.3, 0.1, 0.2, 0.2, 0.4, 0.6],
            "sbp": [120.0, 122.0, 124.0, 130.0, 131.0, 128.0, 130.0, 132.0],
        }
    )
    block = mixed.subject_slopes(frame, "sbp", "env_load", min_n=3)
    # B has only two points and is left out; A and C carry the view.
    assert sorted(row["subject_id"] for row in block["subjects"]) == ["A", "C"]
    assert block["summary"]["n_subjects"] == 2
    # One qualifying person is not a cross-subject view.
    single = mixed.subject_slopes(frame[frame["subject_id"] != "C"], "sbp", "env_load", min_n=3)
    assert single["available"] is False
    assert "2 subjects" in single["reason"]


def test_bundle_carries_the_v04_blocks(bundle):
    assert bundle["meta"]["schema_version"] == "0.4.0"
    assert bundle["methodology"]["version"] == "0.4.0"
    block = bundle["mixed_effects"]
    assert block["available"] and block["primary"] == "sbp ~ condition"
    assert len(block["models"]) >= 8
    assert all(model["n_subjects"] >= 2 for model in block["models"])
    assert bundle["subject_slopes"] and bundle["subject_slopes"][0]["predictor"] == "env_load"
    assert bundle["within_subject"]["available"]
    assert "sbp_wsz" in bundle["series"][0]
    json.dumps(bundle, allow_nan=False)


def test_bundle_explains_when_the_mixed_model_does_not_apply():
    single = pipeline.demo_bundle()
    block = single["mixed_effects"]
    assert block["available"] is False
    assert block["reason"]


def test_excel_has_mixed_effect_sheets(bundle):
    payload = exporter.to_excel(bundle)
    book = pd.ExcelFile(io.BytesIO(payload))
    assert "MixedEffects" in book.sheet_names
    assert "SubjectSlopes" in book.sheet_names
    mixed_sheet = pd.read_excel(io.BytesIO(payload), sheet_name="MixedEffects")
    assert {"outcome", "predictor", "term", "beta", "se", "p_value", "icc", "r2_marginal"} <= set(mixed_sheet.columns)
    slopes = pd.read_excel(io.BytesIO(payload), sheet_name="SubjectSlopes")
    assert {"subject_id", "n", "slope", "r", "mean_outcome"} <= set(slopes.columns)
    readme = pd.read_excel(io.BytesIO(payload), sheet_name="README")
    assert "MixedEffects" in " ".join(str(v) for v in readme.iloc[:, 1].dropna())


def test_markdown_has_the_mixed_chapter(bundle):
    text = exporter.to_markdown(bundle)
    assert "## 6. 혼합효과모형 & 피험자별 민감도" in text
    assert "### 6.1 피험자별 민감도 기울기" in text
    assert "### 6.2 피험자 내 Z-score · 기준 조건 Δ" in text
    assert "## 7. 조건별 평균" in text and "## 8. 지표 정의와 경계" in text
    assert "ICC" in text and "R²m" in text
    assert "Laird & Ware" in text and "Nakagawa" in text


def test_api_health_lists_the_feature():
    from fastapi.testclient import TestClient

    from api.server import app

    payload = TestClient(app).get("/api/health").json()
    assert payload["version"] == "0.4.0"
    assert payload["schema_version"] == "0.4.0"
    for feature in ("mixed_effects", "icc", "nakagawa_r2", "within_subject_z", "subject_slopes"):
        assert feature in payload["features"]


#: Cross-language parity fixture — the same rows and expectations live in
#: tests/web_smoke.py, so the browser engine and this module are checked against
#: one set of numbers (the values below were produced by this module and agreed
#: with statsmodels MixedLM REML).
COMPAT_ROWS = [
    {"subject_id": s, "condition": c, "env_load": e,
     "sbp": 125 + off + (-5.0 if c == "forest" else 0.0) + k * e + noise}
    for s, off, k in (("A", 0.0, 10.0), ("B", 6.0, 4.0), ("C", -4.0, 18.0), ("D", 3.0, -6.0))
    for c, e, noise in zip(
        ("urban", "forest", "urban", "forest", "urban", "forest"),
        (0.1, 0.6, 0.2, 0.5, 0.3, 0.4),
        (-2.0, 1.0, 0.5, -1.0, 2.0, -0.5),
    )
]


def test_cross_language_parity_fixture():
    frame = pd.DataFrame(COMPAT_ROWS)
    model = mixed.fit_model(frame, "sbp", "condition")
    term = model["terms"][1]
    assert term["beta"] == pytest.approx(-3.3833333333333644, rel=1e-9)
    assert term["se"] == pytest.approx(1.069588918025676, rel=1e-9)
    assert term["p_value"] == pytest.approx(0.0015604024368225623, rel=1e-9)
    assert model["icc"] == pytest.approx(0.49239633966237695, rel=1e-9)
    assert model["r2_marginal"] == pytest.approx(0.18088330095185487, rel=1e-9)
    assert model["r2_conditional"] == pytest.approx(0.5842133653194903, rel=1e-9)
    assert model["variance"]["subject"] == pytest.approx(6.658480162953939, rel=1e-9)
    assert model["variance"]["residual"] == pytest.approx(6.8641227213800144, rel=1e-9)
    slope_model = mixed.fit_model(frame, "sbp", "env_load")
    assert slope_model["terms"][1]["beta"] == pytest.approx(-4.071428571428388, rel=1e-9)
    assert slope_model["terms"][1]["se"] == pytest.approx(3.754660554975121, rel=1e-9)
    assert slope_model["icc"] == pytest.approx(0.3842371001267822, rel=1e-9)
    slopes = mixed.subject_slopes(frame, "sbp", "env_load")
    assert slopes["summary"]["median_slope"] == pytest.approx(-3.5714285714285774, rel=1e-9)
    assert slopes["summary"]["min_slope"] == pytest.approx(-16.571428571428573, rel=1e-9)
    assert slopes["summary"]["max_slope"] == pytest.approx(7.428571428571433, rel=1e-9)
    assert (slopes["summary"]["n_high"], slopes["summary"]["n_low"]) == (2, 2)
    assert slopes["subjects"][0]["subject_id"] == "C"
    within = mixed.within_subject_z(frame, ["sbp"], baseline="urban")
    assert within["summary"]["sbp"]["mean_delta"] == pytest.approx(-1.6916666666666593, rel=1e-9)
    assert within["summary"]["sbp"]["mean_abs_z"] == pytest.approx(0.5168025944173209, rel=1e-9)
