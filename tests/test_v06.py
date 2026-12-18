"""v0.6.0 — random-slope LMM, model comparison, slope CIs, bootstrap, figures.

The numerical checks compare the random-slope REML fit with statsmodels'
``MixedLM(re_formula="~x")`` (REML) on the same rows; statsmodels is a
test-only dependency and the comparison is skipped when it is not installed.
Everything else (LRT mixture, slope intervals, bootstrap reproducibility, the
Excel sheets, the Markdown chapters and the figures) runs on numpy + pandas.
"""

from __future__ import annotations

import io
import json
import math
import pathlib

import numpy as np
import pandas as pd
import pytest

from heartmetric_core import (
    SCHEMA_VERSION,
    __version__,
    exporter,
    figures,
    loader,
    metrics,
    mixed,
    pipeline,
    provenance,
)

HERE = pathlib.Path(__file__).resolve().parent
COHORT = HERE.parent / "examples" / "demo_cohort_6x6.csv"

try:  # statsmodels is optional
    import statsmodels.formula.api as smf

    HAVE_SM = True
except Exception:  # noqa: BLE001
    HAVE_SM = False


def hetero_frame(*, subjects: int = 12, per_subject: int = 10, slope_sd: float = 6.0, seed: int = 11) -> pd.DataFrame:
    """A repeated-measures table whose slopes really differ between people."""
    rng = np.random.default_rng(seed)
    rows = []
    for subject in range(subjects):
        offset = rng.normal(0.0, 4.0)
        slope = -2.0 + rng.normal(0.0, slope_sd)
        for _ in range(per_subject):
            x = rng.uniform(0.05, 0.95)
            rows.append(
                {
                    "subject_id": f"S-{subject:02d}",
                    "condition": "urban" if x > 0.5 else "forest",
                    "env_load": x,
                    "sbp": 122.0 + offset + slope * x + rng.normal(0.0, 2.0),
                }
            )
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def cohort():
    frame = loader.load_file(str(COHORT)).frame
    return metrics.add_derived(frame)


@pytest.fixture(scope="module")
def bundle(cohort):
    return pipeline.analyze(cohort, paired=True)


# ------------------------------------------------------------------ versions
def test_version_and_schema_are_0_6_0():
    assert __version__ == "0.6.0"
    assert SCHEMA_VERSION == "0.6.0"


def test_provenance_lists_the_v06_indicators_and_references():
    for key in (
        "lmm_random_slope",
        "lmm_lrt_aic_bic",
        "subject_slope_ci",
        "parametric_bootstrap_ci",
        "forest_plot_figure",
        "condition_trajectory_figure",
    ):
        record = provenance.indicator(key)
        assert record, key
        assert record["formula"]
        assert record["boundary"]
    refs = provenance.methodology()["references"]
    assert "10.1007/b98882" in refs["pinheiro_bates"]                       # Pinheiro & Bates 2000
    assert "10.1080/01621459.1987.10478472" in refs["self_liang"]            # Self & Liang 1987
    assert "10.2307/2533455" in refs["stram_lee"]                            # Stram & Lee 1994
    assert "Bootstrap" in refs["efron_tibshirani"]


