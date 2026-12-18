# NOTICE

HEARTMETRIC — Environmental Cardiovascular Response Platform
Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University

This project is released under the MIT License (see `LICENSE`). This NOTICE
records what the software does and does not claim, so that a reader — or a
reviewer — can check the boundary before using a number it produces.

## 1. Hardware and API boundary

HEARTMETRIC reads blood pressure from a **cuff** (or from a watch value that the
file explicitly names as cuff-calibrated). It never infers mmHg from HRV.

| Stream | Source in HEARTMETRIC | What it contains |
| --- | --- | --- |
| Blood pressure (SBP/DBP) | Cuff reading exported from Apple Health (CSV/XML), or any CSV/Excel/JSON with a cuff column | mmHg, intermittent |
| Beat-to-beat intervals (RRI) | Apple Watch beat-to-beat export, Samsung Health / Galaxy Watch, Polar H10, Garmin, Movesense, Kubios (xlsx/xls/csv) | ms per beat |
| Heart rate | Apple Watch / Galaxy Watch export (CSV/JSON), Apple Health XML, or computed from RRI | bpm |
| HRV | RMSSD · SDNN · pNN50 computed from RRI; Oura `average_hrv` (RMSSD, legacy); Apple Health `HeartRateVariabilitySDNN` | ms, % |
| Environmental exposure | 기상청 / AirKorea / 산림청 or a study's own logger, joined by time | °C, %, µg/m³, 0–1 greenness, forest flag |

- **Oura API v2 publishes no blood-pressure endpoint.** The Oura app can show a
  nighttime BP trend derived from PPG, but it does not expose mmHg readings to
  third-party software. HEARTMETRIC therefore treats a cuff measurement as the
  only source of SBP/DBP, and uses the ring for HR/HRV/sleep timing.
- Apple Health's default export writes HRV as **SDNN**
  (`HeartRateVariabilitySDNN`). **RMSSD and pNN50 are computed here only when a
  beat-to-beat (RRI) file is supplied** — never derived from an SDNN summary.
  SDNN measured over a device window and SDNN computed over our epoch are also
  different quantities and are not compared.
- **Galaxy Watch blood pressure requires a cuff calibration.** A watch BP value
  is shown only when the file names it as calibrated, and it is labelled apart
  from a cuff reading; it is not a substitute for one.
- **RRI cleaning is stated, not hidden.** The interval column is detected by
  name (`rri`, `rr_ms`, `ibi`, `nn`, `beat_interval` …), the unit from the
  median (< 10 → seconds, ×1000), and intervals outside 300–2000 ms or changing
  by more than 20 % from the previous kept interval are removed. Removed beats
  never enter a successive difference, and `artifact_pct` is exported per epoch.
  An epoch with fewer than 20 usable intervals is skipped, not reported as HRV.
- Nightly Oura aggregates are placed at 03:00 local time of their `day`. No
  per-beat data is reconstructed.
- **Time alignment never moves a value.** `align.align_streams` joins separate
  streams on a tolerance the researcher chooses (±0–120 min, a daily aggregate,
  or the v0.3 `overnight_morning` preset). A metric is copied into a row only
  from a row of the same subject within that window; colliding values are
  dropped rather than overwritten, unmatched rows are kept and flagged
  `align_unmatched`, and nothing is interpolated or shifted in time. The
  per-stream match counts are exported with every result so a reader can see how
  much of the table was actually joined.
- **The overnight preset looks backwards only.** `mode="overnight_morning"`
  anchors on a morning cuff reading (default 05:00–12:00) and may attach only
  rows recorded at or before it and within the look-back (default 14 h, one row
  per stream role). The lag of every match is written into the report and a
  reading taken after the cuff is never pulled back onto it.
- **A gap is reported, not filled.** `align.build_timeline_gap_map` states per
  day and per stream how many rows were written and how many joined. A day with
  no observation is `missing`; no value is carried forward from another day.
- **Multiple comparisons are stated, not hidden.** Every comparison table is one
  family: the raw p is reported beside Holm-adjusted p and Benjamini–Hochberg q
  (Holm 1979; Benjamini & Hochberg 1995), with the family size in the bundle.

## 2. No affiliation

HEARTMETRIC is an independent research project. It is **not affiliated with,
endorsed by, or sponsored by Apple Inc., Samsung Electronics, Oura Health Oy, or
any cuff or wearable manufacturer**. Product names are used only to describe
file formats. `web/vendor/xlsx.full.min.js` is the SheetJS community build
(0.20.3) vendored so the workbench can read a workbook offline; its own licence
applies to that file.

## 3. Synthetic demonstration data

`heartmetric_core.synthetic` generates every demonstration value with
`numpy.random.default_rng(seed)`. No vendor sample file, no real participant,
no scraped measurement is used anywhere in this repository. The generator
embeds assumed effect sizes (a forest walk lowers SBP by a few mmHg in the
simulation); those assumptions are illustrative and are **not** findings.

