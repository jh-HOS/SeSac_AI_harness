/**
 * SeSAC Healthcare Insight Dashboard — Apps Script 백엔드
 *
 * 데이터: 스프레드시트 "appsscripts_test"
 *   - _catalog            : 데이터셋 목록(시트명, 실습일, 분류, 제목, 차트종류, x열, y열, 단위, 설명, 출처)
 *   - D01_… ~ D16_…       : 실습별 집계 표 (첫 행 = 머리글)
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
  DATA_CACHE_KEY: 'dashboard_data_v2',
  DATA_CACHE_SEC: 600,       // 대시보드 데이터 10분 캐시
  INSIGHT_CACHE_SEC: 21600,  // 같은 질문의 인사이트 6시간 캐시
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

  return {
    spreadsheetName: ss.getName(),
    spreadsheetUrl: ss.getUrl(),
    updatedAt: Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyyy-MM-dd HH:mm'),
    model: CONFIG.MODEL,
    apiReady: !!findApiKey_(),
    datasets: datasets
  };
}

/** 프런트엔드에서 호출: 전체 대시보드 데이터 */
function getDashboardData(forceRefresh) {
  const cache = CacheService.getScriptCache();
  if (!forceRefresh) {
    const hit = cache.get(CONFIG.DATA_CACHE_KEY);
    if (hit) return JSON.parse(hit);
  }
  const data = buildDashboardData_();
  const json = JSON.stringify(data);
  if (json.length < 95000) cache.put(CONFIG.DATA_CACHE_KEY, json, CONFIG.DATA_CACHE_SEC);
  return data;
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
  '- 개인을 식별하거나 진단·처방을 하지 않습니다.'
].join('\n');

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
 * @param {{scope:string, lens:string, question:string, deep:boolean, noCache:boolean}} req
 *   scope = 'ALL' 또는 데이터셋 id
 */
function generateInsight(req) {
  req = req || {};
  const apiKey = findApiKey_();
  if (!apiKey) {
    throw new Error('스크립트 속성에서 Anthropic API 키를 찾지 못했습니다. 프로젝트 설정 > 스크립트 속성에 ANTHROPIC_API_KEY 를 추가하세요.');
  }

  const data = getDashboardData(false);
  const scope = req.scope || 'ALL';
  const targets = scope === 'ALL' ? data.datasets : data.datasets.filter(function (d) { return d.id === scope; });
  if (!targets.length) throw new Error('데이터셋을 찾을 수 없습니다: ' + scope);

  const lensKey = LENSES[req.lens] ? req.lens : 'summary';
  const question = String(req.question || '').slice(0, 1500).trim();
  const effort = req.deep ? 'high' : 'medium';

  const cacheKey = 'ins_' + hash_([CONFIG.MODEL, scope, lensKey, question, effort, data.updatedAt.slice(0, 10)].join('|'));
  const cache = CacheService.getScriptCache();
  if (!req.noCache) {
    const hit = cache.get(cacheKey);
    if (hit) { const o = JSON.parse(hit); o.cached = true; return o; }
  }

  const dataText = '# 분석 대상 데이터 (' + targets.length + '개 표)\n\n' + targets.map(datasetBlock_).join('\n\n');
  const userText = [
    '분석 관점: ' + LENSES[lensKey],
    question ? '사용자 질문: ' + question : '사용자 질문: (없음) 분석 관점에 맞춰 가장 가치 있는 인사이트를 정리하세요.',
    scope === 'ALL' ? '여러 실습 데이터를 가로질러 연결되는 시사점이 있으면 함께 제시하세요.' : ''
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
    scopeTitle: scope === 'ALL' ? '전체 데이터 브리핑' : targets[0].title,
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
