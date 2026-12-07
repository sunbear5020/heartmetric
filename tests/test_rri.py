"""v0.5.0 — R-R interval raw data, Excel input, and pNN50.

The numbers in this file are computed by hand (or by an independent NumPy
formula inside the test) so a change in the implementation has to be justified
against the definition, not against itself.
"""

from __future__ import annotations

import io
import math

import numpy as np
import pandas as pd
import pytest

from heartmetric_core import exporter, loader, pipeline, rri


# --------------------------------------------------------------- definitions


def test_seconds_are_detected_and_converted():
    values = [0.80, 0.81, 0.79, 0.80, 0.82]
    scale, unit, median = rri.detect_unit(values)
    assert unit == "s" and scale == 1000.0
    assert median == pytest.approx(0.80)

    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-05-06 07:00:00", periods=40, freq="s"),
            "RR": [0.80 + 0.01 * math.sin(i) for i in range(40)],
        }
    )
    result = rri.aggregate(frame, min_intervals=20)
    assert result.unit == "s" and result.unit_scale == 1000.0
    assert any("read as seconds" in warning for warning in result.warnings)
    assert result.frame["hr"].iloc[0] == pytest.approx(75.0, abs=1.0)


def test_millisecond_files_stay_in_milliseconds():
    scale, unit, median = rri.detect_unit([800, 810, 795])
    assert unit == "ms" and scale == 1.0 and median == 800.0


@pytest.mark.parametrize(
    "header",
    ["RRI", "RRI (ms)", "rr_ms", "RR interval", "ibi", "IBI (ms)", "NN", "nn_ms", "beat_interval", "rr_sec"],
)
def test_interval_headers_are_recognized(header):
    assert rri.find_rri_column([header, "hr"]) == header


def test_other_headers_are_not_mistaken_for_intervals():
    assert rri.find_rri_column(["RR systolic", "arrow", "heart rate"]) is None


def test_artifact_screen_removes_range_and_jump_values():
    values = [800, 810, 250, 805, 1450, 800, 2100, 795]
    cleaned = rri.filter_artifacts(values)
    assert cleaned["out_of_range"] == 2  # 250 ms and 2100 ms
    assert cleaned["jump"] == 1  # 1450 ms is a >20 % step from 805 ms
    assert cleaned["removed"] == 3
    assert cleaned["artifact_pct"] == pytest.approx(37.5)
    assert list(cleaned["values"]) == [800.0, 810.0, 805.0, 800.0, 795.0]


def test_rmssd_pnn50_sdnn_and_hr_match_the_definition():
    nn = [800.0, 810.0, 790.0, 800.0, 820.0]
    metrics = rri.hrv_metrics(nn)
    diffs = np.diff(nn)
    assert metrics["rmssd"] == pytest.approx(float(np.sqrt(np.mean(diffs**2))))
    assert metrics["rmssd"] == pytest.approx(math.sqrt(250.0))
    assert metrics["sdnn"] == pytest.approx(float(np.std(nn, ddof=1)))
    assert metrics["sdnn"] == pytest.approx(math.sqrt(130.0))
    assert metrics["pnn50"] == 0.0
    assert metrics["mean_hr"] == pytest.approx(60000.0 / 804.0)
    assert metrics["n_differences"] == 4

    big = rri.hrv_metrics([800.0, 900.0, 800.0, 900.0])
    assert big["pnn50"] == 100.0
    assert big["rmssd"] == pytest.approx(100.0)


def test_a_removed_beat_does_not_create_a_successive_difference():
    # 600 ms is plausible on its own, but the 200 ms step from 800 is not: after
    # removal the 790 ms interval must not be differenced against 600 ms.
    values = [800.0, 810.0, 600.0, 795.0, 800.0]
    cleaned = rri.filter_artifacts(values)
    metrics = rri.hrv_metrics(values, cleaned["keep"])
    assert cleaned["jump"] == 1
    assert metrics["n_differences"] == 2  # 800→810 and 795→800 are the only adjacent pairs
    assert metrics["rmssd"] == pytest.approx(math.sqrt((10.0**2 + 5.0**2) / 2))


# -------------------------------------------------------------------- epochs


def _beat_frame(count: int, start: str, interval_ms: float = 1000.0, condition: str | None = None) -> pd.DataFrame:
    times = [pd.Timestamp(start) + pd.Timedelta(milliseconds=interval_ms * i) for i in range(count)]
    data = {"timestamp": times, "RRI (ms)": [interval_ms] * count}
    if condition:
        data["condition"] = [condition] * count
    return pd.DataFrame(data)


