"""Provenance: what each number is, how it is computed, and where it stops.

Every metric and statistic HEARTMETRIC reports carries a record here:
the formula, the unit, whether it is **measured**, **derived** or
**exploratory**, the reference it follows, and the boundary beyond which it must
not be read. The web workbench renders the same records in its "지표 정의" panel,
so a reader can audit a figure without opening the source.

Kinds
-----
``measured``
    Recorded by a device and passed through QC unchanged (cuff SBP/DBP, wearable
    HR/HRV, environmental sensor values).
``derived``
    A deterministic arithmetic combination of measured values (MAP, pulse
    pressure, dipping, recovery ratio) — reproducible, but not itself measured.
``exploratory``
    A laboratory summary with chosen weights or reference points (stress index,
    environmental load). It orders a series; it is not a clinical score.

License: MIT · Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University
"""

from __future__ import annotations

from typing import Any, Dict

from . import __version__

#: Reference anchors used by the indices, with their exact provenance.
REFERENCES: Dict[str, str] = {
    "pm25_35": "WHO (2005) Air Quality Guidelines, 24-hour PM2.5 interim target 1 = 35 µg/m³ "
    "(the 2021 guideline value is 15 µg/m³; HEARTMETRIC keeps 35 as an explicitly named interim target)",
    "rmssd_50": "RMSSD ≈ 50 ms as a typical healthy adult nightly average — a descriptive anchor, not a cut-off",
    "hr_55_95": "Resting heart rate span 55–95 bpm used only to place a mean on a 0–1 scale",
    "thermal_22": "22 °C as a thermal-comfort centre with a ±15 °C span — laboratory convention, not a standard",
    "dipping": "Ambulatory BP convention: normal 10–20 %, non-dipper 0–10 %, reverse < 0 %, extreme > 20 %",
    "welch": "Welch, B. L. (1947). The generalization of Student's problem. Biometrika 34:28–35",
    "paired_t": "Student (1908); paired t-test on within-subject differences, df = n − 1",
    "cohens_d": "Cohen, J. (1988). Statistical Power Analysis for the Behavioral Sciences, 2nd ed.",
    "cohens_dz": "Lakens, D. (2013). Calculating and reporting effect sizes. Frontiers in Psychology 4:863",
    "permutation": "Sign-flip randomization test: under H0 the two conditions are exchangeable within a subject",
    "sign_test": "Exact two-sided binomial sign test on the direction of paired differences",
    "wilcoxon": "Wilcoxon, F. (1945). Individual comparisons by ranking methods. Biometrics Bulletin 1:80–83",
    "pearson": "Pearson product-moment correlation; p from t = r·√((n−2)/(1−r²)) with df = n − 2",
    "spearman": "Spearman rank correlation with average ranks for ties; p uses the same t approximation",
    "ols": "Ordinary least squares y = b0 + b1·x; slope tested with t = b1/SE(b1), df = n − 2",
    "mann_whitney": "Mann–Whitney U with tie-corrected normal approximation (two-sided)",
    "benjamini_hochberg": "Benjamini, Y. & Hochberg, Y. (1995). Controlling the false discovery rate: "
    "a practical and powerful approach to multiple testing. Journal of the Royal Statistical Society B 57(1):289–300",
    "holm_bonferroni": "Holm, S. (1979). A simple sequentially rejective multiple test procedure. "
    "Scandinavian Journal of Statistics 6(2):65–70",
    "overnight_morning": "Alignment preset, not a statistic: the anchor is a morning cuff reading and only rows "
    "recorded before it (default 14 h look-back) may join — the shape of an Oura nightly aggregate "
    "(placed at 03:00 of its day) plus a post-waking cuff; Oura API v2 has no blood-pressure endpoint",
    "timeline_gap_map": "Coverage audit of the aligned table: rows written and rows joined per stream and "
    "calendar day, with missing days reported as missing (no interpolation, no shifting, no filling)",
    "laird_ware": "Laird, N. M. & Ware, J. H. (1982). Random-effects models for longitudinal data. "
    "Biometrics 38(4):963–974. DOI 10.2307/2529876",
    "nakagawa_schielzeth": "Nakagawa, S. & Schielzeth, H. (2013). A general and simple method for obtaining R² "
    "from generalized linear mixed-effects models. Methods in Ecology and Evolution 4(2):133–142. "
    "DOI 10.1111/j.2041-210x.2012.00261.x",
    "bates_lme4": "Bates, D., Mächler, M., Bolker, B. & Walker, S. (2015). Fitting linear mixed-effects models "
    "using lme4. Journal of Statistical Software 67(1):1–48. DOI 10.18637/jss.v067.i01",
    "pinheiro_bates": "Pinheiro, J. C. & Bates, D. M. (2000). Mixed-Effects Models in S and S-PLUS. "
    "Springer, New York. DOI 10.1007/b98882 (random-effects covariance structures, REML)",
    "self_liang": "Self, S. G. & Liang, K.-Y. (1987). Asymptotic properties of maximum likelihood estimators "
    "and likelihood ratio tests under nonstandard conditions. Journal of the American Statistical "
    "Association 82(398):605–610. DOI 10.1080/01621459.1987.10478472",
    "stram_lee": "Stram, D. O. & Lee, J. W. (1994). Variance components testing in the longitudinal mixed "
    "effects model. Biometrics 50(4):1171–1177. DOI 10.2307/2533455",
    "efron_tibshirani": "Efron, B. & Tibshirani, R. J. (1993). An Introduction to the Bootstrap. "
    "Chapman & Hall, New York (percentile interval, parametric bootstrap)",
    "task_force_1996": "Task Force of the European Society of Cardiology and the North American Society of "
    "Pacing and Electrophysiology (1996). Heart rate variability: standards of measurement, physiological "
    "interpretation, and clinical use. Circulation 93(5):1043–1065",
    "shaffer_2017": "Shaffer, F. & Ginsberg, J. P. (2017). An Overview of Heart Rate Variability Metrics and "
    "Norms. Frontiers in Public Health 5:258. DOI 10.3389/fpubh.2017.00258",
    "rri_screen": "R-R screening convention used here: a 300–2000 ms plausible window, and a successive change "
    "larger than 20 % of the previous kept interval treated as an artifact candidate (ectopic / missed-beat "
    "screen). It is a laboratory convention for cleaning a series, not a diagnosis",
}

