/* =============================================================================
   HEARTMETRIC — browser workbench · v0.6.0
   Clean-room, MIT · FEI · HEL Lab, Gyeongsang National University
   -----------------------------------------------------------------------------
   Everything here runs locally in the browser. No network calls, no uploads.
   The definitions mirror heartmetric_core (Python) so both produce the same
   numbers from the same file and the same tolerance:

     loader   → parseDelimited / mapHeaders / standardize / parseTime
                / parseWorkbook (SheetJS: .xlsx · .xlsm · .xls)
     rri      → findRriColumn / detectRriUnit / filterRriArtifacts / rriMetrics
                / aggregateRri (beats → 5-minute epochs → RMSSD · SDNN · pNN50 · HR)
     cleaner  → cleanRows
     metrics  → addDerived / environmentalLoad / dipping / hrvRecovery / stressIndex
     align    → alignStreams (greedy nearest match, daily aggregation,
                overnight_morning: morning cuff anchor + one-sided night look-back)
                + buildTimelineGapMap (date × stream matched/partial/unmatched/missing)
     stats    → welch / pairedT / cohensDz / permutationP / signTest / subjectPairs
                + benjaminiHochberg / holmBonferroni (one family per table)
     corr     → pearson / spearman / olsRegression
     export   → buildBundle (schema 0.6.0) / markdownReport / cleaned CSV

   The demonstration series is generated in this file (100 % synthetic).
   ========================================================================== */