def test_epochs_are_cut_by_window_and_by_session_pause():
    first = _beat_frame(200, "2026-05-06 07:00:00")  # 200 s
    second = _beat_frame(200, "2026-05-06 09:00:00")  # an hour later
    long_run = _beat_frame(700, "2026-05-06 12:00:00")
    frame = pd.concat([first, second, long_run], ignore_index=True)
    result = rri.aggregate(frame, min_intervals=20)
    # two short sessions + a 700 s run split into 300 s / 300 s / 100 s (last kept)
    assert len(result.frame) == 5
    assert result.frame["timestamp"].iloc[0] == pd.Timestamp("2026-05-06 07:00:00")
    assert result.frame["timestamp"].iloc[1] == pd.Timestamp("2026-05-06 09:00:00")


def test_short_epochs_are_skipped_and_counted():
    frame = _beat_frame(10, "2026-05-06 07:00:00")
    result = rri.aggregate(frame, min_intervals=20)
    assert result.frame.empty
    assert result.skipped_epochs == 1
    assert any("fewer than 20" in warning for warning in result.warnings)


def test_a_file_without_timestamps_gets_a_relative_axis():
    frame = pd.DataFrame({"rri": [1000] * 400})
    result = rri.aggregate(frame, min_intervals=20)
    assert result.time_base == "relative"
    assert len(result.frame) == 2
    assert any("relative time axis" in warning for warning in result.warnings)
    assert result.frame["timestamp"].iloc[0] == rri.RELATIVE_TIME_BASE


def test_condition_labels_are_normalized_and_kept():
    frame = _beat_frame(260, "2026-05-06 07:00:00", condition="숲")
    result = rri.aggregate(frame, min_intervals=20)
    assert result.frame["condition"].iloc[0] == "forest"


# --------------------------------------------------------------------- Excel


def _workbook_bytes(sheets: dict[str, pd.DataFrame], *, header_rows: dict[str, int] | None = None) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            start = (header_rows or {}).get(name, 0)
            frame.to_excel(writer, sheet_name=name, index=False, startrow=start)
    return buffer.getvalue()


def test_excel_sheet_with_rri_is_chosen_over_a_readme_sheet():
    beats = _beat_frame(260, "2026-05-06 07:00:00", 900.0)
    readme = pd.DataFrame([["HEARTMETRIC sample"], ["Synthetic only"]])
    payload = _workbook_bytes({"Readme": readme, "Beat to Beat": beats})
    result = loader.load_excel(payload)
    assert result.format == "excel(Beat to Beat)"
    assert len(result.frame) == 1
    assert result.rri is not None and result.rri["rri_column"] == "RRI (ms)"
    assert result.frame["rmssd"].iloc[0] == pytest.approx(0.0, abs=1e-6)


def test_excel_header_below_metadata_rows_is_found():
    beats = _beat_frame(260, "2026-05-06 07:00:00", 900.0)
    payload = _workbook_bytes({"Beat to Beat": beats}, header_rows={"Beat to Beat": 3})
    result = loader.load_excel(payload)
    assert len(result.frame) == 1
    assert any("header was found on row 4" in warning for warning in result.warnings)


def test_excel_without_rri_loads_as_an_ordinary_table():
    cuff = pd.DataFrame(
        [
            {"timestamp": "2026-05-06 07:10:00", "subject_id": "S-01", "condition": "forest", "sbp": 124, "dbp": 78},
            {"timestamp": "2026-05-06 16:50:00", "subject_id": "S-01", "condition": "urban", "sbp": 132, "dbp": 84},
        ]
    )
    payload = _workbook_bytes({"BP": cuff})
    result = loader.load_excel(payload)
    assert result.rri is None
    assert list(result.frame["sbp"]) == [124, 132]
    assert result.frame["condition"].tolist() == ["forest", "urban"]


def test_excel_bytes_are_detected_by_load_any():
    beats = _beat_frame(260, "2026-05-06 07:00:00", 880.0)
    payload = _workbook_bytes({"Sheet1": beats})
    result = loader.load_any(payload, name="watch_rri.xlsx")
    assert result.format.startswith("excel")
    assert result.rri is not None


