/**
 * SeSAC Healthcare Insight Dashboard — Apps Script 백엔드
 *
 * 데이터: 스프레드시트 "appsscripts_test"
 *   - _catalog            : 데이터셋 목록(시트명, 실습일, 분류, 제목, 차트종류, x열, y열, 단위, 설명, 출처)
 *   - D01_… ~ D17_…       : 실습별 집계 표 (첫 행 = 머리글)
 *   - AI_인사이트_로그      : Claude가 만든 인사이트 기록
 *
 * AI: Anthropic Messages API (UrlFetchApp 직접 호출, Apps Script에는 공식 SDK가 없음)
 *   - API 키는 스크립트 속성에 저장 (ANTHROPIC_API_KEY 권장. 다른 이름이어도 sk-ant- 로 시작하는 값을 찾아 씀)
 */

const CONFIG = {
  SPREADSHEET_ID: '1p-lPDLVTPq9aN1-9P5pUZvwFVzv3AtDSfH-HMy449Iw',
  CATALOG_SHEET: '_catalog',
  LOG_SHEET: 'AI_인사이트_로그',
  API_URL: 'https://api.anthropic.com/v1/messages',
  API_VERSION: '2026-10-21',
  MODEL: 'claude-haiku-5-5',   // 인사이트는 Claude Haiku 5.5로만 답한다 (다른 모델로 넘기는 fallbacks 없음)
  MAX_TOKENS: 16000,
  DATA_CACHE_KEY: 'dashboard_data_v5',
  // ILI 1~4주 예측: Python(scripts/forecast_ili.py)이 이 스프레드시트에 쓴 결과를 읽기만 한다
  FORECAST_SPREADSHEET_ID: '1BdDc54Kplm3M3XCytWwzTxFxjdwbRhToXf9gBHpWqoo',
  FORECAST_SHEETS: { forecast: 'D17_예측', validation: 'D17_예측검증', history: 'D17_예측이력', meta: 'D17_예측메타', observed: 'D16_독감감시' },
  FORECAST_OBS_WEEKS: 60,
  DATA_CACHE_SEC: 600,       // 대시보드 데이터 10분 캐시 (라이브 확인이 바뀐 내용을 먼저 반영)
  INSIGHT_CACHE_SEC: 21600,  // 같은 질문의 인사이트 6시간 캐시
  // 2025 지역사회건강조사(Day19): scripts/build_chs_sheet.py 가 쓴 탭. _catalog 에 넣지 않고 CHS 섹션이 따로 읽는다
  CHS_SHEETS: { meta: 'D19_CHS_지표', sido: 'D19_CHS_시도', sgg: 'D19_CHS_시군구' },
  CHS_CACHE_KEY: 'chs_v1',
  CHS_CACHE_SEC: 21600,      // 연 1회 공개 자료라 6시간 캐시
  KEY_PROPERTY_NAMES: ['ANTHROPIC_API_KEY', 'CLAUDE_API_KEY', 'ANTHROPIC_KEY', 'API_KEY', 'anthropic_api_key']
};

const LENSES = {
  summary:  '핵심 요약: 가장 중요한 수치와 흐름을 먼저 정리한다.',
  anomaly:  '이상 징후 탐지: 급증·급감, 기대와 다른 값, 데이터 품질 문제를 찾는다.',
  equity:   '지역·집단 격차: 지역 간, 집단 간 차이와 그 크기를 비교한다.',
  policy:   '정책·실행 제언: 보건소·지자체가 바로 할 수 있는 조치를 우선순위로 제시한다.'
};

/* ───────────────────────── 웹앱 진입점 ───────────────────────── */