# ------------------------------------------------------------- random slope
def test_random_slope_matches_statsmodels():
    frame = hetero_frame()
    y = frame["sbp"].to_numpy(float)
    X = np.column_stack([np.ones(len(y)), frame["env_load"].to_numpy(float)])
    fit = mixed.fit_random_slope(y, X, X.copy(), frame["subject_id"].to_numpy())
    assert fit["converged"] and not fit["singular"]
    comparison = mixed.compare_random_slope(frame, "sbp", "env_load")
    assert comparison["available"] and comparison["preferred"] == "random_slope"
    if not HAVE_SM:
        pytest.skip("statsmodels not installed")
    model = smf.mixedlm("sbp ~ env_load", frame, groups=frame["subject_id"], re_formula="~env_load").fit(reml=True)
    assert fit["beta"][1] == pytest.approx(model.params.iloc[1], rel=1e-5, abs=1e-6)
    cov_re = model.cov_re.to_numpy()
    assert fit["cov_re"][0, 0] == pytest.approx(cov_re[0, 0], rel=5e-3)
    assert fit["cov_re"][1, 1] == pytest.approx(cov_re[1, 1], rel=5e-3)
    assert fit["cov_re"][0, 1] == pytest.approx(cov_re[0, 1], rel=1e-2)
    assert fit["sigma2e"] == pytest.approx(model.scale, rel=1e-3)
    # REML log-likelihood is the same quantity statsmodels reports
    assert fit["reml_loglik"] == pytest.approx(model.llf, rel=1e-4, abs=1e-3)


def test_random_intercept_loglik_matches_statsmodels(cohort):
    model = mixed.fit_model(cohort, "sbp", "condition", random_slope=False)
    assert model["available"]
    if not HAVE_SM:
        pytest.skip("statsmodels not installed")
    fit = smf.mixedlm(
        'sbp ~ C(condition, Treatment("urban"))',
        cohort.dropna(subset=["sbp"]),
        groups=cohort.dropna(subset=["sbp"])["subject_id"],
    ).fit(reml=True)
    assert model["reml_loglik"] == pytest.approx(fit.llf, rel=1e-6, abs=1e-4)


def test_lrt_and_information_criteria_are_consistent():
    comparison = mixed.compare_random_slope(hetero_frame(), "sbp", "env_load")
    lrt = comparison["lrt"]
    aic = comparison["aic"]
    bic = comparison["bic"]
    # 2Δℓ = 2(ℓ_RS − ℓ_RI) and AIC difference is 2Δℓ + 2Δk
    assert lrt["statistic"] == pytest.approx(
        2.0
        * (
            comparison["random_slope"]["reml_loglik"]
            - comparison["random_intercept"]["reml_loglik"]
        ),
        rel=1e-9,
    )
    assert aic["delta"] == pytest.approx(-lrt["statistic"] + 2 * (4 - 2), rel=1e-9)
    assert bic["delta"] > aic["delta"]  # BIC penalises the two extra parameters harder
    # boundary mixture is never larger than the naive χ²₂ p
    assert lrt["p_value"] <= lrt["p_value_naive_df2"] + 1e-12
    assert 0.0 <= lrt["p_value"] <= 1.0
    # a real slope variance is detected
    assert lrt["p_value"] < 0.01
    assert comparison["covariance"]["sd_slope"] > 0.5


def test_boundary_mixture_p_matches_closed_forms():
    statistic = 5.6557
    expected = 0.5 * math.erfc(math.sqrt(statistic / 2.0)) + 0.5 * math.exp(-statistic / 2.0)
    assert mixed.chi2_sf(statistic, 1) == pytest.approx(math.erfc(math.sqrt(statistic / 2.0)), rel=1e-12)
    assert mixed.chi2_sf(statistic, 2) == pytest.approx(math.exp(-statistic / 2.0), rel=1e-12)
    comparison = mixed.compare_random_slope(hetero_frame(), "sbp", "env_load")
    # the reported p is that mixture, computed from the reported statistic
    recomputed = 0.5 * math.erfc(math.sqrt(comparison["lrt"]["statistic"] / 2.0)) + 0.5 * math.exp(
        -comparison["lrt"]["statistic"] / 2.0
    )
    assert comparison["lrt"]["p_value"] == pytest.approx(recomputed, rel=1e-9)
    assert expected > 0


def test_singular_fit_is_reported_and_the_intercept_model_is_kept(cohort):
    comparison = mixed.compare_random_slope(cohort, "sbp", "env_load")
    assert comparison["available"]
    assert abs(comparison["covariance"]["corr_intercept_slope"]) > 0.99
    assert any("특이점" in note for note in comparison["notes"])
    assert comparison["preferred"] == "random_intercept"


