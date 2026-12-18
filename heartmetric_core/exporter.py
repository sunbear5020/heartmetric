"""Export a HEARTMETRIC analysis to Excel, CSV, JSON or a Markdown report.

The Excel workbook is meant to be handed to a co-author: it opens on a README
sheet that states the license, the data source, the method and what each sheet
holds. The Markdown report is the same result in a form that survives a chat
message, a pull request or a preprint appendix.

License: MIT · Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University
"""

from __future__ import annotations

import io
import json
import math
from pathlib import Path
from typing import Any, Dict, Mapping

import pandas as pd

from .schema import STANDARD_COLUMNS

LICENSE_LINE = "MIT License · Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University"
SCHEMA_VERSION_FALLBACK = "0.6.0"


def _frame_from_records(records: Any, columns: list[str] | None = None) -> pd.DataFrame:
    if records is None:
        return pd.DataFrame()
    if isinstance(records, pd.DataFrame):
        return records.copy()
    if isinstance(records, list) and records and isinstance(records[0], dict):
        frame = pd.DataFrame(records)
        if columns:
            for column in columns:
                if column not in frame.columns:
                    frame[column] = None
            frame = frame[[c for c in columns if c in frame.columns]]
        return frame
    return pd.DataFrame()


def methodology_frame(bundle: Mapping[str, Any]) -> pd.DataFrame:
    """The provenance block as a flat sheet (one indicator per row)."""
    block = bundle.get("methodology") or {}
    indicators = block.get("indicators") if isinstance(block, dict) else None
    if not indicators and isinstance(block, dict):
        indicators = {k: v for k, v in block.items() if isinstance(v, dict)}
    rows = []
    for key, record in (indicators or {}).items():
        rows.append(
            {
                "indicator": key,
                "label": record.get("label"),
                "unit": record.get("unit"),
                "kind": record.get("kind"),
                "device": record.get("device"),
                "formula": record.get("formula"),
                "reference": record.get("reference"),
                "boundary": record.get("boundary"),
            }
        )
    return pd.DataFrame(rows)


def gap_map_frame(bundle: Mapping[str, Any]) -> pd.DataFrame:
    """The date × stream gap grid as one row per cell."""
    block = bundle.get("timeline_gap_map") or {}
    if not isinstance(block, dict):
        return pd.DataFrame()
    rows = []
    for cell in block.get("cells", []):
        rows.append(
            {
                "date": cell.get("date"),
                "stream": cell.get("stream"),
                "role": cell.get("role"),
                "status": cell.get("status"),
                "rows": cell.get("rows"),
                "matched_rows": cell.get("matched_rows"),
                "unmatched_rows": cell.get("unmatched_rows"),
                "subjects": ", ".join(cell.get("subjects") or []),
            }
        )
    return pd.DataFrame(rows)


def alignment_frame(bundle: Mapping[str, Any]) -> pd.DataFrame:
    """Per-stream alignment counts, one row per input stream."""
    block = bundle.get("alignment") or (bundle.get("meta") or {}).get("alignment")
    if not block:
        return pd.DataFrame()
    rows = []
    for stream in block.get("streams", []):
        rows.append(
            {
                "stream": stream.get("name"),
                "role": stream.get("role"),
                "rows": stream.get("rows"),
                "matched_rows": stream.get("matched_rows"),
                "unmatched_rows": stream.get("unmatched_rows"),
                "match_rate_pct": stream.get("match_rate_pct"),
                "mode": block.get("mode"),
                "tolerance_minutes": block.get("tolerance_minutes"),
                "overnight_lookback_hours": block.get("overnight_lookback_hours"),
                "lag_median_minutes": (block.get("lag_minutes") or {}).get("median"),
            }
        )
    return pd.DataFrame(rows)


def mixed_effects_frame(bundle: Mapping[str, Any]) -> pd.DataFrame:
    """Random-intercept models as one row per fixed-effect term."""
    block = bundle.get("mixed_effects") or {}
    if not isinstance(block, dict) or not block.get("available"):
        reason = block.get("reason") if isinstance(block, dict) else None
        if not reason:
            return pd.DataFrame()
        return pd.DataFrame(
            [{"outcome": None, "predictor": None, "term": "unavailable", "note": reason}]
        )
    rows = []
    for model in block.get("models", []):
        for term in model.get("terms", []):
            rows.append(
                {
                    "outcome": model.get("outcome"),
                    "predictor": model.get("predictor"),
                    "type": model.get("type"),
                    "reference": model.get("reference"),
                    "term": term.get("term"),
                    "beta": term.get("beta"),
                    "se": term.get("se"),
                    "ci_low": term.get("ci_low"),
                    "ci_high": term.get("ci_high"),
                    "z": term.get("z"),
                    "p_value": term.get("p_value"),
                    "icc": model.get("icc"),
                    "r2_marginal": model.get("r2_marginal"),
                    "r2_conditional": model.get("r2_conditional"),
                    "n_obs": model.get("n_obs"),
                    "n_subjects": model.get("n_subjects"),
                    "singular": model.get("singular"),
                }
            )
    return pd.DataFrame(rows)


def subject_slopes_frame(bundle: Mapping[str, Any]) -> pd.DataFrame:
    """Per-subject sensitivity slopes with their own 95 % CI, one row per subject and model."""
    blocks = bundle.get("subject_slopes") or []
    if isinstance(blocks, dict):
        blocks = [blocks]
    rows = []
    for block in blocks:
        if not isinstance(block, dict) or not block.get("available"):
            continue
        for subject in block.get("subjects", []):
            rows.append(
                {
                    "outcome": block.get("outcome"),
                    "predictor": block.get("predictor"),
                    "subject_id": subject.get("subject_id"),
                    "n": subject.get("n"),
                    "slope": subject.get("slope"),
                    "slope_se": subject.get("slope_se"),
                    "slope_ci_low": subject.get("slope_ci_low"),
                    "slope_ci_high": subject.get("slope_ci_high"),
                    "slope_p": subject.get("slope_p"),
                    "df": subject.get("df"),
                    "r": subject.get("r"),
                    "mean_outcome": subject.get("mean_outcome"),
                    "mean_predictor": subject.get("mean_predictor"),
                    "sensitivity": subject.get("sensitivity"),
                }
            )
    return pd.DataFrame(rows)