function doGet() {
  return HtmlService.createHtmlOutputFromFile('frontend')
    .setTitle('SeSAC Healthcare Insight')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

/* ───────────────────────── 데이터 ───────────────────────── */

function getSpreadsheet_() {
  return SpreadsheetApp.openById(CONFIG.SPREADSHEET_ID);
}

/** 숫자는 숫자로, 날짜·문자는 시트에 보이는 그대로 문자열로 바꾼다 (google.script.run은 Date를 넘기지 못함). */
function readTable_(sheet) {
  const range = sheet.getDataRange();
  const values = range.getValues();
  const shown = range.getDisplayValues();
  const rows = values.map(function (row, r) {
    return row.map(function (v, c) {
      if (typeof v === 'number') return v;
      if (v === '' || v === null) return null;
      return String(shown[r][c]);
    });
  }).filter(function (row) {
    return row.some(function (v) { return v !== null; });
  });
  return { columns: rows.length ? rows[0].map(String) : [], rows: rows.slice(1) };
}

function buildDashboardData_() {
  const ss = getSpreadsheet_();
  const catSheet = ss.getSheetByName(CONFIG.CATALOG_SHEET);
  if (!catSheet) throw new Error('_catalog 시트를 찾을 수 없습니다.');
  const cat = readTable_(catSheet);
  const idx = {};
  cat.columns.forEach(function (c, i) { idx[c] = i; });

  const datasets = cat.rows.map(function (r) {
    const name = r[idx.sheet];
    const sheet = ss.getSheetByName(name);
    if (!sheet) return null;
    const table = readTable_(sheet);
    return {
      id: name,
      day: r[idx.day],
      category: r[idx.category],
      title: r[idx.title],
      chart: r[idx.chart] || 'bar',
      x: r[idx.x],
      y: String(r[idx.y] || '').split(',').map(function (s) { return s.trim(); }).filter(String),
      unit: r[idx.unit] || '',
      desc: r[idx.desc] || '',
      source: r[idx.source] || '',
      columns: table.columns,
      rows: table.rows
    };
  }).filter(Boolean);

  const forecast = buildForecast_();
  return {
    version: hash_(JSON.stringify([datasets, forecast])).slice(0, 16),   // 시트 내용 지문: 라이브 갱신 때 바뀜 확인용
    spreadsheetName: ss.getName(),
    spreadsheetUrl: ss.getUrl(),
    updatedAt: Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyyy-MM-dd HH:mm'),
    model: CONFIG.MODEL,
    apiReady: !!findApiKey_(),
    datasets: datasets,
    forecast: forecast
  };
}

/**
 * 예측 시트 묶음. D17_예측이 없으면 null(화면은 안내 문구), 읽기 오류는 {error}로 돌려준다.
 * 계산은 하지 않고 Python이 쓴 값을 그대로 넘긴다.
 */
function buildForecast_() {
  try {
    const ss = SpreadsheetApp.openById(CONFIG.FORECAST_SPREADSHEET_ID);
    const S = CONFIG.FORECAST_SHEETS;
    const read = function (name) { const sh = ss.getSheetByName(name); return sh ? readTable_(sh) : null; };
    const fc = read(S.forecast);
    if (!fc || !fc.rows.length) return null;
    const obs = read(S.observed);
    let observed = null;
    if (obs) {
      const keep = ['절기', '주', '시작일', '유행기준', 'ILI'];
      const ix = keep.map(function (c) { return obs.columns.indexOf(c); });
      observed = {
        columns: keep,
        rows: obs.rows.slice(-CONFIG.FORECAST_OBS_WEEKS).map(function (r) { return ix.map(function (i) { return i < 0 ? null : r[i]; }); })
      };
    }
    return {
      forecast: fc,
      validation: read(S.validation),
      history: read(S.history),
      meta: read(S.meta),
      observed: observed,
      sheetUrl: ss.getUrl()
    };
  } catch (e) {
    return { error: String(e && e.message || e) };
  }
}

/** 캐시 한 칸은 100KB까지라 큰 JSON은 나눠 저장한다. 한글은 UTF-8로 한 글자 3바이트라 30,000자(≤90KB)씩 자른다. */
function cachePutChunked_(key, json, sec) {
  const cache = CacheService.getScriptCache(), parts = {}, size = 30000;
  const n = Math.ceil(json.length / size);
  for (let i = 0; i < n; i++) parts[key + '_' + i] = json.slice(i * size, (i + 1) * size);
  parts[key] = String(n);
  cache.putAll(parts, sec);
}
function cacheGetChunked_(key) {
  const cache = CacheService.getScriptCache(), n = Number(cache.get(key));
  if (!n) return null;
  const keys = []; for (let i = 0; i < n; i++) keys.push(key + '_' + i);
  const got = cache.getAll(keys);
  let out = '';
  for (let i = 0; i < n; i++) { if (got[keys[i]] == null) return null; out += got[keys[i]]; }
  return out;
}

/** 프런트엔드에서 호출: 전체 대시보드 데이터 */
function getDashboardData(forceRefresh) {
  if (!forceRefresh) {
    const hit = cacheGetChunked_(CONFIG.DATA_CACHE_KEY);
    if (hit) return JSON.parse(hit);
  }
  const data = buildDashboardData_();
  cachePutChunked_(CONFIG.DATA_CACHE_KEY, JSON.stringify(data), CONFIG.DATA_CACHE_SEC);
  return data;
}

/**
 * 프런트엔드에서 주기적으로 호출: 시트를 다시 읽어 지문이 바뀌었으면 새 데이터를, 같으면 지문만 돌려준다.
 * 시트(데이터베이스)를 누가 고치거나 노트북이 새 행을 넣으면 열려 있는 대시보드가 1분 안에 따라온다.
 */
function liveCheck(clientVersion) {
  const data = buildDashboardData_();
  const checkedAt = Utilities.formatDate(new Date(), 'Asia/Seoul', 'HH:mm:ss');
  if (data.version === clientVersion) return { changed: false, version: data.version, checkedAt: checkedAt };
  cachePutChunked_(CONFIG.DATA_CACHE_KEY, JSON.stringify(data), CONFIG.DATA_CACHE_SEC);
  return { changed: true, version: data.version, checkedAt: checkedAt, data: data };
}

/* ───────────────────────── 지역사회건강조사 2025 (Day19) ───────────────────────── */

/** 숫자만 남긴다 (빈 칸·글자는 null). */
function chsNum_(v) { return typeof v === 'number' && isFinite(v) ? v : null; }

/** 변화 비교의 기준 해: 2019(코로나19 이전)를 쓰고, 그 해 값이 없으면 2018 → 2020 순. 위치(years 기준 인덱스)를 돌려준다. */
const CHS_BASE_IDX = [11, 10, 12];
function chsBaseIdx_(arr) {
  for (let i = 0; i < CHS_BASE_IDX.length; i++) if (arr[CHS_BASE_IDX[i]] != null) return CHS_BASE_IDX[i];
  return -1;
}

/**
 * D19_CHS_* 세 탭을 읽어
 *   index  : 지표 정보 + 2025(·2019) 단면 — 프로필·순위·지도·산점도·히트맵용 (처음 한 번)
 *   trends : 지표별 2008~2025 추이 — 지표를 고를 때 하나씩
 * 으로 나눠 캐시한다. 값은 시트(=원본 부록표)에 있는 그대로이며 여기서 계산하지 않는다.
 */
function buildChs_() {
  const ss = getSpreadsheet_();
  const read = function (name) {
    const sh = ss.getSheetByName(name);
    if (!sh) throw new Error(name + ' 탭이 없습니다. scripts/build_chs_sheet.py --upload 를 먼저 실행하세요.');
    const v = sh.getDataRange().getValues();
    return { head: v[0].map(String), rows: v.slice(1) };
  };
  const M = read(CONFIG.CHS_SHEETS.meta), S = read(CONFIG.CHS_SHEETS.sido), G = read(CONFIG.CHS_SHEETS.sgg);
  const ix = function (T) { const o = {}; T.head.forEach(function (h, i) { o[h] = i; }); return o; };
  const m = ix(M), s = ix(S), g = ix(G);
  const years = []; for (let y = 2008; y <= 2025; y++) years.push(y);

  const meta = M.rows.filter(function (r) { return r[m['번호']] !== ''; }).map(function (r) {
    return { no: Number(r[m['번호']]), domain: r[m['영역']], name: r[m['지표']], def: r[m['정의']], num: r[m['분자']], den: r[m['분모']],
      unit: r[m['단위']], note: r[m['비고']], dir: Number(r[m['방향']]) || 0, sgg: r[m['시군구자료']] === 'Y' };
  });

  const sidoIdx = [], sggIdx = [], trends = {};
  const tr = function (no) { return trends[no] || (trends[no] = { sido: [], sgg: [] }); };
  S.rows.forEach(function (r) {
    const no = Number(r[s['지표번호']]); if (!no) return;
    const v = years.map(function (y) { return chsNum_(r[s['값' + y]]); });
    const se = years.map(function (y) { return chsNum_(r[s['SE' + y]]); });
    // [번호, 시도, 집단, 2025값, 2025SE, CI하한, CI상한, 기준해값, 기준해SE, 기준해]
    const b = chsBaseIdx_(v);
    sidoIdx.push([no, r[s['시도']], r[s['집단']], v[17], se[17], chsNum_(r[s['CI하한2025']]), chsNum_(r[s['CI상한2025']]),
      b < 0 ? null : v[b], b < 0 ? null : se[b], b < 0 ? null : years[b]]);
    tr(no).sido.push([r[s['시도']], r[s['집단']], v, se]);
  });
  G.rows.forEach(function (r) {
    const no = Number(r[g['지표번호']]); if (!no) return;
    const c = years.map(function (y) { return chsNum_(r[g['조율' + y]]); });
    const st = years.map(function (y) { return chsNum_(r[g['표준화' + y]]); });
    // [번호, 키, 시도, 시군구, 구분, 조율, 조율SE, 표준화, 표준화SE, N, 변동계수, 기준해조율, 기준해표준화, 기준해]
    const b = chsBaseIdx_(st), bc = chsBaseIdx_(c);
    sggIdx.push([no, r[g['키']], r[g['시도']], r[g['시군구']], r[g['구분']], c[17], chsNum_(r[g['조율SE2025']]), st[17], chsNum_(r[g['표준화SE2025']]),
      chsNum_(r[g['N2025']]), String(r[g['변동계수2025']] || ''), bc < 0 ? null : c[bc], b < 0 ? null : st[b], b < 0 ? null : years[b], bc < 0 ? null : years[bc]]);
    tr(no).sgg.push([r[g['키']], r[g['구분']], c, st]);
  });
  const index = { years: years, meta: meta, sido: sidoIdx, sgg: sggIdx,
    source: '질병관리청 「2025 지역건강통계 한눈에 보기」 부록표 (2026-02-25 공개, 공공누리 출처표시)',
    builtAt: Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyyy-MM-dd HH:mm') };
  return { index: index, trends: trends };
}

/** 시트를 읽어 index·trends 를 만들고 캐시에 넣는다. 캐시 쓰기가 실패해도 만든 값은 그대로 돌려준다. */
function chsRebuild_() {
  const b = buildChs_();
  try {
    cachePutChunked_(CONFIG.CHS_CACHE_KEY + '_idx', JSON.stringify(b.index), CONFIG.CHS_CACHE_SEC);
    Object.keys(b.trends).forEach(function (no) {
      cachePutChunked_(CONFIG.CHS_CACHE_KEY + '_t' + no, JSON.stringify(b.trends[no]), CONFIG.CHS_CACHE_SEC);
    });
  } catch (e) { console.warn('CHS 캐시 저장 실패: ' + e); }
  return b;
}

/** 프런트엔드에서 호출: CHS 지표 정보와 2025 단면 */
function getChsIndex(force) {
  if (!force) {
    const hit = cacheGetChunked_(CONFIG.CHS_CACHE_KEY + '_idx');
    if (hit) return JSON.parse(hit);
  }
  return chsRebuild_().index;
}

/** 프런트엔드에서 호출: 지표 하나의 2008~2025 추이 (시도·시군구) */
function getChsTrend(no) {
  no = Number(no);
  const hit = cacheGetChunked_(CONFIG.CHS_CACHE_KEY + '_t' + no);
  if (hit) return JSON.parse(hit);
  const b = chsRebuild_();
  return b.trends[no] || { sido: [], sgg: [] };
}

/** AI 인사이트용: 지표별 17개 시도 2025 표준화율 표 + 시군구 분포 요약 (CSV) */
function buildChsContext_() {
  const I = getChsIndex(false);
  const sidoNames = [];
  I.sido.forEach(function (r) { if (sidoNames.indexOf(r[1]) < 0) sidoNames.push(r[1]); });
  const med = function (a) { const b = a.slice().sort(function (x, y) { return x - y; }); const n = b.length; return n ? (n % 2 ? b[(n - 1) / 2] : (b[n / 2 - 1] + b[n / 2]) / 2) : null; };
  const r1 = function (x) { return x == null ? '' : Math.round(x * 10) / 10; };
  const lines = ['번호,영역,지표,방향(+1좋음/-1나쁨/0중립),분모,' + sidoNames.join(',') + ',시도중앙값2025,시도중앙값_기준해,기준해,시군구수,시군구중앙값,시군구최저(이름),시군구최고(이름)'];
  I.meta.forEach(function (mt) {
    const std = {}, std19 = {}, bys = {};
    I.sido.forEach(function (r) { if (r[0] === mt.no && r[2] === '표준화') { std[r[1]] = r[3]; std19[r[1]] = r[7]; if (r[9]) bys[r[9]] = 1; } });
    const by = Object.keys(bys).join('/');   // 시도마다 기준해가 다르면 모두 적는다
    const vals = sidoNames.map(function (n) { return std[n]; });
    const leaf = I.sgg.filter(function (r) { return r[0] === mt.no && r[4] === '시군구' && r[7] != null; });
    leaf.sort(function (a, b) { return a[7] - b[7]; });
    const lo = leaf[0], hi = leaf[leaf.length - 1];
    lines.push([mt.no, mt.domain, '"' + mt.name + '"', mt.dir, '"' + mt.den + '"'].concat(vals.map(r1))
      .concat([r1(med(vals.filter(function (x) { return x != null; }))), r1(med(sidoNames.map(function (n) { return std19[n]; }).filter(function (x) { return x != null; }))), by,
        leaf.length, r1(med(leaf.map(function (r) { return r[7]; }))),
        lo ? r1(lo[7]) + '(' + lo[1] + ')' : '', hi ? r1(hi[7]) + '(' + hi[1] + ')' : '']).join(','));
  });
  return '# 2025 지역사회건강조사 (D19_CHS_시도 · D19_CHS_시군구) — ' + I.source + '\n' +
    '- 값은 표준화율(%, 성·연령 구조 차이를 보정한 값; 기준 인구는 이 자료에 적혀 있지 않음). 부록표에 전국 추정치가 없어 시도·시군구 중앙값과 비교한다.\n' +
    '- 시군구 값은 보건소 관할 단위(258곳). 합계·통합 전 줄은 제외한 분포.\n- 기준해: 변화 비교용으로 2019년(코로나19 이전), 그 해 값이 없으면 2018 → 2020년.\n```csv\n' + lines.join('\n') + '\n```';
}

/* ───────────────────────── Claude 인사이트 ───────────────────────── */

function findApiKey_() {
  const props = PropertiesService.getScriptProperties();
  for (let i = 0; i < CONFIG.KEY_PROPERTY_NAMES.length; i++) {
    const v = props.getProperty(CONFIG.KEY_PROPERTY_NAMES[i]);
    if (v && v.trim()) return v.trim();
  }
  const all = props.getProperties();
  for (const k in all) {
    if (String(all[k]).trim().indexOf('sk-ant-') === 0) return String(all[k]).trim();
  }
  return null;
}

function toCsv_(ds) {
  const esc = function (v) {
    if (v === null || v === undefined) return '';
    const s = String(v);
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  };
  const lines = [ds.columns.map(esc).join(',')];
  ds.rows.forEach(function (r) { lines.push(r.map(esc).join(',')); });
  return lines.join('\n');
}

function datasetBlock_(ds) {
  return '### [' + ds.id + '] ' + ds.title + ' (' + ds.day + ' · ' + ds.category + ')\n' +
    '- 설명: ' + ds.desc + '\n- 단위: ' + ds.unit + '\n- 출처: ' + ds.source + '\n```csv\n' + toCsv_(ds) + '\n```';
}

const SYSTEM_PROMPT = [
  '당신은 서울 보건소·지자체와 일하는 공중보건 데이터 분석가입니다.',
  '아래에 SeSAC 헬스케어 데이터 실습에서 정리한 집계 표들이 주어집니다. 모두 질병관리청·국민건강보험공단·건강보험심사평가원·서울시·미국 FDA 등이 공개한 실제 자료이며, 표마다 기준 시점과 출처가 붙어 있습니다.',
  '',
  '작성 원칙:',
  '- 한국어로, 보건소 실무자가 바로 이해할 수 있는 문장으로 씁니다.',
  '- 모든 주장에는 표에서 읽은 구체적 수치(값, 차이, 비율, 순위)를 근거로 붙입니다. 표에 없는 수치를 만들어내지 않습니다.',
  '- 계산한 값(증감률, 배수 등)은 어떤 두 값으로 계산했는지 알 수 있게 씁니다.',
  '- 표마다 기준 시점·범위가 다르므로(예: 2026년 누적은 11월까지, 대기질은 한 시점 측정) 비교의 한계를 data_caveats에 밝힙니다.',
  '- 인과관계를 단정하지 말고, 상관·가능성 수준으로 표현합니다.',
  '- 호흡기 표본감시(D17_) 해석 기준: 2026-2027 절기 인플루엔자 유행기준은 ILI 12.9명(외래 1,000명당)이며, 2026-2027 지침은 유행주의보 조건에 의원급 검출률 5% 이상을 추가했습니다. K-SenS 주간 표는 2026년 37주(9.6~9.12) 기준 잠정통계입니다.',
  '- 이상탐지 해석 기준: 대시보드는 D17_ILI시계열(2017-09~2026-12, 484주)에 유행기준선(비유행기 평균+2SD, 현 절기는 공식값), MEM(이동유행법: 유행 기준과 강도 4단계), CUSUM(k=0.5, h=4), EARS C1·C2·C3, STL 잔차(사후 분석)를 적용합니다. 사용자 메시지에 [이상탐지 엔진 결과]가 있으면 그 수치를 근거로 쓰되, 성능 평가는 같은 자료로 조정한 표본 내 결과이고 STL은 미래 자료를 쓰는 사후 분해라는 점을 밝힙니다.',
  '- 법정감염병(D16_법정감염병월별, 67종 2025-01~2026-11)은 대시보드가 사건 기반(1급·희귀 질병 발생)·역사적 한계(전년 같은 달 ±1개월 평균+2SD)·준포아송 상한(과산포 보정)·CUSUM·연간 누적 속도로 월별 이상을 판정합니다. 비교 기준이 1년치뿐이라 신호는 확인이 필요한 후보로 다룹니다.',
  '- ILI 1~4주 예측(D17_예측·D17_예측검증)을 다룰 때: 예측값은 반드시 80% 예측구간과 함께 쓰고, 같은 h의 롤링 검증 성능(MAE·WIS·구간적중률)을 나란히 밝힙니다.',
  '- 예측 모델이 기준 모델(이번 주 값 유지·52주 전 값)보다 MAE가 나쁜 h나 기간(유행기·비유행기)이 있으면 숨기지 말고 그대로 적습니다. 앙상블이 단일 모델보다 나쁜 경우도 마찬가지입니다.',
  '- 예측을 확정된 사실처럼 쓰지 않습니다("~할 것이다" 대신 "모델은 ~로 예측하며 80% 구간은 ~"). 공식 판단은 질병관리청 발표를 따른다는 점을 data_caveats에 넣습니다.',
  '- 지역사회건강조사(D19_CHS_) 해석 기준: 표본조사 추정치이므로 지역 간 차이는 95% 신뢰구간(값±1.96×표준오차)이 겹치지 않을 때만 "차이가 있다"고 씁니다. 순위만으로 우열을 말하지 않습니다.',
  '- 조율(그대로의 비율)과 표준화율(성·연령 구조 보정)을 구분해 밝히고, 지역 비교는 표준화율을 우선합니다. 고령 지역은 조율이 높게 나올 수 있습니다.',
  '- 지역 단위 지표 사이의 상관을 개인 수준의 인과로 해석하지 않습니다(생태학적 오류). 변동계수 표시(*, **)가 있는 시군구 값은 불안정하다고 적습니다.',
  '- 2020~2021년은 코로나19 유행기 조사여서 행태 지표(음주·신체활동 등) 추이 해석에 주의가 필요하다고 밝힙니다.',
  '- 개인을 식별하거나 진단·처방을 하지 않습니다.'
].join('\n');

/**
 * 주제별 분석 자료 텍스트. 'forecast'는 예측값·구간·검증 지표·기준 모델 비교만 넣는다.
 * 그 밖의 주제는 데이터셋 표(CSV)를 그대로 넣는다.
 */
function buildContext_(topic, data, targets) {
  if (topic !== 'forecast') {
    return '# 분석 대상 데이터 (' + targets.length + '개 표)\n\n' + targets.map(datasetBlock_).join('\n\n');
  }
  const F = data.forecast;
  if (!F || F.error || !F.forecast) throw new Error('예측 시트(D17_예측)가 없어 예측 인사이트를 만들 수 없습니다. scripts/forecast_ili.py 를 먼저 실행하세요.');
  const csv = function (t) { return t ? toCsv_(t) : '(시트 없음)'; };
  let base = '';
  if (F.observed && F.observed.rows.length) {
    const last = F.observed.rows[F.observed.rows.length - 1], c = F.observed.columns;
    base = '- 예측 기준주 실측: ' + last[c.indexOf('시작일')] + ' (' + last[c.indexOf('절기')] + ' ' + last[c.indexOf('주')] + '주) ILI ' +
      last[c.indexOf('ILI')] + '명/외래 1,000명, 해당 절기 유행기준 ' + last[c.indexOf('유행기준')] + ' (최신 주는 잠정치일 수 있음)\n';
  }
  return '# ILI 1~4주 예측 (D17_예측) — SARIMAX · LightGBM · 앙상블, 80% 예측구간\n' + base +
    '```csv\n' + csv(F.forecast) + '\n```\n\n' +
    '# 롤링 검증 (D17_예측검증) — 2022-23 절기부터 매주 예측 시점 이동, 기준모델MAE=이번 주 값 유지, 계절기준MAE=52주 전 값\n' +
    '```csv\n' + csv(F.validation) + '\n```';
}

const INSIGHT_SCHEMA = {
  type: 'object',
  properties: {
    headline: { type: 'string', description: '한 문장 핵심 메시지 (60자 이내)' },
    summary: { type: 'string', description: '3~4문장 요약' },
    key_findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          title: { type: 'string' },
          evidence: { type: 'string', description: '근거가 된 수치' },
          implication: { type: 'string', description: '실무적 의미' },
          dataset: { type: 'string', description: '근거 데이터셋 id' }
        },
        required: ['title', 'evidence', 'implication', 'dataset'],
        additionalProperties: false
      }
    },
    risks: { type: 'array', items: { type: 'string' } },
    actions: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          action: { type: 'string' },
          priority: { type: 'string', enum: ['높음', '중간', '낮음'] },
          rationale: { type: 'string' }
        },
        required: ['action', 'priority', 'rationale'],
        additionalProperties: false
      }
    },
    data_caveats: { type: 'array', items: { type: 'string' } },
    follow_up_questions: { type: 'array', items: { type: 'string' } }
  },
  required: ['headline', 'summary', 'key_findings', 'risks', 'actions', 'data_caveats', 'follow_up_questions'],
  additionalProperties: false
};