def test_random_slope_refusals_say_why():
    # a factor predictor has no slope variance to estimate
    factor = mixed.compare_random_slope(hetero_frame(), "sbp", "condition")
    assert factor["available"] is False
    assert "continuous" in factor["reason"]

    # two subjects cannot carry a 2×2 covariance
    tiny = hetero_frame(subjects=2, per_subject=8)
    few = mixed.compare_random_slope(tiny, "sbp", "env_load")
    assert few["available"] is False
    assert "3 subjects" in few["reason"]

    # a single reading per person has no within-subject exposure variation
    wide = pd.DataFrame(
        {
            "subject_id": [f"S{i}" for i in range(6)],
            "env_load": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6],
            "sbp": [124.0, 126.0, 123.0, 128.0, 125.0, 127.0],
        }
    )
    assert mixed.compare_random_slope(wide, "sbp", "env_load")["available"] is False


# ---------------------------------------------------------- subject slope CI
def test_subject_slope_interval_matches_the_ols_interval(cohort):
    block = mixed.subject_slopes(cohort, "sbp", "env_load")
    assert block["available"]
    assert all(row["slope_se"] is not None for row in block["subjects"])
    row = block["subjects"][0]
    rows = cohort[cohort["subject_id"].astype(str) == row["subject_id"]]
    x = rows["env_load"].to_numpy(float)
    y = rows["sbp"].to_numpy(float)
    if HAVE_SM:
        import statsmodels.api as sm

        fit = sm.OLS(y, sm.add_constant(x)).fit()
        assert row["slope"] == pytest.approx(float(fit.params[1]), rel=1e-9)
        assert row["slope_se"] == pytest.approx(float(fit.bse[1]), rel=1e-9)
        low, high = fit.conf_int(alpha=0.05)[1]
        assert row["slope_ci_low"] == pytest.approx(float(low), rel=1e-9)
        assert row["slope_ci_high"] == pytest.approx(float(high), rel=1e-9)
        assert row["slope_p"] == pytest.approx(float(fit.pvalues[1]), rel=1e-6)
    assert row["df"] == row["n"] - 2
    assert row["slope_ci_low"] < row["slope"] < row["slope_ci_high"]
    summary = block["summary"]
    assert summary["n_ci_excludes_zero"] <= summary["n_subjects"]
    assert "t(n−2)" in summary["ci_method"]


# ------------------------------------------------------------ bootstrap
def test_parametric_bootstrap_is_reproducible_and_sane(cohort):
    first = mixed.parametric_bootstrap(cohort, "sbp", "condition", n_boot=40, seed=5020)
    second = mixed.parametric_bootstrap(cohort, "sbp", "condition", n_boot=40, seed=5020)
    assert first["available"] and first["model"] == "random_intercept"
    assert first["ci_low"] == pytest.approx(second["ci_low"], rel=0, abs=0)
    assert first["p_value"] == pytest.approx(second["p_value"], rel=0, abs=0)
    assert first["ci_low"] < first["beta"] < first["ci_high"]
    assert 0.0 < first["p_value"] <= 1.0
    assert first["n_success"] == first["n_boot"]
    assert first["seed"] == 5020
    # the bootstrap interval brackets the analytic interval
    assert first["ci_low"] < first["beta"] - 0.5 * first["se_analytic"]
    assert first["ci_high"] > first["beta"] + 0.5 * first["se_analytic"]


def test_parametric_bootstrap_null_p_reflects_a_null_effect():
    rng = np.random.default_rng(4)
    rows = []
    for subject in range(8):
        offset = rng.normal(0, 5)
        for index in range(8):
            rows.append(
                {
                    "subject_id": f"S{subject}",
                    "condition": "forest" if index % 2 else "urban",
                    "sbp": 128 + offset + rng.normal(0, 3),
                }
            )
    frame = pd.DataFrame(rows)
    result = mixed.parametric_bootstrap(frame, "sbp", "condition", n_boot=60)
    assert result["available"]
    assert result["p_value"] > 0.2  # no condition effect in the generator


