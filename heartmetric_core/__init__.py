"""HEARTMETRIC Core — clean-room cardiovascular × environment analytics.

HEARTMETRIC joins three streams that are usually kept apart — cuff blood
pressure, wearable heart rate / HRV, and environmental exposure — onto one
standard table so that the same analysis can be reproduced from a notebook, an
API call or the in-browser workbench.

v0.4.0 asks the question every repeated-measures study has to answer before a
p-value means anything: are those rows independent people or the same people
measured again?

* ``mixed.fit_random_intercept`` / ``mixed.mixed_effects`` — random-intercept
  linear mixed model ``outcome ~ predictor + (1 | subject_id)`` fitted by REML
  (Laird & Ware 1982), with ICC and Nakagawa & Schielzeth (2013) marginal /
  conditional R², and an explicit ``available: false, reason: ...`` when the
  design cannot identify the random effect;
* ``mixed.subject_slopes`` — per-subject sensitivity slopes (n ≥ 3) with a
  median split that is stated as descriptive;
* ``mixed.within_subject_z`` — within-subject z-scores and Δ against a named
  baseline condition, per row and per subject;
* ``exporter`` — ``MixedEffects`` / ``SubjectSlopes`` sheets, a mixed-effects
  chapter in the Markdown report, and ``schema_version "0.4.0"``.

v0.3.0 added what a study reports after the first result — how many tests were
run, which nights are actually covered, and how a nightly aggregate is joined to
a morning cuff:

* ``stats.benjamini_hochberg`` / ``stats.holm_bonferroni`` — multiple-comparison
  control in the order of the input p-values, applied to every comparison table
  (raw ``p_value`` beside ``p_holm`` and ``q_value_bh``);
* ``align.align_streams(mode="overnight_morning")`` — anchor on a morning cuff
  reading and attach only the rows recorded in the hours before it, with the lag
  of every match and the reason of every miss in the report;
* ``align.build_timeline_gap_map`` — a date × stream grid of matched / partial /
  unmatched / missing cells (gaps are reported, never filled);
* ``exporter`` — JSON bundle ``schema_version "0.3.0"`` carrying the gap map and
  the adjusted p-values, plus a gap-map section in the Markdown report and a
  ``GapMap`` sheet in the workbook.

v0.2.0 added what a real study needs before a number can be trusted:

* ``align.align_streams`` — join separate files by time proximity (or by day)
  with a tolerance the researcher chooses, keeping a per-stream match report;
* ``stats.paired_subject_compare`` — subject-level paired comparison with a
  paired t-test, Cohen's d_z, a sign-flip permutation p and an exact sign test;
* ``stats.correlation_profile`` — Pearson r, Spearman ρ and an OLS slope with
  its confidence interval for environment × cardiovascular pairs;
* ``provenance.METHODOLOGY`` — formula, unit, reference and boundary for every
  indicator (measured / derived / exploratory);
* ``exporter.to_markdown`` — a reproducible Markdown report beside the Excel
  workbook and the ``schema_version``-tagged JSON bundle.

Hardware boundary: Oura Ring does not provide mmHg blood pressure through its
API (Oura API v2 has no blood-pressure endpoint), so HEARTMETRIC never pretends
to read BP from a ring. Cuff BP comes from an Apple Health export or any CSV;
the ring/watch contributes HR and HRV. Apple Health reports HRV as SDNN, Oura as
RMSSD: the two are never converted into one another. HEARTMETRIC is an
independent project and is not affiliated with Oura Health Oy or Apple Inc.

License: MIT · Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University
"""

from __future__ import annotations

__version__ = "0.4.0"

