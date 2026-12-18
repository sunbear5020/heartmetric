"""Headless functional check of web/app.js using QuickJS + a tiny DOM stub.

This is a test harness (not part of the site): it runs the real workbench
script, then exercises the functions the page exposes and prints the numbers so
they can be compared with the Python engine.
"""

from __future__ import annotations

import json
import pathlib
import sys

import quickjs

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
APP = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
VENDOR_XLSX = (ROOT / "web" / "vendor" / "xlsx.full.min.js").read_text(encoding="utf-8")
WATCH_XLSX = ROOT / "examples" / "streams" / "watch_rri.xlsx"
WATCH_CSV = ROOT / "examples" / "streams" / "watch_rri.csv"

DOM_STUB = r"""
class FakeCtx {
  setTransform() {} clearRect() {} beginPath() {} moveTo() {} lineTo() {}
  stroke() {} fill() {} arc() {} fillRect() {} fillText() {} setLineDash() {}
}
class FakeEl {
  constructor(id) {
    this.id = id; this.innerHTML = ''; this.textContent = ''; this.className = '';
    this.disabled = false; this.value = ''; this.files = null; this.dataset = {};
    this.classList = { add() {}, remove() {} };
    this.children = []; this.style = {};
    this.clientWidth = 640; this.clientHeight = 240; this.width = 640; this.height = 240;
  }
  addEventListener() {}
  removeEventListener() {}
  querySelector() { return new FakeEl('child'); }
  querySelectorAll() { return []; }
  appendChild() {}
  remove() {}
  click() {}
  getContext() { return new FakeCtx(); }
  focus() {}
  setAttribute() {}
}
const ELEMENTS = {};
globalThis.document = {
  readyState: 'complete',
  getElementById(id) { if (!ELEMENTS[id]) ELEMENTS[id] = new FakeEl(id); return ELEMENTS[id]; },
  querySelector() { return new FakeEl('sel'); },
  querySelectorAll() { return []; },
  createElement() { return new FakeEl('created'); },
  addEventListener() {},
  body: new FakeEl('body'),
};
globalThis.window = globalThis;
globalThis.devicePixelRatio = 1;
globalThis.console = { log() {}, warn() {}, error() {} };
globalThis.addEventListener = function () {};
globalThis.URL = { createObjectURL() { return 'blob:x'; }, revokeObjectURL() {} };
globalThis.Blob = function (parts, options) { this.parts = parts; this.options = options; };
globalThis.setTimeout = function () { return 1; };
globalThis.clearTimeout = function () {};
"""

CSV_BP = """timestamp,subject_id,condition,sbp,dbp
2026-05-06 07:10,S-01,forest,126,78
2026-05-06 08:00,S-01,urban,134,84
2026-05-07 07:10,S-01,forest,124,77
2026-05-07 08:00,S-01,urban,133,83
"""
CSV_WEAR = """timestamp,subject_id,hr,rmssd,sdnn
2026-05-06 07:12,S-01,68,44,90
2026-05-06 08:03,S-01,72,38,80
2026-05-07 07:08,S-01,66,46,92
2026-05-07 08:05,S-01,73,37,79
"""
CSV_ENV = """timestamp,subject_id,pm25,temp_c,green_index
2026-05-06 07:05,S-01,8,23,0.8
2026-05-06 08:05,S-01,27,26,0.1
2026-05-07 07:06,S-01,9,22.5,0.79
2026-05-07 08:02,S-01,25,25.8,0.12
"""