def test_the_shipped_watch_workbook_loads_into_four_epochs():
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "examples" / "streams" / "watch_rri.xlsx"
    result = loader.load_excel(path)
    assert len(result.frame) == 4
    assert result.rri["intervals"] == 1080
    assert result.rri["artifacts"] == 5
    assert set(result.frame["condition"]) == {"forest", "urban"}
    assert result.frame["rmssd"].between(10, 60).all()
    assert result.frame["pnn50"].between(0, 100).all()


def test_csv_with_rri_column_is_aggregated_too():
    lines = ["timestamp,subject_id,condition,rri"]
    for index in range(260):
        stamp = pd.Timestamp("2026-05-06 07:00:00") + pd.Timedelta(seconds=index)
        lines.append(f"{stamp.isoformat(sep=' ')},S-01,urban,{800 + (index % 5) * 5}")
    result = loader.load_csv("\n".join(lines))
    assert result.rri is not None
    assert len(result.frame) == 1
    assert result.frame["subject_id"].iloc[0] == "S-01"
    assert result.frame["condition"].iloc[0] == "urban"


def test_legacy_xls_workbook_is_read_through_xlrd(tmp_path):
    xlwt = pytest.importorskip("xlwt")  # only needed to build the fixture
    book = xlwt.Workbook()
    sheet = book.add_sheet("Beat to Beat")
    sheet.write(0, 0, "Kubios HRV export (synthetic sample)")
    sheet.write(2, 0, "timestamp")
    sheet.write(2, 1, "subject_id")
    sheet.write(2, 2, "condition")
    sheet.write(2, 3, "RRI (ms)")
    for index in range(260):
        stamp = (pd.Timestamp("2026-05-06 07:00:00") + pd.Timedelta(seconds=index)).strftime("%Y-%m-%d %H:%M:%S")
        sheet.write(3 + index, 0, stamp)
        sheet.write(3 + index, 1, "S-01")
        sheet.write(3 + index, 2, "urban")
        sheet.write(3 + index, 3, 880 + (index % 5) * 6)
    path = tmp_path / "kubios_sample.xls"
    book.save(str(path))
    result = loader.load_excel(path)
    assert result.format == "excel(Beat to Beat)"
    assert len(result.frame) == 1
    assert result.rri is not None and result.rri["unit"] == "ms"
    assert any("row 3" in warning for warning in result.warnings)


# ------------------------------------------------------------------ pipeline


def test_pipeline_bundle_carries_the_rri_block_and_pnn50():
    frame = _beat_frame(400, "2026-05-06 07:00:00", 900.0)
    loaded = loader.load_excel(_workbook_bytes({"RRI": frame}))
    bundle = pipeline.analyze_loaded(loaded)
    assert bundle["meta"]["schema_version"] == "0.5.0"
    assert bundle["meta"]["heartmetric_version"] == "0.5.0"
    assert bundle["rri"]["rri_column"] == "RRI (ms)"
    assert bundle["meta"]["rri"]["epochs_kept"] == 2
    assert "pnn50" in bundle["methodology"]["indicators"]
    assert bundle["summary"]["pnn50"] is not None
    assert len(bundle["rri"]["rows"]) == 2


def test_workbook_has_the_rri_summary_sheet():
    frame = _beat_frame(400, "2026-05-06 07:00:00", 900.0)
    bundle = pipeline.analyze_loaded(loader.load_excel(_workbook_bytes({"RRI": frame})))
    payload = exporter.to_excel(bundle)
    book = pd.ExcelFile(io.BytesIO(payload))
    assert "RRISummary" in book.sheet_names
    sheet = pd.read_excel(io.BytesIO(payload), sheet_name="RRISummary")
    assert {"n_intervals", "n_used", "artifacts", "rmssd", "sdnn", "pnn50", "mean_hr"} <= set(sheet.columns)
    readme = pd.read_excel(io.BytesIO(payload), sheet_name="README")
    text = " ".join(str(value) for value in readme.iloc[:, 1].dropna())
    assert "Beat-to-beat" in text or "beat-to-beat" in text


def test_provenance_documents_rri_indicators():
    from heartmetric_core import provenance

    indicators = provenance.METHODOLOGY
    for key in ("rri", "rri_unit", "rri_artifact_filter", "rmssd_from_rri", "sdnn_from_rri", "pnn50_from_rri", "hr_from_rri"):
        record = indicators[key]
        assert record["kind"] in {"measured", "derived"}
        assert record["boundary"]
        assert record["unit"]
    assert "Task Force" in provenance.REFERENCES["task_force_1996"]
    assert "Shaffer" in provenance.REFERENCES["shaffer_2017"]