METHODOLOGY: Dict[str, Dict[str, Any]] = {
    # ------------------------------------------------------------ measured
    "sbp": {
        "label": "수축기 혈압 (SBP)",
        "unit": "mmHg",
        "kind": "measured",
        "device": "cuff blood-pressure monitor (Apple Health export, CSV or Excel)",
        "formula": None,
        "reference": None,
        "boundary": "커프 측정이 혈압의 1차 근거입니다. Galaxy Watch의 혈압은 커프 혈압계로 보정(calibration)해야 표시되는 값이므로, 보정된 워치 BP가 파일에 명시된 경우에만 커프와 구분해 함께 읽습니다. Oura Ring은 mmHg 혈압을 제공하지 않습니다.",
    },
    "dbp": {
        "label": "이완기 혈압 (DBP)",
        "unit": "mmHg",
        "kind": "measured",
        "device": "cuff blood-pressure monitor",
        "formula": None,
        "reference": None,
        "boundary": "동일 세션의 SBP와 짝을 이룹니다. SBP ≤ DBP인 모순 쌍은 분석에서 제외하고 QC에 기록합니다.",
    },
    "hr": {
        "label": "심박수 (HR)",
        "unit": "bpm",
        "kind": "measured",
        "device": "wearable (Apple Watch · Galaxy Watch · Oura legacy) or CSV/Excel",
        "formula": None,
        "reference": None,
        "boundary": "기기별 평균 구간이 다릅니다(야간 평균·안정 심박·순간 심박). 어떤 평균인지 파일의 열 이름으로만 판단합니다.",
    },
    "rmssd": {
        "label": "HRV — RMSSD",
        "unit": "ms",
        "kind": "measured",
        "device": "Oura legacy aggregate (average_hrv), Galaxy Watch / Samsung Health or a computed RRI epoch",
        "formula": None,
        "reference": "RMSSD = √(mean of squared successive R-R differences)",
        "boundary": "Apple Health 기본 내보내기는 SDNN을 주로 기록하므로 RMSSD는 RRI 원시 파일이 있을 때만 계산됩니다. Oura의 RMSSD와 Apple의 SDNN은 서로 다른 양이며 변환하지 않습니다.",
    },
    "sdnn": {
        "label": "HRV — SDNN",
        "unit": "ms",
        "kind": "measured",
        "device": "Apple Health (HKQuantityTypeIdentifierHeartRateVariabilitySDNN) or a computed RRI epoch",
        "formula": None,
        "reference": "SDNN = standard deviation of N-N intervals",
        "boundary": "Apple Health가 기록하는 SDNN은 기기가 정한 구간의 요약값이고, RRI에서 계산한 SDNN은 우리가 정한 epoch의 값입니다. 구간이 다르면 같은 이름이라도 다른 수치이므로 함께 비교하지 않습니다.",
    },
    "pnn50": {
        "label": "HRV — pNN50",
        "unit": "%",
        "kind": "measured",
        "device": "Kubios / HRV app report, or a computed RRI epoch",
        "formula": None,
        "reference": "pNN50 = share of successive N-N differences larger than 50 ms",
        "boundary": "기기가 보고한 pNN50과 RRI에서 계산한 pNN50은 정제 규칙과 구간이 다를 수 있습니다. RRI 경로의 값은 50 ms 문턱에 민감하므로 아티팩트 제거 비율과 함께 읽으세요.",
    },
    "temp_c": {
        "label": "기온",
        "unit": "°C",
        "kind": "measured",
        "device": "weather station · portable sensor · CSV",
        "formula": None,
        "reference": None,
        "boundary": "측정 지점의 대표값이며 개인의 실제 노출(체감·옷차림·그늘)과 다를 수 있습니다.",
    },
    "humidity_pct": {
        "label": "상대습도",
        "unit": "%",
        "kind": "measured",
        "device": "weather station · portable sensor",
        "formula": None,
        "reference": None,
        "boundary": "상대습도는 기온에 따라 같은 수분량도 다른 값을 줍니다.",
    },
    "pm25": {
        "label": "초미세먼지 (PM2.5)",
        "unit": "µg/m³",
        "kind": "measured",
        "device": "air-quality station · sensor · CSV",
        "formula": None,
        "reference": REFERENCES["pm25_35"],
        "boundary": "측정소 값은 개인 흡입량이 아닙니다. 24시간 기준값과 순간 측정을 같은 것으로 읽지 않습니다.",
    },
    "pm10": {
        "label": "미세먼지 (PM10)",
        "unit": "µg/m³",
        "kind": "measured",
        "device": "air-quality station · sensor",
        "formula": None,
        "reference": None,
        "boundary": "PM10과 PM2.5는 다른 입자 크기 구간입니다.",
    },
    "green_index": {
        "label": "녹지지수",
        "unit": "0–1",
        "kind": "measured",
        "device": "NDVI-like greenery index from a map/sensor source",
        "formula": None,
        "reference": None,
        "boundary": "0–1로 정규화된 지수이며 0–100 스케일 파일은 자동으로 1/100 합니다. 측정 반경이 파일마다 다를 수 있습니다.",
    },
    "forest": {
        "label": "산림 여부",
        "unit": "0 / 1",
        "kind": "measured",
        "device": "protocol label",
        "formula": None,
        "reference": None,
        "boundary": "프로토콜 라벨이며 실제 수관 피복률이 아닙니다.",
    },
    "steps": {
        "label": "걸음 수",
        "unit": "count",
        "kind": "measured",
        "device": "wearable / phone",
        "formula": None,
        "reference": None,
        "boundary": "활동량 보정 변수로만 쓰이며 심혈관 지표가 아닙니다.",
    },
    "rri": {
        "label": "R-R 간격 원시값 (RRI / IBI)",
        "unit": "ms (파일이 초 단위면 ×1000)",
        "kind": "measured",
        "device": "Apple Watch beat-to-beat 내보내기 · Samsung Health / Galaxy Watch · Polar H10 · "
        "Garmin · Movesense · Kubios",
        "formula": None,
        "reference": REFERENCES["task_force_1996"],
        "boundary": "박동 사이 간격의 원시값입니다. 앱이 보여주는 HRV 요약(예: Apple 건강의 SDNN)과는 다른 층위이고, 원시 파일이 있을 때만 RMSSD·SDNN·pNN50을 여기서 직접 계산합니다. 기기가 간격을 버리고 평균만 저장했다면 이 값은 존재하지 않습니다.",
    },
    # ------------------------------------------------------------- derived
    "rri_unit": {
        "label": "RRI 단위 자동 감지",
        "unit": "s → ms (×1000) 또는 ms",
        "kind": "derived",
        "device": None,
        "formula": "median(RRI) < 10 → 초로 보고 ×1000; 그 외는 ms (사람의 박동 간격은 0.4–2.0 s)",
        "reference": None,
        "boundary": "중앙값 하나로 정하는 규칙입니다. 감지된 단위와 배율은 경고와 번들에 기록되며, 파일에 단위 열이 있으면 그 표기를 우선 확인하세요.",
    },
    "rri_artifact_filter": {
        "label": "RRI 아티팩트 정제",
        "unit": "ms · %",
        "kind": "derived",
        "device": None,
        "formula": "300 ms 미만 또는 2000 ms 초과 제거 · 직전 유지 간격 대비 20% 초과 변화는 아티팩트 후보로 제외 · "
        "제거 비율 artifact_pct = 제거 수 / 전체 간격 수 × 100",
        "reference": REFERENCES["rri_screen"],
        "boundary": "생리적으로 불가능한 값과 이소성·누락 박동을 거르는 규칙입니다. 제거된 간격은 RMSSD·pNN50의 연속 차분에 쓰지 않아 인위적인 큰 차이를 만들지 않습니다. 제거 비율이 높은 epoch는 그 자체로 신호 품질 경고이며, 값을 보간해 채우지 않습니다.",
    },
    "rmssd_from_rri": {
        "label": "HRV — RMSSD (RRI에서 산출)",
        "unit": "ms",
        "kind": "derived",
        "device": None,
        "formula": "RMSSD = √(mean(ΔNN²)) · ΔNN은 인접하게 유지된 NN 간격의 차이만 사용",
        "reference": f"{REFERENCES['task_force_1996']} · {REFERENCES['shaffer_2017']}",
        "boundary": "박동 단위 원시값에서만 계산되는 파생 지표입니다. epoch 길이가 짧거나(수십 초) 유효 간격이 적으면 값이 불안정하므로 최소 간격 수를 두고 그 미만 epoch는 건너뜁니다.",
    },
    "sdnn_from_rri": {
        "label": "HRV — SDNN (RRI에서 산출)",
        "unit": "ms",
        "kind": "derived",
        "device": None,
        "formula": "SDNN = 표준편차(NN), ddof = 1",
        "reference": REFERENCES["task_force_1996"],
        "boundary": "SDNN은 기록 구간 길이에 따라 커지므로 epoch 길이가 다른 값과 직접 비교하지 않습니다. Apple Health가 기기에서 계산한 SDNN과도 구간이 달라 같은 수치로 읽지 않습니다.",
    },
    "pnn50_from_rri": {
        "label": "HRV — pNN50 (RRI에서 산출)",
        "unit": "%",
        "kind": "derived",
        "device": None,
        "formula": "pNN50 = |ΔNN| > 50 ms 인 인접 차분의 비율 × 100",
        "reference": REFERENCES["task_force_1996"],
        "boundary": "50 ms라는 고정 문턱에 의존하는 지표라, 아티팩트가 남아 있으면 크게 흔들립니다. 정제 후에도 제거 비율이 높은 epoch의 pNN50은 신뢰하지 마세요.",
    },
    "hr_from_rri": {
        "label": "평균 심박수 (RRI에서 산출)",
        "unit": "bpm",
        "kind": "derived",
        "device": None,
        "formula": "mean HR = 60000 / mean(NN)",
        "reference": None,
        "boundary": "간격 평균의 역수이므로 간격 평균과 같은 epoch에서만 유효합니다. 워치가 보고하는 순간 심박·안정 심박과는 다른 평균입니다.",
    },
    "rri_epoch": {
        "label": "RRI epoch 집계",
        "unit": "epoch (기본 300초)",
        "kind": "derived",
        "device": None,
        "formula": "첫 박동을 기준으로 epoch = floor((t − t0) / 300 s) · 타임스탬프가 없으면 RRI 누적합으로 상대 시간축을 만들어 같은 규칙 적용 · "
        "유효 간격 min_intervals(기본 20) 미만 epoch는 제외하고 사유를 기록",
        "reference": REFERENCES["shaffer_2017"],
        "boundary": "집계 창은 우리가 고른 값입니다. 5분 표준 단문기록(short-term) 관례를 기본으로 두었지만, 수면·운동 구간을 나누려면 같은 파일을 다른 epoch로 다시 집계해 비교해야 합니다.",
    },
    "map": {
        "label": "평균동맥압 (MAP)",
        "unit": "mmHg",
        "kind": "derived",
        "device": None,
        "formula": "MAP = DBP + (SBP − DBP) / 3",
        "reference": "Standard approximation of mean arterial pressure over the cardiac cycle",
        "boundary": "근사식입니다. 실제 MAP는 동맥압 파형의 적분이며, 이 값은 SBP/DBP 두 점에서 계산한 추정치입니다.",
    },
    "pp": {
        "label": "맥압 (Pulse pressure)",
        "unit": "mmHg",
        "kind": "derived",
        "device": None,
        "formula": "PP = SBP − DBP",
        "reference": None,
        "boundary": "큰 맥압은 동맥 경직 신호일 수 있으나 이 도구는 진단하지 않습니다. 100 mmHg 초과는 플래그만 남깁니다.",
    },
    "dipping": {
        "label": "야간 하강률",
        "unit": "%",
        "kind": "derived",
        "device": None,
        "formula": "dipping = (day mean − night mean) / day mean × 100",
        "reference": REFERENCES["dipping"],
        "boundary": "야간 창은 기본 22:00–06:00이며 주·야 각 2회 이상이 필요합니다. 수면 시간이 아니라 시계 시간으로 나눕니다.",
    },
    "hrv_recovery": {
        "label": "HRV 회복 지수",
        "unit": "index (100 = no night rise)",
        "kind": "derived",
        "device": None,
        "formula": "index = night RMSSD / day RMSSD × 100",
        "reference": "Night-to-day HRV ratio as a recovery descriptor",
        "boundary": "임상 기준값이 없습니다. 야간 측정이 없으면 그날 첫 측정을 기저로 쓰며 그 사실을 'baseline'에 표기합니다.",
    },
    "bp_load": {
        "label": "혈압 부하 (BP load)",
        "unit": "%",
        "kind": "derived",
        "device": None,
        "formula": "share of readings with SBP ≥ 130 or DBP ≥ 80",
        "reference": "Ambulatory BP load convention (thresholds adjustable in the code)",
        "boundary": "역치 130/80은 코드에서 바꿀 수 있는 관례값이며, 비율은 진단이 아닙니다.",
    },
    "env_load": {
        "label": "환경 부하 (행별)",
        "unit": "0–1",
        "kind": "exploratory",
        "device": None,
        "formula": "mean of available: PM2.5/35 (clamped) · |temp − 22|/15 (clamped) · (1 − green_index)",
        "reference": f"{REFERENCES['pm25_35']} · {REFERENCES['thermal_22']}",
        "boundary": "가중치를 같게 둔 탐색 지표입니다. 혈압·HRV를 포함하지 않아 상관분석에서 순환논리를 피했습니다.",
    },
    "stress_index": {
        "label": "환경 스트레스 지수",
        "unit": "0–100",
        "kind": "exploratory",
        "device": None,
        "formula": "0.30·BP load + 0.25·HRV suppression + 0.20·PM2.5 + 0.15·thermal + 0.10·HR load (missing components dropped, weights renormalized)",
        "reference": f"{REFERENCES['pm25_35']} · {REFERENCES['rmssd_50']} · {REFERENCES['thermal_22']}",
        "boundary": "연구실 요약 지수이며 임상 위험 점수가 아닙니다. 가중치는 선택값이므로 다른 가중치에서는 순위가 달라질 수 있습니다.",
    },
    # ------------------------------------------------------------ statistics
    "welch_t": {
        "label": "Welch t-test (독립표본)",
        "unit": "t, df, p",
        "kind": "derived",
        "device": None,
        "formula": "t = (x̄a − x̄b) / √(s²a/na + s²b/nb), Welch–Satterthwaite df",
        "reference": REFERENCES["welch"],
        "boundary": "두 조건이 서로 다른 관측일 때 씁니다. 같은 사람의 반복 측정에는 대응표본을 쓰세요.",
    },
    "paired_t": {
        "label": "대응표본 t-test",
        "unit": "t, df = n−1, p",
        "kind": "derived",
        "device": None,
        "formula": "t = mean(d) / (SD(d)/√n), d = a − b per subject",
        "reference": REFERENCES["paired_t"],
        "boundary": "subject_id가 양쪽 조건에 모두 있어야 합니다. 없으면 시간 순서 짝짓기로 대체하며 그 사실을 표시합니다.",
    },
    "cohens_d": {
        "label": "Cohen's d",
        "unit": "SD units",
        "kind": "derived",
        "device": None,
        "formula": "d = (x̄a − x̄b) / pooled SD",
        "reference": REFERENCES["cohens_d"],
        "boundary": "0.2/0.5/0.8은 관례적 크기 구간이며 분야·설계에 따라 달라집니다.",
    },
    "cohens_dz": {
        "label": "Cohen's d_z (대응)",
        "unit": "SD units",
        "kind": "derived",
        "device": None,
        "formula": "d_z = mean(a − b) / SD(a − b)",
        "reference": REFERENCES["cohens_dz"],
        "boundary": "대응 설계의 효과크기입니다. 독립표본 d와 같은 숫자 축으로 직접 비교하지 않습니다.",
    },
    "permutation_p": {
        "label": "순열(sign-flip) p",
        "unit": "p",
        "kind": "derived",
        "device": None,
        "formula": "share of 5,000 sign-flipped mean differences ≥ observed |mean difference| (seed 5020)",
        "reference": REFERENCES["permutation"],
        "boundary": "분포 가정이 없는 대안입니다. 몬테카를로 근사이므로 아주 작은 p는 해상도 한계(≈2×10⁻⁴)가 있습니다.",
    },
    "sign_test_p": {
        "label": "부호 검정 p",
        "unit": "p",
        "kind": "derived",
        "device": None,
        "formula": "two-sided binomial test on the number of positive differences",
        "reference": REFERENCES["sign_test"],
        "boundary": "차이의 크기를 무시하고 방향만 봅니다. 차이가 0인 쌍은 제외합니다.",
    },
    "mann_whitney_u": {
        "label": "Mann–Whitney U",
        "unit": "U, p",
        "kind": "derived",
        "device": None,
        "formula": "rank-sum U with tie-corrected normal approximation",
        "reference": REFERENCES["mann_whitney"],
        "boundary": "순위 기반이라 정규성을 가정하지 않지만, 분포 모양이 다르면 '중앙값 차이'로만 읽어야 합니다.",
    },
    "pearson_r": {
        "label": "Pearson r",
        "unit": "−1…1",
        "kind": "derived",
        "device": None,
        "formula": "r = Σ(x−x̄)(y−ȳ) / √(Σ(x−x̄)²·Σ(y−ȳ)²)",
        "reference": REFERENCES["pearson"],
        "boundary": "선형 관계만 봅니다. 시계열 자기상관이 있으면 p값이 실제보다 작아집니다(유효표본 감소).",
    },
    "spearman_rho": {
        "label": "Spearman ρ",
        "unit": "−1…1",
        "kind": "derived",
        "device": None,
        "formula": "Pearson correlation of average ranks",
        "reference": REFERENCES["spearman"],
        "boundary": "단조 관계를 봅니다. 동점이 많으면 ρ가 압축됩니다.",
    },
    "ols_slope": {
        "label": "단순 선형회귀 기울기",
        "unit": "y unit per x unit",
        "kind": "derived",
        "device": None,
        "formula": "b1 = Σ(x−x̄)(y−ȳ)/Σ(x−x̄)², b0 = ȳ − b1·x̄",
        "reference": REFERENCES["ols"],
        "boundary": "관측 범위 밖으로 외삽하지 않습니다. 다중 공변량(활동량·수면·계절)은 보정하지 않습니다.",
    },
    # ------------------------------------------------- v0.3 multiple comparison
    "benjamini_hochberg": {
        "label": "BH-FDR 보정 q-값",
        "unit": "q (adjusted p, 0–1)",
        "kind": "derived",
        "device": None,
        "formula": "오름차순 p_(i)에 대해 q_(i) = min_{j≥i} ( m · p_(j) / j ), 0–1로 절단; q ≤ 0.05면 FDR 5%에서 유의",
        "reference": REFERENCES["benjamini_hochberg"],
        "boundary": "같은 표에서 동시에 검정한 지표 수 m이 기준입니다. 지표를 추가·제거하면 q가 바뀌므로, 표에 없는 지표를 \"검정하지 않은 것\"으로 읽지 마세요. FDR은 거짓 발견의 기대 비율을 통제하며 가족 단위 오류율(FWER)보다 덜 보수적입니다.",
    },
    "holm_bonferroni": {
        "label": "Holm–Bonferroni 보정 p",
        "unit": "p_holm (0–1)",
        "kind": "derived",
        "device": None,
        "formula": "오름차순 p_(i)에 대해 p_holm_(i) = max_{j≤i} min(1, (m − j + 1) · p_(j)); p_holm ≤ 0.05면 FWER 5%에서 유의",
        "reference": REFERENCES["holm_bonferroni"],
        "boundary": "Bonferroni보다 검정력이 높지만 BH-FDR보다 보수적입니다. 두 보정이 다른 결론을 내면 \"보정 방법에 따라 달라진다\"고 보고해야 하며, 유리한 쪽만 골라 쓰지 않습니다.",
    },
    "overnight_morning": {
        "label": "야간 → 아침 커프 결합 (overnight_morning)",
        "unit": "align (n rows, lag minutes)",
        "kind": "derived",
        "device": None,
        "formula": "anchor = 05:00–12:00의 커프 행; 동일 subject_id의 다른 스트림 행 중 0 ≤ (anchor − 관측) ≤ 14시간인 행을 가장 가까운 것부터 역할별 1개씩 결합",
        "reference": REFERENCES["overnight_morning"],
        "boundary": "결합은 열을 나란히 놓는 일이며 값을 옮기거나 보간하지 않습니다. 야간 집계는 실제 수면 구간의 평균이고 03:00에 배치된 값이므로 lag_minutes를 항상 함께 읽으세요. 14시간 밖의 관측은 결합하지 않고 미결합 사유로 남깁니다.",
    },
    # ------------------------------------------------- v0.4 random intercept
    "lmm_random_intercept": {
        "label": "랜덤 절편 선형혼합효과모형",
        "unit": "β, SE, z, p",
        "kind": "derived",
        "device": None,
        "formula": "y_ij = x_ij′β + u_i + e_ij, u_i ~ N(0, σ²_subject), e_ij ~ N(0, σ²_resid); 분산성분은 REML로 추정",
        "reference": f"{REFERENCES['laird_ware']} · {REFERENCES['bates_lme4']}",
        "boundary": "사람마다 하나의 안정된 절편을 가정하는 가장 작은 혼합모형입니다. 조건 효과의 개인차(랜덤 기울기)·조건 간 이월효과·시간 추세는 이 모형이 담지 못하며, v0.6의 `lmm_random_slope`와 비교해 어느 쪽이 이 자료에 맞는지 봅니다. p는 추정된 분산성분을 조건으로 한 Wald z로, 피험자 수가 적으면 반보수적입니다(모수 부트스트랩 옵션 권장). 피험자당 1행뿐이면 랜덤 절편을 식별할 수 없어 모형을 적합하지 않고 사유를 반환합니다.",
    },
    "icc": {
        "label": "급내상관 ICC",
        "unit": "0–1",
        "kind": "derived",
        "device": None,
        "formula": "ICC = σ²_subject / (σ²_subject + σ²_resid)",
        "reference": REFERENCES["laird_ware"],
        "boundary": "전체 분산 중 사람 사이에 고정된 차이가 차지하는 비율입니다. 0에 가까우면 개인 오프셋이 거의 없어 OLS와 비슷해지고, 1에 가까우면 관측이 사실상 사람 수만큼의 정보만 담습니다. 표본이 작으면 ICC 추정 자체가 불안정합니다.",
    },
    "nakagawa_r2": {
        "label": "Nakagawa R² (marginal · conditional)",
        "unit": "0–1",
        "kind": "derived",
        "device": None,
        "formula": "R²m = σ²_fixed / (σ²_fixed + σ²_subject + σ²_resid); R²c = (σ²_fixed + σ²_subject) / (σ²_fixed + σ²_subject + σ²_resid)",
        "reference": REFERENCES["nakagawa_schielzeth"],
        "boundary": "σ²_fixed는 관측별 고정효과 예측값의 분산입니다. 설명된 분산의 비율일 뿐 예측 정확도가 아니며, 조건·노출을 추가하면 자동으로 올라갑니다. 다른 데이터셋의 R²와 직접 비교하지 않습니다.",
    },
    "within_subject_z": {
        "label": "피험자 내 Z-score · 기준 Δ",
        "unit": "SD units · Δ in outcome unit",
        "kind": "derived",
        "device": None,
        "formula": "z_ij = (y_ij − ȳ_i) / SD_i; Δ_i = ȳ_i(condition) − ȳ_i(baseline)",
        "reference": "Within-person standardization (removes the person-level offset)",
        "boundary": "각 사람의 평균과 SD로 나누므로 사람 사이 차이는 제거되지만, 관측 수가 적은 사람의 SD는 불안정합니다. 기준 Δ는 지정한 기준 조건(기본 urban)의 그 사람 평균 대비이며 전체 평균 대비가 아닙니다. 1회만 측정된 사람은 z가 없습니다(NaN).",
    },
    "subject_slopes": {
        "label": "피험자별 민감도 기울기",
        "unit": "outcome unit per predictor unit",
        "kind": "exploratory",
        "device": None,
        "formula": "사람 i의 OLS 기울기 b_i = Σ(x−x̄_i)(y−ȳ_i)/Σ(x−x̄_i)², n_i ≥ 3 · r_i = 상관 · "
        "SE_i = √(SSE_i/(n_i−2)/Sxx_i) · 95% CI = b_i ± t(0.975, n_i−2)·SE_i",
        "reference": REFERENCES["ols"],
        "boundary": "한 사람 안의 기울기이며 사람 사이 차이를 제거한 탐색 지표입니다. 노출을 늘리면 그 사람의 "
        "결과가 얼마나 변하는지를 인과적으로 말하지 않습니다. high/low는 중앙값 기준의 서술적 분할이며 "
        "민감군의 임상 정의가 아닙니다. 각 사람의 구간은 그 사람 잔차에서 나온 것이라 관측이 적은 사람은 "
        "매우 넓고, 구간이 0을 포함한다는 것은 '이 사람의 기울기가 0이다'가 아니라 이 자료로는 0과 "
        "구분되지 않는다는 뜻입니다.",
    },
    "subject_slope_ci": {
        "label": "피험자별 기울기 95% 신뢰구간",
        "unit": "outcome unit per predictor unit",
        "kind": "derived",
        "device": None,
        "formula": "b_i ± t(1−α/2, n_i−2) · SE(b_i), SE(b_i) = √(SSE_i/(n_i−2) / Sxx_i), α = 0.05",
        "reference": f"{REFERENCES['ols']} · Student (1908)",
        "boundary": "사람 한 명의 기울기에 대한 구간입니다. 여러 사람의 구간을 나란히 그린 포레스트 플롯에서 "
        "겹침은 '차이가 없다'는 검정이 아니며, 사람 사이 기울기 차이의 검정은 랜덤 기울기 모형(LRT)이 "
        "담당합니다. 잔차 정규성·등분산 가정 위에 서 있고, n_i−2가 작으면 t 구간이 넓게 나옵니다.",
    },
    "lmm_random_slope": {
        "label": "랜덤 기울기 선형혼합효과모형",
        "unit": "β, SE, z, p · 분산성분 2×2",
        "kind": "derived",
        "device": None,
        "formula": "y_ij = x_ij′β + u_0i + u_1i·x_ij + e_ij, (u_0i, u_1i)′ ~ N(0, D), e_ij ~ N(0, σ²_resid); "
        "D는 3모수(절편 분산·기울기 분산·공분산) 비구조 행렬, REML로 추정(Cholesky 재모수화 + Nelder–Mead)",
        "reference": f"{REFERENCES['laird_ware']} · {REFERENCES['pinheiro_bates']} · {REFERENCES['bates_lme4']}",
        "boundary": "피험자마다 노출 기울기가 다르다고 가정하는 모형입니다. 기울기 분산은 피험자 수와 피험자 "
        "안 노출 변화 범위가 작으면 식별되지 않아 추정이 경계(기울기 분산 0, |상관| 1)에 붙는데, 그때는 "
        "특이점으로 보고하고 랜덤 절편 모형으로 돌아갑니다. 연속 예측변수에만 적합하며(조건 같은 범주형은 "
        "랜덤 기울기 대상이 아님), 모형 적합이 '사람마다 효과가 다르다'는 인과적 증거는 아닙니다.",
    },
    "lmm_lrt_aic_bic": {
        "label": "모형 비교 — LRT · AIC · BIC",
        "unit": "2Δℓ, p · AIC/BIC 차이",
        "kind": "derived",
        "device": None,
        "formula": "2Δℓ = 2(ℓ_RS − ℓ_RI) (REML 우도); p = ½χ²₁ + ½χ²₂ 혼합분포 상측확률(경계 검정), χ²₂ 기준 p 병기 · "
        "AIC = −2ℓ + 2k, BIC = −2ℓ + k·ln(n−p), k = 2(랜덤 절편)/4(랜덤 기울기) 분산·공분산 모수 수",
        "reference": f"{REFERENCES['self_liang']} · {REFERENCES['stram_lee']} · {REFERENCES['pinheiro_bates']}",
        "boundary": "귀무가설(H0: 기울기 분산 0)이 모수 공간의 경계에 있어 가능도비 검정통계량이 χ²로 바로 "
        "따르지 않으므로 ½χ²₁+½χ²₂ 혼합분포를 썼습니다. 이 보정도 근사이며, 피험자 수가 적으면 p가 실제보다 "
        "작게 나오기 쉽습니다. AIC/BIC는 고정효과가 같은 두 모형의 REML 우도로 계산했으므로 고정효과가 다른 "
        "모형끼리 비교하지 마세요. 정보기준 차이는 2~4 정도면 근소하며, 유의성 하나로 모형을 고르지 않습니다.",
    },
    "parametric_bootstrap_ci": {
        "label": "모수 부트스트랩 신뢰구간 · p",
        "unit": "β 단위 · p",
        "kind": "derived",
        "device": None,
        "formula": "적합모형에서 y* = Xβ̂ + Zu + e (u ~ N(0, D̂), e ~ N(0, σ̂²_resid))를 B회 생성·재적합한 β*의 "
        "백분위 구간(2.5·97.5%) · p는 β_term = 0으로 고정한 귀무 시뮬레이션에서 |β*| ≥ |β̂| 비율(+1 보정) · seed 5020 고정",
        "reference": f"{REFERENCES['efron_tibshirani']} · {REFERENCES['laird_ware']}",
        "boundary": "적합된 모형이 참이라는 가정 아래에서만 유효합니다. 모형이 틀렸다면(비선형 관계·이월효과·"
        "누락 공변량) 구간도 틀리므로 Wald z를 대체하지 않고 함께 읽어야 합니다. B가 작으면 p의 해상도가 "
        "1/(B+1)로 제한되고, 수렴하지 않은 재적합은 비율로 따로 보고합니다(숨기지 않음).",
    },
    "forest_plot_figure": {
        "label": "포레스트 플롯 (출판용 그림)",
        "unit": "SVG · PNG 600 dpi",
        "kind": "derived",
        "device": None,
        "formula": "피험자별 기울기 점 + t(n−2) 95% CI 가로막대, 0 기준선, 혼합모형 고정효과 β와 그 95% CI 밴드 · "
        "matplotlib Agg, svg.fonttype=none, svg.hashsalt=heartmetric(같은 번들이면 같은 SVG)",
        "reference": REFERENCES["efron_tibshirani"],
        "boundary": "그림은 표의 값을 그대로 그린 것이며 새로운 추정을 하지 않습니다. 가로막대가 긴 피험자는 "
        "측정이 틀린 것이 아니라 그 사람의 선이 그만큼 덜 알려져 있다는 뜻입니다. 밴드는 평균적인 사람의 "
        "고정효과이고 개인 기울기의 예측구간이 아닙니다.",
    },
    "condition_trajectory_figure": {
        "label": "조건별·피험자별 궤적 그림 (출판용)",
        "unit": "SVG · PNG 600 dpi",
        "kind": "derived",
        "device": None,
        "formula": "지표별 패널: 얇은 선 = 피험자별 시계열(관측 시작 기준 경과일), 굵은 선 = 조건별 일 평균(프로토콜 "
        "공백은 선을 끊음) · matplotlib Agg, SVG 텍스트 유지",
        "reference": None,
        "boundary": "결측일은 보간하지 않고 비워 둡니다. 조건 평균은 그날 그 조건을 측정한 사람들의 평균이라 "
        "날마다 구성원이 다를 수 있고, 그래서 일별 평균의 변동을 개인 변화로 읽으면 안 됩니다. 그림은 "
        "탐색용이며 조건 효과의 검정은 대응비교·혼합모형 쪽에 있습니다.",
    },
    "timeline_gap_map": {
        "label": "스트림 타임라인 갭 맵",
        "unit": "date × stream cell",
        "kind": "derived",
        "device": None,
        "formula": "cell.status = matched(모든 행 결합) · partial(일부 결합) · unmatched(행은 있으나 미결합) · missing(그날 관측 없음); span은 전체 관측의 첫날–마지막날",
        "reference": REFERENCES["timeline_gap_map"],
        "boundary": "관측이 없는 칸은 결측이며 보간·대체하지 않습니다. 스트림마다 관측 기간이 다르면 앞뒤 칸이 missing으로 보이는 것은 정상이며, 그 자체가 \"그 날 그 스트림이 없었다\"는 정보입니다.",
    },
}


def methodology() -> Dict[str, Any]:
    """The provenance block embedded in every exported bundle."""
    return {
        "version": __version__,
        "note": "measured = recorded by a device; derived = arithmetic on measured values; "
        "exploratory = laboratory summary with chosen weights. None of these is a diagnosis.",
        "references": dict(REFERENCES),
        "indicators": {key: dict(value) for key, value in METHODOLOGY.items()},
    }


def indicator(key: str) -> Dict[str, Any]:
    """One indicator's record (empty dict when the key is unknown)."""
    return dict(METHODOLOGY.get(key, {}))