function hash_(s) {
  const bytes = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, s, Utilities.Charset.UTF_8);
  return bytes.map(function (b) { return ('0' + (b & 0xff).toString(16)).slice(-2); }).join('').slice(0, 40);
}

/**
 * 프런트엔드에서 호출: 인사이트 생성
 * @param {{scope:string, lens:string, question:string, deep:boolean, noCache:boolean, context:string}} req
 *   scope = 'ALL' 또는 데이터셋 id, context = 브라우저 이상탐지 엔진이 계산한 요약(선택, 7000자까지)
 */
function generateInsight(req) {
  req = req || {};
  const apiKey = findApiKey_();
  if (!apiKey) {
    throw new Error('스크립트 속성에서 Anthropic API 키를 찾지 못했습니다. 프로젝트 설정 > 스크립트 속성에 ANTHROPIC_API_KEY 를 추가하세요.');
  }

  const data = getDashboardData(false);
  const scope = req.scope || 'ALL';
  const isForecast = scope === 'forecast';
  const isChs = scope === 'chs';
  const targets = isForecast || isChs ? [] : scope === 'ALL' ? data.datasets : data.datasets.filter(function (d) { return d.id === scope; });
  if (!isForecast && !isChs && !targets.length) throw new Error('데이터셋을 찾을 수 없습니다: ' + scope);

  const lensKey = LENSES[req.lens] ? req.lens : 'summary';
  const question = String(req.question || '').slice(0, 1500).trim();
  const effort = req.deep ? 'high' : 'medium';
  const context = isForecast ? '' : String(req.context || '').slice(0, 7000).trim();

  const cacheKey = 'ins_' + hash_([CONFIG.MODEL, scope, lensKey, question, effort, context, data.updatedAt.slice(0, 10)].join('|'));
  const cache = CacheService.getScriptCache();
  if (!req.noCache) {
    const hit = cache.get(cacheKey);
    if (hit) { const o = JSON.parse(hit); o.cached = true; return o; }
  }

  const dataText = isChs ? buildChsContext_() : buildContext_(isForecast ? 'forecast' : 'datasets', data, targets);
  const userText = [
    '분석 관점: ' + LENSES[lensKey],
    question ? '사용자 질문: ' + question : '사용자 질문: (없음) 분석 관점에 맞춰 가장 가치 있는 인사이트를 정리하세요.',
    scope === 'ALL' ? '여러 실습 데이터를 가로질러 연결되는 시사점이 있으면 함께 제시하세요.' :
      isForecast ? '예측값은 80% 구간과 함께, 같은 h의 검증 성능과 기준 모델 비교를 함께 설명하세요. key_findings의 dataset에는 D17_예측 또는 D17_예측검증을 쓰세요.' :
      isChs ? '지역 차이는 신뢰구간 근거와 함께, 조율·표준화율 중 어느 값인지 밝혀 설명하세요. key_findings의 dataset에는 D19_CHS_시도 또는 D19_CHS_시군구를 쓰세요.' : '',
    context ? (isChs ? '\n[대시보드 화면 요약 · 사용자가 고른 지역·지표를 실제 자료로 계산]\n' : '\n[이상탐지 엔진 결과 · 대시보드가 실제 ILI 자료로 계산]\n') + context : ''
  ].join('\n');

  const body = {
    model: CONFIG.MODEL,
    max_tokens: CONFIG.MAX_TOKENS,
    system: [
      { type: 'text', text: SYSTEM_PROMPT },
      { type: 'text', text: dataText, cache_control: { type: 'ephemeral' } }
    ],
    messages: [{ role: 'user', content: userText }],
    output_config: {
      effort: effort,
      format: { type: 'json_schema', schema: INSIGHT_SCHEMA }
    }
  };

  const call = callClaude_(apiKey, body);
  const code = call.code;
  const json = call.json;
  if (!json) throw new Error('API 응답을 해석하지 못했습니다 (HTTP ' + code + ').');

  if (code !== 200) {
    const msg = json && json.error ? json.error.type + ': ' + json.error.message : 'HTTP ' + code;
    const hint = code === 401 ? ' (API 키를 확인하세요)' : code === 429 ? ' (요청 한도 초과, 잠시 후 다시 시도)' : code === 529 ? ' (API 과부하, 잠시 후 다시 시도)' : '';
    throw new Error('Claude API 오류 — ' + msg + hint);
  }
  if (json.stop_reason === 'refusal') {
    throw new Error('모델이 이 요청에 응답하지 않았습니다. 질문을 바꿔 다시 시도하세요.');
  }
  if (json.stop_reason === 'max_tokens') {
    throw new Error('응답이 길이 제한에 걸려 잘렸습니다. 범위를 좁혀 다시 시도하세요.');
  }

  const text = (json.content || [])
    .filter(function (b) { return b.type === 'text'; })
    .map(function (b) { return b.text; })
    .join('');
  let insight;
  try { insight = JSON.parse(text); }
  catch (e) { throw new Error('인사이트 형식을 해석하지 못했습니다.'); }

  const usage = json.usage || {};
  const result = {
    insight: insight,
    scope: scope,
    scopeTitle: scope === 'ALL' ? '전체 데이터 브리핑' : isForecast ? 'ILI 1~4주 예측' : isChs ? '2025 지역사회건강조사' : targets[0].title,
    lens: lensKey,
    question: question,
    model: json.model,
    effort: effort,
    usage: {
      input: usage.input_tokens || 0,
      output: usage.output_tokens || 0,
      cacheRead: usage.cache_read_input_tokens || 0
    },
    createdAt: Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyyy-MM-dd HH:mm:ss'),
    cached: false
  };

  const out = JSON.stringify(result);
  if (out.length < 95000) cache.put(cacheKey, out, CONFIG.INSIGHT_CACHE_SEC);
  logInsight_(result);
  return result;
}