def random_slope_frame(bundle: Mapping[str, Any]) -> pd.DataFrame:
    """Random intercept vs random slope, one row per continuous exposure."""
    block = bundle.get("mixed_effects") or {}
    comparisons = block.get("random_slope") or [] if isinstance(block, dict) else []
    rows = []
    for item in comparisons:
        if not isinstance(item, dict) or not item.get("available"):
            continue
        ri = item.get("random_intercept") or {}
        rs = item.get("random_slope") or {}
        ri_term = (ri.get("terms") or [{}, {}])[-1]
        rs_term = (rs.get("terms") or [{}, {}])[-1]
        lrt = item.get("lrt") or {}
        covariance = item.get("covariance") or {}
        notes = item.get("notes") or []
        rows.append(
            {
                "outcome": item.get("outcome"),
                "predictor": item.get("predictor"),
                "n_obs": item.get("n_obs"),
                "n_subjects": item.get("n_subjects"),
                "beta_ri": ri_term.get("beta"),
                "se_ri": ri_term.get("se"),
                "aic_ri": (item.get("aic") or {}).get("random_intercept"),
                "bic_ri": (item.get("bic") or {}).get("random_intercept"),
                "beta_rs": rs_term.get("beta"),
                "se_rs": rs_term.get("se"),
                "aic_rs": (item.get("aic") or {}).get("random_slope"),
                "bic_rs": (item.get("bic") or {}).get("random_slope"),
                "delta_aic": (item.get("aic") or {}).get("delta"),
                "delta_bic": (item.get("bic") or {}).get("delta"),
                "lrt_2dloglik": lrt.get("statistic"),
                "lrt_p": lrt.get("p_value"),
                "lrt_p_naive_df2": lrt.get("p_value_naive_df2"),
                "var_intercept": covariance.get("var_intercept"),
                "cov_intercept_slope": covariance.get("cov_intercept_slope"),
                "var_slope": covariance.get("var_slope"),
                "sd_slope": covariance.get("sd_slope"),
                "corr_intercept_slope": covariance.get("corr_intercept_slope"),
                "preferred": item.get("preferred"),
                "notes": "; ".join(str(note) for note in notes) if notes else None,
            }
        )
    if rows:
        return pd.DataFrame(rows)
    skipped = block.get("random_slope_skipped") if isinstance(block, dict) else None
    if skipped:
        return pd.DataFrame(
            [
                {
                    "outcome": item.get("outcome"),
                    "predictor": item.get("predictor"),
                    "preferred": "not_fitted",
                    "notes": item.get("reason"),
                }
                for item in skipped
            ]
        )
    return pd.DataFrame()


def bootstrap_frame(bundle: Mapping[str, Any]) -> pd.DataFrame:
    """Parametric bootstrap intervals and Monte Carlo p-values, one row per model."""
    items = bundle.get("bootstrap") or []
    if isinstance(items, dict):
        items = [items]
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if not item.get("available"):
            rows.append(
                {
                    "outcome": item.get("outcome"),
                    "predictor": item.get("predictor"),
                    "available": False,
                    "reason": item.get("reason"),
                }
            )
            continue
        rows.append(
            {
                "outcome": item.get("outcome"),
                "predictor": item.get("predictor"),
                "term": item.get("term"),
                "model": item.get("model"),
                "beta": item.get("beta"),
                "ci_low": item.get("ci_low"),
                "ci_high": item.get("ci_high"),
                "p_value": item.get("p_value"),
                "se_analytic": item.get("se_analytic"),
                "n_boot": item.get("n_boot"),
                "n_success": item.get("n_success"),
                "seed": item.get("seed"),
                "available": True,
            }
        )
    return pd.DataFrame(rows)


def rri_frame(bundle: Mapping[str, Any]) -> pd.DataFrame:
    """Per-epoch R-R interval audit: intervals in, kept, artifacts, HRV."""
    block = bundle.get("rri") or (bundle.get("meta") or {}).get("rri")
    if not isinstance(block, dict):
        return pd.DataFrame()
    rows = block.get("rows") or []
    if not rows:
        return pd.DataFrame()
    return _frame_from_records(
        rows,
        [
            "timestamp",
            "subject_id",
            "condition",
            "session_id",
            "epoch",
            "n_intervals",
            "n_used",
            "artifacts",
            "artifact_pct",
            "rmssd",
            "sdnn",
            "pnn50",
            "mean_hr",
        ],
    )


def bundle_frames(bundle: Mapping[str, Any]) -> Dict[str, pd.DataFrame]:
    """Turn an analysis bundle into the sheet set used by both exporters."""
    summary = bundle.get("summary") or {}
    summary_rows = []
    for key, value in summary.items():
        if isinstance(value, (dict, list)):
            continue
        summary_rows.append({"metric": key, "value": value})
    quality = bundle.get("quality") or {}
    quality_rows = [
        {"check": key, "result": json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value}
        for key, value in quality.items()
    ]

    frames = {
        "Summary": pd.DataFrame(summary_rows),
        "Quality": pd.DataFrame(quality_rows),
        "Alignment": alignment_frame(bundle),
        "GapMap": gap_map_frame(bundle),
        "Conditions": _frame_from_records(bundle.get("conditions")),
        "Exposure": _frame_from_records(bundle.get("exposure")),
        "Comparison": _frame_from_records(bundle.get("comparison")),
        "RRISummary": rri_frame(bundle),
        "MixedEffects": mixed_effects_frame(bundle),
        "RandomSlope": random_slope_frame(bundle),
        "Bootstrap": bootstrap_frame(bundle),
        "SubjectSlopes": subject_slopes_frame(bundle),
        "Daily": _frame_from_records(bundle.get("daily")),
        "Correlations": _frame_from_records(bundle.get("correlations")),
        "Methodology": methodology_frame(bundle),
        "Readings": _frame_from_records(bundle.get("series")),
    }
    return {name: frame for name, frame in frames.items() if not frame.empty}