def test_parametric_bootstrap_can_refit_the_slope_model():
    result = mixed.parametric_bootstrap(
        hetero_frame(), "sbp", "env_load", model="random_slope", n_boot=15
    )
    assert result["available"]
    assert result["model"] == "random_slope"
    assert result["ci_low"] < result["beta"] < result["ci_high"]


def test_parametric_bootstrap_refuses_without_subjects():
    single = pipeline.demo_bundle()
    result = mixed.parametric_bootstrap(single["series"] and pd.DataFrame(single["series"]), "sbp", "condition")
    assert result["available"] is False
    assert result["reason"]


# ------------------------------------------------------------------ bundle
def test_bundle_carries_the_v06_blocks(bundle):
    assert bundle["meta"]["schema_version"] == "0.6.0"
    assert bundle["methodology"]["version"] == "0.6.0"
    block = bundle["mixed_effects"]
    assert block["available"]
    comparisons = block["random_slope"]
    assert len(comparisons) == 6  # the six continuous pairs
    assert all(item["available"] for item in comparisons)
    assert block["n_slope_preferred"] == len([item for item in comparisons if item["preferred"] == "random_slope"])
    assert bundle["bootstrap"] == []  # off unless asked for
    assert all("slope_ci_low" in row for block in bundle["subject_slopes"] for row in block["subjects"])
    json.dumps(bundle, allow_nan=False)


def test_bundle_runs_the_bootstrap_when_asked(cohort):
    bundle = pipeline.analyze(cohort, paired=True, bootstrap=30)
    assert len(bundle["bootstrap"]) == 1
    item = bundle["bootstrap"][0]
    assert item["available"] and item["n_boot"] >= 30
    assert bundle["meta"]["mixed_effects"]["bootstrap"]["computed"] == 1


# ---------------------------------------------------------------- exporters
def test_excel_has_the_v06_sheets_and_columns(cohort):
    analyzed = pipeline.analyze(cohort, paired=True, bootstrap=20)
    payload = exporter.to_excel(analyzed)
    book = pd.ExcelFile(io.BytesIO(payload))
    assert {"RandomSlope", "Bootstrap", "SubjectSlopes", "MixedEffects"} <= set(book.sheet_names)
    bootstrap = pd.read_excel(io.BytesIO(payload), sheet_name="Bootstrap")
    assert {"term", "beta", "ci_low", "ci_high", "p_value", "n_boot", "seed"} <= set(bootstrap.columns)
    assert len(bootstrap) == 1
    slopes = pd.read_excel(io.BytesIO(payload), sheet_name="SubjectSlopes")
    assert {"slope_se", "slope_ci_low", "slope_ci_high", "slope_p", "df"} <= set(slopes.columns)
    random_slope = pd.read_excel(io.BytesIO(payload), sheet_name="RandomSlope")
    assert {
        "beta_ri", "beta_rs", "aic_ri", "aic_rs", "lrt_2dloglik", "lrt_p", "var_slope", "preferred"
    } <= set(random_slope.columns)
    assert len(random_slope) == 6


def test_excel_writes_a_bundle_whose_cells_hold_lists(cohort):
    """A list-valued cell must not take the workbook down (openpyxl)."""
    analyzed = pipeline.analyze(cohort, paired=True)
    analyzed["mixed_effects"]["random_slope"][0]["notes"] = ["하나", "둘"]
    payload = exporter.to_excel(analyzed)
    assert payload
    readme = pd.read_excel(io.BytesIO(payload), sheet_name="README")
    assert "RandomSlope" in " ".join(str(value) for value in readme.iloc[:, 1].dropna())