(() => {
  'use strict';

  const VERSION = '0.6.0';
  const SCHEMA_VERSION = '0.6.0';
  const NIGHT = { start: 22, end: 6 };
  const OVERNIGHT_LOOKBACK_HOURS = 14;
  const MORNING_WINDOW = [5, 12];
  const MATCH_LOG_LIMIT = 500;

  const $ = (id) => document.getElementById(id);
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  /* ---------------------------------------------------------------- utils */
  const num = (v) => {
    if (v === null || v === undefined) return NaN;
    if (typeof v === 'number') return Number.isFinite(v) ? v : NaN;
    const s = String(v).trim().replace(/,/g, '').replace(/\s/g, '');
    if (!s || s === '-' || s.toLowerCase() === 'nan' || s.toLowerCase() === 'null') return NaN;
    const n = Number(s);
    return Number.isFinite(n) ? n : NaN;
  };
  const fmt = (v, digits = 1) => {
    if (v === null || v === undefined || !Number.isFinite(v)) return '—';
    if (Math.abs(v) >= 1000) return Math.round(v).toLocaleString('ko-KR');
    return Number(v).toFixed(digits);
  };
  const pctText = (v, digits = 1) => (Number.isFinite(v) ? `${v >= 0 ? '+' : ''}${v.toFixed(digits)}%` : '—');
  const mean = (arr) => (arr.length ? arr.reduce((s, v) => s + v, 0) / arr.length : NaN);
  const sd = (arr) => {
    if (arr.length < 2) return 0;
    const m = mean(arr);
    return Math.sqrt(arr.reduce((s, v) => s + (v - m) ** 2, 0) / (arr.length - 1));
  };
  const values = (rows, key) => rows.map((r) => r[key]).filter((v) => Number.isFinite(v));
  const round = (value, digits = 3) => {
    if (!Number.isFinite(value)) return null;
    const factor = 10 ** digits;
    return Math.round(value * factor) / factor;
  };

  const pad = (n) => String(n).padStart(2, '0');
  const toDate = (v) => (v instanceof Date && !isNaN(v) ? v : null);
  const fmtDate = (d) => (toDate(d) ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` : '—');
  const fmtStamp = (d) => (toDate(d) ? `${fmtDate(d)} ${pad(d.getHours())}:${pad(d.getMinutes())}` : '—');
  const fmtShort = (d) => (toDate(d) ? `${pad(d.getMonth() + 1)}.${pad(d.getDate())}` : '—');
  const dayKey = (d) => (toDate(d) ? fmtDate(d) : '');

  const fmtP = (p) => {
    if (!Number.isFinite(p)) return '—';
    if (p < 0.0001) return '<0.0001';
    if (p < 0.001) return p.toFixed(4);
    return p.toFixed(3);
  };

  let toastTimer = null;
  function toast(message) {
    const el = $('toast');
    if (!el) return;
    el.textContent = message;
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 3000);
  }

  const escapeHtml = (value) => String(value === null || value === undefined ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

  /* ------------------------------------------------------------- randomness */
  function mulberry32(seed) {
    let a = seed >>> 0;
    return function () {
      a |= 0;
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function makeRng(seed) {
    const uniform = mulberry32(seed);
    return {
      uniform,
      normal(mu = 0, sigma = 1) {
        const u = Math.max(1e-9, uniform());
        const v = uniform();
        return mu + sigma * Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
      },
    };
  }

  /* ---------------------------------------------------------------- schema */
  const SUBJECT = 'subject_id';
  const METRIC_COLUMNS = [
    'sbp', 'dbp', 'hr', 'rmssd', 'sdnn', 'pnn50', 'temp_c', 'humidity_pct',
    'pm25', 'pm10', 'green_index', 'forest', 'steps',
  ];
  const STANDARD_COLUMNS = ['timestamp', SUBJECT, 'source', 'condition', ...METRIC_COLUMNS, 'activity', 'flags', 'notes'];
  const DERIVED_COLUMNS = ['map', 'pp', 'env_load'];

  const ALIASES = {
    timestamp: ['timestamp', 'datetime', 'date time', 'date', 'time', 'start', 'startdate', 'start date',
      'starttime', 'enddate', 'recordedat', 'recorded at', 'measuredat', 'measurement time', 'day',
      'summarydate', 'bedtime start', 'bedtime_start', '측정일', '측정시각', '일시', '날짜', '시간', '측정일시'],
    subject_id: ['subject id', 'subject', 'subjectid', 'participant', 'participant id', 'participantid',
      'participant code', 'person id', 'person', 'record id', 'user id', 'userid',
      '피험자', '피험자id', '피험자번호', '대상자', '대상자id', '참가자', '참가자id', '연구대상'],
    source: ['source', 'device', 'app', 'vendor', '출처', '기기'],
    condition: ['condition', 'group', 'phase', 'condition name', 'segment', 'protocol', 'intervention',
      'activity type', '환경', '조건', '구간', '그룹'],
    sbp: ['sbp', 'systolic', 'systolic bp', 'systolic blood pressure', 'systolicpressure', 'systolic mmhg',
      'bpx systole', 'highest blood pressure', '수축기', '수축기혈압', '최고혈압'],
    dbp: ['dbp', 'diastolic', 'diastolic bp', 'diastolic blood pressure', 'diastolicpressure', 'diastolic mmhg',
      'bpx diastole', 'lowest blood pressure', '이완기', '이완기혈압', '최저혈압'],
    hr: ['hr', 'heart rate', 'heartrate', 'pulse', 'pulse rate', 'bpm', 'pulse bpm', 'average heart rate',
      'averageheartrate', 'mean heart rate', 'resting heart rate', 'restingheartrate', 'lowest heart rate',
      '심박수', '맥박', '심박', '평균심박수'],
    rmssd: ['rmssd', 'rmssd ms', 'rmssdms', 'hrv', 'hrv ms', 'hrvms', 'average hrv', 'averagehrv', 'hrv rmssd',
      '심박변이도', '에이치알브이'],
    sdnn: ['sdnn', 'sdnn ms', 'sdnnms', 'hrv sdnn', '심박변이도sdnn'],
    pnn50: ['pnn50', 'pnn 50', 'pnn50 pct', 'pnn50 percent', 'pnni50', 'nn50 pct', 'nn50 percent',
      'nn50', 'pnn50%', '심박변이도pnn50'],
    temp_c: ['temp', 'temperature', 'temp c', 'tempc', 'air temp', 'airtemperature', 'ambient temperature',
      '기온', '온도'],
    humidity_pct: ['humidity', 'rh', 'relative humidity', 'humidity pct', '습도'],
    pm25: ['pm25', 'pm2 5', 'pm2.5', 'pm 2.5', 'pm25 ugm3', 'fine dust', '초미세먼지'],
    pm10: ['pm10', 'pm 10', 'pm10 ugm3', '미세먼지'],
    green_index: ['green index', 'greenindex', 'ndvi', 'greenness', 'green ratio', '녹지지수', '녹지율'],
    forest: ['forest', 'forest flag', 'is forest', 'forestflag', 'canopy', 'canopy cover', '산림', '숲', '산림여부'],
    activity: ['activity', 'activity type', 'posture', 'state', '활동', '활동유형', '자세'],
    steps: ['steps', 'step count', 'stepcount', '걸음수', '걸음'],
    flags: ['flags', 'qc', 'quality', 'note', 'notes', '메모', '비고'],
  };

  const METRIC_NAME_ALIASES = ['type', 'metric', 'metric name', 'quantity type', 'quantitytype', 'hk type',
    'hktype', 'variable', 'field', 'item', '측정항목', '항목', '지표'];
  const VALUE_ALIASES = ['value', 'val', 'measurement', 'reading', '값', '측정값', '수치'];
  const METRIC_NAME_MAP = {
    systolic: 'sbp', systolicbloodpressure: 'sbp', sbp: 'sbp',
    hkquantitytypeidentifierbloodpressuresystolic: 'sbp',
    diastolic: 'dbp', diastolicbloodpressure: 'dbp', dbp: 'dbp',
    hkquantitytypeidentifierbloodpressurediastolic: 'dbp',
    heartrate: 'hr', hr: 'hr', pulse: 'hr', hkquantitytypeidentifierheartrate: 'hr',
    restingheartrate: 'hr', hkquantitytypeidentifierrestingheartrate: 'hr',
    heartratevariabilityrmssd: 'rmssd', rmssd: 'rmssd',
    hkquantitytypeidentifierheartratevariabilityrmssd: 'rmssd',
    heartratevariabilitysdnn: 'sdnn', sdnn: 'sdnn',
    hkquantitytypeidentifierheartratevariabilitysdnn: 'sdnn',
    pnn50: 'pnn50', pnni50: 'pnn50', nn50: 'pnn50',
    stepcount: 'steps', steps: 'steps', hkquantitytypeidentifierstepcount: 'steps',
  };

  const CONDITION_VALUES = {
    urban: 'urban', city: 'urban', street: 'urban', 도시: 'urban', 도심: 'urban', 가로: 'urban', 시가지: 'urban',
    forest: 'forest', foresthealing: 'forest', healingforest: 'forest', 숲: 'forest', 산림: 'forest',
    산림치유: 'forest', 치유의숲: 'forest', 숲길: 'forest',
    rest: 'rest', resting: 'rest', baseline: 'rest', 휴식: 'rest', 안정: 'rest', 기저: 'rest',
    indoor: 'indoor', 실내: 'indoor', outdoor: 'outdoor', 야외: 'outdoor',
  };

  const normKey = (name) => String(name == null ? '' : name).trim().toLowerCase()
    .replace(/°c|℃/g, 'c').replace(/[^0-9a-z가-힣]+/g, '');

  const ALIAS_LOOKUP = {};
  Object.entries(ALIASES).forEach(([canonical, list]) => {
    ALIAS_LOOKUP[normKey(canonical)] = canonical;
    list.forEach((alias) => { if (!(normKey(alias) in ALIAS_LOOKUP)) ALIAS_LOOKUP[normKey(alias)] = canonical; });
  });

  const CONDITION_LOOKUP = {};
  Object.entries(CONDITION_VALUES).forEach(([label, code]) => { CONDITION_LOOKUP[normKey(label)] = code; });

  const canonicalColumn = (name) => ALIAS_LOOKUP[normKey(name)] || null;
  const canonicalMetricName = (value) => METRIC_NAME_MAP[normKey(value)] || null;
  function normalizeCondition(value) {
    if (value === null || value === undefined) return null;
    const text = String(value).trim();
    if (!text || /^(nan|none|null|-)$/i.test(text)) return null;
    return CONDITION_LOOKUP[normKey(text)] || text.toLowerCase().replace(/\s+/g, '_');
  }
  function normalizeSubject(value) {
    if (value === null || value === undefined) return null;
    let text = String(value).trim();
    if (!text || /^(nan|none|null|-|<na>)$/i.test(text)) return null;
    if (/^\d+\.0$/.test(text)) text = text.slice(0, -2);
    return text;
  }

  const PHYSIO_RANGES = {
    sbp: [60, 260], dbp: [30, 160], hr: [25, 220], rmssd: [1, 300], sdnn: [1, 400], pnn50: [0, 100],
    temp_c: [-40, 55], humidity_pct: [0, 100], pm25: [0, 1000], pm10: [0, 1500],
    green_index: [0, 1], forest: [0, 1], steps: [0, 100000],
  };

  const METRIC_LABELS = {
    sbp: 'SBP', dbp: 'DBP', map: 'MAP', pp: '맥압', hr: 'HR', rmssd: 'RMSSD', sdnn: 'SDNN', pnn50: 'pNN50',
    pm25: 'PM2.5', pm10: 'PM10', temp_c: '기온', green_index: '녹지', humidity_pct: '습도',
    env_load: '환경부하', forest: '산림', steps: '걸음',
  };

  const KIND_LABELS = { measured: 'measured · 실측', derived: 'derived · 파생', exploratory: 'exploratory · 탐색' };

  /* ----------------------------------------------------------- csv parsing */
  function parseDelimited(text) {
    text = String(text).replace(/^\uFEFF/, '');
    const firstLine = text.split(/\r?\n/, 1)[0] || '';
    const delimiter = firstLine.split('\t').length > firstLine.split(',').length ? '\t' : ',';

    const records = [];
    let field = '';
    let row = [];
    let quoted = false;

    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (quoted) {
        if (ch === '"') {
          if (text[i + 1] === '"') { field += '"'; i += 1; } else { quoted = false; }
        } else {
          field += ch;
        }
        continue;
      }
      if (ch === '"') { quoted = true; continue; }
      if (ch === delimiter) { row.push(field); field = ''; continue; }
      if (ch === '\n' || ch === '\r') {
        if (ch === '\r' && text[i + 1] === '\n') i += 1;
        row.push(field); field = '';
        if (row.some((cell) => cell.trim() !== '')) records.push(row);
        row = [];
        continue;
      }
      field += ch;
    }
    if (field !== '' || row.length) { row.push(field); if (row.some((c) => c.trim() !== '')) records.push(row); }
    if (!records.length) return { headers: [], rows: [] };

    const headers = records[0].map((h) => h.trim());
    const rows = records.slice(1).map((cells) => {
      const object = {};
      headers.forEach((header, index) => { object[header] = cells[index] === undefined ? '' : cells[index]; });
      return object;
    });
    return { headers, rows };
  }

  /* --------------------------------------------------------------- loading */
  function parseTime(value) {
    if (value === null || value === undefined) return null;
    if (value instanceof Date) return isNaN(value) ? null : value;
    const raw = String(value).trim();
    if (!raw) return null;
    if (/^\d{9,13}$/.test(raw)) {
      const n = Number(raw);
      const ms = raw.length >= 12 ? n : n * 1000;
      const d = new Date(ms);
      return isNaN(d) ? null : d;
    }
    const iso = raw.replace(' ', 'T').replace(/\s+(UTC|GMT)$/i, 'Z');
    let d = new Date(iso);
    if (!isNaN(d)) return d;
    d = new Date(raw);
    return isNaN(d) ? null : d;
  }

  function mapHeaders(headers) {
    const mapping = {};
    const unmapped = [];
    headers.forEach((header) => {
      const canonical = canonicalColumn(header);
      if (canonical && !(canonical in mapping)) mapping[canonical] = header;
      else unmapped.push(header);
    });
    return { mapping, unmapped };
  }

  function standardize(record, mapping) {
    const out = {};
    Object.entries(mapping).forEach(([canonical, raw]) => { out[canonical] = record[raw]; });
    STANDARD_COLUMNS.forEach((column) => { if (!(column in out)) out[column] = null; });
    out.timestamp = parseTime(out.timestamp);
    out.subject_id = normalizeSubject(out.subject_id);
    out.condition = normalizeCondition(out.condition);
    METRIC_COLUMNS.forEach((column) => { out[column] = num(out[column]); });
    out.activity = out.activity ? String(out.activity) : null;
    if (!out.source) out.source = 'upload';
    return out;
  }

  function pivotLong(records, headers) {
    const nameHeader = headers.find((h) => METRIC_NAME_ALIASES.map(normKey).includes(normKey(h)));
    const valueHeader = headers.find((h) => VALUE_ALIASES.map(normKey).includes(normKey(h)));
    if (!nameHeader || !valueHeader) return null;
    const usable = records.filter((r) => canonicalMetricName(r[nameHeader]));
    if (!usable.length) return null;

    const timeHeader = headers.find((h) => canonicalColumn(h) === 'timestamp');
    const conditionHeader = headers.find((h) => canonicalColumn(h) === 'condition');
    const subjectHeader = headers.find((h) => canonicalColumn(h) === SUBJECT);
    if (!timeHeader) return null;

    const buckets = new Map();
    usable.forEach((record) => {
      const time = parseTime(record[timeHeader]);
      if (!time) return;
      const subject = subjectHeader ? normalizeSubject(record[subjectHeader]) : null;
      const key = time.toISOString() + '|' + (conditionHeader ? String(record[conditionHeader]) : '') + '|' + (subject || '');
      if (!buckets.has(key)) {
        buckets.set(key, {
          timestamp: time,
          subject_id: subject,
          condition: conditionHeader ? normalizeCondition(record[conditionHeader]) : null,
        });
      }
      const metric = canonicalMetricName(record[nameHeader]);
      const value = num(record[valueHeader]);
      if (Number.isFinite(value)) buckets.get(key)[metric] = value;
    });
    return { rows: [...buckets.values()], pivot: true };
  }

  const applyUnits = (rows, warnings) => {
    const max = (key) => {
      const list = values(rows, key);
      return list.length ? Math.max(...list) : null;
    };
    const sbpMax = max('sbp');
    const dbpMax = max('dbp');
    if (sbpMax !== null && sbpMax > 0 && sbpMax < 40 && (dbpMax === null || dbpMax < 30)) {
      rows.forEach((r) => { r.sbp *= 7.50062; r.dbp *= 7.50062; });
      warnings.push('혈압이 kPa로 보여 mmHg로 변환했습니다 (×7.50062)');
    }
    const tempMax = max('temp_c');
    if (tempMax !== null && tempMax > 60 && tempMax < 130) {
      rows.forEach((r) => { if (Number.isFinite(r.temp_c)) r.temp_c = (r.temp_c - 32) * 5 / 9; });
      warnings.push('기온이 °F로 보여 °C로 변환했습니다');
    }
    ['rmssd', 'sdnn'].forEach((key) => {
      const list = values(rows, key);
      if (list.length && Math.max(...list) <= 1.5 && Math.max(...list) > 0) {
        rows.forEach((r) => { if (Number.isFinite(r[key])) r[key] *= 1000; });
        warnings.push(`${key.toUpperCase()}가 초 단위로 보여 ms로 변환했습니다`);
      }
    });
    const green = values(rows, 'green_index');
    if (green.length && Math.max(...green) > 1 && Math.max(...green) <= 100) {
      rows.forEach((r) => { if (Number.isFinite(r.green_index)) r.green_index /= 100; });
      warnings.push('녹지지수가 0–100 스케일로 보여 0–1로 바꿨습니다');
    }
    return rows;
  };

  function finalizeRows(rows, warnings) {
    const kept = rows.filter((r) => r.timestamp instanceof Date);
    if (kept.length !== rows.length) warnings.push(`${rows.length - kept.length}개 행에 시각이 없어 제외했습니다`);
    kept.sort((a, b) => a.timestamp - b.timestamp);
    return kept;
  }

  function loadJson(text, name, warnings) {
    const payload = JSON.parse(text);
    let records = [];
    if (Array.isArray(payload)) records = payload;
    else if (payload && typeof payload === 'object') {
      const key = ['data', 'records', 'readings', 'measurements', 'items', 'results', 'samples']
        .find((k) => Array.isArray(payload[k]));
      if (key) records = payload[key];
      else records = [payload];
    }
    records = records.filter((r) => r && typeof r === 'object');
    if (!records.length) throw new Error('JSON에서 레코드를 찾지 못했습니다');

    const headers = [...new Set(records.flatMap((r) => Object.keys(r)))];
    const { mapping, unmapped } = mapHeaders(headers);

    const ouraLike = 'average_hrv' in records[0] || 'average_heart_rate' in records[0];
    let rows;
    if (ouraLike) {
      rows = records.map((record) => ({
        timestamp: parseTime(record.bedtime_start || (record.day ? `${record.day} 03:00:00` : null)),
        subject_id: normalizeSubject(record.subject_id || record.subject || record.participant),
        source: 'oura',
        condition: normalizeCondition(record.condition),
        hr: num(record.average_heart_rate !== undefined ? record.average_heart_rate : record.resting_heart_rate),
        rmssd: num(record.average_hrv),
        sdnn: num(record.sdnn),
        pm25: num(record.pm25),
        temp_c: num(record.temp_c),
      }));
      warnings.push('Oura 야간 집계는 해당 day의 03:00으로 배치했습니다 (박동 단위 데이터는 없습니다)');
    } else {
      const pivot = pivotLong(records, headers);
      rows = pivot ? pivot.rows : records.map((record) => standardize(record, mapping));
      if (pivot) warnings.push('긴 형식(측정항목 열)을 표준 열로 피벗했습니다');
    }
    rows.forEach((row) => { row.source = row.source || 'json'; row.flags = row.flags || null; });
    applyUnits(rows, warnings);
    return { rows: finalizeRows(rows, warnings), mapping, unmapped, warnings, source: ouraLike ? 'oura' : 'json' };
  }

  function loadText(text, name) {
    const warnings = [];
    const trimmed = String(text).trim();
    if (/\.xml$/i.test(name || '') || trimmed.startsWith('<')) {
      throw new Error('Apple Health XML은 Python 엔진에서 읽습니다 (README의 load_apple_health_xml). CSV로 내보내 주세요.');
    }
    if (/\.json$/i.test(name || '') || trimmed.startsWith('{') || trimmed.startsWith('[')) {
      return loadJson(trimmed, name, warnings);
    }
    const { headers, rows: records } = parseDelimited(text);
    if (!headers.length) throw new Error('빈 파일이거나 구분자를 찾지 못했습니다');
    if (rriColumnOf(headers)) {
      const loaded = loadRriTable(records, headers, name);
      loaded.warnings = warnings.concat(loaded.warnings || []);
      return loaded;
    }
    const { mapping, unmapped } = mapHeaders(headers);
    const pivot = pivotLong(records, headers);
    let rows;
    if (pivot) {
      rows = pivot.rows;
      warnings.push('긴 형식(측정항목 열)을 표준 열로 피벗했습니다');
    } else {
      rows = records.map((record) => standardize(record, mapping));
    }
    if (!Object.keys(mapping).length && !pivot) {
      throw new Error('헤더를 하나도 해석하지 못했습니다. 열 이름을 확인해 주세요.');
    }
    rows.forEach((row) => {
      row.source = row.source || 'csv';
      row.flags = row.flags || null;
    });
    applyUnits(rows, warnings);
    return { rows: finalizeRows(rows, warnings), mapping, unmapped, warnings, source: 'csv' };
  }

  /* ------------------------------------------------------ R-R interval (RRI) */
  // Beat-to-beat intervals (Apple Watch export, Samsung Health / Galaxy Watch,
  // Polar H10, Garmin, Movesense, Kubios) — the raw material for time-domain HRV.
  // Every rule here mirrors heartmetric_core/rri.py; web_smoke.py checks that the
  // two engines produce the same numbers from the same file.
  const RRI_ALIASES = [
    'rri', 'rri ms', 'rri_ms', 'r-r', 'rr', 'rr ms', 'rr_ms', 'rr interval', 'rr_interval',
    'rr intervals', 'rr_intervals', 'rr interval ms', 'rrinterval', 'rri interval',
    'ibi', 'ibi ms', 'ibi_ms', 'inter beat interval', 'interbeatinterval',
    'nn', 'nn ms', 'nn_ms', 'nni', 'nni ms', 'nni_ms', 'nn interval', 'nn_interval',
    'beat interval', 'beat_interval', 'rr sec', 'rr_sec', 'rri sec', 'rrisec',
    'rr time', 'rrtime', 'interval', 'interval ms',
    '알알간격', '심박간격', '박동간격', '알알', 'rri값',
  ];
  const RRI_ALIAS_KEYS = new Set(RRI_ALIASES.map(normKey));
  const RRI_SCREEN = { min: 300, max: 2000, change: 0.20 };
  const RRI_DEFAULT = { epochSeconds: 300, minIntervals: 20, sessionGapSeconds: 5 };
  const RRI_RELATIVE_BASE = new Date(2000, 0, 1, 0, 0, 0);

  const rriColumnOf = (headers) => headers.find((header) => RRI_ALIAS_KEYS.has(normKey(header))) || null;

  const RRI_GROUPS = [
    ['session_id', ['session', 'session id', 'sessionid', 'record', 'recording', 'recording id', 'segment id', 'set', '시행', '세션']],
    ['activity', ['activity', 'activity type', 'posture', 'state', '활동', '활동유형', '자세']],
    ['condition', ['condition', 'group', 'phase', 'protocol', '환경', '조건', '구간', '그룹']],
    ['subject_id', ['subject id', 'subject', 'participant', 'participant id', 'person id', 'user id', '피험자', '피험자id', '대상자', '참가자']],
  ];

  function rriGroupHeaders(headers) {
    const found = {};
    RRI_GROUPS.forEach(([canonical, aliases]) => {
      const wanted = new Set(aliases.map(normKey));
      const hit = headers.find((header) => wanted.has(normKey(header)));
      if (hit) found[canonical] = hit;
    });
    return found;
  }

  function detectRriUnit(values) {
    const finite = values.filter((v) => Number.isFinite(v)).sort((a, b) => a - b);
    if (!finite.length) return { scale: 1, unit: 'ms', median: NaN };
    const middle = Math.floor(finite.length / 2);
    const median = finite.length % 2
      ? finite[middle]
      : (finite[middle - 1] + finite[middle]) / 2;
    return median < 10
      ? { scale: 1000, unit: 's', median }
      : { scale: 1, unit: 'ms', median };
  }

  function filterRriArtifacts(values, options) {
    const { min, max, change } = { ...RRI_SCREEN, ...(options || {}) };
    const keep = new Array(values.length).fill(false);
    const kept = [];
    let outOfRange = 0;
    let jump = 0;
    let previous = null;
    values.forEach((value, index) => {
      if (!Number.isFinite(value) || value < min || value > max) { outOfRange += 1; return; }
      if (previous !== null && Math.abs(value - previous) / previous > change) { jump += 1; return; }
      kept.push(value);
      keep[index] = true;
      previous = value;
    });
    const removed = outOfRange + jump;
    return {
      values: kept, keep, outOfRange, jump, removed,
      artifactPct: values.length ? Math.round((removed / values.length) * 10000) / 100 : 0,
    };
  }

  function rriMetrics(values, keepMask) {
    const original = values.map((value) => (Number.isFinite(value) ? value : NaN));
    const mark = keepMask || original.map(() => true);
    const kept = original.filter((value, index) => mark[index] && Number.isFinite(value));
    const result = {
      nIntervals: kept.length, nUsed: kept.length, rmssd: null, sdnn: null,
      pnn50: null, meanHr: null, meanNn: null, nDifferences: 0,
    };
    if (!kept.length) return result;
    const meanNn = mean(kept);
    result.meanNn = meanNn;
    result.meanHr = meanNn > 0 ? 60000 / meanNn : null;
    if (kept.length > 2) result.sdnn = sd(kept);
    const diffs = [];
    for (let i = 1; i < original.length; i += 1) {
      if (mark[i] && mark[i - 1] && Number.isFinite(original[i]) && Number.isFinite(original[i - 1])) {
        diffs.push(original[i] - original[i - 1]);
      }
    }
    if (diffs.length) {
      result.rmssd = Math.sqrt(mean(diffs.map((value) => value * value)));
      result.pnn50 = (diffs.filter((value) => Math.abs(value) > 50).length / diffs.length) * 100;
      result.nDifferences = diffs.length;
    }
    return result;
  }

  function splitRriEpochs(times, epochSeconds, sessionGapSeconds) {
    if (!times.length) return [];
    const epochMs = epochSeconds * 1000;
    const gapMs = sessionGapSeconds * 1000;
    const epochs = [];
    let start = times[0];
    let previous = times[0];
    let positions = [0];
    for (let i = 1; i < times.length; i += 1) {
      const stamp = times[i];
      if (stamp - start >= epochMs || stamp - previous > gapMs) {
        epochs.push({ start, positions });
        start = stamp;
        positions = [];
      }
      positions.push(i);
      previous = stamp;
    }
    epochs.push({ start, positions });
    return epochs;
  }

  function aggregateRri(items, options) {
    const { epochSeconds, minIntervals, sessionGapSeconds, source, rriColumn, timeBase } = {
      ...RRI_DEFAULT, source: 'rri', rriColumn: 'RRI', ...(options || {}),
    };
    const warnings = [];
    const usable = items.filter((item) => Number.isFinite(item.value) && item.timestamp instanceof Date);
    if (!usable.length) {
      return {
        rows: [], mapping: {}, unmapped: [], warnings: ['RRI 값과 시각을 가진 행이 없습니다.'],
        source, rri: { available: false, rri_column: rriColumn, intervals: 0, epochs_kept: 0, warnings: ['no usable row'] },
      };
    }
    const detected = detectRriUnit(usable.map((item) => item.value));
    if (detected.unit === 's') {
      warnings.push(`RRI 중앙값 ${detected.median.toFixed(3)} < 10 → 초 단위로 보고 ms로 변환했습니다 (×1000)`);
    } else {
      warnings.push(`RRI를 ms로 읽었습니다 (중앙값 ${detected.median.toFixed(1)} ms)`);
    }
    const scale = detected.scale;

    const keys = ['subject_id', 'condition', 'session', 'activity'];
    const buckets = new Map();
    usable.forEach((item) => {
      const key = keys.map((name) => (item[name] === null || item[name] === undefined ? '' : String(item[name]))).join('|');
      if (!buckets.has(key)) buckets.set(key, []);
      buckets.get(key).push(item);
    });

    let intervals = 0;
    let intervalsUsed = 0;
    let artifacts = 0;
    let skipped = 0;
    let epochIndex = 0;
    const rows = [];
    const epochs = [];

    [...buckets.values()]
      .sort((a, b) => a[0].timestamp - b[0].timestamp)
      .forEach((group) => {
        const sorted = group.slice().sort((a, b) => a.timestamp - b.timestamp);
        const times = sorted.map((item) => item.timestamp);
        const values = sorted.map((item) => item.value * scale);
        splitRriEpochs(times, epochSeconds, sessionGapSeconds).forEach((epoch) => {
          const block = epoch.positions.map((position) => values[position]);
          intervals += block.length;
          const cleaned = filterRriArtifacts(block);
          const metrics = rriMetrics(block, cleaned.keep);
          artifacts += cleaned.removed;
          if (metrics.nUsed < minIntervals) { skipped += 1; return; }
          intervalsUsed += metrics.nUsed;
          const first = sorted[epoch.positions[0]];
          const index = epochIndex;
          epochIndex += 1;
          const notes = `RRI epoch ${Math.round(epochSeconds)}s · intervals ${block.length} → `
            + `${metrics.nUsed} kept · artifacts ${cleaned.removed} (${cleaned.artifactPct}%)`;
          rows.push({
            timestamp: epoch.start,
            subject_id: first.subject_id || null,
            source,
            condition: first.condition || null,
            hr: Number.isFinite(metrics.meanHr) ? round(metrics.meanHr, 2) : NaN,
            rmssd: Number.isFinite(metrics.rmssd) ? round(metrics.rmssd, 2) : NaN,
            sdnn: Number.isFinite(metrics.sdnn) ? round(metrics.sdnn, 2) : NaN,
            pnn50: Number.isFinite(metrics.pnn50) ? round(metrics.pnn50, 2) : NaN,
            activity: first.activity || null,
            flags: 'rri:epoch',
            notes,
          });
          epochs.push({
            timestamp: fmtStamp(epoch.start),
            subject_id: first.subject_id || null,
            condition: first.condition || null,
            session_id: first.session || null,
            epoch: index,
            n_intervals: block.length,
            n_used: metrics.nUsed,
            artifacts: cleaned.removed,
            artifact_pct: cleaned.artifactPct,
            rmssd: Number.isFinite(metrics.rmssd) ? round(metrics.rmssd, 2) : null,
            sdnn: Number.isFinite(metrics.sdnn) ? round(metrics.sdnn, 2) : null,
            pnn50: Number.isFinite(metrics.pnn50) ? round(metrics.pnn50, 2) : null,
            mean_hr: Number.isFinite(metrics.meanHr) ? round(metrics.meanHr, 2) : null,
          });
        });
      });

    if (skipped) warnings.push(`${skipped}개 epoch는 유효 간격이 ${minIntervals}개 미만이라 제외했습니다`);
    if (!rows.length) warnings.push('최소 간격 수를 채운 epoch가 없어 HRV 행을 만들지 못했습니다');
    const summary = {
      available: rows.length > 0,
      rri_column: rriColumn,
      unit: detected.unit,
      unit_scale: scale,
      time_base: timeBase || 'timestamp',
      epoch_seconds: epochSeconds,
      min_intervals: minIntervals,
      session_gap_seconds: sessionGapSeconds,
      intervals,
      intervals_used: intervalsUsed,
      artifacts,
      artifact_pct: intervals ? Math.round((artifacts / intervals) * 10000) / 100 : 0,
      epochs: epochs.length + skipped,
      epochs_kept: epochs.length,
      epochs_skipped: skipped,
      warnings,
      rows: epochs,
    };
    return {
      rows, warnings, source,
      mapping: { [rriColumn]: 'rri' },
      rri: summary,
      epochSeconds, minIntervals,
    };
  }

  function loadRriTable(records, headers, name) {
    const column = rriColumnOf(headers);
    const groups = rriGroupHeaders(headers);
    const timeHeader = headers.find((header) => canonicalColumn(header) === 'timestamp') || null;
    const warnings = [];
    const items = records.map((record) => ({
      value: num(record[column]),
      subject_id: groups.subject_id ? normalizeSubject(record[groups.subject_id]) : null,
      condition: groups.condition ? normalizeCondition(record[groups.condition]) : null,
      session: groups.session_id ? String(record[groups.session_id] || '').trim() || null : null,
      activity: groups.activity ? String(record[groups.activity] || '').trim() || null : null,
      timestamp: timeHeader ? parseTime(record[timeHeader]) : null,
    }));

    let timeBase = 'timestamp';
    if (!timeHeader || items.every((item) => !item.timestamp)) {
      timeBase = 'relative';
      let elapsed = 0;
      items.forEach((item) => {
        item.timestamp = new Date(RRI_RELATIVE_BASE.getTime() + elapsed * 1000);
        elapsed += (Number.isFinite(item.value) ? item.value : 0) / 1000;
      });
      warnings.push(
        `파싱 가능한 시각 열이 없어 RRI 누적합으로 상대 시간축을 만들었습니다 `
        + `(기준 ${fmtStamp(RRI_RELATIVE_BASE)}, epoch 300초)`,
      );
    }

    const result = aggregateRri(items, {
      source: groups.subject_id || groups.condition ? 'rri' : 'watch_rri',
      rriColumn: column,
      timeBase,
    });
    const mapping = { [column]: 'rri' };
    Object.entries(groups).forEach(([canonical, header]) => { mapping[header] = canonical; });
    if (timeHeader) mapping[timeHeader] = 'timestamp';
    return {
      rows: result.rows,
      mapping,
      unmapped: headers.filter((header) => !mapping[header] && !Object.values(groups).includes(header)),
      warnings: warnings.concat(result.warnings),
      source: name && /galaxy|samsung/i.test(name) ? 'galaxy_watch' : 'apple_watch',
      rri: result.rri,
    };
  }

  /* ------------------------------------------------------------ Excel input */
  function workbookSheets(buffer) {
    if (typeof XLSX === 'undefined') {
      throw new Error('엑셀 파서(SheetJS)를 불러오지 못했습니다. 파일을 CSV로 저장해 주세요.');
    }
    const data = buffer instanceof ArrayBuffer ? new Uint8Array(buffer) : buffer;
    const book = XLSX.read(data, { type: 'array', cellDates: true });
    return (book.SheetNames || []).map((sheetName) => ({
      name: sheetName,
      raw: XLSX.utils.sheet_to_json(book.Sheets[sheetName], { header: 1, raw: true, defval: null, blankrows: true }),
    })).filter((sheet) => sheet.raw.length);
  }

  function sheetTable(raw) {
    let bestRow = 0;
    let bestScore = 0;
    raw.slice(0, 30).forEach((row, index) => {
      const cells = row.filter((cell) => cell !== null && cell !== undefined && String(cell).trim() !== '');
      if (cells.length < 2) return;
      const score = cells.filter((cell) => canonicalColumn(cell) || rriColumnOf([cell])).length;
      if (score > bestScore) { bestRow = index; bestScore = score; }
    });
    const headers = (raw[bestRow] || []).map((cell, index) => {
      const text = cell === null || cell === undefined ? '' : String(cell).trim();
      return !text || text.toLowerCase() === 'nan' ? `col${index + 1}` : text;
    });
    const counts = {};
    const unique = headers.map((header) => {
      if (counts[header] !== undefined) { counts[header] += 1; return `${header}_${counts[header]}`; }
      counts[header] = 0;
      return header;
    });
    const records = raw.slice(bestRow + 1)
      .filter((row) => row.some((cell) => cell !== null && cell !== undefined && String(cell).trim() !== ''))
      .map((row) => {
        const object = {};
        unique.forEach((header, index) => {
          const cell = row[index];
          object[header] = cell === undefined || cell === null ? '' : cell;
        });
        return object;
      });
    return { headers: unique, records, headerRow: bestRow };
  }

  function parseWorkbook(buffer, name) {
    const sheets = workbookSheets(buffer).map((sheet) => ({ ...sheet, table: sheetTable(sheet.raw) }));
    if (!sheets.length) throw new Error('워크북에서 읽을 수 있는 시트를 찾지 못했습니다');
    const withRri = sheets.find((sheet) => rriColumnOf(sheet.table.headers));
    const withKnown = sheets.find((sheet) => sheet.table.headers.some((header) => canonicalColumn(header)));
    const chosen = withRri || withKnown || sheets[0];
    const warnings = [];
    if (chosen.table.headerRow > 0) {
      warnings.push(`시트 '${chosen.name}': 머리글을 ${chosen.table.headerRow + 1}행에서 찾았습니다 (위 메타데이터 행은 건너뜀)`);
    }
    const { headers, records } = chosen.table;
    if (!records.length) throw new Error(`시트 '${chosen.name}'에 데이터 행이 없습니다`);
    let loaded;
    if (rriColumnOf(headers)) {
      loaded = loadRriTable(records, headers, name || chosen.name);
    } else {
      const { mapping, unmapped } = mapHeaders(headers);
      const pivot = pivotLong(records, headers);
      const rows = pivot ? pivot.rows : records.map((record) => standardize(record, mapping));
      rows.forEach((row) => {
        row.source = row.source || 'excel';
        row.flags = row.flags || null;
      });
      applyUnits(rows, warnings);
      loaded = { rows: finalizeRows(rows, warnings), mapping, unmapped, warnings, source: 'excel' };
      if (!Object.keys(mapping).length) throw new Error('시트의 열 이름을 하나도 해석하지 못했습니다');
    }
    loaded.warnings = warnings.concat(loaded.warnings || []);
    loaded.format = `excel(${chosen.name})`;
    loaded.sheet = chosen.name;
    loaded.sheets = sheets.map((sheet) => sheet.name);
    return loaded;
  }

  /* --------------------------------------------------------------- cleaning */
  const GAP_HOURS = 12;

  function cleanRows(input) {
    const rowsIn = input.length;
    const warnings = [];
    let rows = input.filter((r) => r.timestamp instanceof Date);

    rows = rows.slice().sort((a, b) => a.timestamp - b.timestamp);

    const signature = (r) => METRIC_COLUMNS.map((k) => (Number.isFinite(r[k]) ? r[k].toFixed(1) : '')).join('|');
    const subjectKey = (r) => r[SUBJECT] || '';
    const seen = new Set();
    let duplicatesRemoved = 0;
    rows = rows.filter((row) => {
      const key = row.timestamp.toISOString() + '|' + subjectKey(row) + '|' + (row.condition || '') + '|' + signature(row);
      if (seen.has(key)) { duplicatesRemoved += 1; return false; }
      seen.add(key);
      return true;
    });

    const lastBySignature = new Map();
    rows = rows.filter((row) => {
      const key = signature(row) + '|' + (row.condition || '') + '|' + subjectKey(row);
      const previous = lastBySignature.get(key);
      const within = previous && Math.abs(row.timestamp - previous) <= 60000;
      lastBySignature.set(key, row.timestamp);
      if (within) { duplicatesRemoved += 1; return false; }
      return true;
    });

    const removed = {};
    const flag = (row, code) => {
      const existing = row.flags ? String(row.flags) : '';
      if (existing.split('|').includes(code)) return;
      row.flags = existing ? `${existing}|${code}` : code;
    };

    Object.entries(PHYSIO_RANGES).forEach(([key, [low, high]]) => {
      rows.forEach((row) => {
        const v = row[key];
        if (!Number.isFinite(v)) return;
        if (v < low || v > high) {
          removed[key] = (removed[key] || 0) + 1;
          flag(row, `${key}_range`);
          row[key] = NaN;
        }
      });
    });

    let inconsistent = 0;
    rows.forEach((row) => {
      if (Number.isFinite(row.sbp) && Number.isFinite(row.dbp) && row.sbp <= row.dbp) {
        inconsistent += 1;
        flag(row, 'sbp_le_dbp');
        row.sbp = NaN;
        row.dbp = NaN;
        return;
      }
      if (Number.isFinite(row.sbp) && Number.isFinite(row.dbp) && row.sbp - row.dbp > 100) {
        flag(row, 'wide_pulse_pressure');
      }
      if (Number.isFinite(row.rmssd) && Number.isFinite(row.sdnn) && row.rmssd > row.sdnn * 1.5) {
        flag(row, 'rmssd_gt_sdnn');
      }
    });

    rows.forEach((row) => {
      if (Number.isFinite(row.forest) && row.forest !== 0 && row.forest !== 1) row.forest = NaN;
    });

    const gaps = [];
    for (let i = 1; i < rows.length; i += 1) {
      if (subjectKey(rows[i]) !== subjectKey(rows[i - 1])) continue;
      const hours = (rows[i].timestamp - rows[i - 1].timestamp) / 3600000;
      if (hours >= GAP_HOURS) gaps.push({ from: fmtStamp(rows[i - 1].timestamp), to: fmtStamp(rows[i].timestamp), hours });
    }
    let maxGap = 0;
    for (let i = 1; i < rows.length; i += 1) {
      if (subjectKey(rows[i]) !== subjectKey(rows[i - 1])) continue;
      maxGap = Math.max(maxGap, (rows[i].timestamp - rows[i - 1].timestamp) / 3600000);
    }

    const missing = {};
    METRIC_COLUMNS.forEach((key) => {
      if (!rows.length) return;
      // Only a column that was recorded at least once has a missing share; a
      // column absent from the file (pnn50 without RRI) is "not measured".
      if (!rows.some((r) => Number.isFinite(r[key]))) return;
      missing[key] = Math.round(rows.filter((r) => !Number.isFinite(r[key])).length / rows.length * 1000) / 10;
    });

    const conditions = {};
    rows.forEach((row) => {
      const key = row.condition || '(unlabelled)';
      conditions[key] = (conditions[key] || 0) + 1;
    });

    const subjects = [...new Set(rows.map((r) => r[SUBJECT]).filter(Boolean))];
    const isQualityFlag = (row) => Boolean(row.flags)
      && String(row.flags).split('|').some((code) => code && !code.startsWith('align'));
    const flagged = rows.filter(isQualityFlag).length;
    const span = rows.length
      ? {
        start: fmtStamp(rows[0].timestamp),
        end: fmtStamp(rows[rows.length - 1].timestamp),
        days: Math.round(((rows[rows.length - 1].timestamp - rows[0].timestamp) / 86400000 + 1e-9) * 10) / 10,
      }
      : null;

    return {
      rows,
      qc: {
        rowsIn, rowsOut: rows.length, duplicatesRemoved, removed, inconsistent,
        missing, gaps, maxGap: Math.round(maxGap * 10) / 10, conditions, subjects, flagged, span, warnings,
      },
    };
  }

  /* ---------------------------------------------------------------- metrics */
  const addDerived = (rows) => rows.map((row) => {
    const out = {
      ...row,
      pp: Number.isFinite(row.sbp) && Number.isFinite(row.dbp) ? row.sbp - row.dbp : NaN,
      map: Number.isFinite(row.sbp) && Number.isFinite(row.dbp) ? row.dbp + (row.sbp - row.dbp) / 3 : NaN,
    };
    out.env_load = environmentalLoad(out);
    return out;
  });

  const REFERENCE = { rmssd: 50, hrLow: 55, hrHigh: 95, pm25: 35, thermalCenter: 22, thermalSpan: 15 };
  const STRESS_WEIGHTS = { bp_load: 0.30, hrv_suppression: 0.25, pm25: 0.20, thermal: 0.15, hr_load: 0.10 };

  function environmentalLoad(row) {
    const parts = [];
    if (Number.isFinite(row.pm25)) parts.push(clamp(row.pm25 / REFERENCE.pm25, 0, 1));
    if (Number.isFinite(row.temp_c)) parts.push(clamp(Math.abs(row.temp_c - REFERENCE.thermalCenter) / REFERENCE.thermalSpan, 0, 1));
    if (Number.isFinite(row.green_index)) parts.push(clamp(1 - row.green_index, 0, 1));
    return parts.length ? mean(parts) : NaN;
  }

  const isNight = (date) => {
    const hour = date.getHours();
    return hour >= NIGHT.start || hour < NIGHT.end;
  };

  function bloodPressureLoad(rows, sbpThreshold = 130, dbpThreshold = 80) {
    const valid = rows.filter((r) => Number.isFinite(r.sbp) || Number.isFinite(r.dbp));
    if (!valid.length) return { n: 0, either: NaN };
    const high = valid.filter((r) => (Number.isFinite(r.sbp) && r.sbp >= sbpThreshold)
      || (Number.isFinite(r.dbp) && r.dbp >= dbpThreshold));
    return { n: valid.length, either: high.length / valid.length * 100 };
  }

  function dipping(rows, metric = 'sbp') {
    const day = rows.filter((r) => !isNight(r.timestamp) && Number.isFinite(r[metric])).map((r) => r[metric]);
    const night = rows.filter((r) => isNight(r.timestamp) && Number.isFinite(r[metric])).map((r) => r[metric]);
    if (day.length < 2 || night.length < 2) {
      return { available: false, reason: `주간 ${day.length}회 · 야간 ${night.length}회 (각 2회 이상 필요)`, nDay: day.length, nNight: night.length };
    }
    const dayMean = mean(day);
    const nightMean = mean(night);
    const value = (dayMean - nightMean) / dayMean * 100;
    let category = 'normal dipping';
    if (value < 0) category = 'reverse dipper';
    else if (value < 10) category = 'non-dipper';
    else if (value > 20) category = 'extreme dipper';
    return { available: true, dayMean, nightMean, value, category, nDay: day.length, nNight: night.length };
  }

  function hrvRecovery(rows, metric = 'rmssd') {
    const finite = rows.filter((r) => Number.isFinite(r[metric]));
    if (!finite.length) return { available: false, reason: 'HRV 값이 없습니다' };
    const night = finite.filter((r) => isNight(r.timestamp)).map((r) => r[metric]);
    const day = finite.filter((r) => !isNight(r.timestamp)).map((r) => r[metric]);
    let resting = night;
    let baseline = '야간';
    if (night.length < 2 || day.length < 2) {
      const byDate = new Map();
      finite.slice().sort((a, b) => a.timestamp - b.timestamp).forEach((row) => {
        const key = dayKey(row.timestamp);
        if (!byDate.has(key)) byDate.set(key, row[metric]);
      });
      resting = [...byDate.values()];
      baseline = '그날 첫 측정';
      if (day.length < 2) return { available: false, reason: '주간 HRV 측정이 부족합니다' };
    }
    const dayValues = day.length >= 2 ? day : finite.map((r) => r[metric]);
    if (resting.length < 2) return { available: false, reason: '기저 HRV 측정이 부족합니다' };
    const restingMean = mean(resting);
    const dayMean = mean(dayValues);
    if (dayMean <= 0) return { available: false, reason: '주간 평균이 0입니다' };
    const index = restingMean / dayMean * 100;
    let band = 'blunted';
    if (index >= 110) band = 'enhanced recovery';
    else if (index >= 95) band = 'maintained';
    return { available: true, index, band, baseline, restingMean, dayMean, nResting: resting.length, nDay: dayValues.length };
  }

  function stressIndex(rows) {
    const components = {};
    const load = bloodPressureLoad(rows);
    if (Number.isFinite(load.either)) components.bp_load = load.either;
    const rmssd = values(rows, 'rmssd');
    if (rmssd.length) components.hrv_suppression = clamp(1 - mean(rmssd) / REFERENCE.rmssd, 0, 1) * 100;
    const pm25 = values(rows, 'pm25');
    if (pm25.length) components.pm25 = clamp(mean(pm25) / REFERENCE.pm25, 0, 1) * 100;
    const temp = values(rows, 'temp_c');
    if (temp.length) components.thermal = clamp(Math.abs(mean(temp) - REFERENCE.thermalCenter) / REFERENCE.thermalSpan, 0, 1) * 100;
    const hr = values(rows, 'hr');
    if (hr.length) components.hr_load = clamp((mean(hr) - REFERENCE.hrLow) / (REFERENCE.hrHigh - REFERENCE.hrLow), 0, 1) * 100;

    const keys = Object.keys(components);
    if (!keys.length) return { available: false, index: NaN, components: {} };
    let total = 0;
    let weighted = 0;
    keys.forEach((key) => { const w = STRESS_WEIGHTS[key] || 0; weighted += components[key] * w; total += w; });
    if (total <= 0) { total = keys.length; weighted = keys.reduce((s, k) => s + components[k], 0); }
    const index = weighted / total;
    let band = 'very high';
    if (index < 25) band = 'low';
    else if (index < 50) band = 'moderate';
    else if (index < 75) band = 'high';
    return { available: true, index, band, components };
  }

  function conditionSummary(rows, metrics) {
    const groups = new Map();
    rows.forEach((row) => {
      const key = row.condition || '(unlabelled)';
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(row);
    });
    return [...groups.entries()].map(([condition, group]) => {
      const summary = { condition, n: group.length };
      metrics.forEach((metric) => {
        const list = values(group, metric);
        summary[metric] = list.length ? mean(list) : NaN;
        summary[`${metric}_n`] = list.length;
      });
      return summary;
    });
  }

  function summarize(rows, hrvMetric) {
    const pick = (key) => values(rows, key);
    const stats = {
      rows: rows.length,
      days: new Set(rows.map((r) => dayKey(r.timestamp))).size,
      subjects: new Set(rows.map((r) => r[SUBJECT]).filter(Boolean)).size,
      sbp: mean(pick('sbp')), dbp: mean(pick('dbp')), map: mean(pick('map')), pp: mean(pick('pp')),
      hr: mean(pick('hr')), rmssd: mean(pick('rmssd')), sdnn: mean(pick('sdnn')),
      pm25: mean(pick('pm25')), temp_c: mean(pick('temp_c')), green_index: mean(pick('green_index')),
      sbpN: pick('sbp').length, rmssdN: pick('rmssd').length,
    };
    stats.load = bloodPressureLoad(rows);
    stats.dipping = dipping(rows, 'sbp');
    stats.recovery = hrvRecovery(rows, hrvMetric);
    stats.stress = stressIndex(rows);
    return stats;
  }

  function dailyTable(rows) {
    const byDate = new Map();
    rows.forEach((row) => {
      const key = dayKey(row.timestamp);
      if (!byDate.has(key)) byDate.set(key, []);
      byDate.get(key).push(row);
    });
    return [...byDate.entries()].map(([date, group]) => {
      const item = { date, n: group.length };
      ['sbp', 'dbp', 'map', 'pp', 'hr', 'rmssd', 'sdnn', 'pm25', 'temp_c', 'green_index'].forEach((key) => {
        const list = values(group, key);
        if (list.length) item[key] = Math.round(mean(list) * 10) / 10;
      });
      const counts = {};
      group.forEach((r) => { const c = r.condition || '(unlabelled)'; counts[c] = (counts[c] || 0) + 1; });
      item.dominant_condition = Object.entries(counts).sort((a, b) => b[1] - a[1])[0][0];
      return item;
    });
  }

  /* ------------------------------------------------------------- statistics */
  function betacf(a, b, x) {
    const MAXIT = 300;
    const EPS = 3e-14;
    const FPMIN = 1e-300;
    const qab = a + b;
    const qap = a + 1;
    const qam = a - 1;
    let c = 1;
    let d = 1 - qab * x / qap;
    if (Math.abs(d) < FPMIN) d = FPMIN;
    d = 1 / d;
    let h = d;
    for (let m = 1; m <= MAXIT; m += 1) {
      const m2 = 2 * m;
      let aa = m * (b - m) * x / ((qam + m2) * (a + m2));
      d = 1 + aa * d;
      if (Math.abs(d) < FPMIN) d = FPMIN;
      c = 1 + aa / c;
      if (Math.abs(c) < FPMIN) c = FPMIN;
      d = 1 / d;
      h *= d * c;
      aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2));
      d = 1 + aa * d;
      if (Math.abs(d) < FPMIN) d = FPMIN;
      c = 1 + aa / c;
      if (Math.abs(c) < FPMIN) c = FPMIN;
      d = 1 / d;
      const delta = d * c;
      h *= delta;
      if (Math.abs(delta - 1) < EPS) break;
    }
    return h;
  }

  function logGamma(z) {
    const cof = [76.18009172947146, -86.50532032941677, 24.01409824083091,
      -1.231739572450155, 0.1208650973866179e-2, -0.5395239384953e-5];
    let x = z;
    let y = z;
    let tmp = x + 5.5;
    tmp -= (x + 0.5) * Math.log(tmp);
    let ser = 1.000000000190015;
    for (let j = 0; j < 6; j += 1) { y += 1; ser += cof[j] / y; }
    return -tmp + Math.log(2.5066282746310005 * ser / x);
  }

  function betainc(a, b, x) {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    const logBeta = logGamma(a + b) - logGamma(a) - logGamma(b);
    const front = Math.exp(logBeta + a * Math.log(x) + b * Math.log(1 - x));
    if (x < (a + 1) / (a + b + 2)) return front * betacf(a, b, x) / a;
    return 1 - front * betacf(b, a, 1 - x) / b;
  }

  function tSf(t, df) {
    if (!(df > 0) || !Number.isFinite(df)) return NaN;
    const x = df / (df + t * t);
    const half = 0.5 * betainc(df / 2, 0.5, x);
    return t >= 0 ? half : 1 - half;
  }

  function tCdf(t, df) { return 1 - tSf(t, df); }

  function tQuantile(q, df) {
    let low = -1e3;
    let high = 1e3;
    for (let i = 0; i < 200; i += 1) {
      const mid = (low + high) / 2;
      if (tCdf(mid, df) < q) low = mid; else high = mid;
      if (high - low < 1e-10) break;
    }
    return (low + high) / 2;
  }

  function cohenD(a, b) {
    if (a.length < 2 || b.length < 2) return NaN;
    const pooled = Math.sqrt(((a.length - 1) * sd(a) ** 2 + (b.length - 1) * sd(b) ** 2) / (a.length + b.length - 2));
    if (!pooled) return NaN;
    return (mean(a) - mean(b)) / pooled;
  }

  function hedgesG(a, b) {
    const d = cohenD(a, b);
    const n = a.length + b.length;
    if (!Number.isFinite(d) || n < 4) return NaN;
    return d * (1 - 3 / (4 * n - 9));
  }

  function cohensDz(a, b) {
    const diffs = [];
    const n = Math.min(a.length, b.length);
    for (let i = 0; i < n; i += 1) {
      if (Number.isFinite(a[i]) && Number.isFinite(b[i])) diffs.push(a[i] - b[i]);
    }
    if (diffs.length < 2) return NaN;
    const spread = sd(diffs);
    if (!spread) return NaN;
    return mean(diffs) / spread;
  }

  function permutationP(a, b, iterations = 5000, seed = 5020) {
    const diffs = [];
    const n = Math.min(a.length, b.length);
    for (let i = 0; i < n; i += 1) {
      if (Number.isFinite(a[i]) && Number.isFinite(b[i])) diffs.push(a[i] - b[i]);
    }
    if (diffs.length < 2) return NaN;
    const observed = Math.abs(mean(diffs));
    const rng = makeRng(seed);
    let hits = 0;
    for (let k = 0; k < iterations; k += 1) {
      let total = 0;
      for (let i = 0; i < diffs.length; i += 1) total += (rng.uniform() < 0.5 ? -1 : 1) * diffs[i];
      if (Math.abs(total / diffs.length) >= observed - 1e-12) hits += 1;
    }
    return (hits + 1) / (iterations + 1);
  }

  function signTestP(a, b) {
    const diffs = [];
    const n = Math.min(a.length, b.length);
    for (let i = 0; i < n; i += 1) {
      if (!Number.isFinite(a[i]) || !Number.isFinite(b[i])) continue;
      const d = a[i] - b[i];
      if (d !== 0) diffs.push(d);
    }
    const m = diffs.length;
    if (!m) return NaN;
    const positive = diffs.filter((d) => d > 0).length;
    const tail = Math.min(positive, m - positive);
    let sum = 0;
    for (let k = 0; k <= tail; k += 1) {
      sum += Math.exp(logGamma(m + 1) - logGamma(k + 1) - logGamma(m - k + 1) - m * Math.LN2);
    }
    return Math.min(1, 2 * sum);
  }

  function effectLabel(d) {
    if (!Number.isFinite(d)) return '—';
    const m = Math.abs(d);
    if (m < 0.2) return 'negligible';
    if (m < 0.5) return 'small';
    if (m < 0.8) return 'medium';
    return 'large';
  }

  function welch(a, b, alpha = 0.05) {
    if (a.length < 2 || b.length < 2) return null;
    const v1 = sd(a) ** 2;
    const v2 = sd(b) ** 2;
    const se = Math.sqrt(v1 / a.length + v2 / b.length);
    const diff = mean(a) - mean(b);
    if (!se) return null;
    const t = diff / se;
    const numerator = (v1 / a.length + v2 / b.length) ** 2;
    const denominator = (v1 / a.length) ** 2 / (a.length - 1) + (v2 / b.length) ** 2 / (b.length - 1);
    const df = denominator > 0 ? numerator / denominator : a.length + b.length - 2;
    const p = 2 * tSf(Math.abs(t), df);
    const crit = tQuantile(1 - alpha / 2, df);
    const d = cohenD(a, b);
    return {
      test: 'welch_t', t, df, p: clamp(p, 0, 1), diff,
      nA: a.length, nB: b.length, meanA: mean(a), meanB: mean(b),
      d, dz: NaN, g: hedgesG(a, b), effect: effectLabel(d), permP: NaN, signP: NaN,
      ciLow: diff - crit * se, ciHigh: diff + crit * se,
    };
  }

  function pairedT(a, b, alpha = 0.05) {
    const n = Math.min(a.length, b.length);
    if (n < 2) return null;
    const diff = [];
    for (let i = 0; i < n; i += 1) diff.push(a[i] - b[i]);
    const md = mean(diff);
    const sdd = sd(diff);
    if (!sdd) return null;
    const se = sdd / Math.sqrt(n);
    const t = md / se;
    const df = n - 1;
    const p = 2 * tSf(Math.abs(t), df);
    const crit = tQuantile(1 - alpha / 2, df);
    const dz = cohensDz(a, b);
    return {
      test: 'paired_t', t, df, p: clamp(p, 0, 1), diff: md,
      nA: n, nB: n, meanA: mean(a), meanB: mean(b),
      d: cohenD(a, b), dz, g: hedgesG(a, b), effect: effectLabel(Number.isFinite(dz) ? dz : cohenD(a, b)),
      permP: permutationP(a, b), signP: signTestP(a, b),
      ciLow: md - crit * se, ciHigh: md + crit * se,
    };
  }

  function subjectPairs(rows, metric, groupA, groupB) {
    const buckets = new Map();
    rows.forEach((row) => {
      if (!row[SUBJECT] || !row.condition) return;
      if (!Number.isFinite(row[metric])) return;
      if (row.condition !== groupA && row.condition !== groupB) return;
      const key = `${row[SUBJECT]}||${row.condition}`;
      if (!buckets.has(key)) buckets.set(key, []);
      buckets.get(key).push(row[metric]);
    });
    const bySubject = new Map();
    buckets.forEach((list, key) => {
      const [subject, condition] = key.split('||');
      if (!bySubject.has(subject)) bySubject.set(subject, {});
      bySubject.get(subject)[condition] = mean(list);
    });
    const a = [];
    const b = [];
    [...bySubject.values()].forEach((entry) => {
      if (Number.isFinite(entry[groupA]) && Number.isFinite(entry[groupB])) {
        a.push(entry[groupA]);
        b.push(entry[groupB]);
      }
    });
    return { a, b, subjects: a.length };
  }

  function countSubjectsInBoth(rows, groupA, groupB) {
    const sets = new Map();
    rows.forEach((row) => {
      if (!row[SUBJECT] || !row.condition) return;
      if (!sets.has(row[SUBJECT])) sets.set(row[SUBJECT], new Set());
      sets.get(row[SUBJECT]).add(row.condition);
    });
    let count = 0;
    sets.forEach((set) => { if (set.has(groupA) && set.has(groupB)) count += 1; });
    return count;
  }

  function compareTable(rows, metrics, groupA, groupB, paired) {
    const out = [];
    if (!groupA || !groupB || groupA === groupB) return { rows: out, mode: 'unpaired', nSubjects: 0, note: '', multiple: { family_size: 0 } };
    const pairedSubjects = paired ? countSubjectsInBoth(rows, groupA, groupB) : 0;
    const mode = !paired ? 'unpaired' : pairedSubjects >= 2 ? 'subject' : 'row';
    const rawP = [];
    let note = '';
    if (paired && mode === 'row') {
      note = pairedSubjects === 1
        ? 'subject_id가 1명뿐이라 시간 순서로 짝지었습니다 (같은 사람의 반복 측정).'
        : 'subject_id가 없어 시간 순서로 짝지었습니다 (subject_id를 넣으면 피험자 단위 대응이 됩니다).';
    }
    metrics.forEach((metric) => {
      let a;
      let b;
      let result;
      if (mode === 'subject') {
        const pairs = subjectPairs(rows, metric, groupA, groupB);
        if (pairs.subjects < 2) return;
        a = pairs.a;
        b = pairs.b;
        result = pairedT(a, b);
      } else {
        a = rows.filter((r) => r.condition === groupA && Number.isFinite(r[metric])).map((r) => r[metric]);
        b = rows.filter((r) => r.condition === groupB && Number.isFinite(r[metric])).map((r) => r[metric]);
        if (a.length < 2 || b.length < 2) return;
        if (paired) {
          const n = Math.min(a.length, b.length);
          a = a.slice(0, n);
          b = b.slice(0, n);
          result = pairedT(a, b);
        } else {
          result = welch(a, b);
        }
      }
      if (!result) return;
      rawP.push(result.p);
      out.push({
        metric,
        meanA: result.meanA,
        meanB: result.meanB,
        diff: result.diff,
        pct: result.meanB ? result.diff / result.meanB * 100 : NaN,
        d: result.d,
        dz: result.dz,
        effect: result.effect,
        p: result.p,
        permP: result.permP,
        signP: result.signP,
        ciLow: result.ciLow,
        ciHigh: result.ciHigh,
        nA: a.length,
        nB: b.length,
        nSubjects: mode === 'subject' ? a.length : null,
        test: result.test,
      });
    });
    // The metrics of one table were tested together, so they are one family:
    // raw p is shown beside the BH-FDR q and the Holm-adjusted p, never instead.
    const qBH = benjaminiHochberg(rawP);
    const pHolm = holmBonferroni(rawP);
    out.forEach((row, index) => {
      row.qBH = qBH[index];
      row.pHolm = pHolm[index];
      row.sigFDR = Number.isFinite(row.qBH) && row.qBH <= 0.05;
      row.sigHolm = Number.isFinite(row.pHolm) && row.pHolm <= 0.05;
    });
    const multiple = multipleComparisonSummary(rawP, out);
    return { rows: out, mode, nSubjects: pairedSubjects, note, multiple };
  }

  /* ------------------------------------------- multiple comparison control */
  function benjaminiHochberg(pValues) {
    const out = new Array(pValues.length).fill(NaN);
    const valid = [];
    pValues.forEach((p, index) => { if (Number.isFinite(p)) valid.push([p, index]); });
    const m = valid.length;
    if (!m) return out;
    valid.sort((a, b) => a[0] - b[0]);
    let running = 1;
    for (let i = m - 1; i >= 0; i -= 1) {
      running = Math.min(running, (valid[i][0] * m) / (i + 1));
      valid[i][2] = clamp(running, 0, 1);
    }
    valid.forEach(([, index, value]) => { out[index] = value; });
    return out;
  }

  function holmBonferroni(pValues) {
    const out = new Array(pValues.length).fill(NaN);
    const valid = [];
    pValues.forEach((p, index) => { if (Number.isFinite(p)) valid.push([p, index]); });
    const m = valid.length;
    if (!m) return out;
    valid.sort((a, b) => a[0] - b[0]);
    let running = 0;
    valid.forEach(([p], i) => {
      running = Math.max(running, p * (m - i));
      valid[i][2] = clamp(running, 0, 1);
    });
    valid.forEach(([, index, value]) => { out[index] = value; });
    return out;
  }

  function multipleComparisonSummary(pValues, rows) {
    const family = pValues.filter((p) => Number.isFinite(p)).length;
    return {
      method: 'benjamini_hochberg',
      family: 'metrics compared between the two conditions of this table',
      family_size: family,
      alpha: 0.05,
      tests_unavailable: pValues.length - family,
      rejected_bh_fdr: rows.filter((row) => row.sigFDR).length,
      rejected_holm_fw: rows.filter((row) => row.sigHolm).length,
    };
  }

  /* ------------------------------------------------------------ correlation */
  function pearsonArrays(xs, ys) {
    const n = xs.length;
    if (n < 3) return { r: NaN, n };
    const mx = mean(xs);
    const my = mean(ys);
    let sxy = 0;
    let sxx = 0;
    let syy = 0;
    for (let i = 0; i < n; i += 1) {
      sxy += (xs[i] - mx) * (ys[i] - my);
      sxx += (xs[i] - mx) ** 2;
      syy += (ys[i] - my) ** 2;
    }
    if (!sxx || !syy) return { r: NaN, n };
    const r = sxy / Math.sqrt(sxx * syy);
    const t = r * Math.sqrt((n - 2) / Math.max(1e-15, 1 - r * r));
    return { r, p: 2 * tSf(Math.abs(t), n - 2), n };
  }

  function rank(valuesIn) {
    const sorted = valuesIn.map((v, i) => [v, i]).sort((a, b) => a[0] - b[0]);
    const ranks = new Array(valuesIn.length);
    let i = 0;
    while (i < sorted.length) {
      let j = i;
      while (j + 1 < sorted.length && sorted[j + 1][0] === sorted[i][0]) j += 1;
      const average = (i + j + 2) / 2;
      for (let k = i; k <= j; k += 1) ranks[sorted[k][1]] = average;
      i = j + 1;
    }
    return ranks;
  }

  function spearmanArrays(xs, ys) {
    if (xs.length < 3) return { rho: NaN, n: xs.length };
    const result = pearsonArrays(rank(xs), rank(ys));
    return { rho: result.r, p: result.p, n: result.n };
  }

  function olsRegression(xs, ys) {
    const n = xs.length;
    if (n < 3) return { slope: NaN, intercept: NaN, p: NaN, r2: NaN, n };
    const mx = mean(xs);
    const my = mean(ys);
    let sxx = 0;
    let sxy = 0;
    for (let i = 0; i < n; i += 1) {
      sxx += (xs[i] - mx) ** 2;
      sxy += (xs[i] - mx) * (ys[i] - my);
    }
    if (!sxx) return { slope: NaN, intercept: NaN, p: NaN, r2: NaN, n };
    const slope = sxy / sxx;
    const intercept = my - slope * mx;
    let sse = 0;
    let sst = 0;
    for (let i = 0; i < n; i += 1) {
      sse += (ys[i] - (intercept + slope * xs[i])) ** 2;
      sst += (ys[i] - my) ** 2;
    }
    const df = n - 2;
    if (df < 1 || sse <= 0) return { slope, intercept, p: NaN, r2: NaN, n };
    const se = Math.sqrt(sse / df / sxx);
    const t = slope / se;
    return { slope, intercept, se, t, p: 2 * tSf(Math.abs(t), df), r2: sst > 0 ? 1 - sse / sst : NaN, n };
  }

  /* ------------------------------------------- v0.4 mixed effects (REML) */
  // Same model as heartmetric_core/mixed.py: outcome ~ predictor + (1 | subject),
  // variance components by REML on a one-dimensional profile of λ = σ²_u/σ²_e.
  const MIXED_OUTCOMES = ['sbp', 'dbp', 'rmssd', 'sdnn'];
  const MIXED_PAIRS = [
    ['env_load', 'sbp'], ['env_load', 'rmssd'], ['pm25', 'sbp'], ['pm25', 'rmssd'],
    ['temp_c', 'hr'], ['green_index', 'sbp'],
  ];

  function erf(x) {
    // Abramowitz & Stegun 7.1.26 via the complementary series (|ε| < 1.5e-7).
    const z = Math.abs(x);
    const t = 1 / (1 + z / 2);
    const ans = t * Math.exp(-z * z - 1.26551223 + t * (1.00002368 + t * (0.37409196
      + t * (0.09678418 + t * (-0.18628806 + t * (0.27886807 + t * (-1.13520398
        + t * (1.48851587 + t * (-0.82215223 + t * 0.17087277)))))))));
    return x >= 0 ? 1 - ans : ans - 1;
  }

  const erfc = (x) => 1 - erf(x);

  const normalSf = (z) => 0.5 * (1 - erf(z / Math.SQRT2));

  function invertMatrix(matrix) {
    const n = matrix.length;
    const a = matrix.map((row, i) => row.concat(Array.from({ length: n }, (_, j) => (i === j ? 1 : 0))));
    for (let col = 0; col < n; col += 1) {
      let pivot = col;
      for (let r = col + 1; r < n; r += 1) if (Math.abs(a[r][col]) > Math.abs(a[pivot][col])) pivot = r;
      if (!Number.isFinite(a[pivot][col]) || Math.abs(a[pivot][col]) < 1e-12) return null;
      if (pivot !== col) { const tmp = a[col]; a[col] = a[pivot]; a[pivot] = tmp; }
      const pv = a[col][col];
      for (let j = 0; j < 2 * n; j += 1) a[col][j] /= pv;
      for (let r = 0; r < n; r += 1) {
        if (r === col) continue;
        const f = a[r][col];
        if (!f) continue;
        for (let j = 0; j < 2 * n; j += 1) a[r][j] -= f * a[col][j];
      }
    }
    return a.map((row) => row.slice(n));
  }

  function logDet(matrix) {
    const n = matrix.length;
    const a = matrix.map((row) => row.slice());
    let total = 0;
    for (let col = 0; col < n; col += 1) {
      let pivot = col;
      for (let r = col + 1; r < n; r += 1) if (Math.abs(a[r][col]) > Math.abs(a[pivot][col])) pivot = r;
      const pv = a[pivot][col];
      if (!Number.isFinite(pv) || Math.abs(pv) < 1e-12) return NaN;
      if (pivot !== col) { const tmp = a[col]; a[col] = a[pivot]; a[pivot] = tmp; }
      total += Math.log(Math.abs(a[col][col]));
      for (let r = col + 1; r < n; r += 1) {
        const f = a[r][col] / a[col][col];
        if (!f) continue;
        for (let j = col; j < n; j += 1) a[r][j] -= f * a[col][j];
      }
    }
    return total;
  }

  function matVec(matrix, vector) {
    return matrix.map((row) => row.reduce((sum, value, index) => sum + value * vector[index], 0));
  }

  function goldenMinimize(func, low, high, tol = 1e-9, maxIter = 240) {
    const ratio = (Math.sqrt(5) - 1) / 2;
    let a = low;
    let b = high;
    let c = b - ratio * (b - a);
    let d = a + ratio * (b - a);
    let fc = func(c);
    let fd = func(d);
    for (let i = 0; i < maxIter; i += 1) {
      if (Math.abs(b - a) < tol) break;
      if (fc < fd) {
        b = d; d = c; fd = fc;
        c = b - ratio * (b - a); fc = func(c);
      } else {
        a = c; c = d; fc = fd;
        d = a + ratio * (b - a); fd = func(d);
      }
    }
    return 0.5 * (a + b);
  }

  function fitRandomIntercept(y, X, groups) {
    const n = y.length;
    const p = X[0].length;
    const labels = [];
    const index = new Map();
    groups.forEach((g) => { if (!index.has(g)) { index.set(g, labels.length); labels.push(g); } });
    const k = labels.length;
    if (n <= p || k < 2) return { converged: false, reason: `행이 ${p}개 이하이거나 피험자가 2명 미만입니다` };
    const m = new Array(k).fill(0);
    const groupIndex = groups.map((g) => index.get(g));
    groupIndex.forEach((g) => { m[g] += 1; });
    const groupX = Array.from({ length: k }, () => new Array(p).fill(0));
    const groupY = new Array(k).fill(0);
    const xtx = Array.from({ length: p }, () => new Array(p).fill(0));
    const xty = new Array(p).fill(0);
    let yty = 0;
    for (let i = 0; i < n; i += 1) {
      const g = groupIndex[i];
      for (let a = 0; a < p; a += 1) {
        groupX[g][a] += X[i][a];
        xty[a] += X[i][a] * y[i];
        for (let b = 0; b < p; b += 1) xtx[a][b] += X[i][a] * X[i][b];
      }
      groupY[g] += y[i];
      yty += y[i] * y[i];
    }

    const components = (logLambda) => {
      const lam = Math.exp(logLambda);
      const c = m.map((count) => lam / (1 + lam * count));
      const xtvx = xtx.map((row) => row.slice());
      for (let g = 0; g < k; g += 1) {
        for (let a = 0; a < p; a += 1) for (let b = 0; b < p; b += 1) xtvx[a][b] -= c[g] * groupX[g][a] * groupX[g][b];
      }
      const xtvy = xty.slice();
      for (let g = 0; g < k; g += 1) for (let a = 0; a < p; a += 1) xtvy[a] -= c[g] * groupX[g][a] * groupY[g];
      let ytvy = yty;
      for (let g = 0; g < k; g += 1) ytvy -= c[g] * groupY[g] * groupY[g];
      let logdetV = 0;
      for (let g = 0; g < k; g += 1) logdetV += Math.log1p(lam * m[g]);
      const inv = invertMatrix(xtvx);
      if (!inv) return { ok: false };
      const beta = matVec(inv, xtvy);
      const resid = y.map((value, i) => value - X[i].reduce((sum, xij, a) => sum + xij * beta[a], 0));
      const groupR = new Array(k).fill(0);
      resid.forEach((value, i) => { groupR[groupIndex[i]] += value; });
      let rtv = resid.reduce((sum, value) => sum + value * value, 0);
      for (let g = 0; g < k; g += 1) rtv -= c[g] * groupR[g] * groupR[g];
      rtv = Math.max(rtv, 1e-300);
      const logdetX = logDet(xtvx);
      if (!Number.isFinite(logdetX)) return { ok: false };
      const sigma2e = rtv / (n - p);
      return {
        ok: true,
        criterion: logdetV + logdetX + (n - p) * Math.log(sigma2e),
        lambda: lam,
        beta,
        cov: inv.map((row) => row.map((value) => value * sigma2e)),
        sigma2e,
        sigma2u: lam * sigma2e,
        logdetV,
        logdetX,
      };
    };

    const lowBound = Math.log(1e-9);
    const highBound = Math.log(1e5);
    const grid = Array.from({ length: 61 }, (_, i) => lowBound + (highBound - lowBound) * i / 60);
    let best = -1;
    let bestValue = Infinity;
    grid.forEach((point, i) => {
      const comp = components(point);
      const value = comp.ok ? comp.criterion : Infinity;
      if (value < bestValue) { bestValue = value; best = i; }
    });
    if (best < 0) return { converged: false, reason: '설계행렬이 특이합니다' };
    const low = grid[Math.max(0, best - 1)];
    const high = grid[Math.min(grid.length - 1, best + 1)];
    const objective = (value) => { const comp = components(value); return comp.ok ? comp.criterion : Infinity; };
    const logLambda = goldenMinimize(objective, low, high <= low ? low + 1e-6 : high);
    const final = components(logLambda);
    if (!final.ok) return { converged: false, reason: 'REML 최적점을 계산하지 못했습니다' };
    const se = final.cov.map((row, i) => Math.sqrt(Math.max(row[i], 0)));
    const fitted = X.map((row) => row.reduce((sum, xij, a) => sum + xij * final.beta[a], 0));
    const meanFitted = mean(fitted);
    const sigma2f = fitted.reduce((sum, value) => sum + (value - meanFitted) ** 2, 0) / Math.max(1, n - 1);
    const total = sigma2f + final.sigma2u + final.sigma2e;
    const icc = final.sigma2u / Math.max(final.sigma2u + final.sigma2e, 1e-300);
    const remlLogLik = -0.5 * ((n - p) * Math.log(2 * Math.PI) + (n - p) * Math.log(final.sigma2e)
      + final.logdetV + final.logdetX + (n - p));
    return {
      converged: true,
      singular: logLambda <= lowBound + 1e-6,
      beta: final.beta,
      se,
      sigma2Subject: final.sigma2u,
      sigma2Resid: final.sigma2e,
      icc: clamp(icc, 0, 1),
      r2Marginal: total > 0 ? clamp(sigma2f / total, 0, 1) : NaN,
      r2Conditional: total > 0 ? clamp((sigma2f + final.sigma2u) / total, 0, 1) : NaN,
      nObs: n,
      nSubjects: k,
      remlLogLik,
    };
  }

  /* --------------------------------------- v0.6 random-slope LMM (REML) */
  // Same model as heartmetric_core/mixed.py: outcome ~ predictor + (1 + predictor | subject),
  // a 2x2 unstructured covariance D profiled over sigma2_e. D is parametrized by its
  // Cholesky factor L = [[l11, 0], [l21, l22]] so every candidate is positive definite,
  // and each subject's V_i^-1 = I - Z_i (D^-1 + Z_i'Z_i)^-1 Z_i' (Woodbury).
  function nelderMead3(func, start, step = 0.6, maxIter = 600, tol = 1e-10) {
    let simplex = [start.slice()];
    for (let i = 0; i < 3; i += 1) {
      const point = start.slice();
      point[i] += step;
      simplex.push(point);
    }
    let values = simplex.map(func);
    for (let iter = 0; iter < maxIter; iter += 1) {
      const order = [0, 1, 2, 3].sort((a, b) => values[a] - values[b]);
      simplex = order.map((i) => simplex[i]);
      values = order.map((i) => values[i]);
      if (Math.abs(values[3] - values[0]) <= tol * (Math.abs(values[0]) + 1)) break;
      const centroid = [0, 1, 2].map((j) => (simplex[0][j] + simplex[1][j] + simplex[2][j]) / 3);
      const worst = simplex[3];
      const reflected = centroid.map((c, j) => c + (c - worst[j]));
      const fReflected = func(reflected);
      if (fReflected < values[0]) {
        const expanded = centroid.map((c, j) => c + 2 * (c - worst[j]));
        const fExpanded = func(expanded);
        if (fExpanded < fReflected) { simplex[3] = expanded; values[3] = fExpanded; }
        else { simplex[3] = reflected; values[3] = fReflected; }
      } else if (fReflected < values[2]) {
        simplex[3] = reflected; values[3] = fReflected;
      } else {
        const contracted = centroid.map((c, j) => c + 0.5 * (worst[j] - c));
        const fContracted = func(contracted);
        if (fContracted < values[3]) { simplex[3] = contracted; values[3] = fContracted; }
        else {
          const best = simplex[0].slice();
          simplex = [best, ...[1, 2, 3].map((i) => best.map((b, j) => b + 0.5 * (simplex[i][j] - b)))];
          values = simplex.map(func);
        }
      }
    }
    let bestIndex = 0;
    values.forEach((value, i) => { if (value < values[bestIndex]) bestIndex = i; });
    return { point: simplex[bestIndex], value: values[bestIndex] };
  }

  function fitRandomSlope(y, X, Z, groups) {
    const n = y.length;
    const p = X[0].length;
    const labels = [];
    const index = new Map();
    groups.forEach((g) => { if (!index.has(g)) { index.set(g, labels.length); labels.push(g); } });
    const k = labels.length;
    if (k < 3) return { converged: false, reason: `피험자가 3명 미만이라 기울기 분산을 추정할 수 없습니다 (k=${k})` };
    if (n <= p + k) return { converged: false, reason: '행이 모수보다 충분히 많지 않습니다' };
    const groupIndex = groups.map((g) => index.get(g));
    const ZtZ = Array.from({ length: k }, () => [[0, 0], [0, 0]]);
    const ZtX = Array.from({ length: k }, () => [[0, 0], [0, 0]]);
    const XtX = Array.from({ length: k }, () => [[0, 0], [0, 0]]);
    const Zty = Array.from({ length: k }, () => [0, 0]);
    const Xty = Array.from({ length: k }, () => [0, 0]);
    let yty = 0;
    for (let i = 0; i < n; i += 1) {
      const g = groupIndex[i];
      for (let a = 0; a < 2; a += 1) {
        Zty[g][a] += Z[i][a] * y[i];
        for (let b = 0; b < 2; b += 1) ZtZ[g][a][b] += Z[i][a] * Z[i][b];
        for (let b = 0; b < p; b += 1) ZtX[g][a][b] += Z[i][a] * X[i][b];
      }
      for (let b = 0; b < p; b += 1) {
        Xty[g][b] += X[i][b] * y[i];
        for (let c = 0; c < p; c += 1) XtX[g][b][c] += X[i][b] * X[i][c];
      }
      yty += y[i] * y[i];
    }
    const xtxTotal = [[0, 0], [0, 0]];
    const xtyTotal = [0, 0];
    for (let g = 0; g < k; g += 1) {
      for (let a = 0; a < p; a += 1) {
        xtyTotal[a] += Xty[g][a];
        for (let b = 0; b < p; b += 1) xtxTotal[a][b] += XtX[g][a][b];
      }
    }

    const evaluate = (theta) => {
      const l11 = Math.exp(theta[0]);
      const l21 = theta[1];
      const l22 = Math.exp(theta[2]);
      const D = [[l11 * l11, l11 * l21], [l11 * l21, l21 * l21 + l22 * l22]];
      const Dinv = invertMatrix(D);
      if (!Dinv) return null;
      const coreInvs = [];
      let logdetV = 2 * (theta[0] + theta[2]) * k;
      const xtvx = [[0, 0], [0, 0]];
      const xtvy = [0, 0];
      for (let g = 0; g < k; g += 1) {
        const core = [[Dinv[0][0] + ZtZ[g][0][0], Dinv[0][1] + ZtZ[g][0][1]],
          [Dinv[1][0] + ZtZ[g][1][0], Dinv[1][1] + ZtZ[g][1][1]]];
        const coreInv = invertMatrix(core);
        if (!coreInv) return null;
        const ld = logDet(core);
        if (!Number.isFinite(ld)) return null;
        logdetV += ld;
        coreInvs.push(coreInv);
        for (let a = 0; a < p; a += 1) {
          for (let b = 0; b < p; b += 1) {
            let sum = 0;
            for (let s = 0; s < 2; s += 1) for (let t = 0; t < 2; t += 1) sum += ZtX[g][s][a] * coreInv[s][t] * ZtX[g][t][b];
            xtvx[a][b] += XtX[g][a][b] - sum;
          }
          let sumY = 0;
          for (let s = 0; s < 2; s += 1) for (let t = 0; t < 2; t += 1) sumY += ZtX[g][s][a] * coreInv[s][t] * Zty[g][t];
          xtvy[a] += Xty[g][a] - sumY;
        }
      }
      const inv = invertMatrix(xtvx);
      if (!inv) return null;
      const logdetX = logDet(xtvx);
      if (!Number.isFinite(logdetX)) return null;
      const beta = matVec(inv, xtvy);
      const resid = y.map((value, i) => value - X[i].reduce((sum, xij, a) => sum + xij * beta[a], 0));
      const Zr = Array.from({ length: k }, () => [0, 0]);
      resid.forEach((value, i) => { Zr[groupIndex[i]][0] += Z[i][0] * value; Zr[groupIndex[i]][1] += Z[i][1] * value; });
      let rtv = resid.reduce((sum, value) => sum + value * value, 0);
      for (let g = 0; g < k; g += 1) {
        let q = 0;
        for (let s = 0; s < 2; s += 1) for (let t = 0; t < 2; t += 1) q += Zr[g][s] * coreInvs[g][s][t] * Zr[g][t];
        rtv -= q;
      }
      rtv = Math.max(rtv, 1e-300);
      const sigma2e = rtv / (n - p);
      const criterion = logdetV + logdetX + (n - p) * Math.log(sigma2e);
      const remlLogLik = -0.5 * ((n - p) * Math.log(2 * Math.PI) + (n - p) * Math.log(sigma2e)
        + logdetV + logdetX + (n - p));
      return { criterion, remlLogLik, D, sigma2e, beta, cov: inv.map((row) => row.map((value) => value * sigma2e)) };
    };

    const objective = (theta) => { const comp = evaluate(theta); return comp ? comp.criterion : Infinity; };
    const starts = [[0, 0, -1], [0.5, 0, 0.5], [-0.5, 0, 1.5]];
    let best = null;
    starts.forEach((start) => {
      let step = nelderMead3(objective, start, 0.6, 600);
      step = nelderMead3(objective, step.point, 0.03, 400);
      if (Number.isFinite(step.value) && (!best || step.value < best.value)) best = step;
    });
    if (!best) return { converged: false, reason: 'REML 최적점을 찾지 못했습니다' };
    const final = evaluate(best.point);
    if (!final) return { converged: false, reason: 'REML 최적점을 계산하지 못했습니다' };
    const se = final.cov.map((row, i) => Math.sqrt(Math.max(row[i], 0)));
    const varIntercept = final.D[0][0];
    const varSlope = final.D[1][1];
    const corr = (varIntercept > 0 && varSlope > 0)
      ? final.D[0][1] / Math.sqrt(varIntercept * varSlope) : NaN;
    return {
      converged: true,
      singular: varSlope < 1e-6 || (Number.isFinite(corr) && Math.abs(corr) > 0.9999),
      beta: final.beta,
      se,
      covRe: final.D.map((row) => row.map((value) => value * final.sigma2e)),
      sigma2e: final.sigma2e,
      varIntercept: varIntercept * final.sigma2e,
      varSlope: varSlope * final.sigma2e,
      covInterceptSlope: final.D[0][1] * final.sigma2e,
      corr: Number.isFinite(corr) ? corr : null,
      remlLogLik: final.remlLogLik,
      nObs: n,
      nSubjects: k,
    };
  }

  function chi2Sf(statistic, df) {
    if (!Number.isFinite(statistic) || statistic <= 0) return 1;
    if (df === 1) return erfc(Math.sqrt(statistic / 2));
    if (df === 2) return Math.exp(-statistic / 2);
    return NaN;
  }

  function compareRandomSlope(rows, outcome, predictor) {
    const base = { outcome, predictor, available: false };
    const usable = rows.filter((row) => Number.isFinite(row[outcome])
      && row[SUBJECT] !== undefined && row[SUBJECT] !== null && String(row[SUBJECT]).trim() !== '');
    if (!usable.length) return { ...base, reason: '완전한 행이 없습니다' };
    const values = usable.map((row) => Number(row[predictor]));
    if (!values.every((value) => Number.isFinite(value)) || new Set(values.map((value) => value.toFixed(12))).size < 3) {
      return { ...base, reason: '랜덤 기울기는 값이 세 가지 이상인 연속 예측변수에서만 추정합니다' };
    }
    const y = usable.map((row) => row[outcome]);
    const groups = usable.map((row) => String(row[SUBJECT]));
    const counts = new Map();
    groups.forEach((g) => counts.set(g, (counts.get(g) || 0) + 1));
    const repeated = [...counts.values()].filter((count) => count >= 2).length;
    if (counts.size < 3 || repeated < 3) {
      return { ...base, reason: '반복 측정이 있는 피험자가 3명 미만이라 기울기 분산을 식별할 수 없습니다' };
    }
    const variation = new Map();
    usable.forEach((row) => {
      const key = String(row[SUBJECT]);
      if (!variation.has(key)) variation.set(key, new Set());
      variation.get(key).add(row[predictor].toFixed(12));
    });
    if ([...variation.values()].filter((set) => set.size >= 2).length < 3) {
      return { ...base, reason: '노출 값이 두 가지 이상인 피험자가 3명 미만입니다' };
    }
    const X = usable.map((row) => [1, row[predictor]]);
    const ri = fitRandomIntercept(y, X, groups);
    if (!ri.converged) return { ...base, reason: ri.reason || '랜덤 절편 모형이 수렴하지 않았습니다' };
    const rs = fitRandomSlope(y, X, X.map((row) => row.slice()), groups);
    const n = y.length;
    const p = 2;
    const nResid = n - p;
    const brief = (fit, kParams) => ({
      terms: [
        mixedTerm('(Intercept)', fit.beta[0], fit.se[0]),
        mixedTerm(predictor, fit.beta[1], fit.se[1]),
      ],
      remlLogLik: fit.remlLogLik,
      kParams,
      aic: -2 * fit.remlLogLik + 2 * kParams,
      bic: -2 * fit.remlLogLik + kParams * Math.log(Math.max(nResid, 2)),
    });
    const riBrief = brief(ri, 2);
    if (!rs.converged) {
      return { ...base, reason: rs.reason || '랜덤 기울기 모형이 수렴하지 않았습니다', random_intercept: riBrief };
    }
    const rsBrief = brief(rs, 4);
    const rawStatistic = 2 * (rs.remlLogLik - ri.remlLogLik);
    const improved = rawStatistic > 0;
    const statistic = Math.max(rawStatistic, 0);
    const pMixture = clamp(0.5 * chi2Sf(statistic, 1) + 0.5 * chi2Sf(statistic, 2), 0, 1);
    const pNaive = clamp(chi2Sf(statistic, 2), 0, 1);
    const notes = [];
    if (!improved) notes.push('랜덤 기울기 모형의 REML 우도가 좋아지지 않았습니다(2Δℓ ≤ 0).');
    if (rs.singular) notes.push('특이점: 기울기 분산이 0에 붙었거나 절편–기울기 상관이 ±1에 가깝습니다. 랜덤 절편 모형을 쓰세요.');
    return {
      ...base,
      available: true,
      reason: null,
      n_obs: n,
      n_subjects: counts.size,
      random_intercept: riBrief,
      random_slope: rsBrief,
      lrt: {
        statistic, df: 2, p_value: pMixture, p_value_naive_df2: pNaive,
        test: 'mixture_chi2_1_2', improved,
      },
      aic: { random_intercept: riBrief.aic, random_slope: rsBrief.aic, delta: rsBrief.aic - riBrief.aic },
      bic: { random_intercept: riBrief.bic, random_slope: rsBrief.bic, delta: rsBrief.bic - riBrief.bic },
      preferred: (improved && !rs.singular && rsBrief.aic < riBrief.aic) ? 'random_slope' : 'random_intercept',
      covariance: {
        var_intercept: rs.varIntercept,
        cov_intercept_slope: rs.covInterceptSlope,
        var_slope: rs.varSlope,
        sd_slope: Math.sqrt(Math.max(rs.varSlope, 0)),
        corr_intercept_slope: rs.corr,
        sigma2_resid: rs.sigma2e,
      },
      notes,
    };
  }

  function mixedTerm(name, beta, se) {
    const z = se > 0 ? beta / se : NaN;
    return {
      term: name, beta, se,
      ciLow: beta - 1.959963984540054 * se,
      ciHigh: beta + 1.959963984540054 * se,
      z,
      p: Number.isFinite(z) ? 2 * normalSf(Math.abs(z)) : NaN,
    };
  }

  function fitMixedModel(rows, outcome, predictor, options = {}) {
    const usable = rows.filter((row) => Number.isFinite(row[outcome])
      && row[predictor] !== null && row[predictor] !== undefined && String(row[predictor]).trim() !== ''
      && row[SUBJECT] !== null && row[SUBJECT] !== undefined && String(row[SUBJECT]).trim() !== '');
    if (!usable.length) return { outcome, predictor, available: false, reason: '완전한 행이 없습니다' };
    const numeric = usable.map((row) => Number(row[predictor]));
    const allNumeric = numeric.every((value) => Number.isFinite(value));
    const uniqueNumeric = new Set(numeric.map((value) => value.toFixed(12)));
    const isContinuous = allNumeric && uniqueNumeric.size > 2;
    const y = usable.map((row) => row[outcome]);
    const groups = usable.map((row) => String(row[SUBJECT]));
    let X;
    let names;
    let levels = [];
    let reference = null;
    if (isContinuous) {
      if (uniqueNumeric.size < 2) return { outcome, predictor, available: false, type: 'continuous', reason: '예측변수에 변화가 없습니다' };
      X = usable.map((row, i) => [1, numeric[i]]);
      names = ['(Intercept)', predictor];
    } else {
      const counts = new Map();
      usable.forEach((row) => { const key = String(row[predictor]); counts.set(key, (counts.get(key) || 0) + 1); });
      levels = [...counts.keys()].sort();
      if (levels.length < 2) return { outcome, predictor, available: false, type: 'factor', reason: '예측변수의 수준이 두 개 미만입니다' };
      reference = options.reference && levels.includes(options.reference)
        ? options.reference
        : (levels.includes('urban') ? 'urban' : levels[levels.length - 1]);
      const dummies = levels.filter((level) => level !== reference);
      X = usable.map((row) => [1, ...dummies.map((level) => (String(row[predictor]) === level ? 1 : 0))]);
      names = ['(Intercept)', ...dummies.map((level) => `${predictor}[${level}]`)];
    }
    const subjectCounts = new Map();
    groups.forEach((g) => subjectCounts.set(g, (subjectCounts.get(g) || 0) + 1));
    if (subjectCounts.size < 2) return { outcome, predictor, available: false, reason: '피험자가 2명 미만이라 사람 사이 분산을 추정할 수 없습니다' };
    if (![...subjectCounts.values()].some((count) => count >= 2)) {
      return { outcome, predictor, available: false, reason: '피험자마다 1행뿐이라 랜덤 절편을 식별할 수 없습니다(OLS를 쓰세요)' };
    }
    const fit = fitRandomIntercept(y, X, groups);
    if (!fit.converged) return { outcome, predictor, available: false, reason: fit.reason || '수렴하지 않았습니다' };
    const terms = names.map((name, i) => mixedTerm(name, fit.beta[i], fit.se[i]));
    let subjectsInBoth = null;
    if (!isContinuous) {
      const seen = new Map();
      usable.forEach((row) => {
        const key = String(row[SUBJECT]);
        if (!seen.has(key)) seen.set(key, new Set());
        seen.get(key).add(String(row[predictor]));
      });
      subjectsInBoth = [...seen.values()].filter((set) => levels.every((level) => set.has(level))).length;
    }
    return {
      outcome, predictor,
      type: isContinuous ? 'continuous' : 'factor',
      reference, levels: isContinuous ? null : levels,
      available: true, converged: true, singular: fit.singular,
      nObs: fit.nObs, nSubjects: fit.nSubjects, subjectsInBoth,
      terms,
      variance: { subject: fit.sigma2Subject, residual: fit.sigma2Resid },
      icc: fit.icc, r2Marginal: fit.r2Marginal, r2Conditional: fit.r2Conditional,
      dfMethod: 'wald_z',
    };
  }

  function mixedEffects(rows, options = {}) {
    const base = {
      available: false,
      method: 'random-intercept LMM (REML): outcome ~ predictor + (1 | subject_id)',
      subject_column: SUBJECT,
      models: [],
      skipped: {},
      notes: [],
    };
    if (!rows.length || !rows.some((row) => row[SUBJECT] !== undefined && row[SUBJECT] !== null && String(row[SUBJECT]).trim() !== '')) {
      return { ...base, reason: 'subject_id 열이 없어 반복 측정을 분리할 수 없습니다' };
    }
    const subjects = new Set(rows.map((row) => String(row[SUBJECT])).filter((value) => value.trim() !== ''));
    base.n_obs = rows.length;
    base.n_subjects = subjects.size;
    if (subjects.size < 2) return { ...base, reason: `피험자가 ${subjects.size}명뿐입니다` };
    const models = [];
    const skipped = {};
    const add = (outcome, predictor, reference) => {
      const model = fitMixedModel(rows, outcome, predictor, { reference });
      if (model.available) {
        if (model.type === 'continuous') model.random_slope = compareRandomSlope(rows, outcome, predictor);
        models.push(model);
      } else skipped[`${outcome} ~ ${predictor}`] = model.reason;
    };
    const conditionLevels = new Set(rows.map((row) => row.condition).filter((value) => value !== undefined && value !== null));
    if (conditionLevels.size >= 2) {
      MIXED_OUTCOMES.forEach((outcome) => {
        if (rows.some((row) => Number.isFinite(row[outcome]))) add(outcome, 'condition', options.reference);
      });
    } else {
      skipped['* ~ condition'] = '조건 수준이 두 개 미만입니다';
    }
    MIXED_PAIRS.forEach(([predictor, outcome]) => {
      if (rows.some((row) => Number.isFinite(row[outcome]))) add(outcome, predictor);
    });
    if (!models.length) return { ...base, skipped, reason: '적합할 수 있는 모형이 없습니다' };
    const primaryModel = models.find((model) => model.outcome === 'sbp' && model.predictor === 'condition') || models[0];
    const comparisons = models.map((model) => model.random_slope).filter((item) => item && item.available);
    return {
      ...base,
      available: true,
      reason: null,
      condition_column: 'condition',
      reference: options.reference || 'urban',
      primary: `${primaryModel.outcome} ~ ${primaryModel.predictor}`,
      models,
      random_slope: comparisons,
      random_slope_skipped: models
        .map((model) => model.random_slope)
        .filter((item) => item && !item.available)
        .map((item) => ({ outcome: item.outcome, predictor: item.predictor, reason: item.reason })),
      n_slope_preferred: comparisons.filter((item) => item.preferred === 'random_slope').length,
      skipped,
      notes: [
        'ICC = σ²_subject / (σ²_subject + σ²_resid); 0이면 OLS와 같고, 클수록 개인차가 큽니다.',
        'R² marginal은 고정효과만, conditional은 랜덤 절편까지 포함한 Nakagawa & Schielzeth (2013) 정의입니다.',
        'p는 추정된 분산성분을 조건으로 한 Wald z입니다. 소표본에서는 모수 부트스트랩이 더 정직합니다.',
        '랜덤 기울기 모형(1 + predictor | subject)은 연속 노출에만 적합하며, 가능도비 검정은 경계 검정입니다.',
      ],
    };
  }

  function subjectSlopes(rows, outcome, predictor, minN = 3) {
    const usable = rows.filter((row) => Number.isFinite(row[outcome]) && Number.isFinite(row[predictor])
      && row[SUBJECT] !== undefined && row[SUBJECT] !== null && String(row[SUBJECT]).trim() !== '');
    const grouped = new Map();
    usable.forEach((row) => {
      const key = String(row[SUBJECT]);
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(row);
    });
    const entries = [];
    [...grouped.keys()].sort().forEach((subject) => {
      const group = grouped.get(subject);
      if (group.length < minN) return;
      const xs = group.map((row) => row[predictor]);
      const ys = group.map((row) => row[outcome]);
      const mx = mean(xs);
      const my = mean(ys);
      let sxx = 0;
      let sxy = 0;
      let syy = 0;
      for (let i = 0; i < xs.length; i += 1) {
        sxx += (xs[i] - mx) ** 2;
        sxy += (xs[i] - mx) * (ys[i] - my);
        syy += (ys[i] - my) ** 2;
      }
      if (!sxx || sxx <= 0) return;
      const slope = sxy / sxx;
      const r = sxx > 0 && syy > 0 ? sxy / Math.sqrt(sxx * syy) : NaN;
      const intercept = my - slope * mx;
      let sse = 0;
      for (let i = 0; i < xs.length; i += 1) sse += (ys[i] - (intercept + slope * xs[i])) ** 2;
      const df = xs.length - 2;
      const slopeSe = df >= 1 && sse > 0 ? Math.sqrt(sse / df / sxx) : NaN;
      const slopeT = Number.isFinite(slopeSe) && slopeSe > 0 ? slope / slopeSe : NaN;
      const slopeP = Number.isFinite(slopeT) ? 2 * tSf(Math.abs(slopeT), df) : NaN;
      let ciLow = NaN;
      let ciHigh = NaN;
      if (Number.isFinite(slopeSe) && df >= 1) {
        const critical = tQuantile(0.975, df);
        ciLow = slope - critical * slopeSe;
        ciHigh = slope + critical * slopeSe;
      }
      entries.push({
        subject_id: subject, n: group.length, slope,
        slope_se: Number.isFinite(slopeSe) ? slopeSe : null,
        slope_t: Number.isFinite(slopeT) ? slopeT : null,
        slope_p: Number.isFinite(slopeP) ? slopeP : null,
        slope_ci_low: Number.isFinite(ciLow) ? ciLow : null,
        slope_ci_high: Number.isFinite(ciHigh) ? ciHigh : null,
        df,
        r: Number.isFinite(r) ? r : null,
        mean_outcome: my, mean_predictor: mx,
      });
    });
    if (!entries.length) return { available: false, outcome, predictor, subjects: [], summary: {}, reason: `예측변수 변화가 있는 완전한 쌍이 ${minN}개 이상인 피험자가 없습니다` };
    if (entries.length < 2) return { available: false, outcome, predictor, subjects: [], summary: {}, reason: '피험자가 2명 미만이라 사람 사이 민감도를 비교할 수 없습니다' };
    const slopes = entries.map((entry) => entry.slope).sort((a, b) => a - b);
    const mid = Math.floor(slopes.length / 2);
    const median = slopes.length % 2 ? slopes[mid] : (slopes[mid - 1] + slopes[mid]) / 2;
    entries.forEach((entry) => {
      entry.sensitivity = entry.slope > median ? 'high' : 'low';
    });
    entries.sort((a, b) => b.slope - a.slope);
    const values = entries.map((entry) => entry.slope);
    return {
      available: true, outcome, predictor, min_n: minN, subjects: entries,
      summary: {
        n_subjects: entries.length,
        mean_slope: mean(values),
        sd_slope: values.length > 1 ? sd(values) : null,
        median_slope: median,
        min_slope: Math.min(...values),
        max_slope: Math.max(...values),
        n_high: entries.filter((entry) => entry.sensitivity === 'high').length,
        n_low: entries.filter((entry) => entry.sensitivity === 'low').length,
        n_ci_excludes_zero: entries.filter((entry) => entry.slope_ci_low !== null
          && entry.slope_ci_high !== null
          && (entry.slope_ci_low > 0 || entry.slope_ci_high < 0)).length,
        definition: 'high = slope above the cross-subject median; low = at or below it (descriptive cut)',
        ci_method: 't(n−2) two-sided 95% interval of each subject\'s own OLS slope',
      },
    };
  }

  function withinSubject(rows, metrics, baseline = 'urban') {
    const base = { available: false, baseline, metrics: [], subjects: [], summary: {} };
    if (!rows.length) return { ...base, reason: '행이 없습니다' };
    const subjects = new Set(rows.map((row) => String(row[SUBJECT] || '')).filter((value) => value.trim() !== ''));
    if (subjects.size < 2) return { ...base, reason: '피험자가 2명 미만이라 피험자 내 표준화가 제거할 것이 없습니다' };
    const used = metrics.filter((metric) => rows.some((row) => Number.isFinite(row[metric])));
    if (!used.length) return { ...base, reason: '요청한 지표가 데이터에 없습니다' };
    const conditions = [...new Set(rows.map((row) => row.condition).filter((value) => value !== undefined && value !== null))].sort();
    const grouped = new Map();
    rows.forEach((row) => {
      const key = String(row[SUBJECT] || '');
      if (!key.trim()) return;
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(row);
    });
    const subjectsOut = [];
    const flat = Object.fromEntries(used.map((metric) => [metric, []]));
    [...grouped.keys()].sort().forEach((subject) => {
      const group = grouped.get(subject);
      const entry = { subject_id: subject, n: group.length, metrics: {} };
      used.forEach((metric) => {
        const values = group.map((row) => row[metric]).filter(Number.isFinite);
        if (!values.length) return;
        const m = mean(values);
        const s = values.length > 1 ? sd(values) : NaN;
        let baselineMean = null;
        let delta = null;
        let z = null;
        if (conditions.includes(baseline)) {
          const baseValues = group.filter((row) => String(row.condition) === baseline).map((row) => row[metric]).filter(Number.isFinite);
          if (baseValues.length) {
            baselineMean = mean(baseValues);
            delta = m - baselineMean;
            z = Number.isFinite(s) && s > 0 ? delta / s : null;
          }
        }
        entry.metrics[metric] = { n: values.length, mean: m, sd: Number.isFinite(s) ? s : null, baseline_mean: baselineMean, delta_vs_baseline: delta, z };
        flat[metric].push({ mean: m, sd: s, baseline: baselineMean, delta, z });
      });
      subjectsOut.push(entry);
    });
    const summary = {};
    used.forEach((metric) => {
      const items = flat[metric];
      const deltas = items.map((item) => item.delta).filter((value) => value !== null);
      const zs = items.map((item) => item.z).filter((value) => value !== null);
      const sds = items.map((item) => item.sd).filter((value) => Number.isFinite(value));
      summary[metric] = {
        n_subjects: items.length,
        mean_within_sd: sds.length ? mean(sds) : null,
        mean_delta: deltas.length ? mean(deltas) : null,
        sd_delta: deltas.length > 1 ? sd(deltas) : null,
        mean_abs_z: zs.length ? mean(zs.map((value) => Math.abs(value))) : null,
        n_with_baseline: deltas.length,
      };
    });
    return { available: true, reason: null, baseline, metrics: used, subjects: subjectsOut, summary };
  }

  const WSZ_METRICS = ['sbp', 'dbp', 'hr', 'rmssd', 'sdnn', 'env_load'];

  function addWithinSubjectZ(rows, metrics = WSZ_METRICS) {
    const grouped = new Map();
    rows.forEach((row) => {
      const key = String(row[SUBJECT] || '');
      if (!key.trim()) return;
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(row);
    });
    const stats = new Map();
    grouped.forEach((group, key) => {
      const entry = {};
      metrics.forEach((metric) => {
        const values = group.map((row) => row[metric]).filter(Number.isFinite);
        entry[metric] = { mean: values.length ? mean(values) : NaN, sd: values.length > 1 ? sd(values) : NaN };
      });
      stats.set(key, entry);
    });
    return rows.map((row) => {
      const key = String(row[SUBJECT] || '');
      const entry = stats.get(key);
      const out = { ...row };
      if (!entry) return out;
      metrics.forEach((metric) => {
        const stat = entry[metric];
        if (!stat || !Number.isFinite(stat.sd) || stat.sd <= 0 || !Number.isFinite(row[metric])) {
          out[`${metric}_wsz`] = null;
        } else {
          out[`${metric}_wsz`] = (row[metric] - stat.mean) / stat.sd;
        }
      });
      return out;
    });
  }

  const DEFAULT_PAIRS = [
    ['pm25', 'sbp'], ['pm25', 'dbp'], ['pm25', 'map'], ['pm25', 'rmssd'], ['pm25', 'sdnn'],
    ['green_index', 'sbp'], ['green_index', 'rmssd'], ['temp_c', 'hr'], ['temp_c', 'sbp'],
    ['humidity_pct', 'hr'], ['env_load', 'sbp'], ['env_load', 'rmssd'],
  ];

  function correlationRow(rows, xKey, yKey) {
    const pairs = rows.filter((r) => Number.isFinite(r[xKey]) && Number.isFinite(r[yKey]));
    if (pairs.length < 4) return { x: xKey, y: yKey, n: pairs.length, available: false };
    const xs = pairs.map((p) => p[xKey]);
    const ys = pairs.map((p) => p[yKey]);
    const p = pearsonArrays(xs, ys);
    const s = spearmanArrays(xs, ys);
    const reg = olsRegression(xs, ys);
    return {
      x: xKey, y: yKey, n: pairs.length, available: true,
      r: p.r, rP: p.p, rho: s.rho, rhoP: s.p,
      slope: reg.slope, intercept: reg.intercept, slopeP: reg.p, r2: reg.r2,
    };
  }

  function correlationRows(rows, pairs = DEFAULT_PAIRS) {
    return pairs.map(([x, y]) => correlationRow(rows, x, y)).filter((row) => row.available);
  }

  /* -------------------------------------------------------------- synthetic */
  const EFFECTS = {
    urban: { walkSbp: 2.5, walkDbp: 1.2, walkHr: 21, rmssd: -3.5 },
    forest: { walkSbp: -8, walkDbp: -5, walkHr: 10, rmssd: 6 },
  };
  const ENVIRONMENT = {
    urban: { pm25: 27, green: 0.08, temp: 26.4, humidity: 52, forest: 0 },
    forest: { pm25: 8.5, green: 0.84, temp: 23.4, humidity: 68, forest: 1 },
  };

  function generateDemo(days = 14, seed = 123, startISO = '2026-05-06', subject = 'S-01', anomalies = true) {
    const rng = makeRng(seed);
    const slots = [['night', 3, 0], ['morning', 7, 10], ['walk', 10, 0], ['post', 11, 15], ['evening', 21, 40]];
    const start = new Date(`${startISO}T00:00:00`);
    const baseSbp = 133 + rng.normal(0, 3);
    const baseDbp = 84 + rng.normal(0, 2);
    const baseHr = 71 + rng.normal(0, 2.5);
    const baseRmssd = 37 + rng.normal(0, 3);
    let drift = 0;
    let carryover = 0;
    const rows = [];

    for (let d = 0; d < days; d += 1) {
      const day = new Date(start.getTime() + d * 86400000);
      const condition = d % 2 === 0 ? 'urban' : 'forest';
      const profile = ENVIRONMENT[condition];
      const effect = EFFECTS[condition];
      drift += rng.normal(0, 0.9);
      const dayNoise = rng.normal(0, 1.4);
      const weatherPm = Math.max(3, profile.pm25 + rng.normal(0, condition === 'urban' ? 6.5 : 2.6));
      const weatherTemp = profile.temp + rng.normal(0, 1.5);
      const weatherHumidity = clamp(profile.humidity + rng.normal(0, 6), 30, 95);
      const weatherGreen = clamp(profile.green + rng.normal(0, 0.04), 0.02, 0.97);

      slots.forEach(([slot, hour, minute]) => {
        const timestamp = new Date(day.getTime() + (hour * 60 + minute) * 60000);
        let sbp; let dbp; let hr; let rmssd; let pm25; let temp; let humidity; let green;
        if (slot === 'night') {
          sbp = baseSbp + drift - 16.5 + rng.normal(0, 3) + carryover;
          dbp = baseDbp + drift * 0.6 - 11.5 + rng.normal(0, 2) + carryover * 0.5;
          hr = baseHr - 14 + rng.normal(0, 2.5);
          rmssd = baseRmssd * 1.24 + rng.normal(0, 3.5) + (condition === 'forest' ? 2 : 0);
          pm25 = weatherPm * 0.4 + 4;
          temp = 22 + rng.normal(0, 0.6);
          humidity = Math.min(95, weatherHumidity + 6);
          green = Math.max(0.02, weatherGreen * 0.25);
        } else if (slot === 'morning') {
          sbp = baseSbp + drift + dayNoise + carryover;
          dbp = baseDbp + drift * 0.6 + dayNoise * 0.5 + carryover * 0.5;
          hr = baseHr + 1 + rng.normal(0, 2);
          rmssd = baseRmssd + rng.normal(0, 3);
          pm25 = weatherPm;
          temp = weatherTemp - 1.4;
          humidity = weatherHumidity;
          green = weatherGreen;
        } else if (slot === 'walk') {
          sbp = baseSbp + drift + effect.walkSbp + rng.normal(0, 3.5);
          dbp = baseDbp + drift * 0.6 + effect.walkDbp + rng.normal(0, 2.4);
          hr = baseHr + effect.walkHr + rng.normal(0, 4);
          rmssd = baseRmssd + effect.rmssd + rng.normal(0, 3);
          pm25 = weatherPm;
          temp = weatherTemp;
          humidity = weatherHumidity - 4;
          green = weatherGreen;
        } else if (slot === 'post') {
          sbp = baseSbp + drift + effect.walkSbp * 0.6 + rng.normal(0, 3);
          dbp = baseDbp + drift * 0.6 + effect.walkDbp * 0.6 + rng.normal(0, 2);
          hr = baseHr + 2 + effect.walkHr * 0.18 + rng.normal(0, 2.5);
          rmssd = baseRmssd + effect.rmssd * 0.9 + rng.normal(0, 3);
          pm25 = weatherPm * 0.9;
          temp = weatherTemp + 0.6;
          humidity = weatherHumidity;
          green = weatherGreen;
        } else {
          sbp = baseSbp + drift * 1.1 + dayNoise * 0.6 + effect.walkSbp * 0.5 + rng.normal(0, 3.2);
          dbp = baseDbp + drift * 0.7 + effect.walkDbp * 0.5 + rng.normal(0, 2.2);
          hr = baseHr + 2 + rng.normal(0, 2.2);
          rmssd = baseRmssd + effect.rmssd * 0.55 + rng.normal(0, 3.2);
          pm25 = weatherPm * 0.75;
          temp = weatherTemp - 2.8;
          humidity = weatherHumidity + 3;
          green = weatherGreen;
        }
        const sdnn = rmssd * 2.05 + rng.normal(0, 4);
        rows.push({
          timestamp,
          subject_id: subject,
          source: 'synthetic',
          condition,
          sbp: Math.round(sbp * 10) / 10,
          dbp: Math.round(dbp * 10) / 10,
          hr: Math.round(hr * 10) / 10,
          rmssd: Math.round(Math.max(8, rmssd) * 10) / 10,
          sdnn: Math.round(Math.max(12, sdnn) * 10) / 10,
          temp_c: Math.round(temp * 10) / 10,
          humidity_pct: Math.round(clamp(humidity, 28, 96) * 10) / 10,
          pm25: Math.round(Math.max(1, pm25) * 10) / 10,
          pm10: Math.round(Math.max(2, pm25 * 1.55 + rng.normal(0, 3)) * 10) / 10,
          green_index: Math.round(green * 1000) / 1000,
          forest: profile.forest,
          activity: slot,
          steps: Math.round(Math.abs(rng.normal(0, 6)) + (slot === 'walk' ? 4200 : 0)),
          flags: null,
          notes: slot === 'walk' ? (condition === 'forest' ? '숲길 40분' : '가로 40분') : null,
        });
      });
      carryover = condition === 'forest' ? -1.44 : 0.6;
    }

    // The same three deliberate faults as the Python generator, so the QC panel
    // has something real to report.
    if (anomalies && rows.length >= 21) {
      rows[2].sbp = 0; rows[2].dbp = 0;
      rows[13].sbp = 78; rows[13].dbp = 96;
      const duplicate = { ...rows[30], timestamp: new Date(rows[30].timestamp.getTime() + 60000), notes: '중복 동기화' };
      rows.push(duplicate);
    }
    rows.sort((a, b) => a.timestamp - b.timestamp);
    return rows;
  }

  function generateCohort(subjects = 6, days = 8, seed = 123) {
    const rows = [];
    for (let i = 0; i < subjects; i += 1) {
      rows.push(...generateDemo(days, seed + 101 * i, '2026-05-06', `S-${pad(i + 1)}`, false));
    }
    return rows.sort((a, b) => String(a.subject_id).localeCompare(String(b.subject_id)) || a.timestamp - b.timestamp);
  }

  /* --------------------------------------------------------------- alignment */
  const ROLE_ORDER = ['bp', 'wearable', 'environment'];

  function roleOf(rows) {
    const has = (key) => rows.some((r) => Number.isFinite(r[key]));
    if (has('sbp') || has('dbp')) return 'bp';
    if (has('hr') || has('rmssd') || has('sdnn')) return 'wearable';
    if (has('pm25') || has('green_index') || has('temp_c')) return 'environment';
    return 'other';
  }

  function streamName(stream, index) {
    return stream.name || `stream${index + 1}`;
  }

  function subjectsCompatible(anchor, row, singleSubject) {
    const a = anchor[SUBJECT] || '';
    const b = row[SUBJECT] || '';
    if (a && b) return a === b;
    if (a || b) return singleSubject;
    return true;
  }

  const stripInternal = (row) => {
    const out = {};
    Object.entries(row).forEach(([key, value]) => { if (!key.startsWith('__')) out[key] = value; });
    return out;
  };

  function coalesce(target, source) {
    METRIC_COLUMNS.forEach((key) => {
      const value = source[key];
      if (!Number.isFinite(value)) return;
      if (!Number.isFinite(target[key])) target[key] = value;
    });
    if (!target.condition && source.condition) target.condition = source.condition;
    if (!target[SUBJECT] && source[SUBJECT]) target[SUBJECT] = source[SUBJECT];
    if (!target.notes && source.notes) target.notes = source.notes;
  }

  function addFlag(flags, code) {
    const existing = flags ? String(flags) : '';
    if (existing.split('|').includes(code)) return existing;
    return existing ? `${existing}|${code}` : code;
  }

  function alignStreams(streams, toleranceMinutes, mode = 'tolerance', options = {}) {
    const prepared = streams.map((stream, index) => ({
      name: streamName(stream, index),
      role: roleOf(stream.rows),
      rows: stream.rows,
    }));
    if (!prepared.length) return { rows: [], report: null };
    const anchor = prepared.find((s) => s.role === 'bp') || prepared[0];
    if (mode === 'daily') return alignDaily(prepared);
    if (mode === 'overnight_morning') return alignOvernight(prepared, anchor, options);

    const records = [];
    prepared.forEach((stream) => {
      stream.rows.forEach((row) => {
        records.push({ ...row, __stream: stream.name, __role: stream.role, __assigned: false });
      });
    });
    const toleranceMs = Math.max(0, Number(toleranceMinutes) || 0) * 60000;
    const anchorIndexes = [];
    records.forEach((row, index) => { if (row.__role === anchor.role) anchorIndexes.push(index); });
    const knownSubjects = new Set(records.map((r) => r[SUBJECT]).filter(Boolean));
    const singleSubject = knownSubjects.size <= 1;
    const partners = new Map();
    anchorIndexes.forEach((index) => partners.set(index, []));

    const roles = [...new Set(records.map((r) => r.__role))].filter((role) => role !== anchor.role);
    roles.sort((a, b) => ROLE_ORDER.indexOf(a) - ROLE_ORDER.indexOf(b));

    const warnings = [];
    let unlabelledJoins = 0;
    let blockedJoins = 0;
    const rowTaken = new Set();

    roles.forEach((role) => {
      const candidates = [];
      records.forEach((row, index) => {
        if (row.__role !== role || row.__assigned) return;
        anchorIndexes.forEach((anchorIndex) => {
          const anchorRow = records[anchorIndex];
          const a = anchorRow[SUBJECT] || '';
          const b = row[SUBJECT] || '';
          let bothLabelled = true;
          if (a && b) {
            if (a !== b) return;
          } else if (a || b) {
            bothLabelled = false;
            if (!singleSubject) { row.__blocked = true; return; }
          }
          const delta = Math.abs(row.timestamp - anchorRow.timestamp);
          if (delta <= toleranceMs) candidates.push([delta, anchorIndex, index, bothLabelled]);
        });
      });
      candidates.sort((x, y) => x[0] - y[0] || x[1] - y[1] || x[2] - y[2]);
      const takenAnchor = new Set();
      candidates.forEach(([, anchorIndex, index, bothLabelled]) => {
        if (takenAnchor.has(anchorIndex) || rowTaken.has(index)) return;
        partners.get(anchorIndex).push(index);
        takenAnchor.add(anchorIndex);
        rowTaken.add(index);
        records[index].__assigned = true;
        if (!bothLabelled) unlabelledJoins += 1;
      });
    });
    blockedJoins = records.filter((row) => row.__blocked && !row.__assigned).length;

    const out = [];
    let matched = 0;
    let multi = 0;
    const rolesByAnchor = new Map();
    anchorIndexes.forEach((anchorIndex) => {
      const base = stripInternal(records[anchorIndex]);
      const partnerIndexes = partners.get(anchorIndex);
      rolesByAnchor.set(anchorIndex, partnerIndexes.map((i) => records[i].__role));
      if (partnerIndexes.length) {
        matched += 1;
        partnerIndexes.forEach((i) => coalesce(base, stripInternal(records[i])));
      }
      const names = [records[anchorIndex].__stream]
        .concat(partnerIndexes.map((i) => records[i].__stream))
        .filter((value, i, list) => list.indexOf(value) === i);
      base.source = names.join('+');
      base.flags = addFlag(base.flags, `align:${names.join('+')}`);
      if (!partnerIndexes.length) base.flags = addFlag(base.flags, 'align_unmatched');
      if (new Set(rolesByAnchor.get(anchorIndex)).size > 1 || partnerIndexes.length > 1) multi += 1;
      out.push(base);
    });

    records.forEach((row, index) => {
      if (row.__role === anchor.role && anchorIndexes.includes(index)) return;
      if (row.__assigned) return;
      const base = stripInternal(row);
      base.source = row.__stream;
      base.flags = addFlag(base.flags, `align:${row.__stream}`);
      base.flags = addFlag(base.flags, 'align_unmatched');
      out.push(base);
    });

    const streamReports = prepared.map((stream) => {
      let matchedRows = 0;
      const byDate = {};
      records.forEach((row, index) => {
        if (row.__stream !== stream.name) return;
        const date = dayKey(row.timestamp);
        const cell = byDate[date] || (byDate[date] = { rows: 0, matched: 0 });
        cell.rows += 1;
        if (row.__role === anchor.role && anchorIndexes.includes(index)) {
          if (partners.get(index).length) { matchedRows += 1; cell.matched += 1; }
        } else if (row.__assigned) {
          matchedRows += 1;
          cell.matched += 1;
        }
      });
      return {
        name: stream.name,
        role: stream.role,
        rows: stream.rows.length,
        matched_rows: matchedRows,
        unmatched_rows: stream.rows.length - matchedRows,
        match_rate_pct: stream.rows.length ? Math.round(matchedRows / stream.rows.length * 1000) / 10 : 0,
        by_date: byDate,
      };
    });

    if (unlabelledJoins) warnings.push(`${unlabelledJoins}개 행에 subject_id가 없어 단일 피험자로 결합했습니다.`);
    if (blockedJoins) warnings.push('여러 피험자 데이터에서 subject_id가 없는 스트림의 결합 후보를 거부했습니다.');

    out.sort((a, b) => String(a[SUBJECT] || '').localeCompare(String(b[SUBJECT] || '')) || a.timestamp - b.timestamp);
    return {
      rows: out,
      report: {
        mode: 'tolerance',
        tolerance_minutes: Number(toleranceMinutes) || 0,
        anchor: anchor.role,
        subject_column: SUBJECT,
        streams: streamReports,
        rows_in: records.length,
        rows_out: out.length,
        anchors: anchorIndexes.length,
        anchors_matched: matched,
        match_rate_pct: anchorIndexes.length ? Math.round(matched / anchorIndexes.length * 1000) / 10 : 0,
        rows_with_multiple_streams: multi,
        warnings,
      },
    };
  }

  function inHourWindow(date, window) {
    const value = toDate(date);
    if (!value) return false;
    const hour = value.getHours() + value.getMinutes() / 60 + value.getSeconds() / 3600;
    const [start, end] = window;
    if (start <= end) return hour >= start && hour < end;
    return hour >= start || hour < end;
  }

  function lagSummary(lags) {
    const values = lags.filter((v) => Number.isFinite(v)).slice().sort((a, b) => a - b);
    if (!values.length) return { n: 0 };
    const total = values.reduce((sum, v) => sum + v, 0);
    const middle = values.length % 2
      ? values[(values.length - 1) / 2]
      : (values[values.length / 2 - 1] + values[values.length / 2]) / 2;
    return {
      n: values.length,
      min: round(values[0], 1),
      median: round(middle, 1),
      mean: round(total / values.length, 1),
      max: round(values[values.length - 1], 1),
      unit: 'minutes before the anchor (look-back only)',
    };
  }

  function alignOvernight(prepared, anchor, options = {}) {
    const lookbackHours = Number.isFinite(Number(options.overnightLookbackHours))
      ? Number(options.overnightLookbackHours) : OVERNIGHT_LOOKBACK_HOURS;
    const window = Array.isArray(options.morningWindow) ? options.morningWindow : MORNING_WINDOW;
    const lookbackMs = lookbackHours * 3600000;
    const records = [];
    prepared.forEach((stream) => {
      stream.rows.forEach((row) => {
        records.push({ ...row, __stream: stream.name, __role: stream.role, __assigned: false });
      });
    });
    const anchorIndexes = [];
    const outsideIndexes = [];
    records.forEach((row, index) => {
      if (row.__role !== anchor.role) return;
      if (inHourWindow(row.timestamp, window)) anchorIndexes.push(index);
      else outsideIndexes.push(index);
    });
    const anchorSet = new Set(anchorIndexes);
    const knownSubjects = new Set(records.map((r) => r[SUBJECT]).filter(Boolean));
    const singleSubject = knownSubjects.size <= 1;
    const compatible = (left, right) => {
      const a = left[SUBJECT] || '';
      const b = right[SUBJECT] || '';
      if (a && b) return a === b;
      if (a || b) return singleSubject;
      return true;
    };
    const roles = [...new Set(records.map((r) => r.__role))].filter((role) => role !== anchor.role);
    roles.sort((a, b) => ROLE_ORDER.indexOf(a) - ROLE_ORDER.indexOf(b));
    const partners = new Map();
    anchorIndexes.forEach((index) => partners.set(index, []));
    const warnings = [];
    let unlabelledJoins = 0;

    roles.forEach((role) => {
      const candidates = [];
      records.forEach((row, index) => {
        if (row.__role !== role || row.__assigned) return;
        anchorIndexes.forEach((anchorIndex) => {
          const anchorRow = records[anchorIndex];
          if (!compatible(anchorRow, row)) return;
          const lag = anchorRow.timestamp - row.timestamp;
          // One-sided: a reading after the cuff is never pulled back onto it.
          if (lag >= 0 && lag <= lookbackMs) candidates.push([lag, anchorIndex, index]);
        });
      });
      candidates.sort((x, y) => x[0] - y[0] || x[1] - y[1] || x[2] - y[2]);
      const takenAnchor = new Set();
      candidates.forEach(([lag, anchorIndex, index]) => {
        if (takenAnchor.has(anchorIndex) || records[index].__assigned) return;
        partners.get(anchorIndex).push(index);
        takenAnchor.add(anchorIndex);
        records[index].__assigned = true;
        records[index].__lagMinutes = Math.round((lag / 60000) * 10) / 10;
        if (!(records[anchorIndex][SUBJECT] && records[index][SUBJECT])) unlabelledJoins += 1;
      });
    });

    const out = [];
    let matched = 0;
    let multi = 0;
    const matches = [];
    const lags = [];
    const rolesByAnchor = new Map();
    anchorIndexes.forEach((anchorIndex) => {
      const anchorRow = records[anchorIndex];
      const base = stripInternal(anchorRow);
      const partnerIndexes = partners.get(anchorIndex);
      rolesByAnchor.set(anchorIndex, partnerIndexes.map((i) => records[i].__role));
      if (partnerIndexes.length) {
        matched += 1;
        partnerIndexes.forEach((i) => {
          coalesce(base, stripInternal(records[i]));
          const lag = records[i].__lagMinutes;
          lags.push(lag);
          if (matches.length < MATCH_LOG_LIMIT) {
            matches.push({
              subject_id: base[SUBJECT] || null,
              anchor: fmtStamp(anchorRow.timestamp),
              stream: records[i].__stream,
              role: records[i].__role,
              observed_at: fmtStamp(records[i].timestamp),
              lag_minutes: lag,
            });
          }
        });
      }
      const names = [anchorRow.__stream]
        .concat(partnerIndexes.map((i) => records[i].__stream))
        .filter((value, i, list) => list.indexOf(value) === i);
      base.source = names.join('+');
      base.flags = addFlag(base.flags, `align:${names.join('+')}`);
      base.flags = addFlag(base.flags, 'align:overnight_morning');
      if (!partnerIndexes.length) base.flags = addFlag(base.flags, 'align_unmatched');
      if (new Set(rolesByAnchor.get(anchorIndex)).size > 1 || partnerIndexes.length > 1) multi += 1;
      out.push(base);
    });

    const unmatched = [];
    const unmatchedReasons = {};
    anchorIndexes.forEach((anchorIndex) => {
      const anchorRow = records[anchorIndex];
      const have = new Set(partners.get(anchorIndex).map((i) => records[i].__role));
      roles.forEach((role) => {
        if (have.has(role)) return;
        const roleRows = records.filter((row) => row.__role === role);
        const sameSubject = roleRows.filter((row) => compatible(anchorRow, row));
        let inWindow = false;
        let afterOnly = false;
        sameSubject.forEach((row) => {
          const delta = anchorRow.timestamp - row.timestamp;
          if (delta >= 0 && delta <= lookbackMs) inWindow = true;
          else if (delta < 0 && -delta <= lookbackMs) afterOnly = true;
        });
        let reason;
        if (inWindow) reason = 'already_matched_to_another_anchor';
        else if (afterOnly) reason = 'only_after_anchor';
        else if (!roleRows.length) reason = 'stream_not_present';
        else if (!sameSubject.length) reason = 'no_row_for_this_subject';
        else reason = 'outside_lookback_window';
        const key = `${role}:${reason}`;
        unmatchedReasons[key] = (unmatchedReasons[key] || 0) + 1;
        if (unmatched.length < MATCH_LOG_LIMIT) {
          unmatched.push({
            subject_id: anchorRow[SUBJECT] || null,
            anchor: fmtStamp(anchorRow.timestamp),
            role,
            reason,
          });
        }
      });
    });

    outsideIndexes.forEach((index) => {
      const row = records[index];
      const base = stripInternal(row);
      base.source = row.__stream;
      base.flags = addFlag(base.flags, `align:${row.__stream}`);
      base.flags = addFlag(base.flags, 'align:overnight_morning');
      base.flags = addFlag(base.flags, 'align_outside_morning_window');
      base.flags = addFlag(base.flags, 'align_unmatched');
      out.push(base);
    });

    records.forEach((row, index) => {
      if (row.__role === anchor.role || row.__assigned) return;
      const base = stripInternal(row);
      base.source = row.__stream;
      base.flags = addFlag(base.flags, `align:${row.__stream}`);
      base.flags = addFlag(base.flags, 'align:overnight_morning');
      base.flags = addFlag(base.flags, 'align_unmatched');
      out.push(base);
    });

    const streamReports = prepared.map((stream) => {
      let matchedRows = 0;
      const byDate = {};
      records.forEach((row, index) => {
        if (row.__stream !== stream.name) return;
        const date = dayKey(row.timestamp);
        const cell = byDate[date] || (byDate[date] = { rows: 0, matched: 0 });
        cell.rows += 1;
        if (row.__assigned) {
          matchedRows += 1;
          cell.matched += 1;
        } else if (row.__role === anchor.role && anchorSet.has(index) && (partners.get(index) || []).length) {
          matchedRows += 1;
          cell.matched += 1;
        }
      });
      return {
        name: stream.name,
        role: stream.role,
        rows: stream.rows.length,
        matched_rows: matchedRows,
        unmatched_rows: stream.rows.length - matchedRows,
        match_rate_pct: stream.rows.length ? Math.round(matchedRows / stream.rows.length * 1000) / 10 : 0,
        by_date: byDate,
      };
    });

    if (!anchorIndexes.length) {
      warnings.push(`0${window[0]}:00–${window[1]}:00 안에 ${anchor.role === 'bp' ? '커프 혈압' : anchor.role} 행이 없어 앵커를 만들지 못했습니다.`);
    }
    if (unlabelledJoins) warnings.push(`${unlabelledJoins}개 행에 subject_id가 없어 단일 피험자로 결합했습니다.`);
    if (outsideIndexes.length) {
      warnings.push(`${outsideIndexes.length}개 ${anchor.role} 행이 아침 창 밖이라 별도 행으로 유지했습니다(align_outside_morning_window).`);
    }

    out.sort((a, b) => String(a[SUBJECT] || '').localeCompare(String(b[SUBJECT] || '')) || a.timestamp - b.timestamp);
    return {
      rows: out,
      report: {
        mode: 'overnight_morning',
        preset: 'overnight_morning',
        tolerance_minutes: Math.round(lookbackHours * 60 * 10) / 10,
        anchor: anchor.role,
        subject_column: SUBJECT,
        streams: streamReports,
        rows_in: records.length,
        rows_out: out.length,
        anchors: anchorIndexes.length,
        anchors_matched: matched,
        match_rate_pct: anchorIndexes.length ? Math.round(matched / anchorIndexes.length * 1000) / 10 : 0,
        rows_with_multiple_streams: multi,
        warnings,
        overnight_lookback_hours: lookbackHours,
        morning_window: window,
        anchors_outside_window: outsideIndexes.length,
        lag_minutes: lagSummary(lags),
        matches,
        matches_truncated: lags.length > MATCH_LOG_LIMIT,
        unmatched,
        unmatched_reasons: unmatchedReasons,
      },
    };
  }

  function alignDaily(prepared) {
    const merged = new Map();
    const order = [];
    const countsByStream = new Map();
    const joinedByStream = new Map();
    const streamReports = prepared.map((stream) => ({
      name: stream.name, role: stream.role, rows: stream.rows.length, matched_rows: 0, unmatched_rows: 0, match_rate_pct: null,
    }));
    prepared.forEach((stream) => {
      const buckets = new Map();
      stream.rows.forEach((row) => {
        if (!(row.timestamp instanceof Date)) return;
        const key = `${row[SUBJECT] || ''}||${dayKey(row.timestamp)}`;
        if (!buckets.has(key)) buckets.set(key, []);
        buckets.get(key).push(row);
      });
      const counts = countsByStream.get(stream.name) || {};
      buckets.forEach((group, key) => {
        const date = key.split('||')[1];
        counts[date] = (counts[date] || 0) + group.length;
        if (!merged.has(key)) {
          const [subject, date] = key.split('||');
          merged.set(key, {
            timestamp: new Date(`${date}T00:00:00`),
            subject_id: subject || null,
            source: '',
            condition: null,
            flags: null,
            notes: null,
            __streams: [],
          });
          order.push(key);
        }
        const target = merged.get(key);
        const averaged = {};
        METRIC_COLUMNS.forEach((metric) => {
          const list = values(group, metric);
          averaged[metric] = list.length ? mean(list) : NaN;
        });
        averaged.condition = group.map((r) => r.condition).find(Boolean) || null;
        averaged.notes = group.map((r) => r.notes).find(Boolean) || null;
        coalesce(target, averaged);
        target.__streams.push(stream.name);
      });
      countsByStream.set(stream.name, counts);
    });
    let multi = 0;
    const out = order.map((key) => {
      const row = merged.get(key);
      const names = [...new Set(row.__streams)];
      delete row.__streams;
      if (names.length > 1) multi += 1;
      row.source = names.join('+');
      row.flags = addFlag(row.flags, `align:${names.join('+')}`);
      if (names.length < 2) row.flags = addFlag(row.flags, 'align_unmatched');
      row.__names = names;
      return row;
    });
    // A day is joined for a stream when that stream's rows of the day went into
    // an output row that also carries another stream. Input rows stay the unit.
    out.forEach((row) => {
      const names = row.__names || [];
      if (names.length < 2) return;
      const date = dayKey(row.timestamp);
      names.forEach((name) => {
        const joined = joinedByStream.get(name) || {};
        joined[date] = true;
        joinedByStream.set(name, joined);
      });
    });
    out.sort((a, b) => String(a[SUBJECT] || '').localeCompare(String(b[SUBJECT] || '')) || a.timestamp - b.timestamp);
    streamReports.forEach((entry) => {
      const counts = countsByStream.get(entry.name) || {};
      const joined = joinedByStream.get(entry.name) || {};
      const byDate = {};
      let matchedRows = 0;
      Object.keys(counts).forEach((date) => {
        byDate[date] = { rows: counts[date], matched: joined[date] ? counts[date] : 0 };
        matchedRows += byDate[date].matched;
      });
      entry.by_date = byDate;
      entry.matched_rows = matchedRows;
      entry.unmatched_rows = entry.rows - matchedRows;
      entry.match_rate_pct = entry.rows ? Math.round(matchedRows / entry.rows * 1000) / 10 : 0;
    });
    out.forEach((row) => { delete row.__names; });
    return {
      rows: out,
      report: {
        mode: 'daily',
        tolerance_minutes: 0,
        anchor: 'date',
        subject_column: SUBJECT,
        streams: streamReports,
        rows_in: prepared.reduce((sum, s) => sum + s.rows.length, 0),
        rows_out: out.length,
        anchors: out.length,
        anchors_matched: multi,
        match_rate_pct: out.length ? Math.round(multi / out.length * 1000) / 10 : 0,
        rows_with_multiple_streams: multi,
        warnings: ['일별 집계는 피험자·날짜별 평균으로 결합했습니다.'],
      },
    };
  }

  function isoDatesBetween(first, last, maxDays = 1000) {
    const out = [];
    const start = new Date(`${first}T00:00:00`);
    const end = new Date(`${last}T00:00:00`);
    for (let stamp = start; stamp <= end; stamp = new Date(stamp.getTime() + 86400000)) {
      out.push(fmtDate(stamp));
      if (out.length > maxDays * 4) break;
    }
    return out;
  }

  function dateRuns(dates) {
    const runs = [];
    let previous = null;
    dates.forEach((value) => {
      const stamp = new Date(`${value}T00:00:00`);
      if (previous && Math.round((stamp - previous) / 86400000) === 1) {
        runs[runs.length - 1].end = value;
        runs[runs.length - 1].days += 1;
      } else {
        runs.push({ start: value, end: value, days: 1 });
      }
      previous = stamp;
    });
    return runs;
  }

  function buildTimelineGapMap(streams, report) {
    const prepared = streams.map((stream, index) => ({
      name: streamName(stream, index),
      role: roleOf(stream.rows),
      rows: stream.rows,
    }));
    const reportStreams = new Map();
    ((report && report.streams) || []).forEach((stream) => reportStreams.set(stream.name, stream));
    const rowsByDate = new Map();
    const subjectsByDate = new Map();
    const datesSeen = new Set();
    prepared.forEach((stream) => {
      const counts = {};
      const subjects = {};
      stream.rows.forEach((row) => {
        const date = dayKey(row.timestamp);
        if (!date) return;
        counts[date] = (counts[date] || 0) + 1;
        if (!subjects[date]) subjects[date] = new Set();
        if (row[SUBJECT]) subjects[date].add(String(row[SUBJECT]));
        datesSeen.add(date);
      });
      rowsByDate.set(stream.name, counts);
      subjectsByDate.set(stream.name, subjects);
    });
    const sortedDates = [...datesSeen].sort();
    if (!sortedDates.length) {
      return {
        mode: report ? report.mode : null,
        alignment_known: false,
        span: { start: null, end: null, days: 0, truncated: false },
        streams: prepared.map((s) => ({ name: s.name, role: s.role })),
        dates: [],
        cells: [],
        summary: { dates: 0, streams: prepared.length, cells: 0, cells_matched: 0, cells_partial: 0, cells_unmatched: 0, cells_missing: 0, missing_dates: 0, coverage_pct: 0, join_rate_pct: 0, per_stream: {}, gaps: [] },
      };
    }
    const first = sortedDates[0];
    const last = sortedDates[sortedDates.length - 1];
    const fullSpan = isoDatesBetween(first, last);
    const truncated = fullSpan.length > 1000;
    const dates = truncated ? fullSpan.slice(-1000) : fullSpan;
    const cells = [];
    dates.forEach((date) => {
      prepared.forEach((stream) => {
        const counts = rowsByDate.get(stream.name) || {};
        const rows = counts[date] || 0;
        const info = (reportStreams.get(stream.name) || {}).by_date || {};
        const dayInfo = info[date];
        let status;
        let matched;
        if (rows === 0) { status = 'missing'; matched = 0; }
        else if (!dayInfo) { status = 'present'; matched = null; }
        else {
          matched = Number(dayInfo.matched) || 0;
          if (matched >= rows) status = 'matched';
          else if (matched <= 0) status = 'unmatched';
          else status = 'partial';
        }
        cells.push({
          date,
          stream: stream.name,
          role: stream.role,
          rows,
          matched_rows: matched,
          unmatched_rows: matched === null ? null : rows - matched,
          status,
          subjects: [...((subjectsByDate.get(stream.name) || {})[date] || [])].sort(),
        });
      });
    });
    const perStream = {};
    prepared.forEach((stream) => {
      const streamCells = cells.filter((cell) => cell.stream === stream.name);
      const rowsTotal = streamCells.reduce((sum, cell) => sum + cell.rows, 0);
      const matchedTotal = streamCells.reduce((sum, cell) => sum + (cell.matched_rows || 0), 0);
      const missing = streamCells.filter((cell) => cell.status === 'missing').map((cell) => cell.date);
      const gaps = dateRuns(missing);
      perStream[stream.name] = {
        role: stream.role,
        dates_present: streamCells.filter((cell) => cell.rows > 0).length,
        dates_missing: missing.length,
        cells_matched: streamCells.filter((cell) => cell.status === 'matched').length,
        cells_partial: streamCells.filter((cell) => cell.status === 'partial').length,
        cells_unmatched: streamCells.filter((cell) => cell.status === 'unmatched').length,
        cells_missing: missing.length,
        rows: rowsTotal,
        matched_rows: matchedTotal,
        join_rate_pct: rowsTotal ? Math.round(matchedTotal / rowsTotal * 1000) / 10 : 0,
        longest_gap_days: gaps.reduce((max, gap) => Math.max(max, gap.days), 0),
        gaps,
      };
    });
    const covered = cells.filter((cell) => cell.status === 'matched' || cell.status === 'partial').length;
    const rowsTotal = Object.values(perStream).reduce((sum, entry) => sum + entry.rows, 0);
    const matchedTotal = Object.values(perStream).reduce((sum, entry) => sum + entry.matched_rows, 0);
    const summary = {
      dates: dates.length,
      streams: prepared.length,
      cells: cells.length,
      cells_matched: cells.filter((cell) => cell.status === 'matched').length,
      cells_partial: cells.filter((cell) => cell.status === 'partial').length,
      cells_unmatched: cells.filter((cell) => cell.status === 'unmatched').length,
      cells_missing: cells.filter((cell) => cell.status === 'missing').length,
      missing_dates: new Set(cells.filter((cell) => cell.status === 'missing').map((cell) => cell.date)).size,
      coverage_pct: cells.length ? Math.round(covered / cells.length * 1000) / 10 : 0,
      join_rate_pct: rowsTotal ? Math.round(matchedTotal / rowsTotal * 1000) / 10 : 0,
      per_stream: perStream,
      gaps: Object.values(perStream).flatMap((entry) => entry.gaps),
    };
    return {
      generated_by: `heartmetric ${VERSION}-web`,
      mode: report ? report.mode : null,
      parameters: {
        tolerance_minutes: report ? report.tolerance_minutes : null,
        overnight_lookback_hours: report ? report.overnight_lookback_hours : null,
        morning_window: report ? report.morning_window : null,
        anchor: report ? report.anchor : null,
        subject_column: SUBJECT,
      },
      alignment_known: Boolean(reportStreams.size),
      span: { start: first, end: last, days: fullSpan.length, truncated },
      streams: prepared.map((s) => ({ name: s.name, role: s.role })),
      dates,
      cells,
      summary,
      note: '관측이 없는 칸은 결측이며 보간·대체하지 않습니다. present는 행 수만 알고 그날의 결합 보고가 없는 상태입니다.',
    };
  }

  function splitCohortStreams(rows) {
    const bp = rows.map((row) => ({
      timestamp: new Date(row.timestamp),
      subject_id: row.subject_id,
      source: 'cuff_bp',
      condition: row.condition,
      sbp: row.sbp,
      dbp: row.dbp,
    }));
    const wearable = rows.map((row) => ({
      timestamp: new Date(row.timestamp.getTime() + 3 * 60000),
      subject_id: row.subject_id,
      source: 'wearable',
      condition: row.condition,
      hr: row.hr,
      rmssd: row.rmssd,
      sdnn: row.sdnn,
    }));
    const environment = rows.map((row) => ({
      timestamp: new Date(row.timestamp.getTime() - 7 * 60000),
      subject_id: row.subject_id,
      source: 'environment',
      condition: row.condition,
      temp_c: row.temp_c,
      humidity_pct: row.humidity_pct,
      pm25: row.pm25,
      pm10: row.pm10,
      green_index: row.green_index,
      forest: row.forest,
    }));
    return [
      { name: 'cuff_bp.csv', rows: bp },
      { name: 'wearable.json', rows: wearable },
      { name: 'environment.csv', rows: environment },
    ];
  }

  /* ------------------------------------------------------------ methodology */
  const REFERENCES = {
    pm25: 'WHO (2005) Air Quality Guidelines — 24-hour PM2.5 interim target 1 = 35 µg/m³ (2021 지침값은 15 µg/m³)',
    welcoming: 'Lakens, D. (2013). Calculating and reporting effect sizes. Front. Psychol. 4:863',
    welch: 'Welch, B. L. (1947). The generalization of Student\'s problem. Biometrika 34:28–35',
    permutation: 'Sign-flip randomization test — 조건 교환 가능성만 가정',
    sign: 'Exact two-sided binomial sign test',
    pearson: 'Pearson product-moment correlation · p from t = r√((n−2)/(1−r²))',
    spearman: 'Spearman rank correlation (average ranks, t approximation)',
    ols: 'Ordinary least squares · slope tested with t = b1/SE(b1)',
    bh: 'Benjamini, Y. & Hochberg, Y. (1995). Controlling the false discovery rate. J. R. Stat. Soc. B 57(1):289–300',
    holm: 'Holm, S. (1979). A simple sequentially rejective multiple test procedure. Scand. J. Stat. 6(2):65–70',
    overnight: '야간 집계(03:00 배치)와 아침 커프를 잇는 결합 프리셋 — Oura API v2에 혈압 엔드포인트 없음',
    gapmap: '일자×스트림 커버리지 감사 — 행 수와 결합 행, 결측일. 보간·이동·대체 없음',
    laird: 'Laird, N. M. & Ware, J. H. (1982). Random-effects models for longitudinal data. Biometrics 38(4):963–974. DOI 10.2307/2529876',
    nakagawa: 'Nakagawa, S. & Schielzeth, H. (2013). A general and simple method for obtaining R² from GLMMs. Methods Ecol. Evol. 4(2):133–142. DOI 10.1111/j.2041-210x.2012.00261.x',
    lme4: 'Bates, D., Mächler, M., Bolker, B. & Walker, S. (2015). Fitting linear mixed-effects models using lme4. J. Stat. Softw. 67(1):1–48. DOI 10.18637/jss.v067.i01',
    pinheiro: 'Pinheiro, J. C. & Bates, D. M. (2000). Mixed-Effects Models in S and S-PLUS. Springer. DOI 10.1007/b98882',
    selfLiang: 'Self, S. G. & Liang, K.-Y. (1987). Asymptotic properties of MLE and likelihood ratio tests under nonstandard conditions. JASA 82(398):605–610',
    stramLee: 'Stram, D. O. & Lee, J. W. (1994). Variance components testing in the longitudinal mixed effects model. Biometrics 50(4):1171–1177',
    efron: 'Efron, B. & Tibshirani, R. J. (1993). An Introduction to the Bootstrap. Chapman & Hall',
    dipping: 'Ambulatory BP convention — normal 10–20 %, non-dipper 0–10 %, reverse < 0 %, extreme > 20 %',
    taskForce: 'Task Force of the ESC and NASPE (1996). Heart rate variability: standards of measurement, physiological interpretation, and clinical use. Circulation 93(5):1043–1065',
    shaffer: 'Shaffer, F. & Ginsberg, J. P. (2017). An Overview of Heart Rate Variability Metrics and Norms. Front. Public Health 5:258. DOI 10.3389/fpubh.2017.00258',
    rriScreen: 'R-R screening convention — 300–2000 ms window, successive change > 20 % treated as an artifact candidate. A cleaning convention, not a diagnosis',
  };

  const METHODOLOGY = [
    { key: 'sbp', label: '수축기 혈압 (SBP)', unit: 'mmHg', kind: 'measured', formula: null, boundary: '커프 측정만이 혈압의 근거입니다. Oura API v2에는 혈압 엔드포인트가 없습니다.' },
    { key: 'dbp', label: '이완기 혈압 (DBP)', unit: 'mmHg', kind: 'measured', formula: null, boundary: 'SBP ≤ DBP인 모순 쌍은 분석에서 제외하고 QC에 기록합니다.' },
    { key: 'hr', label: '심박수 (HR)', unit: 'bpm', kind: 'measured', formula: null, boundary: '기기별 평균 구간이 다릅니다(야간 평균·안정 심박·순간 심박).' },
    { key: 'rmssd', label: 'HRV — RMSSD', unit: 'ms', kind: 'measured', formula: null, boundary: 'Oura는 RMSSD, Apple Health는 SDNN을 보고합니다. 서로 변환하지 않습니다.' },
    { key: 'sdnn', label: 'HRV — SDNN', unit: 'ms', kind: 'measured', formula: null, boundary: 'RMSSD와 다른 양이며 기록 구간도 다릅니다. 대체하지 않습니다.' },
    { key: 'pnn50', label: 'HRV — pNN50', unit: '%', kind: 'measured', formula: null, boundary: '기기가 보고한 pNN50과 RRI에서 계산한 값은 정제 규칙·구간이 다를 수 있습니다. 50 ms 문턱에 민감합니다.' },
    { key: 'rri', label: 'R-R 간격 원시값 (RRI / IBI)', unit: 'ms (초 단위면 ×1000)', kind: 'measured', formula: null, boundary: '박동 간격 원시값입니다. 앱의 HRV 요약(예: Apple 건강의 SDNN)과 다른 층위이며, 원시 파일이 있을 때만 여기서 지표를 계산합니다.' },
    { key: 'rri_unit', label: 'RRI 단위 자동 감지', unit: 's → ms', kind: 'derived', formula: 'median(RRI) < 10 → 초로 보고 ×1000, 그 외 ms', boundary: '중앙값 하나로 정하는 규칙입니다. 감지된 단위와 배율은 경고에 기록됩니다.' },
    { key: 'rri_artifact_filter', label: 'RRI 아티팩트 정제', unit: 'ms · %', kind: 'derived', formula: '<300 ms · >2000 ms 제거 · 직전 유지 간격 대비 >20% 변화 제외 · artifact_pct 기록', boundary: '제거된 간격은 연속 차분에 쓰지 않아 인위적 큰 차이를 만들지 않습니다. 제거 비율이 높은 epoch는 신호 품질 경고입니다.' },
    { key: 'rmssd_from_rri', label: 'HRV — RMSSD (RRI 산출)', unit: 'ms', kind: 'derived', formula: '√(mean(ΔNN²)) — 인접하게 유지된 NN 차분만 사용', boundary: '박동 원시값에서만 계산됩니다. 간격이 적은 epoch는 건너뜁니다.' },
    { key: 'sdnn_from_rri', label: 'HRV — SDNN (RRI 산출)', unit: 'ms', kind: 'derived', formula: '표준편차(NN), ddof = 1', boundary: 'SDNN은 구간 길이에 따라 커지므로 epoch 길이가 다른 값과 비교하지 않습니다.' },
    { key: 'pnn50_from_rri', label: 'HRV — pNN50 (RRI 산출)', unit: '%', kind: 'derived', formula: '|ΔNN| > 50 ms 비율 × 100', boundary: '아티팩트가 남아 있으면 크게 흔들립니다. 제거 비율과 함께 읽으세요.' },
    { key: 'hr_from_rri', label: '평균 심박수 (RRI 산출)', unit: 'bpm', kind: 'derived', formula: '60000 / mean(NN)', boundary: '간격 평균의 역수입니다. 워치의 순간·안정 심박과는 다른 평균입니다.' },
    { key: 'rri_epoch', label: 'RRI epoch 집계', unit: 'epoch (기본 300초)', kind: 'derived', formula: '첫 박동에서 300초 경과 또는 5초 이상 박동 없음 → 새 epoch; 유효 간격 20개 미만 epoch는 제외', boundary: '집계 창은 우리가 고른 값입니다. 수면·운동을 나누려면 같은 파일을 다른 epoch로 다시 집계해 비교하세요.' },
    { key: 'pm25', label: '초미세먼지 (PM2.5)', unit: 'µg/m³', kind: 'measured', formula: null, boundary: '측정소 값은 개인 흡입량이 아닙니다.' },
    { key: 'temp_c', label: '기온', unit: '°C', kind: 'measured', formula: null, boundary: '측정 지점의 대표값이며 개인 노출과 다를 수 있습니다.' },
    { key: 'green_index', label: '녹지지수', unit: '0–1', kind: 'measured', formula: null, boundary: '0–100 스케일은 자동으로 1/100 합니다.' },
    { key: 'map', label: '평균동맥압 (MAP)', unit: 'mmHg', kind: 'derived', formula: 'DBP + (SBP − DBP) / 3', boundary: '동맥압 파형의 적분이 아니라 두 점에서 계산한 근사입니다.' },
    { key: 'pp', label: '맥압 (PP)', unit: 'mmHg', kind: 'derived', formula: 'SBP − DBP', boundary: '큰 맥압은 플래그만 남기고 삭제하지 않습니다.' },
    { key: 'dipping', label: '야간 하강률', unit: '%', kind: 'derived', formula: '(주간평균 − 야간평균) / 주간평균 × 100', boundary: '야간 22:00–06:00, 주·야 각 2회 이상 필요. 수면이 아니라 시계 시간 기준입니다.' },
    { key: 'hrv_recovery', label: 'HRV 회복 지수', unit: 'index', kind: 'derived', formula: '야간 HRV / 주간 HRV × 100', boundary: '임상 기준값이 없습니다. 야간 측정이 없으면 그날 첫 측정을 기저로 씁니다.' },
    { key: 'bp_load', label: '혈압 부하', unit: '%', kind: 'derived', formula: 'SBP ≥ 130 또는 DBP ≥ 80 비율', boundary: '역치는 코드에서 바꿀 수 있는 관례값이며 진단이 아닙니다.' },
    { key: 'env_load', label: '환경 부하 (행별)', unit: '0–1', kind: 'exploratory', formula: 'mean( clamp(PM2.5/35) · clamp(|기온−22|/15) · (1−녹지) )', boundary: '혈압·HRV를 포함하지 않아 상관분석의 순환논리를 피했습니다.' },
    { key: 'stress_index', label: '환경 스트레스 지수', unit: '0–100', kind: 'exploratory', formula: '0.30·BP부하 + 0.25·HRV억제 + 0.20·PM2.5 + 0.15·열부담 + 0.10·HR부하', boundary: '연구실 요약 지수이며 임상 위험 점수가 아닙니다.' },
    { key: 'welch_t', label: 'Welch t-test', unit: 't, df, p', kind: 'derived', formula: 't = (x̄a − x̄b) / √(s²a/na + s²b/nb)', boundary: '서로 다른 관측일 때. 같은 사람의 반복 측정에는 대응표본을 쓰세요.' },
    { key: 'paired_t', label: '대응표본 t-test', unit: 't, df = n−1', kind: 'derived', formula: 't = mean(d) / (SD(d)/√n)', boundary: 'subject_id가 양쪽 조건에 모두 있어야 합니다. 없으면 시간순 짝짓기로 대체합니다.' },
    { key: 'cohens_dz', label: "Cohen's d_z", unit: 'SD units', kind: 'derived', formula: 'd_z = mean(a − b) / SD(a − b)', boundary: '대응 설계의 효과크기입니다. 독립표본 d와 같은 축으로 비교하지 않습니다.' },
    { key: 'permutation_p', label: '순열(sign-flip) p', unit: 'p', kind: 'derived', formula: '5,000회 부호 뒤집기 중 관측 |평균차| 이상의 비율', boundary: '분포 가정이 없는 대안이며 몬테카를로 근사입니다.' },
    { key: 'sign_test_p', label: '부호 검정 p', unit: 'p', kind: 'derived', formula: '양(+) 차이 개수에 대한 양측 이항검정', boundary: '차이의 크기를 무시하고 방향만 봅니다. 0 차이는 제외합니다.' },
    { key: 'pearson_r', label: 'Pearson r', unit: '−1…1', kind: 'derived', formula: 'Σ(x−x̄)(y−ȳ) / √(Σ(x−x̄)²·Σ(y−ȳ)²)', boundary: '선형 관계만 봅니다. 자기상관이 있으면 p가 실제보다 작아집니다.' },
    { key: 'spearman_rho', label: 'Spearman ρ', unit: '−1…1', kind: 'derived', formula: '평균 순위의 Pearson 상관', boundary: '단조 관계를 봅니다. 동점이 많으면 압축됩니다.' },
    { key: 'ols_slope', label: '단순 선형회귀 기울기', unit: 'y per x', kind: 'derived', formula: 'b1 = Σ(x−x̄)(y−ȳ)/Σ(x−x̄)², b0 = ȳ − b1·x̄', boundary: '관측 범위 밖으로 외삽하지 않습니다. 공변량은 보정하지 않습니다.' },
    { key: 'benjamini_hochberg', label: 'BH-FDR 보정 q-값', unit: 'q (0–1)', kind: 'derived', formula: 'q_(i) = min_{j≥i} m·p_(j)/j, 0–1 절단; q ≤ 0.05면 FDR 5% 유의', boundary: '같은 표의 지표 수 m이 기준입니다. 지표를 더하면 q가 바뀌므로 표에 없는 지표를 "검정 안 함"으로 읽지 마세요.' },
    { key: 'holm_bonferroni', label: 'Holm–Bonferroni 보정 p', unit: 'p_holm (0–1)', kind: 'derived', formula: 'p_holm_(i) = max_{j≤i} min(1, (m−j+1)·p_(j)); ≤ 0.05면 FWER 5% 유의', boundary: 'BH보다 보수적입니다. 두 방법이 다른 결론을 내면 둘 다 보고하고 유리한 쪽만 고르지 않습니다.' },
    { key: 'lmm_random_intercept', label: '랜덤 절편 혼합효과모형', unit: 'β, SE, z, p', kind: 'derived', formula: 'y_ij = x_ij′β + u_i + e_ij, u_i~N(0,σ²_subject), e_ij~N(0,σ²_resid); REML', boundary: '사람마다 하나의 안정된 절편만 가정합니다. 조건 효과의 개인차(랜덤 기울기)·이월효과는 담지 못하고, p는 분산성분을 조건으로 한 Wald z로 소표본에서 반보수적입니다.' },
    { key: 'icc', label: '급내상관 ICC', unit: '0–1', kind: 'derived', formula: 'σ²_subject / (σ²_subject + σ²_resid)', boundary: '전체 분산 중 사람 사이 고정 차이의 비율입니다. 0이면 OLS와 비슷하고, 표본이 작으면 추정이 불안정합니다.' },
    { key: 'nakagawa_r2', label: 'Nakagawa R² (marginal · conditional)', unit: '0–1', kind: 'derived', formula: 'R²m = σ²_fixed / (σ²_fixed + σ²_subject + σ²_resid); R²c = (σ²_fixed + σ²_subject) / (…)', boundary: '설명된 분산의 비율일 뿐 예측 정확도가 아니며, 변수를 더하면 자동으로 올라갑니다. 다른 데이터셋의 R²와 직접 비교하지 않습니다.' },
    { key: 'within_subject_z', label: '피험자 내 Z-score · 기준 Δ', unit: 'SD units · Δ', kind: 'derived', formula: 'z_ij = (y_ij − ȳ_i) / SD_i; Δ_i = ȳ_i(condition) − ȳ_i(baseline)', boundary: '사람 사이 차이는 제거되지만 관측이 적은 사람의 SD는 불안정합니다. Δ는 지정한 기준 조건(기본 urban)의 그 사람 평균 대비입니다.' },
    { key: 'subject_slopes', label: '피험자별 민감도 기울기', unit: 'outcome per predictor', kind: 'exploratory', formula: '사람 i의 OLS 기울기 b_i, n_i ≥ 3 · r_i = 상관', boundary: '한 사람 안의 기울기입니다. high/low는 중앙값 기준의 서술적 분할이며 임상 민감군의 정의가 아닙니다.' },
    { key: 'lmm_random_slope', label: '랜덤 기울기 혼합효과모형', unit: 'β, SE, z, p · 2×2 분산', kind: 'derived', formula: 'y_ij = x_ij′β + u_0i + u_1i·x_ij + e_ij, (u_0i,u_1i)~N(0,D), D 2×2 비구조 (Cholesky 재모수화 · REML)', boundary: '연속 예측변수에서만 적합합니다. 기울기 분산이 식별되지 않아 경계(0 또는 |r|=1)에 붙으면 특이점으로 보고하고 랜덤 절편 모형을 유지합니다.' },
    { key: 'lmm_lrt_aic_bic', label: '모형 비교 — LRT · AIC · BIC', unit: '2Δℓ, p · ΔAIC/ΔBIC', kind: 'derived', formula: '2Δℓ = 2(ℓ_RS − ℓ_RI) (REML); p = ½χ²₁+½χ²₂ 상측확률 · AIC = −2ℓ+2k, BIC = −2ℓ+k·ln(n−p)', boundary: 'H0에서 기울기 분산이 경계에 있어 혼합분포로 보정했고, χ²₂ 기준 p도 함께 봅니다. 피험자가 적으면 p가 작게 나오기 쉽고, 정보기준 차이 2~4는 근소합니다.' },
    { key: 'subject_slope_ci', label: '피험자별 기울기 95% 신뢰구간', unit: 'outcome per predictor', kind: 'derived', formula: 'b_i ± t(0.975, n_i−2)·SE(b_i), SE = √(SSE_i/(n_i−2)/Sxx_i)', boundary: '그 사람 자신의 잔차에서 나온 구간입니다. 넓다고 측정이 틀린 것이 아니며, 구간 겹침은 차이 없음의 검정이 아닙니다.' },
    { key: 'parametric_bootstrap_ci', label: '모수 부트스트랩 (Python 엔진)', unit: 'β · 95% CI · p', kind: 'derived', formula: '적합모형에서 B회 재표본 후 백분위 구간 · β=0 고정 귀무 시뮬레이션의 몬테카를로 p (seed 5020)', boundary: '모형이 참일 때만 유효합니다. 웹 워크벤치는 계산하지 않고 Python 엔진(--bootstrap)에서만 나옵니다.' },
    { key: 'forest_plot_figure', label: '포레스트 플롯 (피험자별 95% CI)', unit: 'SVG · PNG 2×', kind: 'derived', formula: '피험자별 기울기 점 + t(n−2) 95% CI 가로막대 + 0 기준선 + 혼합모형 β 밴드', boundary: '표의 값을 그대로 그립니다. 밴드는 평균적인 사람의 고정효과이며 개인 기울기의 예측구간이 아닙니다.' },
    { key: 'overnight_morning', label: '야간 → 아침 커프 결합', unit: 'n rows · lag min', kind: 'derived', formula: 'anchor = 05:00–12:00 커프, 동일 subject의 0 ≤ (anchor − 관측) ≤ 14시간 행을 가장 가까운 것부터 역할별 1개', boundary: '값을 옮기거나 보간하지 않습니다. 야간 집계는 03:00에 배치된 수면 평균이므로 lag을 함께 읽으세요.' },
    { key: 'timeline_gap_map', label: '스트림 타임라인 갭 맵', unit: 'date × stream cell', kind: 'derived', formula: 'matched(전부 결합) · partial(일부) · unmatched(행은 있으나 미결합) · missing(그날 없음)', boundary: '관측이 없는 칸은 결측이며 메우지 않습니다. 스트림별 관측 기간 차이로 앞뒤가 결측으로 보이는 것은 정상입니다.' },
  ];

  /* ------------------------------------------------------------------ state */
  const state = {
    rows: [],
    mapping: {},
    unmapped: [],
    warnings: [],
    qc: null,
    source: '—',
    fileName: '—',
    files: [],
    alignment: null,
    gapMap: null,
    groupA: 'forest',
    groupB: 'urban',
    paired: false,
    corrX: 'pm25',
    corrY: 'sbp',
    hrvMetric: 'rmssd',
    tolerance: '30',
    rri: null,
  };

  /* --------------------------------------------------------------- rendering */
  function renderAll() {
    renderQc();
    renderSummary();
    renderCompare();
    renderExposure();
    renderPreview();
    renderCharts();
    renderGapMap();
    renderMixed();
    renderRri();
    renderMethodology();
    const disabled = !state.rows.length;
    ['exportCsv', 'exportJson', 'exportMd'].forEach((id) => { const el = $(id); if (el) el.disabled = disabled; });
    if ($('mergeBtn')) $('mergeBtn').disabled = state.files.length < 2;
  }

  function renderFiles() {
    const list = $('fileList');
    $('fileCount').textContent = state.files.length;
    if (!state.files.length) {
      list.innerHTML = '<li class="muted">아직 불러온 파일이 없습니다.</li>';
      return;
    }
    list.innerHTML = state.files.map((file, index) => {
      const role = roleOf(file.loaded.rows);
      const labels = { bp: '혈압', wearable: '웨어러블', environment: '환경', other: '기타' };
      return `<li>
        <span class="file-name">${escapeHtml(file.name)}</span>
        <span class="file-role role-${role}">${labels[role] || role}</span>
        <span class="file-rows">${file.loaded.rows.length}행</span>
        <button class="file-remove" type="button" data-index="${index}" aria-label="빼기">×</button>
      </li>`;
    }).join('');
    list.querySelectorAll('.file-remove').forEach((button) => {
      button.addEventListener('click', () => {
        const index = Number(button.dataset.index);
        state.files.splice(index, 1);
        renderFiles();
        if (state.files.length >= 2) mergeStreams();
        else if (state.files.length === 1) adoptLoaded(state.files[0].loaded, state.files[0].name);
        else resetAnalysis();
      });
    });
  }

  function renderAlignment() {
    const box = $('alignReport');
    if (!box) return;
    const report = state.alignment;
    if (!report) {
      box.innerHTML = '<p class="muted">파일을 2개 이상 올리면 스트림별 결합 행 수와 매칭률을 보여줍니다.</p>';
      return;
    }
    const label = { bp: '혈압', wearable: '웨어러블', environment: '환경', other: '기타' };
    const rows = report.streams.map((stream) => `
      <tr>
        <td class="metric-name">${escapeHtml(stream.name)}</td>
        <td>${label[stream.role] || stream.role}</td>
        <td>${stream.matched_rows} / ${stream.rows}</td>
        <td>${stream.unmatched_rows}</td>
      </tr>`).join('');
    const warnings = (report.warnings || []).map((w) => `<p class="warn">${escapeHtml(w)}</p>`).join('');
    const presetNote = report.mode === 'overnight_morning'
      ? `<p class="muted">야간→아침 프리셋 · 아침 창 ${report.morning_window[0]}:00–${report.morning_window[1]}:00 · 직전 ${report.overnight_lookback_hours}시간 · `
        + `lag 중앙값 ${report.lag_minutes.median ?? '—'}분 (n=${report.lag_minutes.n})`
        + `${Object.keys(report.unmatched_reasons || {}).length ? ` · 미결합 사유 ${Object.entries(report.unmatched_reasons).map(([k, v]) => `${k} ${v}`).join(', ')}` : ''}</p>`
      : '';
    box.innerHTML = `
      <div class="align-head">
        <span class="align-badge">${report.mode === 'daily' ? '일별 집계' : report.mode === 'overnight_morning' ? '야간→아침' : `±${report.tolerance_minutes}분`}</span>
        <span>앵커 <b>${label[report.anchor] || report.anchor}</b> · 매칭 <b>${report.anchors_matched}/${report.anchors}</b> (${report.match_rate_pct}%)</span>
        <span class="muted">행 ${report.rows_in} → ${report.rows_out}</span>
      </div>
      <div class="table-scroll">
        <table class="data-table align-table">
          <thead><tr><th>스트림</th><th>역할</th><th>결합 행</th><th>미결합</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
      ${presetNote}
      ${warnings}`;
  }

  const GAP_LABELS = {
    matched: '매칭 — 모든 행 결합',
    partial: '부분 — 일부 행만 결합',
    unmatched: '미결합 — 행은 있으나 붙지 않음',
    missing: '결측 — 그날 관측 없음',
    present: '관측 있음 (결합 보고 없음)',
  };

  function renderGapMap() {
    const box = $('gapGrid');
    if (!box) return;
    const scope = $('gapMapScope');
    const summaryBox = $('gapSummary');
    const gap = state.gapMap;
    if (!gap || !gap.dates.length) {
      box.innerHTML = '<p class="muted">파일을 2개 이상 결합하면 일자×스트림 갭 맵이 표시됩니다. 결측은 메우지 않고 그대로 보여줍니다.</p>';
      if (scope) scope.textContent = '—';
      if (summaryBox) summaryBox.innerHTML = '';
      return;
    }
    const roleLabel = { bp: '혈압', wearable: '웨어러블', environment: '환경', other: '기타' };
    const lookup = new Map(gap.cells.map((cell) => [`${cell.stream}||${cell.date}`, cell]));
    const head = gap.dates.map((date) => `<th class="gap-date" title="${date}">${date.slice(5).replace('-', '.')}</th>`).join('');
    const body = gap.streams.map((stream) => {
      const cells = gap.dates.map((date) => {
        const cell = lookup.get(`${stream.name}||${date}`) || { status: 'missing', rows: 0, subjects: [] };
        const matched = cell.matched_rows === null || cell.matched_rows === undefined ? '—' : cell.matched_rows;
        const tip = `${stream.name} · ${date} · ${GAP_LABELS[cell.status] || cell.status} · 행 ${cell.rows} · 결합 ${matched} · 피험자 ${(cell.subjects || []).join(', ') || '—'}`;
        return `<td class="gap-cell gap-${cell.status}" title="${escapeHtml(tip)}">${cell.rows ? `<span>${cell.rows}</span>` : ''}</td>`;
      }).join('');
      return `<tr><th class="gap-rowhead"><span>${escapeHtml(stream.name)}</span><em>${roleLabel[stream.role] || stream.role}</em></th>${cells}</tr>`;
    }).join('');
    box.innerHTML = `<div class="table-scroll gap-scroll"><table class="gap-table">
      <thead><tr><th class="gap-rowhead">스트림</th>${head}</tr></thead>
      <tbody>${body}</tbody>
    </table></div>`;
    if (scope) {
      scope.textContent = `${gap.summary.dates}일 × ${gap.summary.streams}스트림 · 커버리지 ${gap.summary.coverage_pct}%`;
    }
    if (summaryBox) {
      const s = gap.summary;
      const perStream = Object.entries(s.per_stream).map(([name, entry]) => `<li><b>${escapeHtml(name)}</b> — 결합률 ${entry.join_rate_pct}% · 결측 ${entry.dates_missing}일${entry.longest_gap_days ? ` (최장 ${entry.longest_gap_days}일 연속)` : ''}</li>`).join('');
      summaryBox.innerHTML = `<div class="gap-summary-head">매칭 <b>${s.cells_matched}</b> · 부분 <b>${s.cells_partial}</b> · 미결합 <b>${s.cells_unmatched}</b> · 결측 <b>${s.cells_missing}</b> · 결합률 ${s.join_rate_pct}%</div><ul class="gap-streams">${perStream}</ul>`;
    }
  }

  let mixedCache = { rows: null, block: null };

  function currentMixed() {
    if (mixedCache.rows !== state.rows) mixedCache = { rows: state.rows, block: mixedEffects(state.rows) };
    return mixedCache.block;
  }

  function renderMixed() {
    const status = $('mixedStatus');
    const kpis = $('mixedKpis');
    const note = $('mixedNote');
    const tbody = $('mixedTable') ? $('mixedTable').querySelector('tbody') : null;
    const slopesBox = $('mixedSlopes');
    if (!tbody || !kpis) return;
    const block = currentMixed();
    if (!block.available) {
      if (status) { status.textContent = '적용 불가'; status.className = 'status-pill warn'; }
      kpis.innerHTML = '';
      tbody.innerHTML = `<tr><td colspan="10" class="muted">혼합효과모형을 적합하지 않았습니다 — ${escapeHtml(block.reason || '사유 없음')}. 같은 피험자의 반복 측정이 있는 데이터(예: 코호트 6인 데모)에서 계산됩니다.</td></tr>`;
      if (slopesBox) slopesBox.innerHTML = '<p class="muted">피험자별 기울기는 피험자가 2명 이상이고 각자 3회 이상 측정될 때 표시됩니다.</p>';
      const forestBox = $('mixedForest');
      if (forestBox) forestBox.innerHTML = '<p class="muted">피험자별 기울기가 있으면 95% CI 포레스트 플롯이 그려집니다.</p>';
      const compareBox = $('mixedCompare');
      if (compareBox) compareBox.innerHTML = '<p class="muted">랜덤 절편 vs 랜덤 기울기 비교는 반복측정이 있는 데이터에서 계산됩니다.</p>';
      if (note) note.textContent = '반복측정을 독립으로 세지 않기 위해 사람마다 랜덤 절편을 두는 모형입니다.';
      return;
    }
    if (status) { status.textContent = `${block.n_subjects}명 · ${block.models.length}모형`; status.className = 'status-pill ok'; }
    const primary = block.models.find((model) => `${model.outcome} ~ ${model.predictor}` === block.primary) || block.models[0];
    const mainTerm = primary.terms.find((term) => term.term !== '(Intercept)') || primary.terms[0];
    kpis.innerHTML = `
      <div class="mixed-kpi"><span class="kpi-label">고정효과 · ${escapeHtml(primary.outcome)} ~ ${escapeHtml(primary.predictor)}</span>
        <span class="kpi-value">${mainTerm.beta >= 0 ? '+' : ''}${fmt(mainTerm.beta, 2)}</span>
        <span class="kpi-note">${escapeHtml(mainTerm.term)} · 95% CI ${fmt(mainTerm.ciLow, 2)} … ${fmt(mainTerm.ciHigh, 2)} · p ${fmtP(mainTerm.p)}</span></div>
      <div class="mixed-kpi"><span class="kpi-label">ICC (급내상관)</span><span class="kpi-value">${fmt(primary.icc, 3)}</span>
        <span class="kpi-note">σ²<sub>subject</sub> ${fmt(primary.variance.subject, 1)} / σ²<sub>resid</sub> ${fmt(primary.variance.residual, 1)}</span></div>
      <div class="mixed-kpi"><span class="kpi-label">R² marginal · conditional</span><span class="kpi-value">${fmt(primary.r2Marginal, 3)} · ${fmt(primary.r2Conditional, 3)}</span>
        <span class="kpi-note">Nakagawa & Schielzeth (2013)</span></div>
      <div class="mixed-kpi"><span class="kpi-label">관측 / 피험자</span><span class="kpi-value">${block.n_obs} / ${block.n_subjects}</span>
        <span class="kpi-note">피험자당 평균 ${fmt(block.n_obs / block.n_subjects, 1)}행</span></div>`;
    const label = (metric) => METRIC_LABELS[metric] || metric;
    tbody.innerHTML = block.models.map((model) => {
      const term = model.terms.find((item) => item.term !== '(Intercept)') || model.terms[0];
      const sig = Number.isFinite(term.p) && term.p < 0.05;
      return `<tr>
        <td class="metric-name">${escapeHtml(label(model.outcome))}</td>
        <td>${escapeHtml(model.predictor === 'condition' ? '조건' : label(model.predictor))}${model.reference ? `<span class="muted"> (기준 ${escapeHtml(model.reference)})</span>` : ''}</td>
        <td class="mono-cell">${escapeHtml(term.term)}</td>
        <td>${term.beta >= 0 ? '+' : ''}${fmt(term.beta, 3)}</td>
        <td>${fmt(term.se, 3)}</td>
        <td class="muted">${fmt(term.ciLow, 2)} … ${fmt(term.ciHigh, 2)}</td>
        <td>${fmtP(term.p)}${sig ? ' <span class="sig-dot"></span>' : ''}</td>
        <td>${fmt(model.icc, 3)}</td>
        <td>${fmt(model.r2Marginal, 3)}</td>
        <td>${fmt(model.r2Conditional, 3)}</td>
      </tr>`;
    }).join('');
    if (note) {
      const skipped = Object.entries(block.skipped || {});
      note.textContent = `랜덤 절편 선형혼합효과모형 (REML) · p는 Wald z · ICC는 사람 사이 고정 차이의 분산 비중. `
        + `소표본에서는 p가 반보수적일 수 있습니다.${skipped.length ? ` 적합하지 않은 모형: ${skipped.map(([key, why]) => `${key} — ${why}`).join(' · ')}` : ''}`;
    }
    renderForestPlot();
    renderModelCompare(block);
    if (!slopesBox) return;
    const slopesList = [subjectSlopes(state.rows, 'sbp', 'env_load'), subjectSlopes(state.rows, 'rmssd', 'env_load')]
      .filter((item) => item.available);
    if (!slopesList.length) {
      slopesBox.innerHTML = '<p class="muted">피험자별 기울기는 피험자가 2명 이상이고 각자 3회 이상 측정될 때 표시됩니다.</p>';
      return;
    }
    const bounds = slopesList.map((item) => Math.max(...item.subjects.map((row) => Math.abs(row.slope)))).map((value) => value || 1);
    slopesBox.innerHTML = slopesList.map((item, index) => {
      const rows = item.subjects.map((row) => {
        const width = Math.max(2, Math.round(100 * Math.abs(row.slope) / bounds[index]));
        return `<div class="slope-row">
          <span class="slope-subject">${escapeHtml(row.subject_id)}</span>
          <span class="slope-track"><i class="slope-bar ${row.sensitivity}" style="width:${width}%"></i></span>
          <span class="slope-value">${fmt(row.slope, 2)}</span>
          <span class="slope-r muted">r ${fmt(row.r, 2)} · n ${row.n}</span>
        </div>`;
      }).join('');
      const summary = item.summary;
      return `<div class="slope-block">
        <div class="slope-head"><b>${escapeHtml(item.outcome.toUpperCase())} ~ ${escapeHtml(item.predictor)}</b>
          <span class="muted">피험자 ${summary.n_subjects}명 · 기울기 중앙값 ${fmt(summary.median_slope, 2)} · 범위 ${fmt(summary.min_slope, 2)} … ${fmt(summary.max_slope, 2)} · high ${summary.n_high} / low ${summary.n_low}</span></div>
        ${rows}
      </div>`;
    }).join('');
  }

  function renderForestPlot() {
    const box = $('mixedForest');
    if (!box) return;
    const block = subjectSlopes(state.rows, 'sbp', 'env_load');
    if (!block.available) {
      box.innerHTML = '<p class="muted">피험자별 기울기가 있으면 95% CI 포레스트 플롯이 그려집니다.</p>';
      return;
    }
    const mixed = currentMixed();
    const model = (mixed.models || []).find((item) => item.outcome === 'sbp' && item.predictor === 'env_load');
    const term = model ? model.terms.find((item) => item.term !== '(Intercept)') : null;
    const fixed = term ? { beta: term.beta, ciLow: term.ciLow, ciHigh: term.ciHigh } : null;
    const data = forestPlotData(block, fixed);
    box.innerHTML = data ? forestPlotSvg(data) : '<p class="muted">기울기를 그릴 피험자가 없습니다.</p>';
  }

  function renderModelCompare(block) {
    const box = $('mixedCompare');
    if (!box) return;
    const comparisons = (block.random_slope || []);
    if (!comparisons.length) {
      const skipped = (block.random_slope_skipped || []).map((item) => `${item.outcome} ~ ${item.predictor} — ${item.reason}`);
      box.innerHTML = `<p class="muted">랜덤 기울기 비교를 적합하지 못했습니다.${skipped.length ? ` ${escapeHtml(skipped.join(' · '))}` : ''}</p>`;
      return;
    }
    const label = (metric) => METRIC_LABELS[metric] || metric;
    const rows = comparisons.map((item) => {
      const aic = item.aic || {};
      const bic = item.bic || {};
      const lrt = item.lrt || {};
      const covariance = item.covariance || {};
      const singular = (item.notes || []).some((text) => String(text).includes('특이점'));
      const preferred = item.preferred === 'random_slope';
      return `<tr class="${preferred ? 'row-preferred' : ''}">
        <td class="metric-name">${escapeHtml(label(item.outcome))}</td>
        <td>${escapeHtml(item.predictor === 'condition' ? '조건' : label(item.predictor))}</td>
        <td>${fmt(aic.random_intercept, 2)} → ${fmt(aic.random_slope, 2)}</td>
        <td>${fmt(aic.delta, 2)}</td>
        <td>${fmt(bic.delta, 2)}</td>
        <td>${fmt(lrt.statistic, 2)}</td>
        <td>${fmtP(lrt.p_value)}</td>
        <td>${fmtP(lrt.p_value_naive_df2)}</td>
        <td>${fmt(covariance.var_slope, 3)}</td>
        <td>${fmt(covariance.corr_intercept_slope, 2)}</td>
        <td>${preferred ? '<span class="badge-ok">기울기</span>' : singular ? '<span class="badge-warn">특이점</span>' : '절편'}</td>
      </tr>`;
    }).join('');
    const preferredCount = comparisons.filter((item) => item.preferred === 'random_slope').length;
    box.innerHTML = `
      <div class="table-scroll">
        <table class="data-table compare-table">
          <thead><tr><th>결과</th><th>예측변수</th><th>AIC (절편 → 기울기)</th><th>ΔAIC</th><th>ΔBIC</th><th>2Δℓ</th><th>p (경계)</th><th>p (χ²₂)</th><th>기울기 분산</th><th>상관</th><th>선호</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
      <p class="table-foot">가능도비 검정은 경계 검정이라 ½χ²₁+½χ²₂ 혼합분포로 계산했습니다(Self &amp; Liang 1987; Stram &amp; Lee 1994). AIC·BIC는 고정효과가 같은 두 모형의 REML 우도로 계산한 값이며, 특이점(기울기 분산 0 · |r|≈1)이면 랜덤 기울기를 채택하지 않습니다. 이번 데이터에서 랜덤 기울기를 선호한 모형: <b>${preferredCount} / ${comparisons.length}</b>.</p>`;
  }

  /* ------------------------------------------------ v0.6 forest plot (SVG) */
  function forestPlotData(block, fixed) {
    if (!block || !block.available || !block.subjects || !block.subjects.length) return null;
    const items = block.subjects
      .filter((row) => Number.isFinite(row.slope))
      .slice()
      .sort((a, b) => b.slope - a.slope)
      .map((row) => ({
        id: String(row.subject_id),
        n: row.n,
        slope: row.slope,
        low: Number.isFinite(row.slope_ci_low) ? row.slope_ci_low : null,
        high: Number.isFinite(row.slope_ci_high) ? row.slope_ci_high : null,
        sensitivity: row.sensitivity,
      }));
    const bounds = [0];
    items.forEach((item) => {
      bounds.push(item.slope);
      if (item.low !== null) bounds.push(item.low);
      if (item.high !== null) bounds.push(item.high);
    });
    if (fixed) bounds.push(fixed.ciLow, fixed.ciHigh);
    const finite = bounds.filter((value) => Number.isFinite(value));
    const lowValue = Math.min(...finite);
    const highValue = Math.max(...finite);
    const span = Math.max(highValue - lowValue, 1e-9);
    const pad = span * 0.08;
    return {
      outcome: block.outcome,
      predictor: block.predictor,
      items,
      fixed: fixed && Number.isFinite(fixed.beta) ? fixed : null,
      xMin: lowValue - pad,
      xMax: highValue + pad,
      summary: block.summary || {},
    };
  }

  function niceTicks(low, high, count = 5) {
    const span = high - low;
    if (!Number.isFinite(span) || span <= 0) return [low];
    const rawStep = span / count;
    const magnitude = 10 ** Math.floor(Math.log10(rawStep));
    const normalized = rawStep / magnitude;
    const step = (normalized >= 5 ? 5 : normalized >= 2 ? 2 : 1) * magnitude;
    const start = Math.ceil(low / step) * step;
    const ticks = [];
    for (let value = start; value <= high + 1e-9; value += step) ticks.push(Number(value.toFixed(6)));
    return ticks;
  }

  function forestPlotSvg(data, options = {}) {
    if (!data) return '';
    const width = options.width || 760;
    const rowHeight = options.rowHeight || 26;
    const margin = { top: 42, right: 96, bottom: 46, left: 96 };
    const height = margin.top + margin.bottom + rowHeight * data.items.length;
    const plotWidth = width - margin.left - margin.right;
    const x = (value) => margin.left + ((value - data.xMin) / (data.xMax - data.xMin)) * plotWidth;
    const y = (index) => margin.top + rowHeight * index + rowHeight / 2;
    const parts = [];
    parts.push(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="img" aria-label="피험자별 기울기 포레스트 플롯">`);
    parts.push(`<rect width="${width}" height="${height}" fill="#ffffff"/>`);
    parts.push(`<text x="${margin.left}" y="18" font-family="inherit" font-size="13" fill="#1b1a17">피험자별 기울기와 95% 신뢰구간</text>`);
    const summary = data.summary || {};
    const subtitle = [
      `${summary.n_subjects || data.items.length}명`,
      summary.median_slope !== undefined && summary.median_slope !== null ? `중앙값 ${fmt(summary.median_slope, 2)}` : '',
      summary.n_ci_excludes_zero !== undefined ? `95% CI가 0을 포함하지 않는 피험자 ${summary.n_ci_excludes_zero}명` : '',
    ].filter(Boolean).join(' · ');
    parts.push(`<text x="${margin.left}" y="33" font-family="inherit" font-size="10" fill="#6b6a66">${escapeHtml(subtitle)}</text>`);
    if (data.fixed) {
      const left = x(data.fixed.ciLow);
      const right = x(data.fixed.ciHigh);
      parts.push(`<rect x="${left}" y="${margin.top - 6}" width="${Math.max(right - left, 0.6)}" height="${height - margin.top - margin.bottom + 12}" fill="#b06a3b" opacity="0.12"/>`);
      parts.push(`<line x1="${x(data.fixed.beta)}" y1="${margin.top - 6}" x2="${x(data.fixed.beta)}" y2="${height - margin.bottom + 6}" stroke="#b06a3b" stroke-width="1"/>`);
    }
    parts.push(`<line x1="${x(0)}" y1="${margin.top - 6}" x2="${x(0)}" y2="${height - margin.bottom + 6}" stroke="#8a8880" stroke-width="0.8" stroke-dasharray="3 4"/>`);
    niceTicks(data.xMin, data.xMax).forEach((tick) => {
      parts.push(`<line x1="${x(tick)}" y1="${margin.top - 6}" x2="${x(tick)}" y2="${height - margin.bottom + 6}" stroke="#eeece5" stroke-width="0.6"/>`);
      parts.push(`<text x="${x(tick)}" y="${height - margin.bottom + 20}" font-family="inherit" font-size="10" fill="#3d3b36" text-anchor="middle">${tick}</text>`);
    });
    data.items.forEach((item, index) => {
      const cy = y(index);
      parts.push(`<text x="${margin.left - 10}" y="${cy + 4}" font-family="inherit" font-size="11" fill="#1b1a17" text-anchor="end">${escapeHtml(item.id)}` +
        (item.n !== undefined && item.n !== null ? ` <tspan fill="#8a8880" font-size="9">n=${item.n}</tspan>` : '') + `</text>`);
      if (item.low !== null && item.high !== null) {
        parts.push(`<line x1="${x(item.low)}" y1="${cy}" x2="${x(item.high)}" y2="${cy}" stroke="#5c6b5a" stroke-width="1.1"/>`);
        parts.push(`<line x1="${x(item.low)}" y1="${cy - 4}" x2="${x(item.low)}" y2="${cy + 4}" stroke="#5c6b5a" stroke-width="1.1"/>`);
        parts.push(`<line x1="${x(item.high)}" y1="${cy - 4}" x2="${x(item.high)}" y2="${cy + 4}" stroke="#5c6b5a" stroke-width="1.1"/>`);
      }
      parts.push(`<circle cx="${x(item.slope)}" cy="${cy}" r="3.1" fill="#1b1a17" stroke="#ffffff" stroke-width="0.7"/>`);
    });
    if (data.fixed) {
      parts.push(`<text x="${width - margin.right + 6}" y="${margin.top + 4}" font-family="inherit" font-size="9" fill="#b06a3b">혼합모형 β ${fmt(data.fixed.beta, 2)}</text>`);
      parts.push(`<text x="${width - margin.right + 6}" y="${margin.top + 16}" font-family="inherit" font-size="9" fill="#b06a3b">[${fmt(data.fixed.ciLow, 2)}, ${fmt(data.fixed.ciHigh, 2)}]</text>`);
    }
    parts.push(`<text x="${margin.left}" y="${height - 8}" font-family="inherit" font-size="9" fill="#6b6a66">x = ${escapeHtml(String(data.outcome).toUpperCase())} per ${escapeHtml(String(data.predictor))} · 가로막대 = 각 피험자 t(n−2) 95% CI · 밴드 = 혼합모형 고정효과</text>`);
    parts.push('</svg>');
    return parts.join('');
  }

  function downloadUrl(name, url) {
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  function currentForest() {
    const block = subjectSlopes(state.rows, 'sbp', 'env_load');
    if (!block.available) return null;
    const mixed = currentMixed();
    const model = (mixed.models || []).find((item) => item.outcome === 'sbp' && item.predictor === 'env_load');
    const term = model ? model.terms.find((item) => item.term !== '(Intercept)') : null;
    return { block, svgData: forestPlotData(block, term) };
  }

  function downloadForestSvg() {
    const current = currentForest();
    if (!current || !current.svgData) { toast('포레스트 플롯을 그릴 피험자별 기울기가 없습니다'); return; }
    download('heartmetric_slope_forest.svg', forestPlotSvg(current.svgData), 'image/svg+xml;charset=utf-8');
    toast('포레스트 플롯 SVG를 내려받았습니다');
  }

  function downloadForestPng(scale = 2) {
    const current = currentForest();
    if (!current || !current.svgData) { toast('포레스트 플롯을 그릴 피험자별 기울기가 없습니다'); return; }
    const data = current.svgData;
    const baseWidth = 760;
    const rowHeight = 26;
    const margin = { top: 42, right: 96, bottom: 46, left: 96 };
    const baseHeight = margin.top + margin.bottom + rowHeight * data.items.length;
    const canvas = document.createElement('canvas');
    if (!canvas.getContext || !canvas.toDataURL) { toast('이 브라우저에서는 PNG로 저장할 수 없습니다'); return; }
    canvas.width = baseWidth * scale;
    canvas.height = baseHeight * scale;
    const ctx = canvas.getContext('2d');
    ctx.scale(scale, scale);
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, baseWidth, baseHeight);
    const plotWidth = baseWidth - margin.left - margin.right;
    const px = (value) => margin.left + ((value - data.xMin) / (data.xMax - data.xMin)) * plotWidth;
    const py = (index) => margin.top + rowHeight * index + rowHeight / 2;
    ctx.font = '13px system-ui, sans-serif';
    ctx.fillStyle = '#1b1a17';
    ctx.textAlign = 'left';
    ctx.fillText('피험자별 기울기와 95% 신뢰구간', margin.left, 18);
    const summary = data.summary || {};
    ctx.font = '10px system-ui, sans-serif';
    ctx.fillStyle = '#6b6a66';
    ctx.fillText(`${summary.n_subjects || data.items.length}명 · 중앙값 ${fmt(summary.median_slope, 2)}`, margin.left, 33);
    if (data.fixed) {
      ctx.fillStyle = 'rgba(176,106,59,0.12)';
      ctx.fillRect(px(data.fixed.ciLow), margin.top - 6, Math.max(px(data.fixed.ciHigh) - px(data.fixed.ciLow), 0.6), baseHeight - margin.top - margin.bottom + 12);
      ctx.strokeStyle = '#b06a3b';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(px(data.fixed.beta), margin.top - 6);
      ctx.lineTo(px(data.fixed.beta), baseHeight - margin.bottom + 6);
      ctx.stroke();
    }
    ctx.strokeStyle = '#8a8880';
    ctx.setLineDash([3, 4]);
    ctx.beginPath();
    ctx.moveTo(px(0), margin.top - 6);
    ctx.lineTo(px(0), baseHeight - margin.bottom + 6);
    ctx.stroke();
    ctx.setLineDash([]);
    niceTicks(data.xMin, data.xMax).forEach((tick) => {
      ctx.strokeStyle = '#eeece5';
      ctx.beginPath();
      ctx.moveTo(px(tick), margin.top - 6);
      ctx.lineTo(px(tick), baseHeight - margin.bottom + 6);
      ctx.stroke();
      ctx.fillStyle = '#3d3b36';
      ctx.font = '10px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(String(tick), px(tick), baseHeight - margin.bottom + 20);
    });
    data.items.forEach((item, index) => {
      const cy = py(index);
      ctx.fillStyle = '#1b1a17';
      ctx.font = '11px system-ui, sans-serif';
      ctx.textAlign = 'right';
      ctx.fillText(`${item.id}${item.n ? ` (n=${item.n})` : ''}`, margin.left - 10, cy + 4);
      if (item.low !== null && item.high !== null) {
        ctx.strokeStyle = '#5c6b5a';
        ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.moveTo(px(item.low), cy);
        ctx.lineTo(px(item.high), cy);
        ctx.moveTo(px(item.low), cy - 4);
        ctx.lineTo(px(item.low), cy + 4);
        ctx.moveTo(px(item.high), cy - 4);
        ctx.lineTo(px(item.high), cy + 4);
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.fillStyle = '#1b1a17';
      ctx.arc(px(item.slope), cy, 3.1, 0, Math.PI * 2);
      ctx.fill();
    });
    downloadUrl(`heartmetric_slope_forest_${scale}x.png`, canvas.toDataURL('image/png'));
    toast(`포레스트 플롯 PNG(${scale}×)를 내려받았습니다`);
  }

  /* ------------------------------------------------------------- RRI panel */
  function rriTone(summary) {
    if (!summary || !summary.available) return { text: '대기', kind: 'idle' };
    if (!summary.epochs_kept) return { text: '간격 부족', kind: 'warn' };
    if (summary.artifact_pct >= 10) return { text: '정제 필요', kind: 'warn' };
    return { text: `${summary.epochs_kept} epoch`, kind: 'good' };
  }

  function renderRri() {
    const summary = state.rri;
    const status = $('rriStatus');
    const kpis = $('rriKpis');
    const note = $('rriNote');
    const body = $('rriTable') && $('rriTable').querySelector('tbody');
    if (!status || !kpis || !note || !body) return;
    const tone = rriTone(summary);
    status.textContent = tone.text;
    status.className = `status-pill ${tone.kind === 'good' ? 'ok' : tone.kind === 'warn' ? 'warn' : ''}`.trim();
    if (!summary) {
      kpis.innerHTML = '';
      note.textContent = 'Apple Watch 비트-투-비트(.xlsx/.csv)나 Galaxy Watch·Polar H10·Garmin·Kubios의 RRI 파일을 올리면 '
        + '박동 간격에서 RMSSD · SDNN · pNN50 · 평균 심박을 직접 계산합니다.';
      body.innerHTML = '<tr><td colspan="9" class="muted">아직 RRI 파일이 없습니다.</td></tr>';
      return;
    }
    const unitText = summary.unit === 's' ? '초 → ms (×1000)' : 'ms';
    const tiles = [
      ['단위 자동 감지', unitText, summary.rri_column || '—'],
      ['간격 수 (사용/전체)', `${fmt(summary.intervals_used, 0)} / ${fmt(summary.intervals, 0)}`, `epoch ${Math.round(summary.epoch_seconds)}초`],
      ['아티팩트 제거', `${fmt(summary.artifact_pct, 2)}%`, `${fmt(summary.artifacts, 0)}개 · 300–2000 ms · >20%`],
      ['epoch (유지/전체)', `${fmt(summary.epochs_kept, 0)} / ${fmt(summary.epochs, 0)}`, `최소 ${summary.min_intervals}간격`],
      ['평균 RMSSD', fmt(mean((summary.rows || []).map((row) => row.rmssd).filter(Number.isFinite)), 1), 'ms'],
      ['평균 pNN50', fmt(mean((summary.rows || []).map((row) => row.pnn50).filter(Number.isFinite)), 2), '%'],
    ];
    kpis.innerHTML = tiles.map(([label, value, unit]) => `
      <div class="mixed-kpi"><span class="kpi-label">${escapeHtml(label)}</span>
      <span class="kpi-value">${escapeHtml(String(value))}</span>
      <span class="kpi-note">${escapeHtml(String(unit))}</span></div>`).join('');
    note.textContent = (summary.warnings || []).join(' · ') || 'RRI에서 계산한 값입니다.';
    if (!summary.rows || !summary.rows.length) {
      body.innerHTML = '<tr><td colspan="9" class="muted">최소 간격 수를 채운 epoch가 없습니다.</td></tr>';
      return;
    }
    body.innerHTML = summary.rows.map((row) => `<tr>
      <td>${escapeHtml(row.timestamp)}</td>
      <td>${escapeHtml(row.subject_id || '—')}</td>
      <td>${escapeHtml(row.condition || '—')}</td>
      <td>${escapeHtml(String(row.n_intervals))} → ${escapeHtml(String(row.n_used))}</td>
      <td>${escapeHtml(String(row.artifacts))} (${fmt(row.artifact_pct, 2)}%)</td>
      <td>${fmt(row.rmssd, 1)}</td>
      <td>${fmt(row.sdnn, 1)}</td>
      <td>${fmt(row.pnn50, 2)}</td>
      <td>${fmt(row.mean_hr, 1)}</td>
    </tr>`).join('');
  }

  function renderQc() {
    const qc = state.qc;
    const status = $('qcStatus');
    if (!qc) {
      status.textContent = '대기';
      status.className = 'status-pill';
      return;
    }
    const ok = qc.rowsOut > 0;
    status.textContent = ok ? '통과' : '확인 필요';
    status.className = `status-pill ${ok ? 'ok' : 'warn'}`;

    $('qcRows').textContent = `${qc.rowsOut} / ${qc.rowsIn}`;
    $('qcDays').textContent = qc.span ? `${qc.span.days}일` : '—';
    $('qcCond').textContent = Object.entries(qc.conditions).map(([k, v]) => `${k} ${v}`).join(' · ') || '—';
    const removedTotal = Object.values(qc.removed).reduce((s, v) => s + v, 0);
    $('qcRemoved').textContent = `${removedTotal} · ${qc.duplicatesRemoved}`;
    $('qcGap').textContent = qc.maxGap ? `${fmt(qc.maxGap, 1)}시간` : '—';
    $('qcFlags').textContent = `${qc.flagged}행`;

    const notes = [];
    if (qc.subjects.length > 1) notes.push(`<p>피험자 ${qc.subjects.length}명 · 대응표본 비교가 가능합니다.</p>`);
    const removedParts = Object.entries(qc.removed).map(([k, v]) => `${k.toUpperCase()} ${v}건`);
    if (removedTotal) notes.push(`<p class="warn">생리적 범위 밖 값을 제거했습니다 — ${removedParts.join(' · ')}</p>`);
    if (qc.inconsistent) notes.push(`<p class="warn">SBP ≤ DBP 모순 쌍 ${qc.inconsistent}건을 제외했습니다.</p>`);
    if (qc.duplicatesRemoved) notes.push(`<p>정확 중복·60초 내 재동기화 ${qc.duplicatesRemoved}건을 한 번의 측정으로 축약했습니다.</p>`);
    if (qc.gaps.length) notes.push(`<p>${GAP_HOURS}시간 이상 공백 ${qc.gaps.length}건 (최대 ${fmt(qc.maxGap, 1)}시간) — 보정하지 않고 그대로 비교합니다.</p>`);
    const missingHigh = Object.entries(qc.missing).filter(([, v]) => v > 15).map(([k, v]) => `${k.toUpperCase()} ${v}%`);
    if (missingHigh.length) notes.push(`<p>결측이 많은 열: ${missingHigh.join(' · ')}</p>`);
    state.warnings.forEach((w) => notes.push(`<p class="warn">${escapeHtml(w)}</p>`));
    if (!notes.length) notes.push('<p class="muted">범위·모순·중복 이상이 없습니다.</p>');
    $('qcNotes').innerHTML = notes.join('');
  }

  function toneClass(kind) {
    if (kind === 'good') return 'tone-good';
    if (kind === 'warn') return 'tone-warn';
    return '';
  }

  function renderSummary() {
    const rows = state.rows;
    if (!rows.length) return;
    const stats = summarize(rows, state.hrvMetric);
    const cards = $('summaryCards').children;

    cards[0].innerHTML = `<span class="stat-label">평균 혈압</span><span class="stat-value">${fmt(stats.sbp, 0)} / ${fmt(stats.dbp, 0)}</span><span class="stat-note">SBP / DBP mmHg · n=${stats.sbpN}</span>`;
    cards[1].innerHTML = `<span class="stat-label">MAP · 맥압</span><span class="stat-value">${fmt(stats.map, 1)} <span style="font-size:14px;color:var(--muted)">/ ${fmt(stats.pp, 1)}</span></span><span class="stat-note">mmHg · DBP+(SBP−DBP)/3</span>`;

    const dailyMode = state.alignment && state.alignment.mode === 'daily';
    const dip = stats.dipping;
    if (dailyMode) {
      cards[2].innerHTML = `<span class="stat-label">야간 하강률</span><span class="stat-value">—</span><span class="stat-note">일별 집계 모드 — 야간/주간 구분 없음</span>`;
    } else if (dip.available) {
      const good = dip.category === 'normal dipping';
      cards[2].innerHTML = `<span class="stat-label">야간 하강률</span><span class="stat-value">${dip.value.toFixed(1)}%</span><span class="stat-note"><span class="${good ? 'tone-good' : 'tone-warn'}">${dip.category}</span> · 주 ${dip.nDay}/야 ${dip.nNight}</span>`;
    } else {
      cards[2].innerHTML = `<span class="stat-label">야간 하강률</span><span class="stat-value">—</span><span class="stat-note">${dip.reason}</span>`;
    }

    const rec = stats.recovery;
    if (dailyMode) {
      cards[3].innerHTML = `<span class="stat-label">HRV 회복 지수</span><span class="stat-value">—</span><span class="stat-note">일별 집계 모드 — 야간/주간 구분 없음</span>`;
    } else if (rec.available) {
      const good = rec.index >= 95;
      cards[3].innerHTML = `<span class="stat-label">HRV 회복 지수</span><span class="stat-value">${rec.index.toFixed(0)}</span><span class="stat-note"><span class="${good ? 'tone-good' : 'tone-warn'}">${rec.band}</span> · ${rec.baseline}</span>`;
    } else {
      cards[3].innerHTML = `<span class="stat-label">HRV 회복 지수</span><span class="stat-value">—</span><span class="stat-note">${rec.reason}</span>`;
    }

    const envNote = [Number.isFinite(stats.temp_c) ? `기온 ${fmt(stats.temp_c, 1)}°C` : null,
      Number.isFinite(stats.green_index) ? `녹지 ${fmt(stats.green_index, 2)}` : null].filter(Boolean).join(' · ');
    cards[4].innerHTML = `<span class="stat-label">환경 노출</span><span class="stat-value">${Number.isFinite(stats.pm25) ? fmt(stats.pm25, 1) : '—'}</span><span class="stat-note">PM2.5 µg/m³${envNote ? ` · ${envNote}` : ''}</span>`;

    const stress = stats.stress;
    if (stress.available) {
      const good = stress.index < 50;
      cards[5].innerHTML = `<span class="stat-label">환경 스트레스 지수</span><span class="stat-value">${stress.index.toFixed(1)}</span><span class="stat-note"><span class="${good ? 'tone-good' : 'tone-warn'}">${stress.band}</span> · BP ${fmt(stress.components.bp_load, 0)} · HRV ${fmt(stress.components.hrv_suppression, 0)}</span>`;
    } else {
      cards[5].innerHTML = `<span class="stat-label">환경 스트레스 지수</span><span class="stat-value">—</span><span class="stat-note">구성 요소 없음</span>`;
    }

    $('summaryScope').textContent = `${stats.days}일 · ${stats.rows}행${stats.subjects > 1 ? ` · ${stats.subjects}명` : ''}`;
    $('chartMeta').textContent = `${fmtDate(rows[0].timestamp)} → ${fmtDate(rows[rows.length - 1].timestamp)}`;
    $('hrvLabel').textContent = state.hrvMetric === 'sdnn' ? 'SDNN' : 'RMSSD';
  }

  function renderCompare() {
    const head = $('compareHead');
    const tbody = $('compareTable').querySelector('tbody');
    const note = $('pairModeNote');
    const conditions = [...new Set(state.rows.map((r) => r.condition).filter(Boolean))];
    if (conditions.length < 2) {
      tbody.innerHTML = '<tr><td colspan="12" class="muted">조건이 두 개 이상 있는 데이터를 불러오면 비교표가 채워집니다.</td></tr>';
      if (note) note.textContent = '조건 라벨이 두 개 이상 있어야 비교할 수 있습니다.';
      return;
    }
    const metrics = ['sbp', 'dbp', 'map', 'pp', 'hr', 'rmssd', 'sdnn', 'env_load'];
    const result = compareTable(state.rows, metrics, state.groupA, state.groupB, state.paired);
    const mode = result.mode;
    const pairedMode = mode === 'subject' || mode === 'row';
    head.innerHTML = pairedMode
      ? `<tr><th>지표</th><th>A 평균</th><th>B 평균</th><th>Δ (A−B)</th><th>%</th><th>Cohen's d_z</th><th>효과</th><th>p</th><th>q (BH)</th><th>p (Holm)</th><th>순열 p</th><th>95% CI</th></tr>`
      : `<tr><th>지표</th><th>A 평균</th><th>B 평균</th><th>Δ (A−B)</th><th>%</th><th>Cohen's d</th><th>효과</th><th>p</th><th>q (BH)</th><th>p (Holm)</th><th>95% CI</th></tr>`;
    if (!result.rows.length) {
      tbody.innerHTML = `<tr><td colspan="${pairedMode ? 12 : 11}" class="muted">선택한 조건에 측정값이 부족합니다.</td></tr>`;
      return;
    }
    const first = result.rows[0];
    const foot = document.querySelector('#compare .table-foot');
    const testLabel = mode === 'subject' ? `대응표본 t-test (피험자 ${result.nSubjects}명)`
      : mode === 'row' ? '대응표본 t-test (시간순 짝짓기)'
        : 'Welch t-test (독립표본)';
    const multiple = result.multiple || {};
    if (foot) {
      foot.textContent = `A = ${state.groupA} (n=${first.nA}) · B = ${state.groupB} (n=${first.nB}) · ${testLabel} · `
        + '효과크기: |d| < 0.2 무시 · 0.2–0.5 작음 · 0.5–0.8 중간 · ≥ 0.8 큼. '
        + `p는 지표별 원값이고, 이 표의 ${multiple.family_size ?? result.rows.length}개 지표를 한 가족으로 본 q(BH-FDR)와 p(Holm)를 나란히 표시합니다 `
        + `(BH 유의 ${multiple.rejected_bh_fdr ?? 0}건 · Holm 유의 ${multiple.rejected_holm_fw ?? 0}건, alpha 0.05).`;
    }
    if (note) {
      note.textContent = result.note || (mode === 'subject'
        ? `subject_id 대응표본 — 양쪽 조건에 모두 측정된 ${result.nSubjects}명의 평균을 짝지었습니다.`
        : pairedMode ? '대응표본(시간순 짝짓기)으로 계산했습니다.' : '독립표본(Welch)으로 계산했습니다. 같은 사람의 두 조건이라면 대응표본을 켜세요.');
    }
    const label = (m) => METRIC_LABELS[m] || m;
    tbody.innerHTML = result.rows.map((row) => {
      const sig = row.p < 0.05;
      const dValue = pairedMode ? row.dz : row.d;
      const dClass = row.effect === 'large' ? 'large' : row.effect === 'medium' ? 'medium' : row.effect === 'negligible' ? 'negligible' : '';
      const diffClass = row.diff > 0 ? 'pos' : row.diff < 0 ? 'neg' : '';
      return `<tr>
        <td class="metric-name">${sig ? '<span class="sig-dot"></span>' : ''}${label(row.metric)}</td>
        <td>${fmt(row.meanA, 1)}</td>
        <td>${fmt(row.meanB, 1)}</td>
        <td class="${diffClass}">${row.diff > 0 ? '+' : ''}${fmt(row.diff, 1)}</td>
        <td class="${diffClass}">${pctText(row.pct, 1)}</td>
        <td>${fmt(dValue, 2)}</td>
        <td><span class="effect-tag ${dClass}">${row.effect}</span></td>
        <td>${fmtP(row.p)}</td>
        <td class="${row.sigFDR ? 'fdr-sig' : ''}" title="Benjamini–Hochberg q (FDR 5%)">${fmtP(row.qBH)}${row.sigFDR ? ' *' : ''}</td>
        <td class="${row.sigHolm ? 'fdr-sig' : ''}" title="Holm-adjusted p (family-wise 5%)">${fmtP(row.pHolm)}</td>
        ${pairedMode ? `<td>${fmtP(row.permP)}</td>` : ''}
        <td class="muted">${fmt(row.ciLow, 1)} … ${fmt(row.ciHigh, 1)}</td>
      </tr>`;
    }).join('');
  }

  function renderExposure() {
    const tbody = $('exposureTable').querySelector('tbody');
    const conditions = [...new Set(state.rows.map((r) => r.condition).filter(Boolean))];
    if (!conditions.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="muted">조건 정보가 없습니다.</td></tr>';
      return;
    }
    const summary = conditionSummary(state.rows, ['pm25', 'temp_c', 'humidity_pct', 'green_index', 'forest']);
    const forestLabel = (row) => {
      if (!Number.isFinite(row.forest)) return '—';
      const flags = values(state.rows.filter((r) => (r.condition || '(unlabelled)') === row.condition), 'forest');
      const allForest = flags.length > 0 && flags.every((v) => v >= 0.5);
      const allUrban = flags.length > 0 && flags.every((v) => v < 0.5);
      if (!allForest && !allUrban) return '혼합';
      return allForest ? '숲' : '도시';
    };
    tbody.innerHTML = summary.map((row) => `<tr>
      <td class="metric-name">${escapeHtml(row.condition)}</td>
      <td>${row.n}</td>
      <td>${fmt(row.pm25, 1)}</td>
      <td>${fmt(row.temp_c, 1)}</td>
      <td>${fmt(row.humidity_pct, 0)}</td>
      <td>${fmt(row.green_index, 2)}</td>
      <td>${forestLabel(row)}</td>
    </tr>`).join('');
  }

  function renderPreview() {
    const tbody = $('previewTable').querySelector('tbody');
    if (!state.rows.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="muted">—</td></tr>';
      return;
    }
    tbody.innerHTML = state.rows.slice(0, 8).map((row) => `<tr>
      <td class="metric-name">${fmtStamp(row.timestamp)}</td>
      <td>${row[SUBJECT] || '—'}</td>
      <td>${row.condition || '—'}</td>
      <td>${fmt(row.sbp, 0)}</td>
      <td>${fmt(row.dbp, 0)}</td>
      <td>${fmt(row.hr, 0)}</td>
      <td>${fmt(row.rmssd, 0)}</td>
      <td>${fmt(row.pm25, 1)}</td>
      <td class="muted">${escapeHtml(row.flags || '—')}</td>
    </tr>`).join('');
  }

  function renderMethodology() {
    const tbody = $('methodologyTable').querySelector('tbody');
    const refs = $('methodRefs');
    const rows = METHODOLOGY.map((item) => `<tr>
      <td class="metric-name">${escapeHtml(item.label)}</td>
      <td><span class="kind-badge kind-${item.kind}">${KIND_LABELS[item.kind] || item.kind}</span></td>
      <td>${escapeHtml(item.unit || '—')}</td>
      <td class="mono-cell">${escapeHtml(item.formula || '—')}</td>
      <td class="boundary-cell">${escapeHtml(item.boundary)}</td>
    </tr>`).join('');
    tbody.innerHTML = rows;
    $('methodologyScope').textContent = `${METHODOLOGY.length}개 지표 · v${VERSION}`;
    refs.innerHTML = Object.values(REFERENCES).map((ref) => `<li>${escapeHtml(ref)}</li>`).join('');
  }

  /* ----------------------------------------------------------------- charts */
  const INK = '#141413';
  const MUTED = '#6b6a66';
  const LINE = '#dedbd0';
  const BRONZE = '#d97757';
  const SAGE = '#5c6b5a';

  function setupCanvas(canvas) {
    const dpr = window.devicePixelRatio || 1;
    const width = canvas.clientWidth || 400;
    const height = canvas.clientHeight || 200;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    return { ctx, width, height };
  }

  function niceRange(min, max, pad = 0.08) {
    if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
    if (min === max) { min -= 1; max += 1; }
    const span = max - min;
    return [min - span * pad, max + span * pad];
  }

  function conditionBands(ctx, rows, x, top, bottom) {
    let start = 0;
    for (let i = 1; i <= rows.length; i += 1) {
      if (i === rows.length || rows[i].condition !== rows[start].condition) {
        const condition = rows[start].condition;
        if (condition) {
          ctx.fillStyle = condition === 'forest' ? 'rgba(92,107,90,0.12)' : 'rgba(20,20,19,0.045)';
          const x0 = x(rows[start].timestamp);
          const x1 = i < rows.length ? x(rows[i].timestamp) : x(rows[rows.length - 1].timestamp);
          ctx.fillRect(x0, top, Math.max(1, x1 - x0), bottom - top);
        }
        start = i;
      }
    }
  }

  function drawAxes(ctx, width, height, xStart, xEnd, yMin, yMax, xTicks) {
    const padLeft = 46;
    const padRight = 12;
    const padTop = 10;
    const padBottom = 24;
    const plotW = width - padLeft - padRight;
    const plotH = height - padTop - padBottom;
    const x = (t) => padLeft + (t - xStart) / Math.max(1, xEnd - xStart) * plotW;
    const y = (v) => padTop + (1 - (v - yMin) / Math.max(1e-9, yMax - yMin)) * plotH;

    ctx.strokeStyle = LINE;
    ctx.fillStyle = MUTED;
    ctx.font = '10px ' + 'SFMono-Regular, Menlo, monospace';
    ctx.lineWidth = 1;
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    for (let i = 0; i <= 4; i += 1) {
      const value = yMin + (yMax - yMin) * (i / 4);
      const yPos = y(value);
      ctx.beginPath();
      ctx.moveTo(padLeft, yPos);
      ctx.lineTo(width - padRight, yPos);
      ctx.stroke();
      ctx.fillText(`${Math.round(value)}`, padLeft - 8, yPos);
    }
    ctx.textBaseline = 'top';
    xTicks.forEach((tick) => {
      ctx.textAlign = tick.align || 'center';
      ctx.fillText(tick.label, x(tick.time), height - padBottom + 7);
    });
    return { x, y, padLeft, padRight, padTop, padBottom, plotW, plotH };
  }

  function xTicksFor(rows, count = 5) {
    const start = rows[0].timestamp.getTime();
    const end = rows[rows.length - 1].timestamp.getTime();
    const ticks = [];
    for (let i = 0; i < count; i += 1) {
      const time = start + (end - start) * (i / (count - 1));
      const align = i === 0 ? 'left' : i === count - 1 ? 'right' : 'center';
      ticks.push({ time, label: fmtShort(new Date(time)), align });
    }
    return ticks;
  }

  function drawSeries(canvas, rows, series, options) {
    const { ctx, width, height } = setupCanvas(canvas);
    if (!rows.length) return;
    const start = rows[0].timestamp.getTime();
    const end = rows[rows.length - 1].timestamp.getTime();
    let min = Infinity;
    let max = -Infinity;
    series.forEach((s) => rows.forEach((r) => {
      const v = r[s.key];
      if (Number.isFinite(v)) { min = Math.min(min, v); max = Math.max(max, v); }
    }));
    const [yMin, yMax] = niceRange(min, max);
    const axes = drawAxes(ctx, width, height, start, end, yMin, yMax, xTicksFor(rows));
    conditionBands(ctx, rows, axes.x, axes.padTop, height - axes.padBottom);

    series.forEach((s) => {
      const points = rows.filter((r) => Number.isFinite(r[s.key]));
      if (!points.length) return;
      ctx.strokeStyle = s.color;
      ctx.lineWidth = s.width || 1.6;
      ctx.lineJoin = 'round';
      ctx.beginPath();
      points.forEach((point, index) => {
        const px = axes.x(point.timestamp);
        const py = axes.y(point[s.key]);
        if (index === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      });
      ctx.stroke();
      if (s.dots !== false) {
        ctx.fillStyle = s.color;
        points.forEach((point) => {
          ctx.beginPath();
          ctx.arc(axes.x(point.timestamp), axes.y(point[s.key]), 2.6, 0, Math.PI * 2);
          ctx.fill();
        });
      }
    });

    const first = series[0];
    const valid = rows.filter((r) => Number.isFinite(r[first.key]));
    if (valid.length && options.endLabel !== false) {
      const last = valid[valid.length - 1];
      const px = axes.x(last.timestamp);
      const py = axes.y(last[first.key]);
      ctx.fillStyle = first.color;
      ctx.font = '600 10px SFMono-Regular, Menlo, monospace';
      ctx.textAlign = 'right';
      ctx.textBaseline = 'bottom';
      const label = `${Math.round(last[first.key])}`;
      const anchorX = Math.min(px, width - axes.padRight - 2);
      ctx.fillText(label, anchorX, py - 5);
    }
  }

  function drawScatter(canvas, rows, xKey, yKey) {
    const { ctx, width, height } = setupCanvas(canvas);
    const pairs = rows.filter((r) => Number.isFinite(r[xKey]) && Number.isFinite(r[yKey]));
    if (!pairs.length) {
      ctx.fillStyle = MUTED;
      ctx.font = '12px -apple-system, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('선택한 지표에 함께 있는 값이 없습니다', width / 2, height / 2);
      return { available: false, n: 0 };
    }
    const xs = pairs.map((p) => p[xKey]);
    const ys = pairs.map((p) => p[yKey]);
    const [xMin, xMax] = niceRange(Math.min(...xs), Math.max(...xs), 0.1);
    const [yMin, yMax] = niceRange(Math.min(...ys), Math.max(...ys), 0.1);
    const axes = drawAxes(ctx, width, height, xMin, xMax, yMin, yMax,
      [0, 1, 2, 3, 4].map((i) => ({
        time: xMin + (xMax - xMin) * i / 4,
        label: fmt(xMin + (xMax - xMin) * i / 4, xMax < 3 ? 2 : 0),
        align: i === 0 ? 'left' : i === 4 ? 'right' : 'center',
      })));

    const stat = correlationRow(rows, xKey, yKey);
    if (stat.available && Number.isFinite(stat.slope)) {
      ctx.strokeStyle = BRONZE;
      ctx.setLineDash([5, 4]);
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.moveTo(axes.x(xMin), axes.y(clamp(stat.intercept + stat.slope * xMin, yMin, yMax)));
      ctx.lineTo(axes.x(xMax), axes.y(clamp(stat.intercept + stat.slope * xMax, yMin, yMax)));
      ctx.stroke();
      ctx.setLineDash([]);
    }

    pairs.forEach((point) => {
      ctx.fillStyle = point.condition === 'forest' ? SAGE : point.condition === 'urban' ? INK : BRONZE;
      ctx.globalAlpha = point.condition ? 0.72 : 0.5;
      ctx.beginPath();
      ctx.arc(axes.x(point[xKey]), axes.y(point[yKey]), 3.4, 0, Math.PI * 2);
      ctx.fill();
    });
    ctx.globalAlpha = 1;

    if (stat.available) {
      ctx.fillStyle = INK;
      ctx.font = '600 11px SFMono-Regular, Menlo, monospace';
      ctx.textAlign = 'left';
      ctx.textBaseline = 'top';
      ctx.fillText(`r = ${stat.r.toFixed(2)} · ρ = ${stat.rho.toFixed(2)} · n = ${stat.n}`, axes.padLeft + 8, axes.padTop + 6);
    }
    return stat;
  }

  function renderCharts() {
    const rows = state.rows;
    if (!rows.length) return;
    drawSeries($('bpChart'), rows, [
      { key: 'sbp', color: BRONZE, width: 1.8 },
      { key: 'dbp', color: 'rgba(20,20,19,0.5)', width: 1.4, dots: false },
    ], {});

    drawSeries($('hrvChart'), rows, [{ key: state.hrvMetric, color: SAGE, width: 1.8 }], {});

    const stat = drawScatter($('corrChart'), rows, state.corrX, state.corrY);
    $('corrTitle').textContent = `${METRIC_LABELS[state.corrX] || state.corrX} × ${METRIC_LABELS[state.corrY] || state.corrY}`;
    if (stat.available) {
      const strength = Math.abs(stat.r) < 0.2 ? '거의 없음' : Math.abs(stat.r) < 0.4 ? '약함' : Math.abs(stat.r) < 0.6 ? '중간' : '강함';
      const pText = !Number.isFinite(stat.slopeP) ? 'p=—' : stat.slopeP < 0.0001 ? 'p<0.0001' : `p=${stat.slopeP.toFixed(4)}`;
      $('corrNote').textContent = `Pearson r = ${stat.r.toFixed(2)} (${strength}, ${stat.r >= 0 ? '양의' : '음의'} 상관) · `
        + `Spearman ρ = ${stat.rho.toFixed(2)} · 기울기 ${round(stat.slope, 3)} (${pText}) · n = ${stat.n} · 상관은 인과가 아닙니다.`;
    } else {
      $('corrNote').textContent = '상관을 계산할 공통 측정값이 부족합니다.';
    }
  }

  /* -------------------------------------------------------------- selectors */
  function populateSelectors() {
    const conditions = [...new Set(state.rows.map((r) => r.condition).filter(Boolean))];
    const fallback = conditions.length ? conditions : ['forest', 'urban'];
    const build = (select, value) => {
      select.innerHTML = fallback.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join('');
      select.value = fallback.includes(value) ? value : fallback[0];
    };
    build($('groupA'), state.groupA);
    build($('groupB'), state.groupB);
    state.groupA = $('groupA').value;
    state.groupB = $('groupB').value;
    if (state.groupB === state.groupA) {
      const other = fallback.find((c) => c !== state.groupA);
      if (other) { state.groupB = other; $('groupB').value = other; }
    }

    const metricOptions = [
      ['pm25', 'PM2.5'], ['green_index', '녹지'], ['temp_c', '기온'], ['humidity_pct', '습도'],
      ['env_load', '환경부하'], ['sbp', 'SBP'], ['dbp', 'DBP'], ['map', 'MAP'], ['hr', 'HR'],
      ['rmssd', 'RMSSD'], ['sdnn', 'SDNN'],
    ];
    const fill = (select, value) => {
      select.innerHTML = metricOptions.map(([key, label]) => `<option value="${key}">${label}</option>`).join('');
      select.value = metricOptions.some(([key]) => key === value) ? value : metricOptions[0][0];
    };
    fill($('corrX'), state.corrX);
    fill($('corrY'), state.corrY);
    state.corrX = $('corrX').value;
    state.corrY = $('corrY').value;
  }

  function renderMapping() {
    const entries = Object.entries(state.mapping || {});
    $('mapCount').textContent = entries.length ? `${entries.length}개 열` : '—';
    const list = $('mapList');
    if (!entries.length) {
      list.innerHTML = '<li class="muted">매핑된 열이 없습니다.</li>';
      return;
    }
    list.innerHTML = entries.map(([canonical, raw]) => `<li><span>${escapeHtml(raw)}</span><span class="arrow">→</span><span>${escapeHtml(canonical)}</span></li>`).join('');
  }

  /* ------------------------------------------------------------------- load */
  function adopt(loaded, fileName) {
    const cleaned = cleanRows(loaded.rows.map((row) => ({ ...row })));
    if (!cleaned.rows.length) throw new Error('유효한 측정 행이 없습니다. 시각과 값 열을 확인해 주세요.');
    state.rows = addDerived(cleaned.rows);
    state.qc = cleaned.qc;
    state.mapping = loaded.mapping || {};
    state.unmapped = loaded.unmapped || [];
    state.warnings = [...(loaded.warnings || []), ...(cleaned.qc.warnings || [])];
    state.source = loaded.source;
    state.fileName = fileName;
    state.rri = loaded.rri || (loaded.format && loaded.rri ? loaded.rri : null) || null;

    if (!state.rows.some((r) => Number.isFinite(r.rmssd)) && state.rows.some((r) => Number.isFinite(r.sdnn))) {
      state.hrvMetric = 'sdnn';
    } else if (state.rows.some((r) => Number.isFinite(r.rmssd))) {
      state.hrvMetric = 'rmssd';
    }

    $('fileMeta').innerHTML = `<b>${escapeHtml(fileName)}</b> · ${escapeHtml(String(loaded.source).toUpperCase())} · ${cleaned.qc.rowsOut}행 유효 · `
      + `${Object.keys(state.mapping).length}개 열 인식${state.unmapped.length ? ` · 미인식 ${state.unmapped.length}` : ''}`;

    renderMapping();
    populateSelectors();
    renderAll();
    renderAlignment();
    renderRri();
  }

  function adoptLoaded(loaded, fileName) {
    state.alignment = null;
    state.gapMap = null;
    adopt(loaded, fileName);
  }

  function adoptAligned(aligned, label) {
    state.alignment = aligned.report;
    if (!aligned.rows.length) throw new Error('결합된 행이 없습니다. 허용 오차나 파일 구성을 확인해 주세요.');
    const merged = { rows: aligned.rows, mapping: { ...state.files.reduce((acc, f) => ({ ...acc, ...f.loaded.mapping }), {}) }, unmapped: [], warnings: [], source: 'aligned' };
    adopt(merged, label);
  }

  async function handleFiles(fileList) {
    const incoming = Array.from(fileList || []);
    if (!incoming.length) return;
    for (const file of incoming) {
      try {
        const isSheet = /\.(xlsx|xlsm|xls)$/i.test(file.name || '')
          || /spreadsheet|ms-excel/i.test(file.type || '');
        const loaded = isSheet
          ? parseWorkbook(await file.arrayBuffer(), file.name)
          : loadText(await file.text(), file.name);
        state.files.push({ name: file.name, loaded });
      } catch (error) {
        console.error(error);
        toast(`${file.name} · ${error.message}`);
      }
    }
    renderFiles();
    if (!state.files.length) return;
    if (state.files.length === 1) {
      adoptLoaded(state.files[0].loaded, state.files[0].name);
      toast(`${state.files[0].name} · ${state.qc.rowsOut}행을 분석했습니다`);
    } else {
      mergeStreams();
    }
  }

  function mergeStreams() {
    if (state.files.length < 2) {
      if (state.files.length === 1) adoptLoaded(state.files[0].loaded, state.files[0].name);
      return;
    }
    try {
      const choice = state.tolerance;
      const streams = state.files.map((file) => ({ name: file.name, rows: file.loaded.rows }));
      let aligned;
      let modeLabel;
      if (choice === 'daily') {
        aligned = alignStreams(streams, 0, 'daily');
        modeLabel = '일별로';
      } else if (choice === 'overnight_morning') {
        aligned = alignStreams(streams, 0, 'overnight_morning', {
          overnightLookbackHours: OVERNIGHT_LOOKBACK_HOURS,
          morningWindow: MORNING_WINDOW,
        });
        modeLabel = `야간 집계→아침 커프로 (직전 ${OVERNIGHT_LOOKBACK_HOURS}시간)`;
      } else {
        const tolerance = Number(choice) || 0;
        aligned = alignStreams(streams, tolerance, 'tolerance');
        modeLabel = `±${tolerance}분으로`;
      }
      if (!aligned || !aligned.report) return;
      state.gapMap = buildTimelineGapMap(streams, aligned.report);
      const label = state.files.map((f) => f.name).join(' + ');
      adoptAligned(aligned, label);
      renderGapMap();
      const lag = aligned.report.lag_minutes;
      const lagText = lag && lag.n ? ` · lag 중앙값 ${lag.median}분` : '';
      toast(`스트림 ${state.files.length}개를 ${modeLabel} 결합했습니다 · 매칭 ${aligned.report.match_rate_pct}%${lagText}`);
    } catch (error) {
      console.error(error);
      toast(`결합하지 못했습니다: ${error.message}`);
    }
  }

  function loadDemo() {
    const rows = generateDemo();
    state.files = [];
    renderFiles();
    adoptLoaded({
      rows,
      mapping: { timestamp: 'timestamp', subject_id: 'subject_id', condition: 'condition', sbp: 'sbp', dbp: 'dbp', hr: 'hr', rmssd: 'rmssd', sdnn: 'sdnn', pm25: 'pm25', temp_c: 'temp_c', green_index: 'green_index', activity: 'activity' },
      unmapped: [], warnings: [], source: 'synthetic',
    }, 'synthetic_demo_14d.csv');
    toast('합성 데모 14일 · 도시 가로 vs 산림치유를 계산했습니다');
  }

  function loadCohortDemo() {
    const rows = generateCohort(6, 8, 123);
    const streams = splitCohortStreams(rows);
    state.files = streams.map((stream) => ({
      name: stream.name,
      loaded: { rows: stream.rows, mapping: { timestamp: 'timestamp', subject_id: 'subject_id', condition: 'condition' }, unmapped: [], warnings: [], source: 'synthetic' },
    }));
    state.tolerance = '30';
    const select = $('toleranceSelect');
    if (select) select.value = '30';
    renderFiles();
    mergeStreams();
    toast('코호트 데모 6인 · 3개 스트림을 ±30분으로 결합했습니다');
  }

  /* ------------------------------------------------- watch / RRI demo input */
  function generateWatchRecords(days) {
    const rng = makeRng(20260506);
    const plan = [
      ['2026-05-06', 7, 10, 'forest', 1010, 22],
      ['2026-05-06', 16, 40, 'urban', 868, 18],
      ['2026-05-07', 7, 8, 'forest', 1024, 24],
      ['2026-05-07', 16, 38, 'urban', 872, 20],
    ].slice(0, days || 4);
    const rows = [];
    plan.forEach(([day, hour, minute, condition, center, spread], planIndex) => {
      const start = new Date(`${day}T00:00:00`);
      start.setHours(hour, minute, 0, 0);
      let elapsed = 0;
      let previous = center;
      for (let index = 0; index < 260; index += 1) {
        let value;
        if (index === 47 + planIndex * 3) value = 250; // a dropped beat (out of range)
        else if (index === 133 + planIndex * 5) value = 1450; // an ectopic step (>20 %)
        else {
          previous = center + 0.6 * (previous - center) + rng.normal(0, spread);
          value = Math.min(1150, Math.max(650, previous));
        }
        const stamp = new Date(start.getTime() + elapsed * 1000);
        rows.push({
          timestamp: `${fmtDate(stamp)} ${pad(stamp.getHours())}:${pad(stamp.getMinutes())}:${pad(stamp.getSeconds())}`,
          subject_id: 'S-01',
          condition,
          'RRI (ms)': Math.round(value * 100) / 100,
        });
        elapsed += value / 1000;
      }
    });
    return rows;
  }

  const RRI_SAMPLE_HEADERS = ['timestamp', 'subject_id', 'condition', 'RRI (ms)'];

  function loadWatchDemo() {
    const records = generateWatchRecords(4);
    const loaded = loadRriTable(records, RRI_SAMPLE_HEADERS, 'apple_watch_rri.xlsx');
    state.files = [];
    renderFiles();
    adoptLoaded(loaded, 'apple_watch_rri (beat-to-beat)');
    toast(`워치 RRI 데모 · ${loaded.rri.epochs_kept} epoch · 간격 ${loaded.rri.intervals}개에서 HRV를 계산했습니다`);
  }

  function downloadRriSampleCsv() {
    const records = generateWatchRecords(4);
    const escape = (value) => (/[",\n]/.test(String(value)) ? `"${String(value).replace(/"/g, '""')}"` : String(value));
    const lines = [RRI_SAMPLE_HEADERS.join(',')];
    records.forEach((record) => lines.push(RRI_SAMPLE_HEADERS.map((header) => escape(record[header])).join(',')));
    download('heartmetric_watch_rri_sample.csv', '\uFEFF' + lines.join('\n'), 'text/csv;charset=utf-8');
    toast('RRI 샘플 CSV를 내려받았습니다. 그대로 다시 올려 확인해 보세요');
  }

  function downloadRriSampleXlsx() {
    if (typeof XLSX === 'undefined') { toast('엑셀 생성기를 불러오지 못했습니다'); return; }
    const records = generateWatchRecords(4);
    const book = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(book, XLSX.utils.aoa_to_sheet([
      ['HEARTMETRIC sample — Apple Watch beat-to-beat export (synthetic)'],
      ['All values are generated for testing; no person was measured.'],
    ]), 'Readme');
    const rows = [RRI_SAMPLE_HEADERS].concat(
      records.map((record) => RRI_SAMPLE_HEADERS.map((header) => record[header])),
    );
    // Title and device line above the real header, as a device export writes it.
    const sheet = XLSX.utils.aoa_to_sheet([
      ['Apple Watch — Heart Rate Variability (beat-to-beat sample)'],
      ['Subject: S-01 · Device: Apple Watch Series 9 · Timezone: Asia/Seoul'],
      [],
    ].concat(rows));
    XLSX.utils.book_append_sheet(book, sheet, 'Beat to Beat');
    const payload = XLSX.write(book, { bookType: 'xlsx', type: 'array' });
    const blob = new Blob([payload], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = 'heartmetric_watch_rri_sample.xlsx';
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    toast('RRI 샘플 엑셀(.xlsx)을 내려받았습니다. 다시 올려 엑셀 경로를 확인해 보세요');
  }

  function loadOvernightDemo() {
    const rows = generateDemo(14, 123, '2026-05-06', 'S-01', false);
    const minuteOf = (date) => date.getHours() * 60 + date.getMinutes();
    const shift = (date, minutes) => new Date(date.getTime() + minutes * 60000);
    const morningCuff = rows
      .filter((row) => minuteOf(row.timestamp) === 430)
      .map((row) => ({
        timestamp: row.timestamp,
        subject_id: row.subject_id,
        condition: row.condition,
        sbp: row.sbp,
        dbp: row.dbp,
      }));
    const nightWearable = rows
      .filter((row) => minuteOf(row.timestamp) === 180)
      .map((row) => ({
        timestamp: row.timestamp,
        subject_id: row.subject_id,
        hr: row.hr,
        rmssd: row.rmssd,
        sdnn: row.sdnn,
      }));
    // The environmental logger writes on its own clock: 7 minutes before the
    // cuff, and five minutes before the evening label.
    const environment = rows
      .filter((row) => minuteOf(row.timestamp) === 430 || minuteOf(row.timestamp) === 1300)
      .map((row) => ({
        timestamp: shift(row.timestamp, minuteOf(row.timestamp) === 430 ? -7 : -5),
        subject_id: row.subject_id,
        temp_c: row.temp_c,
        humidity_pct: row.humidity_pct,
        pm25: row.pm25,
        pm10: row.pm10,
        green_index: row.green_index,
        forest: row.forest,
      }));
    state.files = [
      { name: 'morning_cuff.csv', loaded: { rows: morningCuff, mapping: { timestamp: 'timestamp', subject_id: 'subject_id', condition: 'condition', sbp: 'sbp', dbp: 'dbp' }, unmapped: [], warnings: [], source: 'synthetic' } },
      { name: 'night_wearable.json', loaded: { rows: nightWearable, mapping: { timestamp: 'timestamp', subject_id: 'subject_id', hr: 'hr', rmssd: 'rmssd', sdnn: 'sdnn' }, unmapped: [], warnings: [], source: 'synthetic' } },
      { name: 'morning_environment.csv', loaded: { rows: environment, mapping: { timestamp: 'timestamp', subject_id: 'subject_id', pm25: 'pm25', temp_c: 'temp_c', green_index: 'green_index' }, unmapped: [], warnings: [], source: 'synthetic' } },
    ];
    state.tolerance = 'overnight_morning';
    const select = $('toleranceSelect');
    if (select) select.value = 'overnight_morning';
    renderFiles();
    mergeStreams();
    toast('야간 데모 14일 · 03:00 야간 집계와 07:10 아침 커프를 결합했습니다');
  }

  function resetAnalysis() {
    state.rows = [];
    state.qc = null;
    state.mapping = {};
    state.warnings = [];
    state.alignment = null;
    state.gapMap = null;
    state.rri = null;
    state.fileName = '—';
    $('fileMeta').textContent = '아직 불러온 파일이 없습니다.';
    $('qcStatus').textContent = '대기';
    $('qcStatus').className = 'status-pill';
    $('mapCount').textContent = '—';
    $('mapList').innerHTML = '<li class="muted">파일을 불러오면 매핑 결과가 표시됩니다.</li>';
    $('qcNotes').innerHTML = '<p class="muted">데모를 불러오면 세 가지 인위적 결함이 어떻게 처리되는지 볼 수 있습니다.</p>';
    ['qcRows', 'qcDays', 'qcCond', 'qcRemoved', 'qcGap', 'qcFlags', 'summaryScope', 'chartMeta'].forEach((id) => { $(id).textContent = '—'; });
    $('compareTable').querySelector('tbody').innerHTML = '<tr><td colspan="11" class="muted">조건이 두 개 이상 있는 데이터를 불러오면 비교표가 채워집니다.</td></tr>';
    $('exposureTable').querySelector('tbody').innerHTML = '<tr><td colspan="7" class="muted">—</td></tr>';
    $('previewTable').querySelector('tbody').innerHTML = '<tr><td colspan="9" class="muted">—</td></tr>';
    $('exportCsv').disabled = true;
    $('exportJson').disabled = true;
    $('exportMd').disabled = true;
    const cards = $('summaryCards').children;
    const labels = ['평균 혈압|SBP / DBP', 'MAP · 맥압|mmHg', '야간 하강률|22:00–06:00', 'HRV 회복 지수|야간/주간 HRV', '환경 노출|PM2.5 · 기온', '환경 스트레스 지수|0–100 연구 지표'];
    cards.forEach((card, index) => {
      const [label, note] = labels[index].split('|');
      card.innerHTML = `<span class="stat-label">${label}</span><span class="stat-value">—</span><span class="stat-note">${note}</span>`;
    });
    ['bpChart', 'hrvChart', 'corrChart'].forEach((id) => {
      const canvas = $(id);
      const ctx = canvas.getContext('2d');
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    });
    renderAlignment();
    renderGapMap();
  }

  function reset() {
    state.files = [];
    renderFiles();
    resetAnalysis();
    toast('초기화했습니다');
  }

  /* ---------------------------------------------------------------- export */
  function download(name, text, type) {
    const blob = new Blob([text], { type });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }

  function mixedBundleShape(block) {
    const shape = {
      available: Boolean(block.available),
      reason: block.reason || null,
      method: block.method,
      subject_column: block.subject_column,
      condition_column: block.condition_column,
      reference: block.reference,
      n_obs: block.n_obs,
      n_subjects: block.n_subjects,
      primary: block.primary,
      models: [],
      random_slope: (block.random_slope || []).map((item) => ({
        outcome: item.outcome,
        predictor: item.predictor,
        available: item.available,
        reason: item.reason,
        n_obs: item.n_obs,
        n_subjects: item.n_subjects,
        random_intercept: item.random_intercept,
        random_slope: item.random_slope,
        lrt: item.lrt,
        aic: item.aic,
        bic: item.bic,
        preferred: item.preferred,
        covariance: item.covariance,
        notes: item.notes,
      })),
      random_slope_skipped: block.random_slope_skipped || [],
      n_slope_preferred: block.n_slope_preferred,
      skipped: block.skipped || {},
      notes: block.notes || [],
    };
    (block.models || []).forEach((model) => {
      shape.models.push({
        outcome: model.outcome,
        predictor: model.predictor,
        type: model.type,
        reference: model.reference,
        levels: model.levels,
        available: model.available,
        converged: model.converged,
        singular: model.singular,
        n_obs: model.nObs,
        n_subjects: model.nSubjects,
        subjects_in_both: model.subjectsInBoth,
        terms: model.terms.map((term) => ({
          term: term.term, beta: term.beta, se: term.se,
          ci_low: term.ciLow, ci_high: term.ciHigh, z: term.z,
          p_value: Number.isFinite(term.p) ? term.p : null,
        })),
        variance: model.variance,
        icc: model.icc,
        r2_marginal: model.r2Marginal,
        r2_conditional: model.r2Conditional,
        df_method: model.dfMethod,
      });
    });
    return shape;
  }

  function buildBundle() {
    const rows = state.rows;
    const stats = summarize(rows, state.hrvMetric);
    const comparison = compareTable(rows, ['sbp', 'dbp', 'map', 'pp', 'hr', 'rmssd', 'sdnn', 'env_load'], state.groupA, state.groupB, state.paired);
    const exposure = conditionSummary(rows, ['pm25', 'pm10', 'temp_c', 'humidity_pct', 'green_index', 'forest']);
    const conditions = conditionSummary(rows, ['sbp', 'dbp', 'map', 'pp', 'hr', 'rmssd', 'sdnn', 'pm25', 'temp_c']);
    const correlations = correlationRows(rows);
    const nSubjects = stats.subjects;
    const mixedBlock = mixedBundleShape(currentMixed());
    const slopes = [subjectSlopes(rows, 'sbp', 'env_load'), subjectSlopes(rows, 'rmssd', 'env_load')]
      .filter((item) => item.available);
    const within = withinSubject(rows, ['sbp', 'dbp', 'hr', 'rmssd', 'sdnn', 'env_load'], state.groupB);
    const zRows = addWithinSubjectZ(rows);
    const pairedBy = comparison.mode;
    return {
      meta: {
        schema_version: SCHEMA_VERSION,
        generated_at: new Date().toISOString(),
        heartmetric_version: `${VERSION}-web`,
        license: 'MIT · Copyright (c) 2026 FEI · HEL Lab, Gyeongsang National University',
        comparison: { a: state.groupA, b: state.groupB, paired: state.paired, paired_by: pairedBy, n_subjects: nSubjects, note: comparison.note || undefined },
        night_window: '22:00–06:00',
        multiple_comparison: comparison.multiple,
        mixed_effects: {
          available: mixedBlock.available,
          primary: mixedBlock.primary,
          n_models: mixedBlock.models.length,
          method: mixedBlock.method,
          random_slope: {
            n_tested: mixedBlock.random_slope.length,
            n_preferred: mixedBlock.n_slope_preferred,
          },
        },
        timeline_gap_map: state.gapMap ? state.gapMap.summary : undefined,
        rri: state.rri ? { ...state.rri, rows: undefined } : undefined,
        alignment: state.alignment || undefined,
        input: { file: state.fileName, source: state.source, streams: state.files.map((f) => f.name) },
        disclaimer: 'Research summary of the submitted series; not a medical diagnosis. The hardware boundary stands: a cuff measure is the only blood-pressure source and Oura reports no mmHg BP.',
      },
      quality: {
        rows_in: state.qc.rowsIn,
        rows_out: state.qc.rowsOut,
        duplicates_removed: state.qc.duplicatesRemoved,
        removed_out_of_range: state.qc.removed,
        removed_inconsistent: state.qc.inconsistent,
        missing_pct: state.qc.missing,
        max_gap_hours: state.qc.maxGap,
        gaps: state.qc.gaps,
        conditions: state.qc.conditions,
        subjects: state.qc.subjects,
        span: state.qc.span,
        warnings: state.warnings,
      },
      summary: {
        rows: stats.rows,
        days: stats.days,
        subjects: stats.subjects,
        sbp: round(stats.sbp, 1),
        dbp: round(stats.dbp, 1),
        map: round(stats.map, 1),
        pp: round(stats.pp, 1),
        hr: round(stats.hr, 1),
        rmssd: round(stats.rmssd, 1),
        sdnn: round(stats.sdnn, 1),
        pm25: round(stats.pm25, 1),
        temp_c: round(stats.temp_c, 1),
        green_index: round(stats.green_index, 3),
        bp_load_pct: round(stats.load.either, 1),
        dipping: {
          available: stats.dipping.available,
          day_mean: round(stats.dipping.dayMean, 1),
          night_mean: round(stats.dipping.nightMean, 1),
          dipping_pct: round(stats.dipping.value, 1),
          category: stats.dipping.category,
          n_day: stats.dipping.nDay,
          n_night: stats.dipping.nNight,
        },
        hrv_recovery: {
          available: stats.recovery.available,
          index: round(stats.recovery.index, 1),
          band: stats.recovery.band,
          baseline: stats.recovery.baseline,
          resting_mean_ms: round(stats.recovery.restingMean, 1),
          day_mean_ms: round(stats.recovery.dayMean, 1),
        },
        stress_index: {
          available: stats.stress.available,
          index: round(stats.stress.index, 1),
          band: stats.stress.band,
          components: Object.fromEntries(Object.entries(stats.stress.components || {}).map(([k, v]) => [k, round(v, 1)])),
        },
      },
      conditions: conditions.map((row) => Object.fromEntries(Object.entries(row).map(([k, v]) => [k, typeof v === 'number' ? round(v, 2) : v]))),
      exposure: exposure.map((row) => Object.fromEntries(Object.entries(row).map(([k, v]) => [k, typeof v === 'number' ? round(v, 2) : v]))),
      comparison: comparison.rows.map((row) => ({
        metric: row.metric,
        paired_by: pairedBy,
        n_subjects: row.nSubjects,
        n_a: row.nA,
        mean_a: round(row.meanA, 2),
        n_b: row.nB,
        mean_b: round(row.meanB, 2),
        diff: round(row.diff, 2),
        pct_change: round(row.pct, 1),
        cohens_d: round(row.d, 2),
        cohens_dz: round(row.dz, 2),
        effect: row.effect,
        test: row.test,
        p_value: Number.isFinite(row.p) ? Number(row.p.toPrecision(4)) : null,
        p_holm: Number.isFinite(row.pHolm) ? Number(row.pHolm.toPrecision(4)) : null,
        q_value_bh: Number.isFinite(row.qBH) ? Number(row.qBH.toPrecision(4)) : null,
        significant_fdr_05: Boolean(row.sigFDR),
        significant_holm_05: Boolean(row.sigHolm),
        permutation_p: Number.isFinite(row.permP) ? Number(row.permP.toPrecision(4)) : null,
        sign_test_p: Number.isFinite(row.signP) ? Number(row.signP.toPrecision(4)) : null,
        ci_low: round(row.ciLow, 2),
        ci_high: round(row.ciHigh, 2),
      })),
      daily: dailyTable(rows),
      multiple_comparison: comparison.multiple,
      mixed_effects: mixedBlock,
      subject_slopes: slopes,
      within_subject: within,
      timeline_gap_map: state.gapMap || undefined,
      rri: state.rri || undefined,
      correlations: correlations.map((row) => ({
        x: row.x, y: row.y, n: row.n,
        pearson_r: round(row.r, 3),
        pearson_p: Number.isFinite(row.rP) ? Number(row.rP.toPrecision(3)) : null,
        spearman_rho: round(row.rho, 3),
        spearman_p: Number.isFinite(row.rhoP) ? Number(row.rhoP.toPrecision(3)) : null,
        slope: round(row.slope, 4),
        intercept: round(row.intercept, 3),
        slope_p: Number.isFinite(row.slopeP) ? Number(row.slopeP.toPrecision(3)) : null,
        r_squared: round(row.r2, 3),
      })),
      methodology: {
        version: VERSION,
        note: 'measured = recorded by a device; derived = arithmetic on measured values; exploratory = laboratory summary with chosen weights. None is a diagnosis.',
        references: REFERENCES,
        indicators: Object.fromEntries(METHODOLOGY.map((item) => [item.key, item])),
      },
      series: rows.map((row, index) => {
        const item = { timestamp: fmtStamp(row.timestamp) };
        if (row[SUBJECT]) item.subject_id = row[SUBJECT];
        if (row.condition) item.condition = row.condition;
        METRIC_COLUMNS.concat(DERIVED_COLUMNS).forEach((key) => { if (Number.isFinite(row[key])) item[key] = round(row[key], 2); });
        WSZ_METRICS.forEach((key) => {
          const value = zRows[index] ? zRows[index][`${key}_wsz`] : null;
          if (Number.isFinite(value)) item[`${key}_wsz`] = round(value, 3);
        });
        if (row.activity) item.activity = row.activity;
        if (row.flags) item.flags = row.flags;
        return item;
      }),
    };
  }

  function exportCsv() {
    if (!state.rows.length) return;
    const header = STANDARD_COLUMNS.concat(DERIVED_COLUMNS).join(',');
    const escape = (value) => {
      const text = value === null || value === undefined ? '' : String(value);
      return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
    };
    const lines = [header];
    state.rows.forEach((row) => {
      lines.push(STANDARD_COLUMNS.concat(DERIVED_COLUMNS).map((column) => {
        if (column === 'timestamp') return escape(fmtStamp(row.timestamp));
        if (column === 'condition') return escape(row.condition || '');
        if (column === SUBJECT) return escape(row[SUBJECT] || '');
        if (column === 'activity' || column === 'notes' || column === 'source' || column === 'flags') {
          return escape(row[column] || '');
        }
        const value = row[column];
        return escape(Number.isFinite(value) ? Math.round(value * 100) / 100 : '');
      }).join(','));
    });
    download(`heartmetric_cleaned_${fmtDate(new Date())}.csv`, '\uFEFF' + lines.join('\n'), 'text/csv;charset=utf-8');
    toast('정리된 CSV를 내려받았습니다');
  }

  function exportJson() {
    if (!state.rows.length) return;
    const bundle = buildBundle();
    download(`heartmetric_bundle_${fmtDate(new Date())}.json`, JSON.stringify(bundle, null, 2), 'application/json');
    toast('분석 번들(JSON, schema 0.6.0 · RRI 집계 · 혼합효과모형 · 랜덤 기울기 비교 · 갭 맵 · BH-FDR)을 내려받았습니다');
  }

  function mdCell(value, digits = 2) {
    if (value === null || value === undefined || value === '') return '—';
    if (typeof value === 'number') return Number.isFinite(value) ? value.toFixed(digits) : '—';
    return String(value).replace(/\|/g, '\\|');
  }

  function markdownReport() {
    const bundle = buildBundle();
    const meta = bundle.meta;
    const quality = bundle.quality;
    const summary = bundle.summary;
    const lines = [];
    lines.push('# HEARTMETRIC 분석 리포트');
    lines.push('');
    lines.push(`**FEI · HEL Lab, 경상국립대학교** · v${VERSION} (bundle schema ${SCHEMA_VERSION})  `);
    lines.push(`생성: ${meta.generated_at} · 100% 로컬 실행 · MIT License`);
    lines.push('');
    lines.push('> 연구 요약입니다. 진단이 아니며, 커프 혈압 측정과 의료진의 판단이 언제나 기준입니다. Oura Health Oy · Apple Inc.와 제휴하지 않은 독립 프로젝트입니다.');
    lines.push('');
    lines.push('## 1. 데이터와 품질');
    lines.push('');
    lines.push(`- 유효 행: **${quality.rows_out}** / 입력 ${quality.rows_in}`);
    lines.push(`- 피험자: ${quality.subjects.length ? quality.subjects.join(', ') : '—'}`);
    if (quality.span) lines.push(`- 관측 기간: ${quality.span.start} → ${quality.span.end} (${quality.span.days}일)`);
    lines.push(`- 조건: ${Object.entries(quality.conditions).map(([k, v]) => `${k} ${v}`).join(', ') || '—'}`);
    lines.push(`- 제거: 범위 밖 ${Object.values(quality.removed_out_of_range).reduce((s, v) => s + v, 0)}건 · 모순 쌍 ${quality.removed_inconsistent}건 · 중복 ${quality.duplicates_removed}건`);
    lines.push(`- 최대 공백: ${quality.max_gap_hours}시간 (보정하지 않음)`);
    const align = bundle.meta.alignment;
    if (align) {
      lines.push(`- 스트림 결합: ${align.mode} · 허용 오차 ${align.tolerance_minutes}분 · 앵커 매칭 ${align.anchors_matched}/${align.anchors} (${align.match_rate_pct}%)`);
      if (align.mode === 'overnight_morning') {
        const lag = align.lag_minutes || {};
        lines.push(`  - 야간→아침 프리셋: 아침 창 ${align.morning_window ? `${align.morning_window[0]}:00–${align.morning_window[1]}:00` : '—'} · 되돌아보기 ${align.overnight_lookback_hours}시간 · lag 중앙값 ${lag.median}분 (n=${lag.n})`);
        const reasons = Object.entries(align.unmatched_reasons || {});
        if (reasons.length) lines.push(`  - 미결합 사유: ${reasons.map(([k, v]) => `${k} ${v}건`).join(', ')}`);
      }
      align.streams.forEach((stream) => {
        lines.push(`  - ${stream.name} (${stream.role}): ${stream.matched_rows}/${stream.rows}행 결합`);
      });
    }
    lines.push('');
    lines.push('## 2. 요약 지표');
    lines.push('');
    lines.push('| 지표 | 값 | 단위 | 근거 구분 |');
    lines.push('| --- | --- | --- | --- |');
    lines.push(`| 평균 혈압 (SBP/DBP) | ${mdCell(summary.sbp, 1)} / ${mdCell(summary.dbp, 1)} | mmHg | measured |`);
    lines.push(`| MAP · 맥압 | ${mdCell(summary.map, 1)} / ${mdCell(summary.pp, 1)} | mmHg | derived |`);
    if (summary.dipping.available) lines.push(`| 야간 하강률 | ${mdCell(summary.dipping.dipping_pct, 1)}% (${summary.dipping.category}) | % | derived |`);
    if (summary.hrv_recovery.available) lines.push(`| HRV 회복 지수 | ${mdCell(summary.hrv_recovery.index, 1)} (${summary.hrv_recovery.band}, baseline ${summary.hrv_recovery.baseline}) | index | derived |`);
    if (summary.stress_index.available) lines.push(`| 환경 스트레스 지수 | ${mdCell(summary.stress_index.index, 1)} (${summary.stress_index.band}) | 0–100 | exploratory |`);
    lines.push(`| 평균 PM2.5 | ${mdCell(summary.pm25, 1)} | µg/m³ | measured |`);
    lines.push(`| 평균 기온 | ${mdCell(summary.temp_c, 1)} | °C | measured |`);
    lines.push('');
    if (bundle.rri && bundle.rri.available) {
      lines.push('');
      lines.push('### 2.1 R-R 간격 원시값 → HRV');
      lines.push('');
      lines.push(`RRI 열 \`${bundle.rri.rri_column}\` · 단위 ${bundle.rri.unit === 's' ? '초 → ms (×1000)' : 'ms'} · `
        + `epoch ${Math.round(bundle.rri.epoch_seconds)}초 · 간격 ${bundle.rri.intervals_used}/${bundle.rri.intervals} 사용 · `
        + `아티팩트 ${bundle.rri.artifacts} (${bundle.rri.artifact_pct}%) · 시간축 ${bundle.rri.time_base === 'relative' ? '상대(누적합)' : '타임스탬프'}`);
      lines.push('');
      lines.push('| 시각 | 조건 | 간격 (사용/전체) | 제거 | RMSSD | SDNN | pNN50 | 평균 HR |');
      lines.push('| --- | --- | --- | --- | --- | --- | --- | --- |');
      (bundle.rri.rows || []).forEach((row) => {
        lines.push(`| ${row.timestamp} | ${row.condition || '—'} | ${row.n_used}/${row.n_intervals} | ${row.artifacts} (${row.artifact_pct}%) | `
          + `${mdCell(row.rmssd, 1)} | ${mdCell(row.sdnn, 1)} | ${mdCell(row.pnn50, 2)} | ${mdCell(row.mean_hr, 1)} |`);
      });
      lines.push('');
      lines.push('간격 정의는 Task Force ESC/NASPE (1996)와 Shaffer & Ginsberg (2017)를 따릅니다. 아티팩트 제거 규칙(300–2000 ms, >20% 변화)은 정제 관례이며 진단이 아닙니다.');
    }
    lines.push('');
    lines.push('## 3. 조건별 비교');
    lines.push('');
    lines.push(`A = **${meta.comparison.a}**, B = **${meta.comparison.b}** · 방식: \`${meta.comparison.paired_by}\` · Δ는 A − B`);
    if (meta.comparison.note) lines.push('');
    if (meta.comparison.note) lines.push(`> ${meta.comparison.note}`);
    lines.push('');
    const paired = meta.comparison.paired_by === 'subject' || meta.comparison.paired_by === 'row';
    lines.push(paired
      ? '| metric | n | mean_a | mean_b | diff | cohens_dz | effect | p | q_bh | p_holm | permutation_p | ci_low | ci_high |'
      : '| metric | n | mean_a | mean_b | diff | cohens_d | effect | p | q_bh | p_holm | ci_low | ci_high |');
    lines.push(paired
      ? '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |'
      : '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |');
    bundle.comparison.forEach((row) => {
      const adjusted = `${row.q_value_bh == null ? '—' : row.q_value_bh} | ${row.p_holm == null ? '—' : row.p_holm}`;
      lines.push(paired
        ? `| ${row.metric} | ${row.n_a} | ${mdCell(row.mean_a, 2)} | ${mdCell(row.mean_b, 2)} | ${mdCell(row.diff, 2)} | ${mdCell(row.cohens_dz, 2)} | ${row.effect} | ${row.p_value} | ${adjusted} | ${row.permutation_p == null ? '—' : row.permutation_p} | ${mdCell(row.ci_low, 2)} | ${mdCell(row.ci_high, 2)} |`
        : `| ${row.metric} | ${row.n_a} | ${mdCell(row.mean_a, 2)} | ${mdCell(row.mean_b, 2)} | ${mdCell(row.diff, 2)} | ${mdCell(row.cohens_d, 2)} | ${row.effect} | ${row.p_value} | ${adjusted} | ${mdCell(row.ci_low, 2)} | ${mdCell(row.ci_high, 2)} |`);
    });
    lines.push('');
    lines.push('효과크기: |d| < 0.2 무시 · 0.2–0.5 작음 · 0.5–0.8 중간 · ≥ 0.8 큼. p는 지표별 원값이고, 같은 표의 지표를 한 가족으로 본 **BH-FDR q**와 **Holm 보정 p**를 나란히 표시합니다(Benjamini & Hochberg 1995; Holm 1979). 대응표본에서는 d_z를 읽으세요.');
    const mc = bundle.multiple_comparison || {};
    if (mc.family_size) {
      lines.push('');
      lines.push(`다중 비교: 가족 크기 m = ${mc.family_size} · alpha ${mc.alpha} · BH-FDR 유의 ${mc.rejected_bh_fdr}건 · Holm 유의 ${mc.rejected_holm_fw}건`);
    }
    lines.push('');
    lines.push('## 4. 환경 노출 × 심혈관 상관');
    lines.push('');
    lines.push('| x | y | n | pearson_r | pearson_p | spearman_rho | slope | slope_p | r_squared |');
    lines.push('| --- | --- | --- | --- | --- | --- | --- | --- | --- |');
    bundle.correlations.forEach((row) => {
      lines.push(`| ${row.x} | ${row.y} | ${row.n} | ${mdCell(row.pearson_r, 3)} | ${row.pearson_p == null ? '—' : row.pearson_p} | ${mdCell(row.spearman_rho, 3)} | ${mdCell(row.slope, 4)} | ${row.slope_p == null ? '—' : row.slope_p} | ${mdCell(row.r_squared, 3)} |`);
    });
    lines.push('');
    lines.push('r은 선형, ρ는 단조 관계입니다. 기울기는 OLS 추정치이며 관측 범위 밖으로 외삽하지 않습니다. 상관은 인과가 아닙니다.');
    lines.push('');
    lines.push('## 5. 스트림 타임라인 갭 맵');
    lines.push('');
    const gap = bundle.timeline_gap_map;
    if (gap && gap.summary && gap.summary.cells) {
      const gs = gap.summary;
      lines.push(`${gs.dates}일 × ${gs.streams}개 스트림 · 매칭 ${gs.cells_matched} · 부분 ${gs.cells_partial} · 미결합 ${gs.cells_unmatched} · 결측 ${gs.cells_missing} (커버리지 ${gs.coverage_pct}%)`);
      lines.push('');
      lines.push('| 스트림 | 역할 | 관측일 | 결측일 | 결합 | 미결합 | 결측 | 최장 연속 결측 | 결합률 |');
      lines.push('| --- | --- | --- | --- | --- | --- | --- | --- | --- |');
      Object.entries(gs.per_stream).forEach(([name, entry]) => {
        lines.push(`| ${name} | ${entry.role} | ${entry.dates_present} | ${entry.dates_missing} | ${entry.cells_matched} | ${entry.cells_unmatched} | ${entry.cells_missing} | ${entry.longest_gap_days}일 | ${entry.join_rate_pct}% |`);
      });
      lines.push('');
      lines.push('관측이 없는 칸은 **결측**이며 보간·대체하지 않습니다. 스트림마다 관측 기간이 달라 앞뒤 날짜가 결측으로 보이는 것은 그 날 그 스트림이 없었다는 뜻입니다.');
    } else {
      lines.push('_스트림을 2개 이상 결합하면 일자×스트림 갭 맵이 만들어집니다._');
    }
    lines.push('');
    lines.push('## 6. 혼합효과모형 & 피험자별 민감도');
    lines.push('');
    const mixedBlock = bundle.mixed_effects || {};
    if (mixedBlock.available) {
      lines.push('랜덤 절편 선형혼합효과모형 `outcome ~ predictor + (1 | subject_id)` — 분산성분은 REML로 추정했습니다(Laird & Ware 1982). ICC는 전체 분산 중 사람 사이 고정 차이의 비중, R²m / R²c는 Nakagawa & Schielzeth (2013)의 marginal·conditional 설명 분산입니다.');
      lines.push('');
      lines.push(`적합 모형 ${mixedBlock.models.length}개 · 관측 ${mixedBlock.n_obs} · 피험자 ${mixedBlock.n_subjects}명 · 기준 조건 ${mixedBlock.reference}`);
      lines.push('');
      lines.push('| 결과 | 예측변수 | 항 | β | SE | 95% CI | p | ICC | R²m | R²c | n (관측/피험자) |');
      lines.push('| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |');
      mixedBlock.models.forEach((model) => {
        model.terms.filter((term) => term.term !== '(Intercept)').forEach((term) => {
          lines.push(`| ${model.outcome} | ${model.predictor} | ${term.term} | ${mdCell(term.beta, 3)} | ${mdCell(term.se, 3)} | ${mdCell(term.ci_low, 2)} … ${mdCell(term.ci_high, 2)} | ${term.p_value == null ? '—' : Number(term.p_value).toPrecision(4)} | ${mdCell(model.icc, 3)} | ${mdCell(model.r2_marginal, 3)} | ${mdCell(model.r2_conditional, 3)} | ${model.n_obs}/${model.n_subjects} |`);
        });
      });
      lines.push('');
      lines.push('p는 추정된 분산성분을 조건으로 한 Wald z입니다. 피험자 수가 적으면 반보수적이므로 소표본에서는 모수 부트스트랩을 권합니다.');
      const skipped = Object.entries(mixedBlock.skipped || {});
      if (skipped.length) lines.push(`적합하지 않은 모형: ${skipped.map(([key, why]) => `${key} — ${why}`).join(', ')}`);
      lines.push('');
      (bundle.subject_slopes || []).forEach((itemBlock) => {
        const itemSummary = itemBlock.summary || {};
        lines.push(`### 6.1 피험자별 민감도 기울기 — ${itemBlock.outcome} ~ ${itemBlock.predictor}`);
        lines.push('');
        lines.push(`피험자 ${itemSummary.n_subjects}명 · 기울기 중앙값 ${mdCell(itemSummary.median_slope, 3)} · 범위 ${mdCell(itemSummary.min_slope, 3)} … ${mdCell(itemSummary.max_slope, 3)} · high ${itemSummary.n_high} / low ${itemSummary.n_low}`);
        lines.push('');
        lines.push('| 피험자 | n | 기울기 | SE | 95% CI | p | r | 평균 결과 | 민감도 |');
        lines.push('| --- | --- | --- | --- | --- | --- | --- | --- | --- |');
        itemBlock.subjects.forEach((subject) => {
          const ci = subject.slope_ci_low == null ? '—' : `${mdCell(subject.slope_ci_low, 3)} … ${mdCell(subject.slope_ci_high, 3)}`;
          lines.push(`| ${subject.subject_id} | ${subject.n} | ${mdCell(subject.slope, 3)} | ${mdCell(subject.slope_se, 3)} | ${ci} | ${subject.slope_p == null ? '—' : Number(subject.slope_p).toPrecision(4)} | ${mdCell(subject.r, 3)} | ${mdCell(subject.mean_outcome, 2)} | ${subject.sensitivity} |`);
        });
        lines.push('');
      });
      if (mixedBlock.available) lines.push('기울기는 한 사람 안에서 계산한 탐색 지표이며, high/low는 중앙값 기준의 서술적 분할입니다.');
      lines.push('');
      const within = bundle.within_subject || {};
      if (within.available) {
        lines.push('### 6.2 피험자 내 Z-score · 기준 조건 Δ');
        lines.push('');
        lines.push('| 지표 | 피험자 | 피험자 내 SD 평균 | 기준 Δ 평균 | Δ SD | \\|z\\| 평균 |');
        lines.push('| --- | --- | --- | --- | --- | --- |');
        Object.entries(within.summary).forEach(([metric, entry]) => {
          lines.push(`| ${metric} | ${entry.n_subjects} | ${mdCell(entry.mean_within_sd, 3)} | ${mdCell(entry.mean_delta, 3)} | ${mdCell(entry.sd_delta, 3)} | ${mdCell(entry.mean_abs_z, 3)} |`);
        });
        lines.push('');
        lines.push(`각 값은 그 사람의 평균·SD로 표준화했고(z), Δ는 **${within.baseline}** 조건의 그 사람 평균 대비입니다. 1회만 측정된 사람은 z가 없습니다.`);
        lines.push('');
      }
      const comparisons = mixedBlock.random_slope || [];
      if (comparisons.length) {
        lines.push('### 6.3 랜덤 기울기 모형 비교 — 개인차가 통계적으로 설명되는가');
        lines.push('');
        lines.push('랜덤 절편 모형과 랜덤 기울기 모형 `outcome ~ predictor + (1 + predictor | subject_id)`을 같은 행에 적합했습니다. 2Δℓ은 REML 우도비이고 p는 경계 검정(½χ²₁ + ½χ²₂) 값입니다(Self & Liang 1987; Stram & Lee 1994).');
        lines.push('');
        lines.push('| 결과 | 예측변수 | β 절편모형 | β 기울기모형 | AIC (RI → RS) | ΔAIC | 2Δℓ | p (경계) | p (χ²₂) | 기울기 분산 | 상관 | 선호 모형 |');
        lines.push('| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |');
        comparisons.forEach((item) => {
          if (!item.available) {
            lines.push(`| ${item.outcome} | ${item.predictor} | — | — | — | — | — | — | — | — | — | 미적합 (${item.reason}) |`);
            return;
          }
          const riTerm = (item.random_intercept.terms || [])[1] || {};
          const rsTerm = (item.random_slope.terms || [])[1] || {};
          lines.push(`| ${item.outcome} | ${item.predictor} | ${mdCell(riTerm.beta, 3)} | ${mdCell(rsTerm.beta, 3)} | ${mdCell(item.aic.random_intercept, 2)} → ${mdCell(item.aic.random_slope, 2)} | ${mdCell(item.aic.delta, 2)} | ${mdCell(item.lrt.statistic, 2)} | ${item.lrt.p_value == null ? '—' : Number(item.lrt.p_value).toPrecision(4)} | ${item.lrt.p_value_naive_df2 == null ? '—' : Number(item.lrt.p_value_naive_df2).toPrecision(4)} | ${mdCell(item.covariance.var_slope, 3)} | ${mdCell(item.covariance.corr_intercept_slope, 2)} | ${item.preferred} |`);
        });
        lines.push('');
        lines.push('특이점(기울기 분산 0 또는 |상관| ≈ 1)이 보고된 모형은 랜덤 기울기를 채택하지 않고 랜덤 절편 모형을 답으로 유지합니다. 웹 워크벤치는 모수 부트스트랩을 계산하지 않으며, 소표본 구간은 Python 엔진(`--bootstrap`)에서 확인하세요.');
        lines.push('');
      }
    } else {
      lines.push(`_혼합효과모형을 적합하지 않았습니다 — ${mixedBlock.reason || '피험자 정보를 확인할 수 없습니다'}._`);
      lines.push('');
    }
    lines.push('## 7. 조건별 평균');
    lines.push('');
    lines.push('| 조건 | n | SBP | DBP | HR | RMSSD | PM2.5 |');
    lines.push('| --- | --- | --- | --- | --- | --- | --- |');
    bundle.conditions.forEach((row) => {
      lines.push(`| ${row.condition} | ${row.n} | ${mdCell(row.sbp, 1)} | ${mdCell(row.dbp, 1)} | ${mdCell(row.hr, 1)} | ${mdCell(row.rmssd, 1)} | ${mdCell(row.pm25, 1)} |`);
    });
    lines.push('');
    lines.push('## 8. 지표 정의와 경계');
    lines.push('');
    lines.push('| 지표 | 구분 | 수식 | 경계 |');
    lines.push('| --- | --- | --- | --- |');
    METHODOLOGY.forEach((item) => {
      lines.push(`| ${item.label} | ${item.kind} | ${item.formula || '—'} | ${item.boundary} |`);
    });
    lines.push('');
    lines.push(`인용: FEI · HEL Lab, Gyeongsang National University. (2026). HEARTMETRIC (v${VERSION}). MIT License.`);
    lines.push('');
    return lines.join('\n');
  }

  function exportMd() {
    if (!state.rows.length) return;
    download(`heartmetric_report_${fmtDate(new Date())}.md`, markdownReport(), 'text/markdown;charset=utf-8');
    toast('Markdown 리포트를 내려받았습니다');
  }

  /* ----------------------------------------------------------------- events */
  function bind() {
    const dropzone = $('dropzone');
    const input = $('fileInput');
    dropzone.addEventListener('click', () => input.click());
    dropzone.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); input.click(); }
    });
    ['dragenter', 'dragover'].forEach((type) => dropzone.addEventListener(type, (event) => {
      event.preventDefault();
      dropzone.classList.add('dragover');
    }));
    ['dragleave', 'drop'].forEach((type) => dropzone.addEventListener(type, (event) => {
      event.preventDefault();
      dropzone.classList.remove('dragover');
    }));
    dropzone.addEventListener('drop', (event) => {
      const files = event.dataTransfer && event.dataTransfer.files;
      if (files && files.length) handleFiles(files);
    });
    input.addEventListener('change', () => {
      if (input.files && input.files.length) handleFiles(input.files);
      input.value = '';
    });

    $('watchBtn').addEventListener('click', loadWatchDemo);
    $('rriSampleXlsx').addEventListener('click', downloadRriSampleXlsx);
    $('rriSampleCsv').addEventListener('click', downloadRriSampleCsv);
    $('demoBtn').addEventListener('click', loadDemo);
    $('cohortBtn').addEventListener('click', loadCohortDemo);
    $('nightBtn').addEventListener('click', loadOvernightDemo);
    $('resetBtn').addEventListener('click', reset);
    $('clearFilesBtn').addEventListener('click', () => { state.files = []; renderFiles(); resetAnalysis(); });
    $('mergeBtn').addEventListener('click', mergeStreams);
    $('toleranceSelect').addEventListener('change', (event) => {
      state.tolerance = event.target.value;
      if (state.files.length >= 2) mergeStreams();
    });
    $('exportCsv').addEventListener('click', exportCsv);
    $('exportJson').addEventListener('click', exportJson);
    $('exportMd').addEventListener('click', exportMd);
    const forestSvgButton = $('downloadForestSvg');
    if (forestSvgButton) forestSvgButton.addEventListener('click', downloadForestSvg);
    const forestPngButton = $('downloadForestPng');
    if (forestPngButton) forestPngButton.addEventListener('click', () => downloadForestPng(2));

    $('groupA').addEventListener('change', (event) => { state.groupA = event.target.value; renderCompare(); });
    $('groupB').addEventListener('change', (event) => { state.groupB = event.target.value; renderCompare(); });
    $('pairedToggle').addEventListener('change', (event) => { state.paired = event.target.checked; renderCompare(); });
    $('corrX').addEventListener('change', (event) => { state.corrX = event.target.value; renderCharts(); });
    $('corrY').addEventListener('change', (event) => { state.corrY = event.target.value; renderCharts(); });

    let resizeTimer = null;
    window.addEventListener('resize', () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(renderCharts, 160);
    });
    window.addEventListener('error', (event) => {
      toast(`스크립트 오류: ${event.message}`);
    });
  }

  /* ------------------------------------------------------------------- init */
  function init() {
    bind();
    renderMethodology();
    try {
      loadDemo();
    } catch (error) {
      console.error(error);
      toast(`데모 생성 실패: ${error.message}`);
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();

  // exposed for verification in the live page
  window.HEARTMETRIC = {
    version: VERSION,
    schemaVersion: SCHEMA_VERSION,
    state,
    loadText,
    parseWorkbook,
    loadRriTable,
    aggregateRri,
    rriMetrics,
    filterRriArtifacts,
    detectRriUnit,
    rriColumnOf,
    splitRriEpochs,
    loadWatchDemo,
    generateWatchRecords,
    downloadRriSampleXlsx,
    downloadRriSampleCsv,
    renderRri,
    cleanRows,
    alignStreams,
    buildTimelineGapMap,
    roleOf,
    compareTable,
    mixedEffects,
    fitMixedModel,
    fitRandomSlope,
    compareRandomSlope,
    chi2Sf,
    subjectSlopes,
    forestPlotData,
    forestPlotSvg,
    downloadForestSvg,
    downloadForestPng,
    withinSubject,
    addWithinSubjectZ,
    benjaminiHochberg,
    holmBonferroni,
    correlationRow,
    generateDemo,
    generateCohort,
    loadCohortDemo,
    loadOvernightDemo,
    renderMixed,
    buildBundle,
    markdownReport,
  };
})();