def _readme_frame(bundle: Mapping[str, Any]) -> pd.DataFrame:
    meta = bundle.get("meta") or {}
    comparison = meta.get("comparison") or {}
    alignment = bundle.get("alignment") or meta.get("alignment") or {}
    paired_by = comparison.get("paired_by") or "unpaired"
    rows = [
        ("Project", "HEARTMETRIC — Environmental Cardiovascular Response Platform"),
        ("Lab", "FEI · HEL Lab, Gyeongsang National University"),
        ("License", LICENSE_LINE),
        ("Generated", meta.get("generated_at", "")),
        ("Version", meta.get("heartmetric_version", "")),
        ("Bundle schema", meta.get("schema_version", SCHEMA_VERSION_FALLBACK)),
        ("Comparison", f"{comparison.get('b', '')} → {comparison.get('a', '')} ({paired_by})"),
        ("Subjects", comparison.get("n_subjects", "—")),
        ("Night window", meta.get("night_window", "")),
        ("Data", meta.get("input", {}).get("data", "user-supplied") if isinstance(meta.get("input"), dict) else "user-supplied"),
        ("", ""),
        (
            "Sheets",
            "Summary · Quality · Alignment · GapMap · Conditions · Exposure · Comparison · "
            "RRISummary · MixedEffects · RandomSlope · Bootstrap · SubjectSlopes · Daily · Correlations · "
            "Methodology · Readings",
        ),
        ("Indices", "MAP = DBP + (SBP−DBP)/3 · PP = SBP−DBP · Dipping = (day−night)/day × 100"),
        (
            "R-R intervals",
            "A beat-to-beat (RRI) file is aggregated into epochs: the unit comes from the median "
            "(<10 → seconds, ×1000), 300–2000 ms and >20 % successive-change artifacts are removed, "
            "then RMSSD · SDNN · pNN50 · mean HR = 60000/mean(NN) are computed per epoch — see RRISummary",
        ),
        ("", "HRV recovery = night RMSSD / day RMSSD × 100 (baseline named in the Summary sheet)"),
        ("", "Stress index: 0.30 BP load + 0.25 HRV suppression + 0.20 PM2.5 + 0.15 thermal + 0.10 HR load"),
        ("", "Environmental load (row): mean of PM2.5/35 · |temp−22|/15 · (1−green), each clamped to 0–1"),
        (
            "Statistics",
            "Welch t (independent) · paired t with d_z, sign-flip permutation and exact sign test "
            "(subject-level when subject_id exists) · Pearson r + Spearman ρ + OLS slope",
        ),
        (
            "Mixed model",
            "Random-intercept LMM outcome ~ predictor + (1 | subject_id) by REML (Laird & Ware 1982); "
            "random-slope LMM outcome ~ predictor + (1 + predictor | subject_id) with an unstructured 2×2 "
            "random-effect covariance, compared by AIC/BIC and a REML likelihood-ratio test "
            "(½χ²₁+½χ²₂ boundary mixture; Self & Liang 1987, Stram & Lee 1994) — see RandomSlope; "
            "ICC = σ²_subject/(σ²_subject+σ²_resid); Nakagawa & Schielzeth (2013) marginal/conditional R²; "
            "Wald z p (small samples: see Bootstrap)",
        ),
        (
            "Per-subject slope",
            "Each person's OLS slope with its own standard error and t(n−2) 95 % CI (SubjectSlopes); "
            "the CI is that person's line, not a test of between-person differences — that is RandomSlope",
        ),
        (
            "Bootstrap",
            "Parametric bootstrap (seed 5020): percentile CI from data simulated at the fitted model, "
            "Monte-Carlo p from simulations with the coefficient fixed at 0 (Efron & Tibshirani 1993)",
        ),
        (
            "Multiple comparison",
            "The metrics of one comparison table are one family: raw p is reported beside "
            "Holm-adjusted p and Benjamini–Hochberg q (BH 1995; Holm 1979) — see Comparison",
        ),
        ("Correlation caveat", "Correlation is not causation; autocorrelated series shrink the effective sample size."),
    ]
    if alignment:
        rows.append(
            (
                "Alignment",
                f"{alignment.get('mode')} · tolerance {alignment.get('tolerance_minutes')} min · "
                f"matched {alignment.get('anchors_matched')}/{alignment.get('anchors')} "
                f"({alignment.get('match_rate_pct')}%)",
            )
        )
        if alignment.get("mode") == "overnight_morning":
            lag = alignment.get("lag_minutes") or {}
            rows.append(
                (
                    "Overnight preset",
                    f"morning cuff {alignment.get('morning_window')} · look-back "
                    f"{alignment.get('overnight_lookback_hours')} h · median lag "
                    f"{lag.get('median')} min (n={lag.get('n')})",
                )
            )
    gap_summary = bundle.get("timeline_gap_map", {}).get("summary") if isinstance(bundle.get("timeline_gap_map"), dict) else None
    if gap_summary:
        rows.append(
            (
                "Gap map",
                f"{gap_summary.get('dates')} days × {gap_summary.get('streams')} streams · "
                f"matched {gap_summary.get('cells_matched')} / partial {gap_summary.get('cells_partial')} / "
                f"unmatched {gap_summary.get('cells_unmatched')} / missing {gap_summary.get('cells_missing')}",
            )
        )
    rows += [
        ("", ""),
        (
            "Disclaimer",
            "These are research descriptors of the submitted time series, not a diagnosis. "
            "A cuff measurement and a clinician remain the reference. HEARTMETRIC is not "
            "affiliated with Apple Inc., Samsung Electronics, Oura Health Oy or any device maker.",
        ),
        ("Contact", "bkim5020@gnu.ac.kr"),
    ]
    return pd.DataFrame(rows, columns=["item", "detail"])