function callClaude_(apiKey, body) {
  const headers = { 'x-api-key': apiKey, 'anthropic-version': CONFIG.API_VERSION };
  const res = UrlFetchApp.fetch(CONFIG.API_URL, {
    method: 'post',
    contentType: 'application/json',
    headers: headers,
    payload: JSON.stringify(body),
    muteHttpExceptions: true
  });
  let json = null;
  try { json = JSON.parse(res.getContentText('UTF-8')); } catch (e) { /* 아래에서 처리 */ }
  return { code: res.getResponseCode(), json: json };
}

function logInsight_(r) {
  try {
    const ss = getSpreadsheet_();
    const sh = ss.getSheetByName(CONFIG.LOG_SHEET) || ss.insertSheet(CONFIG.LOG_SHEET);
    if (sh.getLastRow() === 0) {
      sh.appendRow(['timestamp', 'scope', 'question', 'model', 'input_tokens', 'output_tokens', 'answer']);
    }
    sh.appendRow([
      r.createdAt, r.scope + ' / ' + r.lens, r.question || '(관점 기본)', r.model,
      r.usage.input, r.usage.output, JSON.stringify(r.insight).slice(0, 45000)
    ]);
  } catch (e) {
    console.warn('인사이트 로그 기록 실패: ' + e.message);
  }
}