from . import (  # noqa: E402
    align,
    cleaner,
    exporter,
    loader,
    metrics,
    mixed,
    pipeline,
    provenance,
    stats,
    synthetic,
)
from .align import (  # noqa: E402
    AlignedStreams,
    AlignmentReport,
    align_files,
    align_streams,
    build_timeline_gap_map,
)
from .cleaner import CleanReport, clean  # noqa: E402
from .exporter import (  # noqa: E402
    methodology_frame,
    save,
    to_csv,
    to_csv_dir,
    to_excel,
    to_json,
    to_markdown,
)
from .loader import load_any, load_csv, load_file, load_json, merge  # noqa: E402
from .metrics import (  # noqa: E402
    environmental_load,
    environmental_stress_index,
    hrv_recovery,
    mean_arterial_pressure,
    nocturnal_dipping,
    pulse_pressure,
)
from .pipeline import (  # noqa: E402
    SCHEMA_VERSION,
    analyze,
    analyze_file,
    analyze_loaded,
    analyze_streams,
    demo_bundle,
    demo_overnight,
    demo_streams,
)
from .mixed import (  # noqa: E402
    add_within_subject_z,
    fit_model,
    fit_random_intercept,
    mixed_effects,
    subject_slopes,
    summarize_mixed,
    within_subject_z,
)
from .provenance import METHODOLOGY, REFERENCES, methodology  # noqa: E402
from .schema import STANDARD_COLUMNS  # noqa: E402
from .stats import (  # noqa: E402
    adjust_p_values,
    benjamini_hochberg,
    cohens_d,
    cohens_dz,
    compare,
    compare_table,
    correlation_profile,
    correlation_table,
    holm_bonferroni,
    linear_regression,
    mann_whitney_u,
    multiple_comparison_summary,
    paired_subject_compare,
    paired_ttest,
    pearson,
    sign_flip_permutation,
    sign_test,
    spearman,
    subject_pairs,
    welch_ttest,
    wilcoxon_signed_rank,
)
from .synthetic import generate  # noqa: E402

__all__ = [
    "__version__",
    "SCHEMA_VERSION",
    "STANDARD_COLUMNS",
    "METHODOLOGY",
    "REFERENCES",
    "methodology",
    "analyze",
    "analyze_file",
    "analyze_loaded",
    "analyze_streams",
    "demo_bundle",
    "demo_overnight",
    "demo_streams",
    "clean",
    "CleanReport",
    "load_any",
    "load_csv",
    "load_file",
    "load_json",
    "merge",
    "align",
    "align_streams",
    "align_files",
    "AlignedStreams",
    "AlignmentReport",
    "build_timeline_gap_map",
    "pulse_pressure",
    "mean_arterial_pressure",
    "nocturnal_dipping",
    "hrv_recovery",
    "environmental_stress_index",
    "environmental_load",
    "welch_ttest",
    "paired_ttest",
    "mann_whitney_u",
    "cohens_d",
    "cohens_dz",
    "sign_flip_permutation",
    "sign_test",
    "wilcoxon_signed_rank",
    "benjamini_hochberg",
    "holm_bonferroni",
    "adjust_p_values",
    "multiple_comparison_summary",
    "subject_pairs",
    "paired_subject_compare",
    "compare",
    "compare_table",
    "pearson",
    "spearman",
    "linear_regression",
    "correlation_profile",
    "correlation_table",
    "fit_random_intercept",
    "fit_model",
    "mixed_effects",
    "within_subject_z",
    "add_within_subject_z",
    "subject_slopes",
    "summarize_mixed",
    "to_csv",
    "to_csv_dir",
    "to_excel",
    "to_json",
    "to_markdown",
    "save",
    "methodology_frame",
    "generate",
    "loader",
    "cleaner",
    "metrics",
    "mixed",
    "stats",
    "exporter",
    "pipeline",
    "synthetic",
    "provenance",
]


def about() -> dict:
    """Short provenance block used by the API and the workbench footer."""
    return {
        "name": "HEARTMETRIC",
        "tagline": "Environmental Cardiovascular Response Platform",
        "version": __version__,
        "schema_version": SCHEMA_VERSION,
        "license": "MIT",
        "copyright": "Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University",
        "affiliation": "Independent open-source project; not affiliated with Oura Health Oy or Apple Inc.",
        "blood_pressure_source": "cuff reading exported from Apple Health (or any CSV/JSON); "
        "Oura API v2 exposes no blood-pressure endpoint",
    }