## 4. R-R interval boundary (v0.5)

`rri.aggregate` turns a beat-to-beat column into HRV epochs. The definitions
follow the Task Force of the ESC/NASPE (1996) and Shaffer & Ginsberg (2017); the
choices that are ours, not theirs, are listed here:

- **Epoch length** is 300 s by default. SDNN grows with the window, so values
  from different epoch lengths are not compared.
- **Artifact rules** (300–2000 ms, >20 % successive change) are a cleaning
  convention for a series, not a diagnosis. A high `artifact_pct` is a signal
  quality warning; nothing is interpolated back in.
- **Relative time** is used when a file has no timestamp: the axis is the
  cumulative sum of intervals from a fixed base (2000-01-01), and the bundle
  says `time_base: "relative"`. The resulting epoch timestamps are positions on
  that synthetic axis, not clock time.
- **A session break is a new epoch**: five seconds without a beat ends an epoch,
  so two separate sittings are not averaged into one 5-minute row.
- `pnn50` depends on a fixed 50 ms threshold and is sensitive to any artifact
  that survives; read it beside `artifact_pct`, not alone.

## 5. Mixed-model boundary (v0.4 → v0.6)

`mixed.mixed_effects` fits a **random-intercept** model: one stable offset per
subject. It accounts for repeated measures by the same person
(pseudoreplication) and reports the ICC and Nakagawa & Schielzeth R².
`mixed.fit_random_slope` (v0.6) adds the **random-slope** model
`outcome ~ predictor + (1 + predictor | subject_id)` with a 2×2 unstructured
covariance, for continuous exposures only.

- p-values of the fixed effects are **Wald z** computed from the GLS covariance
  conditional on the estimated variance components (the convention of
  `statsmodels` MixedLM). They are anti-conservative when the number of subjects
  is small. `mixed.parametric_bootstrap` (v0.6, off unless asked for) simulates
  from the fitted model and refits it B times — its percentile interval and
  Monte-Carlo p are reported **beside** the Wald z, never instead of it.
- The random-slope covariance needs at least three subjects with repeated
  exposure values. When the slope variance is not identifiable the estimate
  lands on the boundary (slope variance → 0, |intercept–slope correlation| → 1);
  the fit is reported as `singular` and the random-intercept model stands. A
  `singular` flag is not a warning about the data being wrong — it is the honest
  statement that this design cannot support the extra parameters.
- The likelihood-ratio test between the two models is a **boundary test**: under
  the null the slope variance sits on the edge of the parameter space, so 2Δℓ is
  compared with ½χ²₁ + ½χ²₂ (Self & Liang 1987; Stram & Lee 1994) and the naive
  χ²₂ p is printed beside it. AIC/BIC are computed from the REML likelihood of
  the two models (identical fixed effects); the two extra covariance parameters
  are counted (k = 4 vs 2).
- A condition effect that differs between people, a carry-over between two
  conditions of a crossover, or a time trend is not modelled. The condition
  coefficient is a within-subject contrast under those assumptions, not a causal
  claim.
- When fewer than two subjects exist, or every subject contributes a single row,
  the random effect is not identifiable. The fit returns `available: false` with
  the reason; it never reports a variance component it could not estimate.
- Per-subject slopes (`subject_slopes`) are exploratory: one person's line, with
  a median split that is a descriptive cut, not a clinical sensitive group. Since
  v0.6 each slope carries its own t(n−2) 95 % CI — a person with four readings
  gets a wide interval, and a wide interval is not a failed measurement.
- Figures (`heartmetric_core/figures.py`, optional matplotlib extra) draw the
  table's values; they are not a second estimate. The band in the forest plot is
  the mixed model's fixed effect — the average person — not a prediction
  interval for an individual.

## 6. Not a medical device

HEARTMETRIC is a research and self-tracking tool. It does not diagnose,
treat, cure or prevent any disease, and no index it computes (nocturnal
dipping category, HRV recovery index, environmental stress index) is a clinical
threshold. A validated cuff measurement and a clinician remain the reference.

## 7. Privacy

The in-browser workbench parses and analyses files locally: nothing is
uploaded, there is no analytics script, and no file leaves the page. The
optional FastAPI server processes data in the memory of the machine you run it
on and stores nothing. Health data is special-category personal data under
GDPR Art. 9 and Korean 개인정보 보호법; a study that collects it needs IRB
approval and a de-identification plan before HEARTMETRIC is pointed at it.

## 8. Citation

    FEI · HEL Lab, Gyeongsang National University. (2026).
    HEARTMETRIC: Environmental Cardiovascular Response Platform (v0.6.0) [Software].
    https://github.com/sunbear5020/heartmetric

Contact: bkim5020@gnu.ac.kr