/** 프런트엔드에서 호출: 최근 인사이트 기록 */
function getRecentInsights(limit) {
  limit = Math.min(Number(limit) || 8, 30);
  const sh = getSpreadsheet_().getSheetByName(CONFIG.LOG_SHEET);
  if (!sh || sh.getLastRow() < 2) return [];
  const n = Math.min(limit, sh.getLastRow() - 1);
  const rows = sh.getRange(sh.getLastRow() - n + 1, 1, n, 7).getDisplayValues().reverse();
  return rows.map(function (r) {
    let insight = null;
    try { insight = JSON.parse(r[6]); } catch (e) { /* 잘린 기록은 건너뜀 */ }
    return { createdAt: r[0], scope: r[1], question: r[2], model: r[3], insight: insight };
  }).filter(function (x) { return x.insight; });
}

/* ───────────────────────── 편집기에서 직접 실행하는 점검용 ───────────────────────── */

/** 편집기에서 실행: 데이터 읽기와 API 키 존재 여부 확인 */
function checkSetup() {
  const d = buildDashboardData_();
  const key = findApiKey_();
  console.log('데이터셋 ' + d.datasets.length + '개, API 키 ' + (key ? '확인됨 (' + key.slice(0, 10) + '…)' : '없음'));
  d.datasets.forEach(function (x) { console.log(x.id + ' — ' + x.rows.length + '행'); });
}

/** 편집기에서 실행: Claude 호출 1회 시험 (비용 발생) */
function testInsight() {
  const r = generateInsight({ scope: 'D16_ILI주별', lens: 'summary', noCache: true });
  console.log(JSON.stringify(r, null, 2));
}