CHECK = r"""
(() => {
  const H = window.HEARTMETRIC;
  const out = { version: H.version, schema: H.schemaVersion };
  out.demo = { rows: H.state.rows.length, qcRows: H.state.qc.rowsOut, subjects: H.state.qc.subjects.length };

  const unpaired = H.compareTable(H.state.rows, ['sbp'], 'forest', 'urban', false);
  out.unpaired = { mode: unpaired.mode, n: unpaired.rows.length,
    meanA: unpaired.rows[0].meanA, meanB: unpaired.rows[0].meanB, p: unpaired.rows[0].p };

  const paired = H.compareTable(H.state.rows, ['sbp'], 'forest', 'urban', true);
  out.pairedSingle = { mode: paired.mode, dz: paired.rows[0].dz, permP: paired.rows[0].permP, note: paired.note };

  const corr = H.correlationRow(H.state.rows, 'pm25', 'sbp');
  out.corr = { r: corr.r, rho: corr.rho, slope: corr.slope, p: corr.rP, n: corr.n };

  const cohort = H.generateCohort(6, 8, 123);
  out.cohort = { rows: cohort.length, subjects: new Set(cohort.map(r => r.subject_id)).size };

  const split = (rows) => ([
    { name: 'cuff_bp.csv', rows: rows.map(r => ({ timestamp: new Date(r.timestamp), subject_id: r.subject_id, condition: r.condition, sbp: r.sbp, dbp: r.dbp })) },
    { name: 'wearable.json', rows: rows.map(r => ({ timestamp: new Date(r.timestamp.getTime() + 3 * 60000), subject_id: r.subject_id, condition: r.condition, hr: r.hr, rmssd: r.rmssd, sdnn: r.sdnn })) },
    { name: 'environment.csv', rows: rows.map(r => ({ timestamp: new Date(r.timestamp.getTime() - 7 * 60000), subject_id: r.subject_id, condition: r.condition, pm25: r.pm25, temp_c: r.temp_c, green_index: r.green_index, forest: r.forest })) },
  ]);
  const streams = split(cohort);
  const aligned = H.alignStreams(streams, 30, 'tolerance');
  out.alignment = {
    mode: aligned.report.mode, anchors: aligned.report.anchors, matched: aligned.report.anchors_matched,
    rate: aligned.report.match_rate_pct, rowsIn: aligned.report.rows_in, rowsOut: aligned.report.rows_out,
    streams: aligned.report.streams.map(s => [s.name, s.role, s.matched_rows, s.rows, s.unmatched_rows]),
    warnings: aligned.report.warnings,
  };

  const cleaned = H.cleanRows(aligned.rows.map(r => ({ ...r })));
  out.mergedQc = { rowsOut: cleaned.qc.rowsOut, subjects: cleaned.qc.subjects.length, conditions: cleaned.qc.conditions, flags: cleaned.qc.flagged };

  const mergedCompare = H.compareTable(cleaned.rows, ['sbp', 'rmssd'], 'forest', 'urban', true);
  out.subjectPaired = {
    mode: mergedCompare.mode, nSubjects: mergedCompare.nSubjects,
    rows: mergedCompare.rows.map(r => ({ metric: r.metric, meanA: r.meanA, meanB: r.meanB, dz: r.dz, p: r.p, perm: r.permP, sign: r.signP, n: r.nA })),
  };

  const daily = H.alignStreams(streams, 0, 'daily');
  out.daily = { rows: daily.rows.length, matched: daily.report.anchors_matched, anchors: daily.report.anchors,
    first: { sbp: daily.rows[0].sbp, rmssd: daily.rows[0].rmssd, pm25: daily.rows[0].pm25 } };

  const bp = H.loadText(JSON.parse(__CSV_BP__), 'bp.csv');
  const wear = H.loadText(JSON.parse(__CSV_WEAR__), 'wear.csv');
  const env = H.loadText(JSON.parse(__CSV_ENV__), 'env.csv');
  out.csvRoles = [H.roleOf(bp.rows), H.roleOf(wear.rows), H.roleOf(env.rows)];
  const three = H.alignStreams([{ name: 'bp.csv', rows: bp.rows }, { name: 'wear.csv', rows: wear.rows }, { name: 'env.csv', rows: env.rows }], 15, 'tolerance');
  out.threeCsv = { rows: three.rows.length, matched: three.report.anchors_matched,
    sbp: three.rows[0].sbp, rmssd: three.rows[0].rmssd, pm25: three.rows[0].pm25 };

  const tight = H.alignStreams([{ name: 'bp.csv', rows: bp.rows }, { name: 'wear.csv', rows: wear.rows }], 0, 'tolerance');
  out.zeroTolerance = { rows: tight.rows.length, matched: tight.report.anchors_matched };

  const bundle = H.buildBundle();
  out.bundle = { schema: bundle.meta.schema_version, version: bundle.meta.heartmetric_version,
    alignment: Boolean(bundle.meta.alignment), correlations: bundle.correlations.length,
    methodology: Object.keys(bundle.methodology.indicators).length, series: bundle.series.length,
    multiple: bundle.meta.multiple_comparison, gap: bundle.timeline_gap_map && bundle.timeline_gap_map.summary };
  out.bundleJson = JSON.stringify(bundle).length;
  const md = H.markdownReport();
  out.markdown = { chars: md.length, sections: ['# HEARTMETRIC 분석 리포트', '## 3. 조건별 비교', '## 5. 스트림 타임라인 갭 맵', '## 6. 혼합효과모형', '## 8. 지표 정의와 경계'].every(s => md.includes(s)), q: md.includes('q_bh') };

  // ---- v0.3: BH-FDR / Holm beside the raw p
  const ps = [0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.205, 0.212, 0.216, 0.222, 0.251];
  out.multiple = { bh: H.benjaminiHochberg(ps), holm: H.holmBonferroni(ps) };
  const table = H.compareTable(H.state.rows, ['sbp', 'dbp', 'map', 'pp', 'hr', 'rmssd', 'sdnn', 'env_load'], 'forest', 'urban', false);
  out.fdrTable = { family: table.multiple.family_size, rejected: table.multiple.rejected_bh_fdr,
    rows: table.rows.map(r => ({ metric: r.metric, p: r.p, q: r.qBH, holm: r.pHolm, sig: r.sigFDR })) };

  // ---- v0.3: overnight_morning preset + timeline gap map
  const demo = H.generateDemo(6, 123, '2026-05-06', 'S-01', false);
  const minute = (d) => d.getHours() * 60 + d.getMinutes();
  const shift = (d, m) => new Date(d.getTime() + m * 60000);
  const morning = demo.filter(r => minute(r.timestamp) === 430).map(r => ({ timestamp: r.timestamp, subject_id: r.subject_id, condition: r.condition, sbp: r.sbp, dbp: r.dbp }));
  const night = demo.filter(r => minute(r.timestamp) === 180).map(r => ({ timestamp: r.timestamp, subject_id: r.subject_id, hr: r.hr, rmssd: r.rmssd }));
  const overnightEnv = demo.filter(r => minute(r.timestamp) === 430 || minute(r.timestamp) === 1300).map(r => ({ timestamp: shift(r.timestamp, minute(r.timestamp) === 430 ? -7 : -5), subject_id: r.subject_id, pm25: r.pm25, temp_c: r.temp_c, green_index: r.green_index }));
  const nightStreams = [{ name: 'morning_cuff.csv', rows: morning }, { name: 'night_wearable.json', rows: night }, { name: 'morning_env.csv', rows: overnightEnv }];
  const overnight = H.alignStreams(nightStreams, 0, 'overnight_morning');
  out.overnight = {
    mode: overnight.report.mode, anchors: overnight.report.anchors, matched: overnight.report.anchors_matched,
    rate: overnight.report.match_rate_pct, lookback: overnight.report.overnight_lookback_hours,
    window: overnight.report.morning_window, lag: overnight.report.lag_minutes,
    matches: overnight.report.matches.length, reasons: overnight.report.unmatched_reasons,
    first: { rmssd: overnight.rows[0].rmssd, pm25: overnight.rows[0].pm25, flags: overnight.rows[0].flags },
  };
  const gap = H.buildTimelineGapMap(nightStreams, overnight.report);
  out.gapMap = { dates: gap.summary.dates, streams: gap.summary.streams, cells: gap.summary.cells,
    matched: gap.summary.cells_matched, partial: gap.summary.cells_partial, missing: gap.summary.cells_missing,
    coverage: gap.summary.coverage_pct };

  // the panel path: the demo button drives renderFiles → mergeStreams → renderAll
  H.loadOvernightDemo();
  out.uiOvernightDemo = { files: H.state.files.length, mode: H.state.alignment && H.state.alignment.mode,
    rows: H.state.rows.length, gapCells: H.state.gapMap ? H.state.gapMap.summary.cells : 0,
    bundleGap: H.buildBundle().timeline_gap_map ? H.buildBundle().timeline_gap_map.summary.cells_missing : null };

  // ---- v0.4: random-intercept mixed model, ICC, R², per-subject slopes
  const compat = __COMPAT__;
  const cm = H.fitMixedModel(compat, 'sbp', 'condition');
  const cmSlope = H.fitMixedModel(compat, 'sbp', 'env_load');
  out.mixedCompat = {
    available: cm.available, nObs: cm.nObs, nSubjects: cm.nSubjects,
    term: cm.terms[1].term, beta: cm.terms[1].beta, se: cm.terms[1].se,
    ciLow: cm.terms[1].ciLow, ciHigh: cm.terms[1].ciHigh, p: cm.terms[1].p, z: cm.terms[1].z,
    icc: cm.icc, r2m: cm.r2Marginal, r2c: cm.r2Conditional, variance: cm.variance,
    slope: { beta: cmSlope.terms[1].beta, se: cmSlope.terms[1].se, icc: cmSlope.icc },
  };
  const cs = H.subjectSlopes(compat, 'sbp', 'env_load');
  out.mixedSlopes = { available: cs.available, summary: cs.summary,
    first: cs.subjects[0], ids: cs.subjects.map(row => [row.subject_id, row.slope]) };
  const cw = H.withinSubject(compat, ['sbp'], 'urban');
  out.mixedWithin = cw.summary.sbp;
  const cz = H.addWithinSubjectZ(compat, ['sbp']);
  out.mixedRowZ = { mean: cz.reduce((sum, row) => sum + row.sbp_wsz, 0) / cz.length };

  // ---- v0.6: subject slope 95% CI, random-slope comparison, forest plot
  const slopeCi = H.subjectSlopes(compat, 'sbp', 'env_load');
  out.slopeCi = {
    summary: slopeCi.summary,
    rows: slopeCi.subjects.map((row) => [row.subject_id, row.slope, row.slope_se,
      row.slope_ci_low, row.slope_ci_high, row.slope_p, row.df]),
  };
  const rs = H.compareRandomSlope(compat, 'sbp', 'env_load');
  out.randomSlope = {
    available: rs.available,
    riBeta: rs.random_intercept.terms[1].beta,
    rsBeta: rs.random_slope.terms[1].beta,
    rsSe: rs.random_slope.terms[1].se,
    lrt: rs.lrt,
    aic: rs.aic,
    bic: rs.bic,
    covariance: rs.covariance,
    preferred: rs.preferred,
  };
  const rsFactor = H.compareRandomSlope(compat, 'sbp', 'condition');
  out.randomSlopeRefused = { available: rsFactor.available, reason: rsFactor.reason };
  const forestData = H.forestPlotData(slopeCi, {
    beta: rs.random_intercept.terms[1].beta,
    ciLow: rs.random_intercept.terms[1].ciLow,
    ciHigh: rs.random_intercept.terms[1].ciHigh,
  });
  const forestSvg = H.forestPlotSvg(forestData);
  out.forest = {
    items: forestData.items.length,
    xMin: forestData.xMin,
    xMax: forestData.xMax,
    bytes: forestSvg.length,
    isSvg: forestSvg.startsWith('<svg'),
    textCount: (forestSvg.match(/<text/g) || []).length,
    hasCircle: forestSvg.includes('<circle'),
    hasErrorBar: forestSvg.includes('stroke="#5c6b5a"'),
  };

  const refused = H.fitMixedModel(
    [{ subject_id: 'A', condition: 'urban', sbp: 130 }, { subject_id: 'B', condition: 'forest', sbp: 125 }],
    'sbp', 'condition');
  out.mixedRefused = { available: refused.available, reason: refused.reason };

  // the cohort demo drives renderFiles → mergeStreams → renderAll → renderMixed
  H.loadCohortDemo();
  H.renderMixed();
  const cohortMixed = H.mixedEffects(H.state.rows);
  const cohortBundle = H.buildBundle();
  out.uiMixedCohort = {
    rows: H.state.rows.length,
    available: cohortMixed.available,
    models: cohortMixed.models.length,
    primary: cohortMixed.primary,
    icc: cohortMixed.models[0].icc,
    bundleMixed: cohortBundle.mixed_effects.available,
    bundleModels: cohortBundle.mixed_effects.models.length,
    schema: cohortBundle.meta.schema_version,
    slopes: cohortBundle.subject_slopes.length,
    within: cohortBundle.within_subject.available,
    rowZ: Object.prototype.hasOwnProperty.call(cohortBundle.series[0], 'sbp_wsz'),
    status: document.getElementById('mixedStatus').textContent,
  };
  out.uiForest = {
    svg: document.getElementById('mixedForest').innerHTML.includes('<svg'),
    compare: document.getElementById('mixedCompare').innerHTML.includes('AIC'),
    compareRows: (document.getElementById('mixedCompare').innerHTML.match(/<tr/g) || []).length,
  };
  const cohortCmp = H.mixedEffects(H.state.rows);
  out.cohortRandomSlope = {
    count: (cohortCmp.random_slope || []).length,
    preferred: cohortCmp.n_slope_preferred,
    skipped: (cohortCmp.random_slope_skipped || []).length,
  };
  const cohortBundleV06 = H.buildBundle();
  out.bundleV06 = {
    schema: cohortBundleV06.meta.schema_version,
    randomSlope: (cohortBundleV06.mixed_effects.random_slope || []).length,
    slopeCi: cohortBundleV06.subject_slopes[0].subjects[0].slope_ci_low !== undefined,
    metaSlope: cohortBundleV06.meta.mixed_effects.random_slope,
  };
  const cohortMd = H.markdownReport();
  out.mixedMarkdown = ['## 6. 혼합효과모형 & 피험자별 민감도', '### 6.1 피험자별 민감도 기울기',
    '### 6.2 피험자 내 Z-score', '### 6.3 랜덤 기울기 모형 비교', '## 7. 조건별 평균',
    '## 8. 지표 정의와 경계'].every((s) => cohortMd.includes(s));

  // ---- v0.5: RRI engine, Excel input, and parity with the Python engine
  const bytes = new Uint8Array(__XLSX_BYTES__);
  const workbook = H.parseWorkbook(bytes.buffer, 'watch_rri.xlsx');
  const byTime = (a, b) => (a.timestamp < b.timestamp ? -1 : a.timestamp > b.timestamp ? 1 : 0);
  out.rriXlsx = {
    rows: workbook.rri.rows.length,
    unit: workbook.rri.unit,
    intervals: workbook.rri.intervals,
    used: workbook.rri.intervals_used,
    artifacts: workbook.rri.artifacts,
    pct: workbook.rri.artifact_pct,
    kept: workbook.rri.epochs_kept,
    skipped: workbook.rri.epochs_skipped,
    headerWarning: (workbook.warnings || []).some((w) => w.includes('머리글') || w.toLowerCase().includes('header')),
    values: workbook.rri.rows.slice().sort(byTime)
      .map((r) => [r.condition, r.rmssd, r.sdnn, r.pnn50, r.mean_hr, r.n_intervals, r.n_used, r.artifacts]),
  };
  const csvLoaded = H.loadText(__WATCH_CSV__, 'watch_rri.csv');
  out.rriCsv = {
    unit: csvLoaded.rri.unit,
    rows: csvLoaded.rri.rows.length,
    values: csvLoaded.rri.rows.slice().sort(byTime)
      .map((r) => [r.condition, r.rmssd, r.sdnn, r.pnn50, r.mean_hr, r.n_intervals, r.n_used, r.artifacts]),
  };
  const demoRecords = H.generateWatchRecords(4);
  const demoLoaded = H.loadRriTable(demoRecords, ['timestamp', 'subject_id', 'condition', 'RRI (ms)'], 'apple_watch_rri.xlsx');
  out.rriDemo = {
    rows: demoLoaded.rows.length,
    epochSeconds: demoLoaded.rri.epoch_seconds,
    minIntervals: demoLoaded.rri.min_intervals,
    artifacts: demoLoaded.rri.artifacts,
    conditions: [...new Set(demoLoaded.rows.map((r) => r.condition))].sort(),
    first: demoLoaded.rows[0] ? { rmssd: demoLoaded.rows[0].rmssd, sdnn: demoLoaded.rows[0].sdnn, pnn50: demoLoaded.rows[0].pnn50, hr: demoLoaded.rows[0].hr } : null,
  };
  const seconds = H.detectRriUnit([0.8, 0.81, 0.79, 0.8]);
  const direct = H.rriMetrics([800, 810, 790, 800, 820]);
  out.rriUnit = { scale: seconds.scale, unit: seconds.unit, rmssd: direct.rmssd, sdnn: direct.sdnn, pnn50: direct.pnn50, hr: direct.meanHr };
  const screened = H.filterRriArtifacts([800, 810, 250, 805, 1450, 800, 2100, 795]);
  out.rriScreen = { outOfRange: screened.outOfRange, jump: screened.jump, removed: screened.removed, pct: screened.artifactPct, kept: screened.values };
  const savedRows = H.state.rows;
  const savedRri = H.state.rri;
  H.state.rows = csvLoaded.rows;
  H.state.rri = csvLoaded.rri;
  H.renderRri();
  out.rriUi = {
    status: document.getElementById('rriStatus').textContent,
    kpis: document.getElementById('rriKpis').innerHTML.length,
    note: document.getElementById('rriNote').textContent.slice(0, 40),
    table: document.getElementById('rriTable').querySelector('tbody').innerHTML.includes('RMSSD') === false,
  };
  H.state.rows = savedRows;
  H.state.rri = savedRri;
  return out;
})()
"""