def _flatten_cells(frame: pd.DataFrame) -> pd.DataFrame:
    """Turn list/dict cells into text so openpyxl can always write the sheet.

    A row that carries several values in one field (the reasons a model was
    skipped, the notes of a model comparison) must not take the whole workbook
    down with ``Cannot convert […] to Excel`` — the values are joined into one
    readable cell instead, and the JSON bundle keeps the structured form.
    """
    out = frame.copy()
    for column in out.columns:
        series = out[column]
        if series.map(lambda value: isinstance(value, (list, tuple, set, dict))).any():
            out[column] = series.map(
                lambda value: (
                    ", ".join(str(item) for item in value)
                    if isinstance(value, (list, tuple, set))
                    else (json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else value)
                )
            )
    return out


def to_excel(
    bundle: Mapping[str, Any] | pd.DataFrame,
    path: str | Path | None = None,
    *,
    sheet_order: list[str] | None = None,
) -> bytes | str:
    """Write a multi-sheet workbook; returns bytes when no path is given."""
    if isinstance(bundle, pd.DataFrame):
        bundle = {"series": bundle.to_dict(orient="records"), "meta": {}}
    frames = bundle_frames(bundle)
    order = sheet_order or [
        "Summary", "Quality", "Alignment", "GapMap", "Conditions", "Exposure", "Comparison",
        "RRISummary", "MixedEffects", "RandomSlope", "Bootstrap", "SubjectSlopes", "Daily",
        "Correlations", "Methodology", "Readings",
    ]
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        _readme_frame(bundle).to_excel(writer, sheet_name="README", index=False)
        for name in order:
            frame = frames.get(name)
            if frame is None or frame.empty:
                continue
            frame = _flatten_cells(frame)
            frame.to_excel(writer, sheet_name=name[:31], index=False)
            worksheet = writer.sheets[name[:31]]
            for index, column in enumerate(frame.columns, start=1):
                width = max(10, min(42, int(max([len(str(column))] + [len(str(v)) for v in frame[column].head(200)]) + 2)))
                worksheet.column_dimensions[worksheet.cell(row=1, column=index).column_letter].width = width
            worksheet.freeze_panes = "A2"
    payload = buffer.getvalue()
    if path is None:
        return payload
    Path(str(path)).parent.mkdir(parents=True, exist_ok=True)
    Path(str(path)).write_bytes(payload)
    return str(path)


def to_csv(frame: pd.DataFrame, path: str | Path | None = None, *, encoding: str = "utf-8-sig") -> bytes | str:
    """Write one table as CSV (UTF-8 with BOM so Excel opens Korean text)."""
    working = frame.copy()
    for column in STANDARD_COLUMNS:
        if column not in working.columns and column == "timestamp":
            working[column] = None
    payload = working.to_csv(index=False, encoding=encoding)
    if path is None:
        return payload.encode(encoding)
    Path(str(path)).parent.mkdir(parents=True, exist_ok=True)
    Path(str(path)).write_text(payload, encoding=encoding)
    return str(path)


def to_csv_dir(bundle: Mapping[str, Any], directory: str | Path) -> list[str]:
    """Write each table of a bundle as its own CSV; returns the file paths."""
    target = Path(str(directory))
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for name, frame in bundle_frames(bundle).items():
        path = target / f"heartmetric_{name.lower()}.csv"
        frame.to_csv(path, index=False, encoding="utf-8-sig")
        written.append(str(path))
    return written


def to_json(bundle: Mapping[str, Any], path: str | Path | None = None, *, indent: int = 2) -> bytes | str:
    payload = json.dumps(bundle, ensure_ascii=False, indent=indent, allow_nan=False)
    if path is None:
        return payload.encode("utf-8")
    Path(str(path)).parent.mkdir(parents=True, exist_ok=True)
    Path(str(path)).write_text(payload, encoding="utf-8")
    return str(path)


# --------------------------------------------------------------- markdown


def _fmt(value: Any, digits: int = 1) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, float):
        if value != value:  # NaN
            return "—"
        return f"{value:.{digits}f}"
    return str(value)


#: Columns whose value is a p-value or an adjusted p-value: 0.0000 is not a
#: report of certainty, so these are printed with scientific notation when tiny.
P_VALUE_COLUMNS = frozenset(
    {"p_value", "p_holm", "q_value_bh", "permutation_p", "sign_test_p",
     "pearson_p", "spearman_p", "slope_p", "mann_whitney_p"}
)


def _fmt_p(value: Any) -> str:
    if value is None or value == "":
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return "—"
    if number == 0:
        return "<1e-300"
    if number < 0.0001:
        return f"{number:.2e}"
    return f"{number:.4f}"


