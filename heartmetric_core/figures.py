"""Publication figures: per-subject slope forest and condition trajectories.

A sensitivity table is hard to put in a paper. This module turns one analysis
bundle into two figures, each written twice — as **SVG** (text stays editable in
Illustrator/Inkscape, which most journals ask for) and as a **high-resolution
PNG** (default 600 dpi):

``slope_forest``
    One row per subject: their own OLS slope of the outcome on the exposure with
    the t(n−2) 95 % confidence interval drawn as an error bar, ordered by slope,
    with the linear mixed model's fixed-effect β and its 95 % interval as a
    band behind them. The band is the *average* person and the bars are *one
    person each* — the figure is built to show that they are different things.
``condition_trajectory``
    Per-subject trajectories of a cardiovascular metric across the study, one
    thin line per subject, with the condition means drawn thick. Nothing is
    smoothed and no missing day is interpolated.

Why matplotlib
--------------
The figures are drawn with matplotlib (BSD/PSF licence) through the Agg backend,
so nothing is taken from a vendor tool and the same bundle reproduces the same
file on any machine. Every plotted value comes from the analysis output — the
slope intervals are the ones ``mixed.subject_slopes`` computed, and the band is
the mixed model's own fixed effect, not a second estimate.

Boundaries
----------
* A subject's interval comes from that subject's residual variance, so a person
  with four readings gets a very wide bar. A wide bar is not a failed
  measurement; it is how much one person's line is actually known.
* The band is the mixed model's fixed effect (Wald 95 % CI, or the parametric
  bootstrap interval when the bundle carries one); it is not a prediction
  interval and it does not bound the individual slopes.
* Trajectories are plotted in calendar order per subject. Gaps are gaps — the
  line is broken where a day has no reading.
* Figures are optional: matplotlib is a separate extra (``pip install
  'heartmetric[figures]'``) and the rest of the package runs without it.

License: MIT · Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import __version__

__all__ = [
    "DEFAULT_DPI",
    "FIGURE_FORMATS",
    "FigureArtifact",
    "FigureBackendError",
    "available_korean_font",
    "condition_trajectory_figure",
    "export_figures",
    "figure_backend_available",
    "slope_forest_figure",
]

#: Formats written for every figure.
FIGURE_FORMATS: tuple[str, ...] = ("svg", "png")

#: Print resolution used for the PNG files.
DEFAULT_DPI = 600

_FIGURE_DPI_SCREEN = 100.0

KOREAN_FONT_CANDIDATES: tuple[str, ...] = (
    "Noto Sans CJK KR",
    "Malgun Gothic",
    "Apple SD Gothic Neo",
    "AppleGothic",
    "NanumGothic",
    "Source Han Sans KR",
    "UnDotum",
    "Gulim",
)


class FigureBackendError(RuntimeError):
    """Raised when matplotlib is not installed."""


def figure_backend_available() -> bool:
    """True when matplotlib can be imported (figures are an optional extra)."""
    try:  # pragma: no cover - trivial
        import matplotlib  # noqa: F401

        return True
    except Exception:  # pragma: no cover - trivial
        return False


def _plt():
    try:
        import matplotlib

        matplotlib.use("Agg", force=False)
        from matplotlib import pyplot as plt
    except Exception as exc:  # pragma: no cover - depends on the environment
        raise FigureBackendError(
            "Figure export needs matplotlib: pip install 'heartmetric[figures]'"
        ) from exc
    return plt


def available_korean_font() -> str | None:
    """First installed Korean-capable font, or ``None``.

    Axis labels, subject ids and the figure footer are Korean in this lab, so the
    figures prefer a Hangul face and keep DejaVu Sans as the fallback for the
    Latin labels (SBP, RMSSD, β).
    """
    try:
        from matplotlib import font_manager

        installed = {font.name for font in font_manager.fontManager.ttflist}
    except Exception:  # pragma: no cover - matplotlib missing
        return None
    for name in KOREAN_FONT_CANDIDATES:
        if name in installed:
            return name
    return None


def _style(plt) -> None:
    korean = available_korean_font()
    sans = ([korean] if korean else []) + ["DejaVu Sans", "Arial", "Helvetica"]
    plt.rcParams.update(
        {
            "figure.dpi": _FIGURE_DPI_SCREEN,
            "savefig.dpi": DEFAULT_DPI,
            "savefig.bbox": "tight",
            "font.family": "sans-serif",
            "font.sans-serif": sans,
            "font.size": 8,
            "axes.titlesize": 9,
            "axes.labelsize": 8,
            "axes.linewidth": 0.6,
            "axes.edgecolor": "#3d3b36",
            "axes.labelcolor": "#26251f",
            "xtick.color": "#3d3b36",
            "ytick.color": "#3d3b36",
            "xtick.labelsize": 7,
            "ytick.labelsize": 7,
            "legend.fontsize": 7,
            "legend.frameon": False,
            "svg.fonttype": "none",  # text stays text for journals
            "svg.hashsalt": "heartmetric",  # stable ids: same bundle → same bytes
        }
    )


INK = "#1b1a17"
SAGE = "#5c6b5a"
BRONZE = "#b06a3b"
MUTED = "#8a8880"


# --------------------------------------------------------------------------- #
# artifact container
# --------------------------------------------------------------------------- #
@dataclass
class FigureArtifact:
    """One rendered figure, held in memory, with the paths it was written to."""

    name: str
    caption: str
    svg: bytes = b""
    png: bytes = b""
    meta: Dict[str, Any] = field(default_factory=dict)
    paths: Dict[str, Path] = field(default_factory=dict)

    @property
    def stem(self) -> str:
        return f"heartmetric_{self.name}"

    def write(self, directory: str | Path, *, formats: Sequence[str] = FIGURE_FORMATS) -> Dict[str, Path]:
        """Write the requested formats and remember where they went."""
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        for fmt in formats:
            fmt = fmt.lower().lstrip(".")
            if fmt not in FIGURE_FORMATS:
                raise ValueError(f"unsupported figure format: {fmt}")
            payload = getattr(self, fmt)
            if not payload:
                continue
            path = target / f"{self.stem}.{fmt}"
            path.write_bytes(payload)
            self.paths[fmt] = path
        return self.paths

    def to_manifest(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "caption": self.caption,
            "files": {fmt: str(path) for fmt, path in self.paths.items()},
            "bytes": {"svg": len(self.svg), "png": len(self.png)},
            **self.meta,
        }


def _render(plt, fig, *, name: str, caption: str, dpi: int, meta: Dict[str, Any]) -> FigureArtifact:
    svg_buffer = io.BytesIO()
    fig.savefig(svg_buffer, format="svg", metadata={"Date": None, "Creator": None})
    png_buffer = io.BytesIO()
    fig.savefig(png_buffer, format="png", dpi=int(dpi), facecolor="white")
    plt.close(fig)
    return FigureArtifact(
        name=name,
        caption=caption,
        svg=svg_buffer.getvalue(),
        png=png_buffer.getvalue(),
        meta={"dpi": int(dpi), **meta},
    )


def _footer(fig, *, source: str, extra: str = "") -> None:
    text = (
        f"HEARTMETRIC v{__version__} · MIT · FEI · HEL Lab, Gyeongsang National University"
        f"  |  source: {source}"
    )
    if extra:
        text = f"{text}  |  {extra}"
    fig.text(0.005, -0.005, text, ha="left", va="bottom", fontsize=5.6, color="#6b6a66")


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _slope_block(bundle: Mapping[str, Any], *, outcome: str | None = None, predictor: str | None = None) -> Dict[str, Any] | None:
    blocks = bundle.get("subject_slopes") or []
    if isinstance(blocks, dict):
        blocks = [blocks]
    candidates = [block for block in blocks if isinstance(block, dict) and block.get("available")]
    if not candidates:
        return None
    for block in candidates:
        if outcome and block.get("outcome") != outcome:
            continue
        if predictor and block.get("predictor") != predictor:
            continue
        return block
    return candidates[0]


def _fixed_effect_for(bundle: Mapping[str, Any], outcome: str, predictor: str) -> Dict[str, Any] | None:
    """The mixed model's fixed effect for the same pair, with its interval.

    A parametric bootstrap interval wins when the bundle carries one (it is the
    honest small-sample interval); otherwise the Wald interval of the random
    intercept model is used.
    """
    block = bundle.get("mixed_effects") or {}
    for model in block.get("models") or []:
        if model.get("outcome") == outcome and model.get("predictor") == predictor:
            term = next(
                (item for item in model.get("terms") or [] if item.get("term") != "(Intercept)"),
                None,
            )
            if term:
                return {
                    "beta": float(term["beta"]),
                    "ci_low": float(term["ci_low"]),
                    "ci_high": float(term["ci_high"]),
                    "source": "random-intercept LMM · Wald 95 % CI",
                    "model": "random_intercept",
                }
    for bootstrap in bundle.get("bootstrap") or []:
        if bootstrap.get("outcome") == outcome and bootstrap.get("predictor") == predictor and bootstrap.get("available"):
            return {
                "beta": float(bootstrap["beta"]),
                "ci_low": float(bootstrap["ci_low"]),
                "ci_high": float(bootstrap["ci_high"]),
                "source": f"parametric bootstrap · B={bootstrap.get('n_boot')} · seed {bootstrap.get('seed')}",
                "model": bootstrap.get("model"),
            }
    return None


def _metric_label(metric: str) -> str:
    labels = {
        "sbp": "SBP",
        "dbp": "DBP",
        "hr": "HR",
        "rmssd": "RMSSD",
        "sdnn": "SDNN",
        "env_load": "환경 부하",
        "pm25": "PM2.5",
    }
    return labels.get(metric, metric.upper())


# --------------------------------------------------------------------------- #
# figure 1 — forest of per-subject slopes
# --------------------------------------------------------------------------- #
def slope_forest_figure(
    bundle: Mapping[str, Any],
    *,
    outcome: str | None = None,
    predictor: str | None = None,
    dpi: int = DEFAULT_DPI,
) -> FigureArtifact:
    """Per-subject slopes with their own 95 % CI, against the mixed-model mean.

    Rows are ordered by slope (steepest at the top). Each bar is that person's
    t(n−2) interval; the number after their id is how many readings it rests on.
    The vertical line is 0 and the shaded band is the fixed-effect β ± 95 % CI.
    """
    block = _slope_block(bundle, outcome=outcome, predictor=predictor)
    if block is None:
        raise ValueError("this bundle has no per-subject slopes — the data needs ≥ 2 subjects with ≥ 3 readings each")
    subjects = [row for row in block.get("subjects") or [] if row.get("slope") is not None]
    if not subjects:
        raise ValueError("the slope block is empty")
    subjects = sorted(subjects, key=lambda row: float(row["slope"]))
    labels = [
        f"{row['subject_id']} (n={row.get('n')})" if row.get("n") is not None else str(row["subject_id"])
        for row in subjects
    ]
    slopes = np.array([float(row["slope"]) for row in subjects], dtype=float)
    lows = np.array(
        [float(row["slope_ci_low"]) if row.get("slope_ci_low") is not None else np.nan for row in subjects],
        dtype=float,
    )
    highs = np.array(
        [float(row["slope_ci_high"]) if row.get("slope_ci_high") is not None else np.nan for row in subjects],
        dtype=float,
    )
    has_ci = bool(np.isfinite(lows).any() and np.isfinite(highs).any())

    fixed = _fixed_effect_for(bundle, str(block.get("outcome")), str(block.get("predictor")))
    extremes = np.concatenate(
        [
            slopes,
            lows[np.isfinite(lows)],
            highs[np.isfinite(highs)],
            [0.0],
            [fixed["ci_low"], fixed["ci_high"]] if fixed else [],
        ]
    )
    finite = extremes[np.isfinite(extremes)]
    span = float(finite.max() - finite.min()) if finite.size else 1.0
    pad = max(span * 0.08, 1e-6)
    x_min, x_max = float(finite.min()) - pad, float(finite.max()) + pad

    height = max(2.4, 0.34 * len(subjects) + 1.6)
    plt = _plt()
    _style(plt)
    fig, ax = plt.subplots(figsize=(6.4, height))
    positions = np.arange(len(subjects))

    if fixed:
        ax.axvspan(fixed["ci_low"], fixed["ci_high"], color=BRONZE, alpha=0.12, zorder=0, linewidth=0)
        ax.axvline(fixed["beta"], color=BRONZE, linewidth=1.0, zorder=1)
        label = (
            f"혼합모형 β = {fixed['beta']:.3g} [{fixed['ci_low']:.3g}, {fixed['ci_high']:.3g}]"
        )
        ax.text(
            0.99,
            0.015,
            label,
            transform=ax.transAxes,
            ha="right",
            va="bottom",
            fontsize=6.6,
            color=BRONZE,
        )
    ax.axvline(0.0, color=MUTED, linewidth=0.7, linestyle=(0, (2, 3)), zorder=1)

    if has_ci:
        lower = slopes - np.where(np.isfinite(lows), lows, slopes)
        upper = np.where(np.isfinite(highs), highs, slopes) - slopes
        ax.errorbar(
            slopes,
            positions,
            xerr=np.vstack([np.abs(lower), np.abs(upper)]),
            fmt="none",
            ecolor=SAGE,
            elinewidth=0.9,
            capsize=2.5,
            capthick=0.9,
            zorder=2,
        )
    ax.scatter(slopes, positions, s=22, color=INK, edgecolor="white", linewidth=0.5, zorder=3)

    ax.set_yticks(positions)
    ax.set_yticklabels(labels)
    ax.set_ylim(-0.8, len(subjects) - 0.2)
    ax.set_xlim(x_min, x_max)
    ax.set_xlabel(f"피험자별 기울기 — {_metric_label(str(block.get('outcome')))} per {block.get('predictor')}")
    ax.set_ylabel("피험자")
    summary = block.get("summary") or {}
    subtitle = (
        f"{summary.get('n_subjects')}명 · 중앙값 {summary.get('median_slope'):.3g}"
        if summary.get("median_slope") is not None
        else f"{len(subjects)}명"
    )
    if has_ci:
        subtitle += f" · 95 % 구간이 0을 포함하지 않는 피험자 {summary.get('n_ci_excludes_zero', '—')}명"
    ax.set_title(
        f"피험자별 민감도 기울기와 95 % 신뢰구간  ·  {subtitle}",
        loc="left",
    )
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.grid(axis="x", color="#e7e4dc", linewidth=0.5, zorder=0)
    fig.tight_layout()
    _footer(
        fig,
        source="mixed.subject_slopes (t(n−2) CI); mixed_effects fixed effect",
        extra=f"{block.get('outcome')} ~ {block.get('predictor')}",
    )
    return _render(
        plt,
        fig,
        name="slope_forest",
        caption=(
            f"피험자별 {block.get('outcome')} ~ {block.get('predictor')} 기울기와 95 % 신뢰구간, "
            "혼합모형 고정효과 β 밴드"
        ),
        dpi=dpi,
        meta={
            "outcome": block.get("outcome"),
            "predictor": block.get("predictor"),
            "n_subjects": len(subjects),
            "fixed_effect_source": fixed["source"] if fixed else None,
        },
    )


# --------------------------------------------------------------------------- #
# figure 2 — condition trajectories
# --------------------------------------------------------------------------- #
def condition_trajectory_figure(
    bundle: Mapping[str, Any],
    *,
    metrics: Sequence[str] = ("sbp", "rmssd"),
    dpi: int = DEFAULT_DPI,
) -> FigureArtifact:
    """Per-subject trajectories of the cardiovascular metrics, by condition.

    Thin lines are individual people (so a person whose pressure never moves is
    visible as a flat line), thick lines are the condition means across people.
    Readings are placed in time order; days without a reading stay empty.
    """
    rows = bundle.get("series") or []
    frame = pd.DataFrame(rows)
    if frame.empty:
        raise ValueError("this bundle has no series to plot")
    if "timestamp" not in frame.columns:
        raise ValueError("the series has no timestamp column")
    frame["_time"] = pd.to_datetime(frame["timestamp"], errors="coerce")
    frame = frame.dropna(subset=["_time"])
    if frame.empty:
        raise ValueError("no parseable timestamps in the series")
    subject_column = "subject_id"
    conditions = sorted(
        {str(value) for value in frame.get("condition", pd.Series(dtype=object)).dropna().unique()}
    ) or ["all"]
    used = [metric for metric in metrics if metric in frame.columns and frame[metric].notna().any()]
    if not used:
        raise ValueError("none of the requested metrics are present in the series")
    colours = {name: colour for name, colour in zip(conditions, (INK, BRONZE, SAGE, "#7a6f9b", "#4d7f9c"))}
    plt = _plt()
    _style(plt)
    fig, axes = plt.subplots(len(used), 1, figsize=(6.4, 2.35 * len(used) + 0.6), sharex=True, squeeze=False)
    for axis, metric in zip(axes[:, 0], used):
        values = pd.to_numeric(frame[metric], errors="coerce")
        working = frame.assign(_value=values).dropna(subset=["_value"])
        if working.empty:
            axis.text(0.5, 0.5, f"{metric}: 값 없음", ha="center", va="center", transform=axis.transAxes)
            continue
        base = working["_time"].min()
        working = working.assign(_day=(working["_time"] - base).dt.total_seconds() / 86400.0)
        if subject_column in working.columns and working[subject_column].notna().any():
            grouped = working.groupby(working[subject_column].astype(str), sort=True)
            for name, group in grouped:
                ordered = group.sort_values("_day")
                colour = colours.get(str(ordered["condition"].iloc[0]), MUTED)
                axis.plot(
                    ordered["_day"],
                    ordered["_value"],
                    color=colour,
                    alpha=0.28,
                    linewidth=0.7,
                    zorder=2,
                )
        for name in conditions:
            subset = working if name == "all" else working[working["condition"].astype(str) == name]
            if subset.empty:
                continue
            means = subset.groupby(subset["_day"].round(2))["_value"].mean().sort_index()
            days = means.index.to_numpy(dtype=float)
            # A mean is drawn as one segment per run of consecutive study days;
            # a gap in the protocol is a gap, not a straight line through it.
            breaks = np.flatnonzero(np.diff(days) > 1.2) + 1
            for segment_index, segment in enumerate(np.split(np.arange(len(days)), breaks)):
                if segment.size == 0:
                    continue
                axis.plot(
                    days[segment],
                    means.to_numpy()[segment],
                    color=colours.get(name, MUTED),
                    linewidth=1.6,
                    marker="o",
                    markersize=2.4,
                    label=f"{name} 평균" if segment_index == 0 else None,
                    zorder=3,
                )
        axis.set_ylabel(_metric_label(metric))
        axis.grid(axis="y", color="#eeece5", linewidth=0.5, zorder=0)
        for side in ("top", "right"):
            axis.spines[side].set_visible(False)
        legend = axis.legend(loc="upper right", ncol=len(conditions))
        if legend:
            legend.set_title("굵은 선 = 조건 평균, 얇은 선 = 피험자", prop={"size": 6})
            legend.get_title().set_fontsize(6)
            legend.get_title().set_color(MUTED)
    axes[-1, 0].set_xlabel("관측 시작으로부터 경과일")
    axes[0, 0].set_title(
        "조건별 · 피험자별 변화 궤적  ·  결측일은 비워 둡니다", loc="left"
    )
    fig.tight_layout()
    _footer(fig, source="series (cleaned standard table)", extra=" · ".join(used))
    return _render(
        plt,
        fig,
        name="condition_trajectory",
        caption="조건별·피험자별 심혈관 지표 변화 궤적 (얇은 선 = 피험자, 굵은 선 = 조건 평균)",
        dpi=dpi,
        meta={"metrics": list(used), "subjects": int(frame[subject_column].nunique()) if subject_column in frame else 0},
    )


# --------------------------------------------------------------------------- #
# batch export
# --------------------------------------------------------------------------- #
def export_figures(
    bundle: Mapping[str, Any],
    directory: str | Path,
    *,
    formats: Sequence[str] = FIGURE_FORMATS,
    dpi: int = DEFAULT_DPI,
    names: Sequence[str] = ("slope_forest", "condition_trajectory"),
    strict: bool = False,
) -> list[FigureArtifact]:
    """Render and write the requested figures; returns the artifacts.

    A figure whose input is missing (no per-subject slopes, no series) is skipped
    unless ``strict`` is set, so a partially configured run still produces what
    it can. Each artifact records the paths it wrote.
    """
    builders = {
        "slope_forest": lambda: slope_forest_figure(bundle, dpi=dpi),
        "condition_trajectory": lambda: condition_trajectory_figure(bundle, dpi=dpi),
    }
    artifacts: list[FigureArtifact] = []
    for name in names:
        if name not in builders:
            raise ValueError(f"unknown figure: {name}")
        try:
            artifact = builders[name]()
        except (ValueError, FigureBackendError):
            if strict:
                raise
            continue
        artifact.write(directory, formats=formats)
        artifacts.append(artifact)
    return artifacts