COMPAT_ROWS = [
    {"subject_id": s, "condition": c, "env_load": e, "sbp": 125 + off + (-5.0 if c == "forest" else 0.0) + k * e + noise}
    for s, off, k in (("A", 0.0, 10.0), ("B", 6.0, 4.0), ("C", -4.0, 18.0), ("D", 3.0, -6.0))
    for c, e, noise in zip(
        ("urban", "forest", "urban", "forest", "urban", "forest"),
        (0.1, 0.6, 0.2, 0.5, 0.3, 0.4),
        (-2.0, 1.0, 0.5, -1.0, 2.0, -0.5),
    )
]

#: Values produced by heartmetric_core.mixed (and checked against statsmodels in
#: tests/test_mixed.py) for COMPAT_ROWS — the cross-language parity fixture.
EXPECTED_MIXED = {
    "beta": -3.3833333333333644,
    "se": 1.069588918025676,
    "p": 0.0015604024368225623,
    "icc": 0.49239633966237695,
    "r2m": 0.18088330095185487,
    "r2c": 0.5842133653194903,
    "var_subject": 6.658480162953939,
    "var_resid": 6.8641227213800144,
    "slope_beta": -4.071428571428388,
    "slope_se": 3.754660554975121,
    "slope_icc": 0.3842371001267822,
    "slope_median": -3.5714285714285774,
    "slope_min": -16.571428571428573,
    "slope_max": 7.428571428571433,
    "within_delta": -1.6916666666666593,
    "within_abs_z": 0.5168025944173209,
}