def _markdown_table(frame: pd.DataFrame, columns: list[str] | None = None, digits: int = 2) -> str:
    if frame is None or frame.empty:
        return "_no rows_"
    columns = [c for c in (columns or list(frame.columns)) if c in frame.columns]
    if not columns:
        return "_no rows_"
    header = "| " + " | ".join(columns) + " |"
    rule = "| " + " | ".join("---" for _ in columns) + " |"
    lines = [header, rule]
    for _, row in frame.iterrows():
        cells = []
        for column in columns:
            value = row[column]
            if column in P_VALUE_COLUMNS:
                cells.append(_fmt_p(value))
            elif isinstance(value, float):
                cells.append(_fmt(value, digits))
            else:
                cells.append("—" if value is None or value == "" else str(value))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def to_markdown(bundle: Mapping[str, Any], path: str | Path | None = None) -> str:
    """Render the bundle as a Markdown report (Korean headings, same numbers)."""
    meta = bundle.get("meta") or {}
    summary = bundle.get("summary") or {}
    quality = bundle.get("quality") or {}
    comparison = _frame_from_records(bundle.get("comparison"))
    correlations = _frame_from_records(bundle.get("correlations"))
    conditions = _frame_from_records(bundle.get("conditions"))
    alignment = bundle.get("alignment") or meta.get("alignment") or {}
    gap_map = bundle.get("timeline_gap_map") if isinstance(bundle.get("timeline_gap_map"), dict) else {}
    mixed_block = bundle.get("mixed_effects") if isinstance(bundle.get("mixed_effects"), dict) else {}
    slopes_block = bundle.get("subject_slopes") if isinstance(bundle.get("subject_slopes"), list) else []
    within_block = bundle.get("within_subject") if isinstance(bundle.get("within_subject"), dict) else {}
    multiple_comparison = bundle.get("multiple_comparison") or meta.get("multiple_comparison") or {}
    methodology = methodology_frame(bundle)
    comparison_meta = meta.get("comparison") or {}

    lines: list[str] = []
    lines.append("# HEARTMETRIC 분석 리포트")
    lines.append("")
    lines.append(
        f"**FEI · HEL Lab, 경상국립대학교** · v{meta.get('heartmetric_version', '0.4.0')} "
        f"(bundle schema {meta.get('schema_version', SCHEMA_VERSION_FALLBACK)})  "
    )
    lines.append(f"생성: {meta.get('generated_at', '—')} · 100% 로컬 실행 · MIT License")
    lines.append("")
    lines.append(
        "> 연구 요약입니다. 진단이 아니며, 커프 혈압 측정과 의료진의 판단이 언제나 기준입니다. "
        "Oura Health Oy · Apple Inc.와 제휴하지 않은 독립 프로젝트입니다."
    )
    lines.append("")

    rows_out = quality.get("rows_out", summary.get("rows"))
    lines.append("## 1. 데이터와 품질")
    lines.append("")
    lines.append(f"- 유효 행: **{rows_out}** / 입력 {quality.get('rows_in', '—')}")
    if quality.get("span"):
        span = quality["span"]
        lines.append(f"- 관측 기간: {span.get('start', '—')} → {span.get('end', '—')} ({span.get('days', '—')}일)")
    conditions_text = ", ".join(f"{k} {v}" for k, v in (quality.get("conditions") or {}).items())
    if conditions_text:
        lines.append(f"- 조건: {conditions_text}")
    lines.append(
        f"- 제거: 범위 밖 {sum((quality.get('removed_out_of_range') or {}).values())}건 · "
        f"모순 쌍 {quality.get('removed_inconsistent', 0)}건 · 중복 {quality.get('duplicates_removed', 0)}건"
    )
    lines.append(f"- 최대 공백: {quality.get('max_gap_hours', '—')}시간 (보정하지 않음)")
    if alignment:
        tolerance_label = "되돌아보기" if alignment.get("mode") == "overnight_morning" else "허용 오차"
        lines.append(
            f"- 스트림 결합: {alignment.get('mode')} · {tolerance_label} {alignment.get('tolerance_minutes')}분 · "
            f"앵커 매칭 {alignment.get('anchors_matched')}/{alignment.get('anchors')}"
            f"({alignment.get('match_rate_pct')}%)"
        )
        if alignment.get("mode") == "overnight_morning":
            lag = alignment.get("lag_minutes") or {}
            window = alignment.get("morning_window") or []
            window_text = f"{window[0]:02d}:00–{window[1]:02d}:00" if len(window) == 2 else "—"
            lines.append(
                f"  - 야간→아침 프리셋: 아침 창 {window_text} · 되돌아보기 "
                f"{alignment.get('overnight_lookback_hours')}시간 · lag 중앙값 {lag.get('median')}분 (n={lag.get('n')})"
            )
            reasons = alignment.get("unmatched_reasons") or {}
            if reasons:
                lines.append(
                    "  - 미결합 사유: " + ", ".join(f"{k} {v}건" for k, v in reasons.items())
                )
        for stream in alignment.get("streams", []):
            lines.append(
                f"  - {stream.get('name')} ({stream.get('role')}): {stream.get('matched_rows')}/{stream.get('rows')}행 결합"
            )
    lines.append("")

    lines.append("## 2. 요약 지표")
    lines.append("")
    lines.append("| 지표 | 값 | 단위 | 근거 구분 |")
    lines.append("| --- | --- | --- | --- |")
    lines.append(f"| 평균 혈압 (SBP/DBP) | {_fmt(summary.get('sbp'), 1)} / {_fmt(summary.get('dbp'), 1)} | mmHg | measured |")
    lines.append(f"| MAP · 맥압 | {_fmt(summary.get('map'), 1)} / {_fmt(summary.get('pp'), 1)} | mmHg | derived |")
    dipping = summary.get("dipping") or {}
    if dipping.get("available"):
        lines.append(
            f"| 야간 하강률 | {_fmt(dipping.get('dipping_pct'), 1)}% ({dipping.get('category')}) | % | derived |"
        )
    recovery = summary.get("hrv_recovery") or {}
    if recovery.get("available"):
        lines.append(
            f"| HRV 회복 지수 | {_fmt(recovery.get('index'), 1)} ({recovery.get('band')}, baseline {recovery.get('baseline')}) | index | derived |"
        )
    stress = summary.get("stress_index") or {}
    if stress.get("available"):
        lines.append(f"| 환경 스트레스 지수 | {_fmt(stress.get('index'), 1)} ({stress.get('band')}) | 0–100 | exploratory |")
    lines.append(f"| 평균 PM2.5 | {_fmt(summary.get('pm25'), 1)} | µg/m³ | measured |")
    lines.append(f"| 평균 기온 | {_fmt(summary.get('temp_c'), 1)} | °C | measured |")
    lines.append("")

    lines.append("## 3. 조건별 비교")
    lines.append("")
    a = comparison_meta.get("a", "A")
    b = comparison_meta.get("b", "B")
    paired_by = comparison_meta.get("paired_by", "unpaired")
    lines.append(f"A = **{a}**, B = **{b}** · 방식: `{paired_by}` · Δ는 A − B")
    lines.append("")
    if not comparison.empty:
        lines.append(
            _markdown_table(
                comparison,
                ["metric", "n_a", "mean_a", "n_b", "mean_b", "diff", "cohens_d", "cohens_dz",
                 "effect", "p_value", "p_holm", "q_value_bh", "significant_fdr_05",
                 "permutation_p", "ci_low", "ci_high"],
            )
        )
        lines.append("")
        lines.append(
            "효과크기: |d| < 0.2 무시 · 0.2–0.5 작음 · 0.5–0.8 중간 · ≥ 0.8 큼. "
            "p는 보정 전 값이고, 같은 표의 지표들을 한 가족으로 본 **Holm 보정 p**와 "
            "**BH-FDR q**를 나란히 표시합니다(`significant_fdr_05`는 q ≤ 0.05). "
            "대응표본에서는 `cohens_dz`를 읽으세요."
        )
        if multiple_comparison:
            lines.append("")
            lines.append(
                f"다중 비교: 가족 크기 m = {multiple_comparison.get('family_size')} · alpha "
                f"{multiple_comparison.get('alpha')} · BH-FDR 유의 {multiple_comparison.get('rejected_bh_fdr')}건 · "
                f"Holm 유의 {multiple_comparison.get('rejected_holm_fw')}건 "
                "(Benjamini & Hochberg 1995; Holm 1979)"
            )
    else:
        lines.append("_조건 두 개 이상의 데이터가 있어야 비교표가 만들어집니다._")
    lines.append("")

    lines.append("## 4. 환경 노출 × 심혈관 상관")
    lines.append("")
    if not correlations.empty:
        lines.append(
            _markdown_table(
                correlations,
                ["x", "y", "n", "pearson_r", "pearson_p", "spearman_rho", "spearman_p",
                 "slope", "slope_p", "r_squared"],
            )
        )
        lines.append("")
        lines.append(
            "r은 선형, ρ는 단조 관계입니다. 기울기는 y = 절편 + 기울기·x 의 OLS 추정치이며 "
            "관측 범위 밖으로 외삽하지 않습니다. 상관은 인과가 아닙니다."
        )
    else:
        lines.append("_환경 지표와 심혈관 지표가 함께 있는 행이 부족합니다._")
    lines.append("")

    lines.append("## 5. 스트림 타임라인 갭 맵")
    lines.append("")
    gap_summary = (gap_map or {}).get("summary") or {}
    if gap_summary and gap_summary.get("cells"):
        lines.append(
            f"{gap_summary.get('dates')}일 × {gap_summary.get('streams')}개 스트림 · "
            f"매칭 {gap_summary.get('cells_matched')} · 부분 {gap_summary.get('cells_partial')} · "
            f"미결합 {gap_summary.get('cells_unmatched')} · 결측 {gap_summary.get('cells_missing')} "
            f"(커버리지 {gap_summary.get('coverage_pct')}%)"
        )
        lines.append("")
        lines.append("| 스트림 | 역할 | 관측일 | 결측일 | 결합 | 미결합 | 결측 | 최장 연속 결측 | 결합률 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for name, entry in (gap_summary.get("per_stream") or {}).items():
            lines.append(
                f"| {name} | {entry.get('role')} | {entry.get('dates_present')} | {entry.get('dates_missing')} | "
                f"{entry.get('cells_matched')} | {entry.get('cells_unmatched')} | {entry.get('cells_missing')} | "
                f"{entry.get('longest_gap_days')}일 | {entry.get('join_rate_pct')}% |"
            )
        lines.append("")
        lines.append(
            "관측이 없는 칸은 **결측**이며 보간·대체하지 않습니다. 스트림마다 관측 기간이 달라 "
            "앞뒤 날짜가 결측으로 보이는 것은 그 날 그 스트림이 없었다는 뜻입니다."
        )
    else:
        lines.append("_스트림을 2개 이상 결합하면 일자×스트림 갭 맵이 만들어집니다._")
    lines.append("")

    # -------------------------------------------------- v0.4 mixed effects
    lines.append("## 6. 혼합효과모형 & 피험자별 민감도")
    lines.append("")
    if mixed_block.get("available"):
        lines.append(
            "랜덤 절편 선형혼합효과모형 `outcome ~ predictor + (1 | subject_id)` — 분산성분은 REML로 "
            "추정했습니다(Laird & Ware 1982). 같은 사람의 반복 측정을 독립으로 세지 않도록 "
            "사람마다 하나의 절편을 두었고, **ICC**는 전체 분산 중 사람 사이 고정 차이의 비중, "
            "**R²m / R²c**는 Nakagawa & Schielzeth (2013)의 marginal(고정효과만)·conditional(랜덤 절편 포함) "
            "설명 분산입니다."
        )
        lines.append("")
        lines.append(
            f"적합 모형 {len(mixed_block.get('models') or [])}개 · 관측 {mixed_block.get('n_obs')} · "
            f"피험자 {mixed_block.get('n_subjects')}명 · 기준 조건 {mixed_block.get('reference')}"
        )
        lines.append("")
        lines.append(
            "| 결과 | 예측변수 | 항 | β | SE | 95% CI | z | p | ICC | R²m | R²c | n (관측/피험자) |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for model in mixed_block.get("models") or []:
            for term in model.get("terms") or []:
                if term.get("term") == "(Intercept)":
                    continue
                lines.append(
                    f"| {model.get('outcome')} | {model.get('predictor')} | {term.get('term')} | "
                    f"{_fmt(term.get('beta'), 3)} | {_fmt(term.get('se'), 3)} | "
                    f"{_fmt(term.get('ci_low'), 3)} … {_fmt(term.get('ci_high'), 3)} | "
                    f"{_fmt(term.get('z'), 2)} | {_fmt_p(term.get('p_value'))} | "
                    f"{_fmt(model.get('icc'), 3)} | {_fmt(model.get('r2_marginal'), 3)} | "
                    f"{_fmt(model.get('r2_conditional'), 3)} | "
                    f"{model.get('n_obs')}/{model.get('n_subjects')} |"
                )
        lines.append("")
        lines.append(
            "p는 추정된 분산성분을 조건으로 한 Wald z입니다. 피험자 수가 적으면 반보수적이므로 "
            "소표본에서는 모수 부트스트랩을 권합니다. 피험자당 1행뿐이면 랜덤 절편을 식별할 수 없어 "
            "모형을 적합하지 않고 사유를 남깁니다."
        )
        skipped = mixed_block.get("skipped") or {}
        if skipped:
            lines.append("")
            lines.append(
                "적합하지 않은 모형: " + ", ".join(f"`{key}` — {reason}" for key, reason in skipped.items())
            )
        if slopes_block:
            lines.append("")
            lines.append("### 6.1 피험자별 민감도 기울기")
            lines.append("")
            for block in slopes_block:
                summary = block.get("summary") or {}
                lines.append(
                    f"**{block.get('outcome')} ~ {block.get('predictor')}** — 피험자 {summary.get('n_subjects')}명 · "
                    f"기울기 중앙값 {_fmt(summary.get('median_slope'), 3)} · 범위 "
                    f"{_fmt(summary.get('min_slope'), 3)} … {_fmt(summary.get('max_slope'), 3)} · "
                    f"high {summary.get('n_high')} / low {summary.get('n_low')}"
                )
                lines.append("")
                lines.append("| 피험자 | n | 기울기 | SE | 95% CI | p | r | 평균 결과 | 민감도 |")
                lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
                for subject in block.get("subjects") or []:
                    ci_text = (
                        f"{_fmt(subject.get('slope_ci_low'), 3)} … {_fmt(subject.get('slope_ci_high'), 3)}"
                        if subject.get("slope_ci_low") is not None
                        else "—"
                    )
                    lines.append(
                        f"| {subject.get('subject_id')} | {subject.get('n')} | "
                        f"{_fmt(subject.get('slope'), 3)} | {_fmt(subject.get('slope_se'), 3)} | "
                        f"{ci_text} | {_fmt_p(subject.get('slope_p'))} | {_fmt(subject.get('r'), 3)} | "
                        f"{_fmt(subject.get('mean_outcome'), 2)} | {subject.get('sensitivity')} |"
                    )
                lines.append("")
                lines.append(
                    "기울기는 한 사람 안에서 계산한 탐색 지표입니다. high/low는 중앙값 기준의 서술적 "
                    "분할이며 임상 민감군의 정의가 아닙니다. 각 사람의 95% 구간은 그 사람 자신의 잔차에서 "
                    "나온 t(n−2) 구간이라, 관측이 적은 사람은 매우 넓습니다."
                )
                lines.append("")
        if within_block.get("available"):
            lines.append("### 6.2 피험자 내 Z-score · 기준 조건 Δ")
            lines.append("")
            within_summary = within_block.get("summary") or {}
            if within_summary:
                lines.append("| 지표 | 피험자 | 피험자 내 SD 평균 | 기준 Δ 평균 | Δ SD | |z| 평균 |")
                lines.append("| --- | --- | --- | --- | --- | --- |")
                for metric, entry in within_summary.items():
                    lines.append(
                        f"| {metric} | {entry.get('n_subjects')} | {_fmt(entry.get('mean_within_sd'), 3)} | "
                        f"{_fmt(entry.get('mean_delta'), 3)} | {_fmt(entry.get('sd_delta'), 3)} | "
                        f"{_fmt(entry.get('mean_abs_z'), 3)} |"
                    )
                lines.append("")
            lines.append(
                f"각 값은 그 사람의 평균·SD로 표준화했고(z), Δ는 **{within_block.get('baseline')}** 조건의 "
                "그 사람 평균 대비입니다. 1회만 측정된 사람은 z가 없습니다."
            )
            lines.append("")

        # ---------------------------------------- v0.6 random slope comparison
        comparisons = [item for item in (mixed_block.get("random_slope") or []) if isinstance(item, dict)]
        if comparisons:
            lines.append("### 6.3 랜덤 기울기 모형 비교 — 개인차가 통계적으로 설명되는가")
            lines.append("")
            lines.append(
                "랜덤 절편 모형 `outcome ~ predictor + (1 | subject_id)`과 랜덤 기울기 모형 "
                "`outcome ~ predictor + (1 + predictor | subject_id)`을 같은 행에 적합해 비교했습니다. "
                "2Δℓ은 REML 우도비이고 p는 경계 검정(½χ²₁ + ½χ²₂) 값입니다 — 피험자 수가 적으면 실제보다 "
                "작게 나오기 쉬우므로 AIC·BIC 차이와 함께 읽으세요(Self & Liang 1987; Stram & Lee 1994)."
            )
            lines.append("")
            lines.append(
                "| 결과 | 예측변수 | β 절편모형 | β 기울기모형 | AIC (RI → RS) | ΔAIC | BIC (RI → RS) | 2Δℓ | p (경계) | p (χ²₂) | 기울기 분산 | 상관 | 선호 모형 |"
            )
            lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
            for item in comparisons:
                if not item.get("available"):
                    lines.append(
                        f"| {item.get('outcome')} | {item.get('predictor')} | — | — | — | — | — | — | — | — | — | — | 미적합 ({item.get('reason')}) |"
                    )
                    continue
                aic = item.get("aic") or {}
                bic = item.get("bic") or {}
                lrt = item.get("lrt") or {}
                covariance = item.get("covariance") or {}
                ri_term = ((item.get("random_intercept") or {}).get("terms") or [{}, {}])[-1]
                rs_term = ((item.get("random_slope") or {}).get("terms") or [{}, {}])[-1]
                corr = covariance.get("corr_intercept_slope")
                lines.append(
                    f"| {item.get('outcome')} | {item.get('predictor')} | "
                    f"{_fmt(ri_term.get('beta'), 3)} | {_fmt(rs_term.get('beta'), 3)} | "
                    f"{_fmt(aic.get('random_intercept'), 2)} → {_fmt(aic.get('random_slope'), 2)} | "
                    f"{_fmt(aic.get('delta'), 2)} | "
                    f"{_fmt(bic.get('random_intercept'), 2)} → {_fmt(bic.get('random_slope'), 2)} | "
                    f"{_fmt(lrt.get('statistic'), 2)} | {_fmt_p(lrt.get('p_value'))} | "
                    f"{_fmt_p(lrt.get('p_value_naive_df2'))} | "
                    f"{_fmt(covariance.get('var_slope'), 3)} | {_fmt(corr, 3)} | {item.get('preferred')} |"
                )
            lines.append("")
            singular_items = [item for item in comparisons if any("특이점" in str(n) for n in (item.get("notes") or []))]
            lines.append(
                "특이점(기울기 분산 0 또는 |상관| ≈ 1)이 보고된 모형은 랜덤 기울기를 채택하지 않고 "
                "랜덤 절편 모형을 답으로 유지합니다."
                + (f" 이번에는 {len(singular_items)}개 모형이 특이점이었습니다." if singular_items else "")
            )
            lines.append("")
        skipped_slopes = mixed_block.get("random_slope_skipped") or []
        if skipped_slopes:
            lines.append(
                "랜덤 기울기를 적합하지 못한 모형: "
                + ", ".join(
                    f"`{item.get('outcome')} ~ {item.get('predictor')}` — {item.get('reason')}"
                    for item in skipped_slopes
                )
            )
            lines.append("")

        bootstrap_items = [item for item in (bundle.get("bootstrap") or []) if isinstance(item, dict)]
        if bootstrap_items:
            lines.append("### 6.4 모수 부트스트랩 — 소표본에서의 β")
            lines.append("")
            lines.append(
                "| 결과 | 예측변수 | 항 | β | 부트스트랩 95% CI | p (부트스트랩) | Wald SE | B (성공) | seed |"
            )
            lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
            for item in bootstrap_items:
                if not item.get("available"):
                    lines.append(
                        f"| {item.get('outcome')} | {item.get('predictor')} | — | — | — | — | — | — | — |"
                    )
                    continue
                lines.append(
                    f"| {item.get('outcome')} | {item.get('predictor')} | {item.get('term')} | "
                    f"{_fmt(item.get('beta'), 3)} | {_fmt(item.get('ci_low'), 3)} … {_fmt(item.get('ci_high'), 3)} | "
                    f"{_fmt_p(item.get('p_value'))} | {_fmt(item.get('se_analytic'), 3)} | "
                    f"{item.get('n_boot')} ({item.get('n_success')}) | {item.get('seed')} |"
                )
            lines.append("")
            notes = [
                str(item.get("note")) for item in bootstrap_items if item.get("note")
            ]
            lines.append(
                "적합된 모형에서 데이터를 다시 만들어 β의 표집분포를 흉내 낸 구간이고, p는 β=0으로 고정한 "
                "귀무 시뮬레이션과 관측 |β|를 비교한 몬테카를로 값입니다(Efron & Tibshirani 1993). "
                "B가 작으면 p의 해상도가 1/(B+1)로 제한됩니다."
                + (" " + " ".join(notes) if notes else "")
            )
            lines.append("")

        figures_block = bundle.get("figures")
        if isinstance(figures_block, list) and figures_block:
            lines.append("### 6.5 그림")
            lines.append("")
            for item in figures_block:
                if not isinstance(item, dict):
                    continue
                files = item.get("files") or {}
                file_text = ", ".join(f"`{Path(str(path)).name}`" for path in files.values()) or "—"
                lines.append(f"- **{item.get('name')}** — {item.get('caption')} ({file_text})")
            lines.append("")
            lines.append(
                "그림은 표의 값을 그대로 그린 것이며 새로운 추정을 하지 않습니다. 슬로프 그림의 밴드는 "
                "고정효과(평균적인 사람)이고 가로막대는 각 사람의 구간입니다."
            )
            lines.append("")
    else:
        lines.append(
            f"_혼합효과모형을 적합하지 않았습니다 — {mixed_block.get('reason') or '피험자 정보를 확인할 수 없습니다'}._"
        )
        lines.append("")

    lines.append("## 7. 조건별 평균")
    lines.append("")
    lines.append(_markdown_table(conditions))
    lines.append("")

    lines.append("## 8. 지표 정의와 경계")
    lines.append("")
    lines.append("| 지표 | 구분 | 수식 | 경계 |")
    lines.append("| --- | --- | --- | --- |")
    for _, row in methodology.iterrows():
        lines.append(
            f"| {row.get('label')} | {row.get('kind')} | {row.get('formula') or '—'} | {row.get('boundary') or '—'} |"
        )
    lines.append("")
    lines.append(f"인용: FEI · HEL Lab, Gyeongsang National University. (2026). HEARTMETRIC (v{meta.get('heartmetric_version', '0.4.0')}). MIT License.")
    lines.append("")

    text = "\n".join(lines)
    if path is None:
        return text
    Path(str(path)).parent.mkdir(parents=True, exist_ok=True)
    Path(str(path)).write_text(text, encoding="utf-8")
    return str(path)


def save(
    bundle: Mapping[str, Any],
    path: str | Path,
    *,
    fmt: str | None = None,
) -> str:
    """Save by extension (``.xlsx`` / ``.csv`` / ``.json`` / ``.md``)."""
    suffix = (fmt or Path(str(path)).suffix.lstrip(".")).lower()
    if suffix in ("xlsx", "xls", "excel"):
        return str(to_excel(bundle, path))
    if suffix == "csv":
        return str(to_csv(bundle_frames(bundle).get("Readings", pd.DataFrame()), path))
    if suffix == "json":
        return str(to_json(bundle, path))
    if suffix in ("md", "markdown"):
        return str(to_markdown(bundle, path))
    raise ValueError(f"unsupported export format: {suffix}")
