"""R-R interval (RRI) raw data → standard HRV metrics.

A watch or chest strap that records **beat-to-beat intervals** gives the raw
material for time-domain HRV; an HRV number printed by an app does not. This
module takes the raw interval column (Apple Watch beat-to-beat export, Samsung
Health / Galaxy Watch RRI sheet, Polar H10, Garmin, Movesense, Kubios export),
detects its unit, removes physiologically impossible intervals, and aggregates
the beats into one row per epoch with the four time-domain indices a study
reports:

  * ``rmssd``  — root mean square of successive NN differences (ms)
  * ``sdnn``   — standard deviation of NN intervals (ms, n − 1)
  * ``pnn50``  — share of successive NN differences > 50 ms (%)
  * ``hr``     — mean heart rate 60000 / mean(NN) (bpm)

Definitions follow the Task Force of the ESC and the NASPE (1996) and Shaffer &
Ginsberg (2017). Two conventions are chosen here and stated in the export:

Unit
    The median interval decides the unit. A median below 10 is read as seconds
    (a human interval is 0.4–2.0 s) and multiplied by 1000; anything else is
    read as milliseconds. The detected unit and scale are recorded in the
    result, never silently applied.

Artifacts
    Intervals outside 300–2000 ms (25–200 bpm) are impossible for a resting
    RRI series and are removed. A successive change larger than 20 % of the
    previous kept interval is also treated as an artifact candidate (the
    conventional ectopic/missed-beat screen). RMSSD and pNN50 are computed only
    across **adjacent** kept intervals, so a removed beat never manufactures a
    large difference; the removed share is reported as ``artifact_pct``.

Aggregation
    With a timestamp column, beats fall into fixed epochs (default 5 min,
    anchored at the first beat). Without one, a relative time axis is built from
    the cumulative interval sum and the same epoch rule applies. An epoch with
    fewer than ``min_intervals`` kept intervals is skipped and counted, because
    RMSSD and pNN50 on a handful of beats are not a measurement.

License: MIT · Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

import numpy as np
import pandas as pd

from . import schema
from .schema import CONDITION, FLAGS, NOTES, SOURCE, SUBJECT, TIMESTAMP

#: Header spellings accepted for the interval column (normalized before matching).
RRI_ALIASES: List[str] = [
    "rri", "rri ms", "rri_ms", "r-r", "rr", "rr ms", "rr_ms", "rr interval", "rr_interval",
    "rr intervals", "rr_intervals", "rr interval ms", "rrinterval", "rri interval",
    "ibi", "ibi ms", "ibi_ms", "inter beat interval", "interbeatinterval",
    "nn", "nn ms", "nn_ms", "nni", "nni ms", "nni_ms", "nn interval", "nn_interval",
    "beat interval", "beat_interval", "rr sec", "rr_sec", "rri sec", "rrisec",
    "rr time", "rrtime", "interval", "interval ms",
    "알알간격", "심박간격", "박동간격", "알알", "rri값",
]

#: Optional grouping columns kept beside the epoch when a file carries them.
GROUP_ALIASES: Dict[str, List[str]] = {
    "session_id": ["session", "session id", "sessionid", "session_id", "record", "recording",
                   "recording id", "segment id", "set", "시행", "세션"],
    "activity": ["activity", "activity type", "posture", "state", "활동", "활동유형", "자세"],
    "condition": ["condition", "group", "phase", "protocol", "환경", "조건", "구간", "그룹"],
    "subject_id": ["subject id", "subject", "participant", "participant id", "person id",
                   "user id", "피험자", "피험자id", "대상자", "참가자"],
}

MIN_RR_MS = 300.0
MAX_RR_MS = 2000.0
SECONDS_IF_MEDIAN_BELOW = 10.0
DEFAULT_ARTIFACT_CHANGE = 0.20
DEFAULT_EPOCH_SECONDS = 300.0
DEFAULT_SESSION_GAP_SECONDS = 5.0
DEFAULT_MIN_INTERVALS = 20
RELATIVE_TIME_BASE = pd.Timestamp("2000-01-01 00:00:00")


@dataclass
class RRIResult:
    """Epoch table plus what the aggregation understood about the input."""

    frame: pd.DataFrame
    mapping: Dict[str, str] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    rri_column: str = ""
    unit: str = "ms"
    unit_scale: float = 1.0
    time_base: str = "timestamp"
    epoch_seconds: float = DEFAULT_EPOCH_SECONDS
    min_intervals: int = DEFAULT_MIN_INTERVALS
    session_gap_seconds: float = DEFAULT_SESSION_GAP_SECONDS
    intervals: int = 0
    intervals_used: int = 0
    artifacts: int = 0
    artifact_pct: float = 0.0
    epochs: List[Dict[str, Any]] = field(default_factory=list)
    skipped_epochs: int = 0

    def summary(self) -> Dict[str, Any]:
        return {
            "available": bool(len(self.frame)),
            "rri_column": self.rri_column,
            "unit": self.unit,
            "unit_scale": self.unit_scale,
            "time_base": self.time_base,
            "epoch_seconds": self.epoch_seconds,
            "min_intervals": self.min_intervals,
            "session_gap_seconds": self.session_gap_seconds,
            "intervals": self.intervals,
            "intervals_used": self.intervals_used,
            "artifacts": self.artifacts,
            "artifact_pct": self.artifact_pct,
            "epochs": self.skipped_epochs + len(self.frame),
            "epochs_kept": len(self.frame),
            "epochs_skipped": self.skipped_epochs,
            "warnings": list(self.warnings),
            "rows": self.epochs,
        }


# ------------------------------------------------------------------ detection


def find_rri_column(columns: Iterable[object]) -> str | None:
    """Return the raw header that holds R-R intervals, or ``None``.

    Only exact normalized matches are accepted, so a column called
    ``RR_systolic`` or ``arrival`` is not mistaken for intervals.
    """
    wanted = {schema.normalize_key(alias) for alias in RRI_ALIASES}
    for raw in columns:
        if schema.normalize_key(raw) in wanted:
            return str(raw)
    return None


def find_group_columns(columns: Iterable[object]) -> Dict[str, str]:
    """Detect optional grouping headers (session, activity, condition, subject)."""
    found: Dict[str, str] = {}
    names = list(columns)
    for canonical, aliases in GROUP_ALIASES.items():
        wanted = {schema.normalize_key(alias) for alias in aliases}
        for raw in names:
            if schema.normalize_key(raw) in wanted:
                found[canonical] = str(raw)
                break
    return found


# ---------------------------------------------------------------------- units


def detect_unit(values: Sequence[float]) -> tuple[float, str, float]:
    """Return ``(scale, unit, median)`` for raw interval values."""
    finite = np.asarray([v for v in values if v is not None and np.isfinite(v)], dtype=float)
    if finite.size == 0:
        return 1.0, "ms", float("nan")
    median = float(np.median(finite))
    if median < SECONDS_IF_MEDIAN_BELOW:
        return 1000.0, "s", median
    return 1.0, "ms", median


def filter_artifacts(
    values: Sequence[float],
    *,
    min_ms: float = MIN_RR_MS,
    max_ms: float = MAX_RR_MS,
    max_change: float = DEFAULT_ARTIFACT_CHANGE,
) -> Dict[str, Any]:
    """Range + successive-change screen.

    Returns the kept values, the kept mask, and the counts of each removal rule.
    ``max_change`` is compared with the previous **kept** interval so one bad
    beat cannot cascade into a chain of rejections.
    """
    raw = np.asarray(list(values), dtype=float)
    kept: List[float] = []
    keep = np.zeros(raw.shape, dtype=bool)
    out_of_range = 0
    jump = 0
    previous: float | None = None
    for index, value in enumerate(raw):
        if not np.isfinite(value) or value < min_ms or value > max_ms:
            out_of_range += 1
            continue
        if previous is not None and abs(value - previous) / previous > max_change:
            jump += 1
            continue
        kept.append(float(value))
        keep[index] = True
        previous = float(value)
    return {
        "values": np.asarray(kept, dtype=float),
        "keep": keep,
        "out_of_range": out_of_range,
        "jump": jump,
        "removed": int(out_of_range + jump),
        "artifact_pct": round(float(out_of_range + jump) / raw.size * 100, 2) if raw.size else 0.0,
    }


def hrv_metrics(values: Sequence[float], keep_mask: Optional[Sequence[bool]] = None) -> Dict[str, Any]:
    """Time-domain HRV from a sequence of NN intervals in milliseconds.

    ``keep_mask`` marks which original positions survived artifact removal; the
    successive differences are then taken only between adjacent survivors, so a
    removed beat never manufactures a large difference.
    """
    original = np.asarray(list(values), dtype=float)
    mark = (
        np.ones(original.shape, dtype=bool)
        if keep_mask is None
        else np.asarray(list(keep_mask), dtype=bool)
    )
    nn = original[mark]
    result: Dict[str, Any] = {
        "n_intervals": int(nn.size),
        "n_used": int(nn.size),
        "rmssd": None,
        "sdnn": None,
        "pnn50": None,
        "mean_hr": None,
        "mean_nn": None,
        "n_differences": 0,
    }
    if nn.size:
        result["mean_nn"] = float(np.mean(nn))
        if float(np.mean(nn)) > 0:
            result["mean_hr"] = float(60000.0 / float(np.mean(nn)))
        if nn.size > 2:
            result["sdnn"] = float(np.std(nn, ddof=1))
        positions = np.flatnonzero(mark)
        adjacent = positions[1:] == positions[:-1] + 1
        if adjacent.any():
            left = positions[:-1][adjacent]
            right = positions[1:][adjacent]
            diffs_array = original[right] - original[left]
            result["rmssd"] = float(np.sqrt(np.mean(np.square(diffs_array))))
            result["pnn50"] = float(np.sum(np.abs(diffs_array) > 50.0) / diffs_array.size * 100.0)
            result["n_differences"] = int(diffs_array.size)
    return result


# ---------------------------------------------------------------- aggregation


def _coerce_time(values: pd.Series) -> pd.Series:
    """Parse a time column: epoch seconds/milliseconds or timestamp text (naive local)."""
    if pd.api.types.is_numeric_dtype(values):
        numbers = pd.to_numeric(values, errors="coerce")
        finite = numbers.dropna()
        scale = 1e-3 if len(finite) and float(finite.abs().max()) > 1e11 else 1.0
        parsed = pd.to_datetime(numbers * scale, unit="s", errors="coerce")
    else:
        parsed = pd.to_datetime(
            values.astype("string").str.strip(), errors="coerce", format="mixed"
        )
    if isinstance(parsed.dtype, pd.DatetimeTZDtype):
        parsed = parsed.dt.tz_convert("Asia/Seoul").dt.tz_localize(None)
    return parsed


def _split_epochs(
    times: "np.ndarray",
    *,
    epoch_seconds: float,
    session_gap_seconds: float,
) -> List[tuple[pd.Timestamp, "np.ndarray"]]:
    """Split one recording group into epochs.

    A new epoch starts when the configured window has elapsed since the epoch's
    first beat, or when the recorder paused (no beat for more than
    ``session_gap_seconds``, default 5 s). The second rule keeps two separate
    sessions from being averaged into the same 5-minute row.
    """
    if times.size == 0:
        return []
    epoch_ns = float(epoch_seconds) * 1e9
    gap_ns = float(session_gap_seconds) * 1e9
    bounds: List[int] = [0]
    start = times[0].astype("datetime64[ns]").astype("int64")
    previous = start
    for index in range(1, times.size):
        current = times[index].astype("datetime64[ns]").astype("int64")
        if (current - start) >= epoch_ns or (current - previous) > gap_ns:
            bounds.append(index)
            start = current
        previous = current
    bounds.append(times.size)
    return [
        (pd.Timestamp(times[bounds[i]]), np.arange(bounds[i], bounds[i + 1]))
        for i in range(len(bounds) - 1)
    ]


def aggregate(
    frame: pd.DataFrame,
    *,
    rri_column: str | None = None,
    time_column: str | None = None,
    epoch_seconds: float = DEFAULT_EPOCH_SECONDS,
    min_intervals: int = DEFAULT_MIN_INTERVALS,
    session_gap_seconds: float = DEFAULT_SESSION_GAP_SECONDS,
    max_change: float = DEFAULT_ARTIFACT_CHANGE,
    min_ms: float = MIN_RR_MS,
    max_ms: float = MAX_RR_MS,
    source: str = "rri",
    group_columns: Optional[Sequence[str]] = None,
) -> RRIResult:
    """Aggregate a raw R-R interval table into one row per epoch."""
    warnings: List[str] = []
    if frame is None or frame.empty:
        return RRIResult(frame=schema.empty_frame(), warnings=["RRI input is empty"])

    rri_column = rri_column or find_rri_column(frame.columns)
    if rri_column is None:
        raise ValueError("no R-R interval column was found")
    if rri_column not in frame.columns:
        raise ValueError(f"RRI column not found: {rri_column}")

    raw_values = pd.to_numeric(frame[rri_column], errors="coerce")
    finite = raw_values.dropna()
    if not len(finite):
        return RRIResult(
            frame=schema.empty_frame(),
            warnings=[f"column '{rri_column}' holds no numeric interval"],
            rri_column=str(rri_column),
        )
    scale, unit, median = detect_unit(finite.to_list())
    if unit == "s":
        warnings.append(
            f"RRI median {median:.3f} < {SECONDS_IF_MEDIAN_BELOW:.0f} → intervals were read as seconds "
            f"and converted to ms (×1000)"
        )
    else:
        warnings.append(f"RRI read as milliseconds (median {median:.1f} ms)")

    group_headers = find_group_columns(frame.columns)
    if group_columns:
        keep = {str(name) for name in group_columns}
        group_headers = {k: v for k, v in group_headers.items() if k in keep or v in keep}

    time_header = time_column
    if time_header is None:
        for candidate in frame.columns:
            if schema.canonical_column(candidate) == TIMESTAMP:
                time_header = str(candidate)
                break

    working = pd.DataFrame({"_rr": raw_values})
    working["_rr_ms"] = raw_values * scale
    time_base = "timestamp"
    if time_header is not None and time_header in frame.columns:
        times = _coerce_time(frame[time_header])
        if times.notna().any():
            working["_time"] = times
        else:
            warnings.append(f"column '{time_header}' could not be parsed as time; a relative axis was built")
            time_header = None
    if time_header is None:
        time_base = "relative"
        # Elapsed position of each beat: the cumulative sum of the intervals.
        filled = working["_rr_ms"].fillna(0.0)
        cumulative = (filled.cumsum() - filled).clip(lower=0.0) / 1000.0
        working["_time"] = RELATIVE_TIME_BASE + pd.to_timedelta(cumulative, unit="s")
        warnings.append(
            "no parsable timestamp: a relative time axis was built from the cumulative R-R sum "
            f"(base {RELATIVE_TIME_BASE.isoformat(sep=' ')}, epochs of {epoch_seconds:.0f} s)"
        )

    for canonical, header in group_headers.items():
        if canonical == "subject_id":
            working["_subject"] = frame[header].map(schema.normalize_subject)
        elif canonical == "condition":
            working["_condition"] = frame[header].map(schema.normalize_condition)
        elif canonical == "session_id":
            working["_session"] = frame[header].astype("string").str.strip()
        elif canonical == "activity":
            working["_activity"] = frame[header].astype("string").str.strip()

    usable = working.dropna(subset=["_rr_ms", "_time"]).sort_values("_time", kind="mergesort")
    if usable.empty:
        return RRIResult(
            frame=schema.empty_frame(),
            warnings=warnings + ["no row had both an interval and a time"],
            rri_column=str(rri_column),
            unit=unit,
            unit_scale=scale,
            time_base=time_base,
        )

    keys = [key for key in ("_subject", "_condition", "_session", "_activity") if key in usable.columns]
    rows: List[Dict[str, Any]] = []
    epochs: List[Dict[str, Any]] = []
    intervals = 0
    intervals_used = 0
    artifacts = 0
    skipped = 0
    epoch_counter = 0

    groups: List[tuple[Any, pd.DataFrame]]
    if keys:
        groups = list(usable.groupby(keys, dropna=False, sort=True))
    else:
        groups = [((), usable)]

    for group_key, block in groups:
        block = block.sort_values("_time", kind="mergesort")
        labels = dict(zip(keys, group_key if isinstance(group_key, tuple) else (group_key,)))
        split = _split_epochs(
            block["_time"].to_numpy(),
            epoch_seconds=epoch_seconds,
            session_gap_seconds=session_gap_seconds,
        )
        for start_time, positions in split:
            values = block["_rr_ms"].to_numpy(dtype=float)[positions]
            intervals += int(values.size)
            cleaned = filter_artifacts(values, min_ms=min_ms, max_ms=max_ms, max_change=max_change)
            metrics = hrv_metrics(values, cleaned["keep"])
            artifacts += int(cleaned["removed"])
            if metrics["n_used"] < int(min_intervals):
                skipped += 1
                continue
            intervals_used += int(metrics["n_used"])
            stamp = pd.Timestamp(start_time)
            epoch_index = epoch_counter
            epoch_counter += 1
            notes = (
                f"RRI epoch {int(epoch_seconds)}s · intervals {int(values.size)} → "
                f"{metrics['n_used']} kept · artifacts {cleaned['removed']} "
                f"({cleaned['artifact_pct']}%)"
            )
            rows.append(
                {
                    TIMESTAMP: stamp,
                    SUBJECT: labels.get("_subject"),
                    SOURCE: source,
                    CONDITION: labels.get("_condition"),
                    "hr": round(metrics["mean_hr"], 2) if metrics["mean_hr"] is not None else pd.NA,
                    "rmssd": round(metrics["rmssd"], 2) if metrics["rmssd"] is not None else pd.NA,
                    "sdnn": round(metrics["sdnn"], 2) if metrics["sdnn"] is not None else pd.NA,
                    "pnn50": round(metrics["pnn50"], 2) if metrics["pnn50"] is not None else pd.NA,
                    "activity": labels.get("_activity"),
                    FLAGS: "rri:epoch",
                    NOTES: notes,
                }
            )
            epochs.append(
                {
                    "timestamp": stamp.isoformat(sep=" "),
                    "subject_id": labels.get("_subject"),
                    "condition": labels.get("_condition"),
                    "session_id": labels.get("_session"),
                    "epoch": epoch_index,
                    "n_intervals": int(values.size),
                    "n_used": int(metrics["n_used"]),
                    "artifacts": int(cleaned["removed"]),
                    "artifact_pct": cleaned["artifact_pct"],
                    "rmssd": round(metrics["rmssd"], 2) if metrics["rmssd"] is not None else None,
                    "sdnn": round(metrics["sdnn"], 2) if metrics["sdnn"] is not None else None,
                    "pnn50": round(metrics["pnn50"], 2) if metrics["pnn50"] is not None else None,
                    "mean_hr": round(metrics["mean_hr"], 2) if metrics["mean_hr"] is not None else None,
                }
            )


    if skipped:
        warnings.append(
            f"{skipped} epoch(s) had fewer than {int(min_intervals)} usable intervals and were skipped"
        )
    out = pd.DataFrame(rows)
    for column in schema.STANDARD_COLUMNS:
        if column not in out.columns:
            out[column] = pd.NA
    out = out[list(schema.STANDARD_COLUMNS)]
    if not out.empty:
        out[TIMESTAMP] = pd.to_datetime(out[TIMESTAMP], errors="coerce")
        out = out.sort_values(TIMESTAMP, kind="mergesort").reset_index(drop=True)
    else:
        warnings.append("no epoch met the minimum interval count; no HRV row was produced")

    mapping = {str(rri_column): "rri"}
    for canonical, header in group_headers.items():
        mapping[str(header)] = canonical
    if time_header is not None:
        mapping[str(time_header)] = TIMESTAMP

    return RRIResult(
        frame=out,
        mapping=mapping,
        warnings=warnings,
        rri_column=str(rri_column),
        unit=unit,
        unit_scale=scale,
        time_base=time_base,
        epoch_seconds=float(epoch_seconds),
        min_intervals=int(min_intervals),
        session_gap_seconds=float(session_gap_seconds),
        intervals=intervals,
        intervals_used=intervals_used,
        artifacts=artifacts,
        artifact_pct=round(artifacts / intervals * 100, 2) if intervals else 0.0,
        epochs=epochs,
        skipped_epochs=skipped,
    )


#: Public alias: the epoch aggregator is what a caller usually wants.
aggregate_rri_epochs = aggregate


def rri_frame(result: RRIResult) -> pd.DataFrame:
    """The per-epoch audit table used by the workbook's ``RRISummary`` sheet."""
    if not result.epochs:
        return pd.DataFrame()
    return pd.DataFrame(result.epochs)