#: v0.6 — per-subject slope intervals and the random-slope comparison for
#: COMPAT_ROWS, produced by heartmetric_core.mixed (subject_slopes /
#: compare_random_slope) and checked against statsmodels in tests/test_v06.py.
EXPECTED_SLOPE_CI = {
    "C": (7.428571428571433, 6.91198308766, -11.762170182271543, 26.61931303941441, 4, 0.343),
    "A": (-0.5714285714285774, 6.91198308766, -19.762170182271518, 18.619313039414372, 4, 0.938),
    "B": (-6.571428571428575, 6.91198308766, -25.76217018227148, 12.619313039414312, 4, 0.396),
    "D": (-16.571428571428573, 6.91198308766, -35.76217018227149, 2.6193130394143473, 4, 0.075),
}
EXPECTED_RANDOM_SLOPE = {
    "ri_beta": -4.071428571428388,
    "rs_beta": -4.071428571428955,
    "rs_se": 5.057989252812404,
    "lrt": 0.8982236224411082,
    "lrt_p": 0.4907266037830154,
    "lrt_p_naive": 0.6381947373718082,
    "aic_delta": 3.101776377558892,
    "var_slope": 54.557303207986635,
    "corr": -0.6575617610139854,
}

EXPECTED_BH = [0.012, 0.048, 0.1008, 0.1008, 0.1008, 0.12, 0.12686, 0.24218, 0.24218,
               0.24218, 0.24218, 0.251]