def test_markdown_has_the_v06_chapters(bundle):
    text = exporter.to_markdown(bundle)
    assert "### 6.3 랜덤 기울기 모형 비교" in text
    assert "### 6.1 피험자별 민감도 기울기" in text
    assert "| 피험자 | n | 기울기 | SE | 95% CI | p | r | 평균 결과 | 민감도 |" in text
    assert "Self & Liang 1987" in text and "Stram & Lee 1994" in text
    assert "랜덤 기울기 모형 `outcome ~ predictor + (1 + predictor | subject_id)`" in text


def test_markdown_reports_the_bootstrap_when_present(cohort):
    bundle = pipeline.analyze(cohort, paired=True, bootstrap=25)
    text = exporter.to_markdown(bundle)
    assert "### 6.4 모수 부트스트랩" in text
    assert "Efron & Tibshirani 1993" in text


# ------------------------------------------------------------------ figures
def test_figures_export_svg_and_png(tmp_path):
    if not figures.figure_backend_available():
        pytest.skip("matplotlib not installed")
    frame = loader.load_file(str(COHORT)).frame
    bundle = pipeline.analyze(metrics.add_derived(frame), paired=True)
    artifacts = figures.export_figures(bundle, tmp_path, formats=("svg", "png"), dpi=300)
    names = {artifact.name for artifact in artifacts}
    assert names == {"slope_forest", "condition_trajectory"}
    forest = next(item for item in artifacts if item.name == "slope_forest")
    assert forest.svg.startswith(b"<?xml")
    assert b"<text" in forest.svg  # text stays text (svg.fonttype=none)
    assert forest.paths["png"].exists() and forest.paths["svg"].exists()
    assert forest.png[:8] == b"\x89PNG\r\n\x1a\n"
    assert forest.meta["dpi"] == 300
    assert forest.meta["n_subjects"] >= 2


def test_figures_are_reproducible(tmp_path):
    if not figures.figure_backend_available():
        pytest.skip("matplotlib not installed")
    frame = loader.load_file(str(COHORT)).frame
    bundle = pipeline.analyze(metrics.add_derived(frame), paired=True)
    first = figures.slope_forest_figure(bundle)
    second = figures.slope_forest_figure(bundle)
    # svg.hashsalt keeps the element ids stable, so the bytes match
    assert first.svg == second.svg
    assert first.png == second.png


def test_figures_skip_a_bundle_without_slopes(tmp_path):
    if not figures.figure_backend_available():
        pytest.skip("matplotlib not installed")
    single = pipeline.demo_bundle()
    with pytest.raises(ValueError):
        figures.slope_forest_figure(single)
    artifacts = figures.export_figures(single, tmp_path, formats=("svg",))
    assert all(item.name != "slope_forest" for item in artifacts)


def test_cli_writes_figures_and_reports_them(tmp_path, capsys):
    if not figures.figure_backend_available():
        pytest.skip("matplotlib not installed")
    from heartmetric_core.__main__ import main

    out = tmp_path / "report.md"
    code = main(
        [
            "-i",
            str(COHORT),
            "--paired",
            "--plots-dir",
            str(tmp_path / "figs"),
            "--plot-format",
            "svg",
            "--plot-dpi",
            "200",
            "-o",
            str(out),
        ]
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert "figure slope_forest" in printed
    assert (tmp_path / "figs" / "heartmetric_slope_forest.svg").exists()
    text = out.read_text(encoding="utf-8")
    assert "### 6.5 그림" in text
    assert "heartmetric_slope_forest.svg" in text


# ---------------------------------------------------------------------- API
def test_api_health_lists_the_v06_features():
    from fastapi.testclient import TestClient

    from api.server import app

    payload = TestClient(app).get("/api/health").json()
    assert payload["version"] == "0.6.0"
    assert payload["schema_version"] == "0.6.0"
    for feature in (
        "lmm_random_slope",
        "lmm_lrt_aic_bic",
        "subject_slope_ci",
        "parametric_bootstrap_ci",
        "figure_export",
    ):
        assert feature in payload["features"]
