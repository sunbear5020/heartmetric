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
  const RRI_DEFAULT = { epochSeconds: 300, minIntervals: 20, sessionGapSeconds: 5, timeBase: 'relative' };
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
      raw: XLSX.utils.sheet_to_json(book.Sheets[sheetName], { header: 1, raw: true, defval: null, blankrows: false }),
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