EXPECTED_HOLM = [0.012, 0.088, 0.39, 0.39, 0.39, 0.42, 0.444, 1.0, 1.0, 1.0, 1.0, 1.0]


def verify(result: dict, python_values: list | None = None) -> list[str]:
    """Checks the run must satisfy; returns the failures (empty means pass)."""
    failures: list[str] = []

    def check(label: str, condition: bool, detail: str = "") -> None:
        if not condition:
            failures.append(f"{label}{(': ' + detail) if detail else ''}")

    check("version 0.5.0", result.get("version") == "0.6.0" and result.get("schema") == "0.6.0",
          str(result.get("version")))
    check("demo rows", result["demo"]["rows"] > 0)
    check("welch row", result["unpaired"]["n"] == 1)
    check("paired mode", result["pairedSingle"]["mode"] in {"subject", "row"})
    check("correlation r", abs(result["corr"]["r"]) <= 1)
    check("alignment matched", result["alignment"]["matched"] > 0)
    check("three csv joined", result["threeCsv"]["sbp"] == 126 and result["threeCsv"]["rmssd"] == 44)
    check("zero tolerance unmatched", result["zeroTolerance"]["matched"] == 0)
    check("bundle schema", result["bundle"]["schema"] == "0.6.0", str(result["bundle"]["schema"]))
    check("markdown sections", result["markdown"]["sections"] is True)
    check("markdown q column", result["markdown"]["q"] is True)

    bh = [round(float(v), 5) for v in result["multiple"]["bh"]]
    holm = [round(float(v), 5) for v in result["multiple"]["holm"]]
    check("BH matches SciPy values", bh == [round(v, 5) for v in EXPECTED_BH], str(bh))
    check("Holm matches statsmodels values", holm == [round(v, 5) for v in EXPECTED_HOLM], str(holm))
    table = result["fdrTable"]
    check("family size", table["family"] == len(table["rows"]), str(table["family"]))
    check("FDR rejects some", table["rejected"] >= 1)
    for row in table["rows"]:
        check(f"{row['metric']} q >= p", row["q"] >= row["p"] - 1e-12)
        check(f"{row['metric']} holm >= bh", row["holm"] >= row["q"] - 1e-12)

    overnight = result["overnight"]
    check("overnight mode", overnight["mode"] == "overnight_morning")
    check("overnight anchors matched", overnight["matched"] == overnight["anchors"] and overnight["anchors"] > 0)
    check("overnight lookback", overnight["lookback"] == 14)
    check("overnight lag recorded", overnight["lag"]["n"] == overnight["matches"] > 0)
    check("overnight flag", "align:overnight_morning" in str(overnight["first"]["flags"]))
    check("overnight merged night value", overnight["first"]["rmssd"] is not None)

    gap = result["gapMap"]
    check("gap cells", gap["cells"] == gap["dates"] * gap["streams"], str(gap))
    check("gap matched cells", gap["matched"] > 0)
    check("gap coverage", gap["coverage"] > 0)

    ui = result["uiOvernightDemo"]
    check("UI overnight demo", ui["mode"] == "overnight_morning" and ui["rows"] > 0 and ui["gapCells"] > 0, str(ui))

    # ---- v0.4 parity: JS engine vs the Python constants above
    mixed_result = result["mixedCompat"]
    expected = EXPECTED_MIXED

    def close(label: str, value: float, target: float, rel: float = 1e-6, abs_tol: float = 1e-9) -> None:
        check(label, value is not None and abs(value - target) <= max(abs_tol, abs(target) * rel),
              f"{value} vs {target}")

    check("mixed available", mixed_result["available"] and mixed_result["nObs"] == 24 and mixed_result["nSubjects"] == 4, str(mixed_result))
    check("mixed term", mixed_result["term"] == "condition[forest]")
    close("mixed beta", mixed_result["beta"], expected["beta"])
    close("mixed se", mixed_result["se"], expected["se"])
    close("mixed p", mixed_result["p"], expected["p"], rel=1e-4, abs_tol=1e-9)
    close("mixed icc", mixed_result["icc"], expected["icc"])
    close("mixed r2m", mixed_result["r2m"], expected["r2m"])
    close("mixed r2c", mixed_result["r2c"], expected["r2c"])
    close("mixed var subject", mixed_result["variance"]["subject"], expected["var_subject"], rel=1e-6)
    close("mixed var residual", mixed_result["variance"]["residual"], expected["var_resid"], rel=1e-6)
    close("continuous slope beta", mixed_result["slope"]["beta"], expected["slope_beta"])
    close("continuous slope se", mixed_result["slope"]["se"], expected["slope_se"], rel=1e-4)
    close("continuous slope icc", mixed_result["slope"]["icc"], expected["slope_icc"])

    slopes_result = result["mixedSlopes"]
    check("subject slopes available", slopes_result["available"] and slopes_result["summary"]["n_subjects"] == 4)
    close("slope median", slopes_result["summary"]["median_slope"], expected["slope_median"], abs_tol=1e-6)
    close("slope min", slopes_result["summary"]["min_slope"], expected["slope_min"], abs_tol=1e-6)
    close("slope max", slopes_result["summary"]["max_slope"], expected["slope_max"], abs_tol=1e-6)
    check("slope high/low split", slopes_result["summary"]["n_high"] == 2 and slopes_result["summary"]["n_low"] == 2,
          str(slopes_result["summary"]))
    check("steepest subject first", slopes_result["first"]["subject_id"] == "C", str(slopes_result["first"]))
    close("slope r", slopes_result["first"]["r"], 0.473354, rel=1e-4, abs_tol=1e-6)

    within_result = result["mixedWithin"]
    close("within delta", within_result["mean_delta"], expected["within_delta"])
    close("within |z|", within_result["mean_abs_z"], expected["within_abs_z"])
    check("within n", within_result["n_with_baseline"] == 4)
    check("row z centred", abs(result["mixedRowZ"]["mean"]) < 1e-9, str(result["mixedRowZ"]))

    refused = result["mixedRefused"]
    check("one row per subject refused", refused["available"] is False and "1행" in str(refused["reason"]), str(refused))

    ui_mixed = result["uiMixedCohort"]
    check("UI cohort mixed", ui_mixed["available"] and ui_mixed["models"] == 10 and ui_mixed["primary"] == "sbp ~ condition", str(ui_mixed))
    check("UI cohort bundle", ui_mixed["schema"] == "0.6.0" and ui_mixed["bundleMixed"] and ui_mixed["bundleModels"] == 10, str(ui_mixed))
    check("UI cohort slopes/within/row z", ui_mixed["slopes"] == 2 and ui_mixed["within"] and ui_mixed["rowZ"], str(ui_mixed))
    check("UI mixed panel status", "명" in str(ui_mixed["status"]), str(ui_mixed.get("status")))
    check("mixed markdown chapter", result["mixedMarkdown"] is True)

    # ---- v0.6: slope CI, random-slope comparison, forest plot
    slope_rows = {row[0]: row for row in result["slopeCi"]["rows"]}
    for subject_id, (slope, se, low, high, df, p) in EXPECTED_SLOPE_CI.items():
        row = slope_rows.get(subject_id)
        check(f"slope ci row {subject_id}", row is not None, str(list(slope_rows)))
        if row is None:
            continue
        close(f"{subject_id} slope", row[1], slope)
        close(f"{subject_id} slope se", row[2], se, rel=1e-6, abs_tol=1e-7)
        close(f"{subject_id} slope ci low", row[3], low, rel=1e-6, abs_tol=1e-6)
        close(f"{subject_id} slope ci high", row[4], high, rel=1e-6, abs_tol=1e-6)
        check(f"{subject_id} df", row[6] == df, str(row[6]))
        check(f"{subject_id} slope p", row[5] is not None and abs(row[5] - p) <= 5e-4, str(row[5]))
    check("slope ci summary", result["slopeCi"]["summary"]["n_ci_excludes_zero"] == 0,
          str(result["slopeCi"]["summary"]))

    random_slope = result["randomSlope"]
    expected_rs = EXPECTED_RANDOM_SLOPE
    check("random slope available", random_slope["available"] is True, str(random_slope))
    close("random slope ri beta", random_slope["riBeta"], expected_rs["ri_beta"])
    close("random slope rs beta", random_slope["rsBeta"], expected_rs["rs_beta"], rel=1e-5, abs_tol=1e-6)
    close("random slope rs se", random_slope["rsSe"], expected_rs["rs_se"], rel=1e-5, abs_tol=1e-6)
    close("random slope lrt", random_slope["lrt"]["statistic"], expected_rs["lrt"], rel=1e-6, abs_tol=1e-6)
    close("random slope lrt p", random_slope["lrt"]["p_value"], expected_rs["lrt_p"], rel=1e-5, abs_tol=1e-6)
    close("random slope naive p", random_slope["lrt"]["p_value_naive_df2"], expected_rs["lrt_p_naive"], rel=1e-5, abs_tol=1e-6)
    close("random slope aic delta", random_slope["aic"]["delta"], expected_rs["aic_delta"], rel=1e-5, abs_tol=1e-5)
    close("random slope var slope", random_slope["covariance"]["var_slope"], expected_rs["var_slope"], rel=1e-4, abs_tol=1e-4)
    close("random slope corr", random_slope["covariance"]["corr_intercept_slope"], expected_rs["corr"], rel=1e-4, abs_tol=1e-5)
    check("random slope prefers intercept", random_slope["preferred"] == "random_intercept", str(random_slope["preferred"]))
    check("random slope refuses a factor",
          result["randomSlopeRefused"]["available"] is False and "연속" in str(result["randomSlopeRefused"]["reason"]),
          str(result["randomSlopeRefused"]))

    forest = result["forest"]
    check("forest items", forest["items"] == 4, str(forest))
    check("forest svg", forest["isSvg"] and forest["bytes"] > 1200, str(forest["bytes"]))
    check("forest texts and marks", forest["textCount"] >= 6 and forest["hasCircle"] and forest["hasErrorBar"], str(forest))
    ui_forest = result["uiForest"]
    check("UI forest svg", ui_forest["svg"] is True, str(ui_forest))
    check("UI model comparison", ui_forest["compare"] is True and ui_forest["compareRows"] == 7, str(ui_forest))
    cohort_rs = result["cohortRandomSlope"]
    check("cohort random slope comparisons", cohort_rs["count"] == 6, str(cohort_rs))
    bundle_v06 = result["bundleV06"]
    check("bundle v0.6 random slope", bundle_v06["schema"] == "0.6.0" and bundle_v06["randomSlope"] == 6
          and bundle_v06["slopeCi"] is True and bundle_v06["metaSlope"]["n_tested"] == 6, str(bundle_v06))

    # ---- v0.5: RRI engine and Excel input
    xlsx = result["rriXlsx"]
    check("excel sheet + header found", xlsx["rows"] == 4 and xlsx["headerWarning"], str(xlsx))
    check("excel interval count", xlsx["intervals"] == 1080 and xlsx["used"] == 1075, str(xlsx))
    check("excel artifacts", xlsx["artifacts"] == 5 and xlsx["skipped"] == 0, str(xlsx))
    check("excel unit ms", xlsx["unit"] == "ms", str(xlsx.get("unit")))
    check("csv and xlsx agree", result["rriCsv"]["values"] == xlsx["values"] and result["rriCsv"]["rows"] == 4,
          str(result["rriCsv"]["rows"]))
    if python_values is not None:
        check("python/excel row count", len(python_values) == len(xlsx["values"]),
              f"{len(python_values)} vs {len(xlsx['values'])}")
        for expected, actual in zip(python_values, xlsx["values"]):
            for label, want, got in zip(("rmssd", "sdnn", "pnn50", "hr"), expected[1:5], actual[1:5]):
                ok = want is None and got is None
                if not ok:
                    ok = want is not None and got is not None and abs(float(want) - float(got)) <= 0.011
                check(f"python/js {expected[0]} {label}", ok, f"{got} vs {want}")
            check(f"python/js {expected[0]} conditions", expected[0] == actual[0], f"{actual[0]} vs {expected[0]}")

    unit = result["rriUnit"]
    check("seconds detected", unit["unit"] == "s" and unit["scale"] == 1000, str(unit))
    check("rriMetrics definition", abs(unit["rmssd"] - 15.811388300841896) < 1e-9
          and abs(unit["sdnn"] - 11.40175425099138) < 1e-9 and unit["pnn50"] == 0, str(unit))

    screen = result["rriScreen"]
    check("artifact screen", screen["outOfRange"] == 2 and screen["jump"] == 1 and screen["removed"] == 3, str(screen))
    check("artifact kept values", screen["kept"] == [800, 810, 805, 800, 795], str(screen["kept"]))

    demo = result["rriDemo"]
    check("watch demo epochs", demo["rows"] == 4 and demo["epochSeconds"] == 300 and demo["minIntervals"] == 20, str(demo))
    check("watch demo conditions", demo["conditions"] == ["forest", "urban"], str(demo["conditions"]))
    check("watch demo artifacts", demo["artifacts"] >= 4, str(demo["artifacts"]))
    check("watch demo values", demo["first"] is not None and 5 < demo["first"]["rmssd"] < 80
          and demo["first"]["pnn50"] >= 0, str(demo["first"]))

    ui = result["rriUi"]
    check("RRI panel status", "epoch" in str(ui["status"]), str(ui))
    check("RRI panel kpis and table", ui["kpis"] > 100 and ui["table"], str(ui))
    return failures


def main() -> int:
    ctx = quickjs.Context()
    ctx.eval(DOM_STUB)
    ctx.eval(VENDOR_XLSX)
    ctx.eval(APP)
    from heartmetric_core import loader as py_loader

    python_rri = py_loader.load_excel(WATCH_XLSX)
    python_rows = sorted(python_rri.rri["rows"], key=lambda row: row["timestamp"])
    python_values = [
        [row["condition"], row["rmssd"], row["sdnn"], row["pnn50"], row["mean_hr"],
         row["n_intervals"], row["n_used"], row["artifacts"]]
        for row in python_rows
    ]
    script = (
        CHECK.replace("__COMPAT__", json.dumps(COMPAT_ROWS))
        .replace("__CSV_BP__", json.dumps(json.dumps(CSV_BP)))
        .replace("__CSV_WEAR__", json.dumps(json.dumps(CSV_WEAR)))
        .replace("__CSV_ENV__", json.dumps(json.dumps(CSV_ENV)))
    )
    script = (
        script.replace("__XLSX_BYTES__", json.dumps(list(WATCH_XLSX.read_bytes())))
        .replace("__WATCH_CSV__", json.dumps(WATCH_CSV.read_text(encoding="utf-8-sig")))
    )
    ctx.eval("var PY_RRI = %s;" % json.dumps(python_values))
    raw = ctx.eval(script)
    raw = ctx.eval("JSON.stringify(" + "(" + script + "))") if not isinstance(raw, (dict, list, str)) else raw
    result = raw if isinstance(raw, (dict, list)) else json.loads(raw)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    failures = verify(result, python_values)
    if failures:
        print("\nFAILED CHECKS:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(f"\nall checks passed ({len(result)} sections)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
