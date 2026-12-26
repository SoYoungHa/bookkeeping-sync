'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const pad = n => String(n).padStart(2, '0');
const local = d => d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + 'T' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
const COLORS = ['#116c5b', '#c6684f', '#466a88', '#c19042', '#876f96', '#5c8c71', '#b07b62'];
const TAB_ORDER = ['home', 'rows', 'accounts', 'sync'];

let prefs = { theme: 'auto', hideAmounts: false, invertColors: false, editMode: false };
const fmtRaw = c => (Math.abs(c) / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money = c => prefs.hideAmounts ? '****' : fmtRaw(c);
const net = c => prefs.hideAmounts ? '****' : (c < 0 ? '−' : '') + fmtRaw(c);
const dir = (t, cat) => {
  if (t === '转账' || t === '余额修正' || cat === '转账') return 0;
  return ['收入', '收款', '借入'].includes(t) ? 1 : ['支出', '还款', '借出'].includes(t) ? -1 : 0;
};
const rowDir = r => r ? dir(r.type, r.category) : 0;
const signed = r => {
  if (prefs.hideAmounts) return '****';
  const s = rowDir(r);
  return (s > 0 ? '+' : s < 0 ? '−' : '') + fmtRaw(r.amount_cents);
};
const total = (rs, sign) => rs.reduce((s, r) => s + (rowDir(r) === sign ? r.amount_cents : 0), 0);
const catLabel = c => (c || '未分类').replaceAll('/', ' · ');
const majorCat = c => (c || '未分类').split('/')[0];
function weekday(dateStr) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateStr || '');
  if (!m) return '';
  return WEEKDAYS[new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).getDay()];
}

const now = new Date();
let page = 'home', scope = 'month', year = now.getFullYear(), month = now.getMonth() + 1;
let periodAutoPicked = false;
let state = { queue: [] }, snapshot = null, rows = [], rowsById = new Map(), queued = [], balances = {}, debts = [];
let filter = { text: '', type: '', cat: '', exactCat: '', acc: '', day: '', pending: false, sort: 'time', limit: 60 };
let tone = -1, catLevel = 'major', topTab = 'bills', activeBar = null;
let sheetMode = null, viewingKey = null, editor = null, sheetTimer = null, toastHideTimer = null;
let link = '等待连接', online = false, code = '', flashTimer, searchTimer, saving = false;
let pendingAnim = '';

const sysDarkMedia = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)');
if (sysDarkMedia && sysDarkMedia.addEventListener) {
  sysDarkMedia.addEventListener('change', () => { if (prefs.theme === 'auto') applyTheme(); });
}

function applyTheme() {
  const isDark = prefs.theme === 'dark' || (prefs.theme === 'auto' && !!(sysDarkMedia && sysDarkMedia.matches));
  document.documentElement.dataset.theme = isDark ? 'dark' : 'light';
  document.documentElement.dataset.invert = prefs.invertColors ? '1' : '0';
  if (window.Book && Book.setTheme) {
    try { Book.setTheme(isDark); } catch (_) {}
  }
}

function savePrefs(patch) {
  prefs = { ...prefs, ...patch };
  applyTheme();
  if (window.Book && Book.setPrefs) {
    try { Book.setPrefs(JSON.stringify(prefs)); } catch (_) {}
  }
  render();
}

function flash(message) {
  clearTimeout(flashTimer);
  clearTimeout(toastHideTimer);
  const el = $('toast');
  el.textContent = message;
  el.hidden = false;
  requestAnimationFrame(() => el.classList.add('show'));
  flashTimer = setTimeout(() => {
    el.classList.remove('show');
    toastHideTimer = setTimeout(() => { el.hidden = true; }, 240);
  }, 3000);
}

function btn(act, text, cls = '', v = '') {
  return '<button type="button" data-do="' + act + '" data-v="' + esc(v) + '" class="' + cls + '">' + esc(text) + '</button>';
}

function options(items, selected, placeholder = '') {
  return (placeholder ? [''] : []).concat(items).map(v =>
    '<option value="' + esc(v) + '" ' + (v === selected ? 'selected' : '') + '>' + esc(v ? catLabel(v) : placeholder) + '</option>'
  ).join('');
}

function recLabel(r) { return r.transaction_object || catLabel(r.category) || r.type; }

function latestPeriod() {
  if (!rows.length) return { y: now.getFullYear(), m: now.getMonth() + 1 };
  const t = rows[0].transaction_time || '';
  return { y: Number(t.slice(0, 4)) || now.getFullYear(), m: Number(t.slice(5, 7)) || (now.getMonth() + 1) };
}

function applyState(data) {
  state = data;
  if (data.prefs && typeof data.prefs === 'object') {
    prefs = { ...prefs, ...data.prefs };
    applyTheme();
  }
  snapshot = data.snapshot;
  if (!snapshot) return;
  rowsById = new Map(snapshot.entries.map(r => [r.id, r]));
  balances = Object.assign(Object.create(null), snapshot.balances || {});
  debts = Array.isArray(snapshot.debts) ? snapshot.debts : [];
  const view = new Map(snapshot.entries.map(r => ['r' + r.id, { ...r, key: 'r' + r.id }]));
  const adjust = (r, d) => {
    if (!r) return;
    if (r.account in balances) balances[r.account] += d * r.amount_cents * (r.type === '转账' ? -1 : rowDir(r));
    if (r.type === '转账' && r.target_account in balances) balances[r.target_account] += d * r.amount_cents;
  };
  queued = (state.queue || []).map(op => {
    const key = op.id ? 'r' + op.id : 'n' + op.op;
    const r = { ...(op.next || op.data), id: op.id, key, op, status: 'confirmed', currency: 'CNY' };
    adjust(rowsById.get(op.id), -1);
    adjust(r, 1);
    view.set(key, r);
    return r;
  });
  rows = Array.from(view.values()).sort((a, b) => b.transaction_time.localeCompare(a.transaction_time) || b.id - a.id);
  if (!periodAutoPicked && rows.length) {
    periodAutoPicked = true;
    const curPrefix = year + '-' + pad(month);
    if (!rows.some(r => r.transaction_time.startsWith(curPrefix))) {
      const lp = latestPeriod();
      year = lp.y;
      month = lp.m;
    }
  }
}

function rowsFor(sc, y, m) {
  const prefix = sc === 'all' ? '' : String(y) + (sc === 'month' ? '-' + pad(m) : '');
  return prefix ? rows.filter(r => r.transaction_time.startsWith(prefix)) : rows;
}
function selected() { return rowsFor(scope, year, month); }

function prevPeriodRows() {
  if (scope === 'month') {
    const d = new Date(year, month - 2, 1);
    return { label: '上月', rs: rowsFor('month', d.getFullYear(), d.getMonth() + 1) };
  }
  if (scope === 'year') {
    return { label: '上年', rs: rowsFor('year', year - 1, 1) };
  }
  return null;
}

function period() {
  const label = scope === 'month' ? year + '年' + month + '月' : scope === 'year' ? year + '年' : '全部日期';
  const lp = latestPeriod();
  const isLatest = scope === 'all' || (scope === 'year' && year === lp.y) || (scope === 'month' && year === lp.y && month === lp.m);
  const bar = '<div class="bar"><div class="step">' +
    (scope === 'all' ? '' : btn('prev', '‹')) +
    '<strong>' + label + '</strong>' +
    (scope === 'all' ? '' : btn('next', '›')) +
    '</div><div class="seg">' +
    [['month', '月'], ['year', '年'], ['all', '全部']].map(([k, v]) => btn('period', v, scope === k ? 'on' : '', k)).join('') +
    '</div></div>';
  const hint = (!isLatest && rows.length)
    ? '<div class="period-hint"><span>正在查看历史时段</span>' + btn('latest', '回到最新（' + (scope === 'year' ? lp.y + '年' : lp.y + '年' + lp.m + '月') + '）›', 'link') + '</div>'
    : '';
  return bar + hint;
}

function listItem(r, showFullDate = false) {
  const cat = catLabel(r.category);
  const d = rowDir(r);
  const markCls = d > 0 ? 'mark inc' : d === 0 ? 'mark xfer' : 'mark';
  const tm = showFullDate ? r.transaction_time.slice(0, 16) : r.transaction_time.slice(5, 16);
  const acc = r.account + (r.target_account ? ' → ' + r.target_account : '');
  const sub = tm + ' · ' + cat + ' · ' + acc;
  const badge = r.op ? '<small>' + (r.op.error ? '需处理' : '待同步') + '</small>' : r.status === 'pending' ? '<small>待分类</small>' : '';
  return '<button type="button" class="bookrow" data-do="view" data-v="' + esc(r.key) + '">' +
    '<span class="' + markCls + '">' + esc(majorCat(r.category).slice(0, 1)) + '</span>' +
    '<span class="grow"><strong>' + esc(recLabel(r)) + '</strong><small>' + esc(sub) + '</small></span>' +
    '<span class="amount ' + (d > 0 ? 'gain' : d < 0 ? 'expense' : '') + '">' + signed(r) + badge + '</span></button>';
}

function buildTrend(rs) {
  let buckets = [];
  let unit = '';
  if (scope === 'month') {
    const days = new Date(year, month, 0).getDate();
    unit = '日';
    for (let i = 1; i <= days; i++) {
      const key = year + '-' + pad(month) + '-' + pad(i);
      const showLbl = i === 1 || (i % 5 === 0 && days - i >= 2) || i === days;
      buckets.push({ key, title: month + '月' + i + '日', label: showLbl ? String(i) : '', inc: 0, out: 0, drill: 'day:' + key });
    }
    for (const r of rs) {
      const s = rowDir(r), idx = Number(r.transaction_time.slice(8, 10)) - 1;
      if (s && buckets[idx]) buckets[idx][s > 0 ? 'inc' : 'out'] += r.amount_cents;
    }
  } else if (scope === 'year') {
    unit = '月';
    for (let i = 1; i <= 12; i++) {
      buckets.push({ key: year + '-' + pad(i), title: year + '年' + i + '月', label: String(i), inc: 0, out: 0, drill: 'month:' + year + '-' + i });
    }
    for (const r of rs) {
      const s = rowDir(r), idx = Number(r.transaction_time.slice(5, 7)) - 1;
      if (s && buckets[idx]) buckets[idx][s > 0 ? 'inc' : 'out'] += r.amount_cents;
    }
  } else {
    const years = Array.from(new Set(rs.map(r => r.transaction_time.slice(0, 4)).filter(Boolean))).sort();
    if (years.length > 1) {
      unit = '年';
      const map = new Map(years.map(y => [y, { key: y, title: y + '年', label: y, inc: 0, out: 0, drill: 'year:' + y }]));
      for (const r of rs) {
        const s = rowDir(r), b = map.get(r.transaction_time.slice(0, 4));
        if (s && b) b[s > 0 ? 'inc' : 'out'] += r.amount_cents;
      }
      buckets = Array.from(map.values());
    } else {
      unit = '月';
      const y = years[0] || String(year);
      for (let i = 1; i <= 12; i++) {
        buckets.push({ key: y + '-' + pad(i), title: y + '年' + i + '月', label: String(i), inc: 0, out: 0, drill: 'month:' + y + '-' + i });
      }
      for (const r of rs) {
        const s = rowDir(r), idx = Number(r.transaction_time.slice(5, 7)) - 1;
        if (s && buckets[idx]) buckets[idx][s > 0 ? 'inc' : 'out'] += r.amount_cents;
      }
    }
  }

  const max = Math.max(0, ...buckets.map(b => Math.max(b.inc, b.out)));
  if (activeBar != null && !buckets[activeBar]) activeBar = null;
  const barsHtml = buckets.map((b, i) => {
    const hi = max ? Math.max(b.inc ? 4 : 0, Math.round(100 * b.inc / max)) : 0;
    const ho = max ? Math.max(b.out ? 4 : 0, Math.round(100 * b.out / max)) : 0;
    return '<button type="button" class="tbar' + (activeBar === i ? ' on' : '') + '" data-do="bar" data-v="' + i + '" aria-label="' + esc(b.title) + '">' +
      '<i class="inc" style="height:' + hi + '%"></i>' +
      '<i style="height:' + ho + '%"></i>' +
      (b.label ? '<span>' + esc(b.label) + '</span>' : '') +
      '</button>';
  }).join('');

  let foot;
  if (activeBar != null && buckets[activeBar]) {
    const b = buckets[activeBar];
    foot = '<div class="trend-callout"><div><strong>' + esc(b.title) + '</strong>　<span class="gain">收 +' + money(b.inc) + '</span> · <span class="expense">支 −' + money(b.out) + '</span></div>' +
      btn('barDrill', '看明细 ›', 'link', b.drill) + '</div>';
  } else {
    foot = '<div class="trend-foot"><span>按' + unit + '统计 · 点击柱条查看详情</span><span>单' + unit + '峰值 ¥' + money(max) + '</span></div>';
  }

  return '<div class="panel"><div class="line"><h2>收支趋势</h2><small><b class="gain">● 收入</b>　<b class="expense">● 支出</b></small></div>' +
    '<div class="trend-wrap"><div class="trend">' + barsHtml + '</div>' + foot + '</div></div>';
}

function buildDonut(sorted, sum, label) {
  if (!sorted.length || !sum) return '';
  const r = 48, C = 2 * Math.PI * r;
  const top = sorted.slice(0, 6);
  const rest = sorted.slice(6).reduce((s, x) => s + x[1].sum, 0);
  const slices = top.map(([k, v], i) => ({ name: k, val: v.sum, color: COLORS[i % COLORS.length] }));
  if (rest > 0) slices.push({ name: '其他', val: rest, color: '#9aa7a1' });

  let offset = 0;
  const circles = slices.map(s => {
    const len = (s.val / sum) * C;
    const dash = Math.max(0.8, len - (slices.length > 1 ? 1.5 : 0)) + ' ' + C;
    const el = '<circle cx="66" cy="66" r="' + r + '" fill="none" stroke="' + s.color + '" stroke-width="17" stroke-dasharray="' + dash + '" stroke-dashoffset="' + (-offset).toFixed(2) + '"/>';
    offset += len;
    return el;
  }).join('');

  const legend = slices.slice(0, 5).map(s => {
    const pct = (s.val * 100 / sum).toFixed(1);
    const drillAct = s.name === '其他' ? '' : (catLevel === 'minor' ? 'drillMinor' : 'drill');
    return drillAct
      ? '<button type="button" class="legend-item" data-do="' + drillAct + '" data-v="' + esc(s.name) + '"><span class="dot" style="background:' + s.color + '"></span><span class="lname">' + esc(catLabel(s.name)) + '</span><small>' + pct + '%</small></button>'
      : '<div class="legend-item"><span class="dot" style="background:' + s.color + '"></span><span class="lname">' + esc(s.name) + '</span><small>' + pct + '%</small></div>';
  }).join('');

  return '<div class="donut-layout"><div class="donut-box"><svg viewBox="0 0 132 132">' +
    '<circle cx="66" cy="66" r="' + r + '" fill="none" stroke="var(--soft)" stroke-width="17"/>' +
    circles + '</svg><div class="donut-center"><small>' + label + '</small><strong>¥' + money(sum) + '</strong></div></div>' +
    '<div class="donut-legend">' + legend + '</div></div>';
}

function buildInsights(rs) {
  const expRows = rs.filter(r => rowDir(r) === -1);
  if (!expRows.length) return '';
  let body = '';
  if (topTab === 'bills') {
    const top5 = [...expRows].sort((a, b) => b.amount_cents - a.amount_cents).slice(0, 5);
    body = top5.map(r => listItem(r, scope !== 'month')).join('');
  } else {
    const map = new Map();
    for (const r of expRows) {
      const m = (r.transaction_object || '').trim();
      if (!m) continue;
      const cur = map.get(m) || { sum: 0, count: 0 };
      cur.sum += r.amount_cents;
      cur.count += 1;
      map.set(m, cur);
    }
    const topM = Array.from(map).sort((a, b) => b[1].sum - a[1].sum).slice(0, 5);
    const maxM = topM.length ? topM[0][1].sum : 1;
    body = topM.length ? topM.map(([name, info], i) =>
      '<button type="button" class="rank" data-do="merchant" data-v="' + esc(name) + '">' +
      '<div class="rank-top"><span class="rank-name"><span class="rank-dot" style="background:' + COLORS[i % COLORS.length] + '"></span><strong>' + esc(name) + '</strong><small>' + info.count + '笔</small></span>' +
      '<span class="rank-val expense">−' + money(info.sum) + ' ›</span></div>' +
      '<i><em style="width:' + Math.max(6, Math.round(info.sum * 100 / maxM)) + '%;background:' + COLORS[i % COLORS.length] + '"></em></i></button>'
    ).join('') : '<p>期间暂无商户统计</p>';
  }
  return '<div class="panel"><div class="line panel-head"><h2>消费聚焦</h2><div class="seg seg-sm">' +
    btn('topTab', '大额支出', topTab === 'bills' ? 'on' : '', 'bills') +
    btn('topTab', '高频商户', topTab === 'merchants' ? 'on' : '', 'merchants') +
    '</div></div>' + body + '</div>';
}

function overview() {
  const rs = selected();
  const inc = total(rs, 1), out = total(rs, -1), sum = tone > 0 ? inc : out;
  const reportableCount = rs.filter(r => rowDir(r) !== 0).length;
  const pendingCount = rs.filter(r => r.status === 'pending').length;

  // Sub-metrics: MoM / YoY comparison + daily avg + savings rate
  const metaItems = [];
  const prev = prevPeriodRows();
  if (prev && prev.rs.length) {
    const prevOut = total(prev.rs, -1);
    if (prevOut > 0) {
      const diffPct = ((out - prevOut) * 100 / prevOut);
      const signStr = diffPct > 0 ? '+' : '';
      metaItems.push('<span>较' + prev.label + '支出 <b>' + (prefs.hideAmounts ? '***' : signStr + diffPct.toFixed(1) + '%') + '</b></span>');
    }
  }
  if (out > 0) {
    let days = 30;
    if (scope === 'month') {
      const isCur = year === now.getFullYear() && month === (now.getMonth() + 1);
      days = isCur ? Math.max(1, now.getDate()) : new Date(year, month, 0).getDate();
    } else if (scope === 'year') {
      const isCurY = year === now.getFullYear();
      days = isCurY ? Math.max(1, Math.ceil((now - new Date(year, 0, 1)) / 86400000)) : 365;
    } else {
      const ds = rs.map(r => r.transaction_time.slice(0, 10)).filter(Boolean);
      if (ds.length > 1) {
        const span = Math.round((new Date(ds[0]) - new Date(ds[ds.length - 1])) / 86400000) + 1;
        days = Math.max(1, span);
      } else days = 1;
    }
    metaItems.push('<span>日均支出 <b>¥' + money(Math.round(out / days)) + '</b></span>');
  }
  if (inc > 0 && !prefs.hideAmounts) {
    const rate = ((inc - out) * 100 / inc).toFixed(0);
    metaItems.push('<span>结余率 <b>' + rate + '%</b></span>');
  }
  metaItems.push('<span>收支 <b>' + reportableCount + '</b> 笔</span>');

  const scopeTitle = scope === 'month' ? '本月结余' : scope === 'year' ? '本年结余' : '累计结余';
  const heroHtml = '<div class="hero">' +
    '<small>' + scopeTitle + '　/　元</small>' +
    '<strong class="big">' + net(inc - out) + '</strong>' +
    '<div class="pair">' +
    '<button type="button" class="hero-kpi" data-do="kpi" data-v="收入"><small>收入 ›</small><b>+' + money(inc) + '</b></button>' +
    '<button type="button" class="hero-kpi" data-do="kpi" data-v="支出"><small>支出 ›</small><b>−' + money(out) + '</b></button>' +
    '</div>' +
    '<div class="hero-meta">' + metaItems.join('') + '</div></div>';

  const banners =
    (state.queue && state.queue.length ? '<button type="button" class="banner" data-do="sync"><span>有 ' + state.queue.length + ' 笔本机修改待同步</span><span>查看 ›</span></button>' : '') +
    (pendingCount ? '<button type="button" class="banner" data-do="goPending"><span>当前时段有 ' + pendingCount + ' 笔待分类账目</span><span>筛选 ›</span></button>' : '');

  const cats = new Map();
  for (const r of rs) {
    if (rowDir(r) === tone) {
      const k = catLevel === 'minor' ? (r.category || '未分类') : majorCat(r.category);
      const cur = cats.get(k) || { sum: 0, count: 0 };
      cur.sum += r.amount_cents;
      cur.count += 1;
      cats.set(k, cur);
    }
  }
  const sortedCats = Array.from(cats).sort((a, b) => b[1].sum - a[1].sum);
  const drillAct = catLevel === 'minor' ? 'drillMinor' : 'drill';
  const ranks = sortedCats.map(([k, info], i) => {
    const pct = sum ? (info.sum * 100 / sum).toFixed(1) : '0.0';
    return '<button type="button" class="rank" data-do="' + drillAct + '" data-v="' + esc(k) + '">' +
      '<div class="rank-top"><span class="rank-name"><span class="rank-dot" style="background:' + COLORS[i % COLORS.length] + '"></span><strong>' + esc(catLabel(k)) + '</strong><small>' + info.count + '笔 · ' + pct + '%</small></span>' +
      '<span class="rank-val">' + money(info.sum) + ' ›</span></div>' +
      '<i><em style="width:' + pct + '%;background:' + COLORS[i % COLORS.length] + '"></em></i></button>';
  }).join('');

  const catPanel = '<div class="panel"><div class="line panel-head"><h2>分类占比</h2><div class="sub-controls">' +
    '<div class="seg seg-sm">' + btn('expense', '支出', tone < 0 ? 'on' : '') + btn('income', '收入', tone > 0 ? 'on' : '') + '</div>' +
    '<div class="seg seg-sm">' + btn('catLevel', '大类', catLevel === 'major' ? 'on' : '', 'major') + btn('catLevel', '小类', catLevel === 'minor' ? 'on' : '', 'minor') + '</div>' +
    '</div></div>' +
    (sortedCats.length ? buildDonut(sortedCats, sum, tone > 0 ? '总收入' : '总支出') + ranks : '<p class="empty">当前时段暂无' + (tone > 0 ? '收入' : '支出') + '</p>') +
    '</div>';

  const recent = rs.length
    ? '<div class="panel"><div class="line panel-head"><h2>最近账目</h2>' + btn('rows', '全部账单 ›', 'link') + '</div>' + rs.slice(0, 5).map(r => listItem(r)).join('') + '</div>'
    : '';

  return period() + heroHtml + banners + buildTrend(rs) + catPanel + buildInsights(rs) + recent +
    '<p class="small" style="padding:4px 2px">口径与电脑看板一致：内部转账与余额修正不计入收支汇总。</p>';
}

function resultList() {
  if (!$('result')) return;
  const q = filter.text.trim().toLowerCase();
  let rs = selected().filter(r =>
    (!filter.type || r.type === filter.type) &&
    (!filter.acc || r.account === filter.acc || r.target_account === filter.acc) &&
    (!filter.cat || majorCat(r.category) === filter.cat) &&
    (!filter.exactCat || (r.category || '未分类') === filter.exactCat) &&
    (!filter.day || r.transaction_time.startsWith(filter.day)) &&
    (!filter.pending || r.status === 'pending') &&
    (!q || [r.transaction_object, r.note, r.category, r.transaction_time, r.account, r.target_account, r.participant, (r.amount_cents / 100).toFixed(2)].join(' ').toLowerCase().includes(q))
  );

  if (filter.sort === 'amt_desc') rs = [...rs].sort((a, b) => b.amount_cents - a.amount_cents || b.transaction_time.localeCompare(a.transaction_time));
  else if (filter.sort === 'amt_asc') rs = [...rs].sort((a, b) => a.amount_cents - b.amount_cents || b.transaction_time.localeCompare(a.transaction_time));

  const inc = total(rs, 1), out = total(rs, -1);
  const activeTags = [];
  if (filter.day) activeTags.push('<button type="button" class="tag" data-do="dropDay">日期 ' + esc(filter.day) + ' ×</button>');
  if (filter.exactCat) activeTags.push('<button type="button" class="tag" data-do="dropExactCat">' + esc(catLabel(filter.exactCat)) + ' ×</button>');

  let html = '';
  if (filter.sort === 'time') {
    const groups = [];
    let cur = null;
    for (const r of rs.slice(0, filter.limit)) {
      const d = r.transaction_time.slice(0, 10);
      if (!cur || cur.day !== d) {
        cur = { day: d, items: [], inc: 0, out: 0 };
        groups.push(cur);
      }
      cur.items.push(r);
      const s = rowDir(r);
      if (s > 0) cur.inc += r.amount_cents;
      else if (s < 0) cur.out += r.amount_cents;
    }
    for (const g of groups) {
      const sums = [];
      if (g.out) sums.push('<span class="expense">支 −' + money(g.out) + '</span>');
      if (g.inc) sums.push('<span class="gain">收 +' + money(g.inc) + '</span>');
      html += '<div class="group"><span><strong>' + esc(g.day) + '</strong> ' + esc(weekday(g.day)) + '</span><span class="group-sums">' + sums.join('') + '</span></div>';
      html += g.items.map(r => listItem(r, false)).join('');
    }
  } else {
    html = rs.slice(0, filter.limit).map(r => listItem(r, true)).join('');
  }

  const hasFilter = filter.text || filter.type || filter.cat || filter.exactCat || filter.acc || filter.day || filter.pending || filter.sort !== 'time';
  $('result').innerHTML =
    (activeTags.length ? '<div class="chips">' + activeTags.join('') + '</div>' : '') +
    '<div class="result-bar"><span>共 <b>' + rs.length + '</b> 笔 · 收 +' + money(inc) + ' · 支 −' + money(out) + '</span>' +
    (hasFilter ? btn('clear', '重置筛选', 'link') : '') + '</div>' +
    (html || '<div class="empty">当前条件下没有匹配的账目</div>') +
    (rs.length > filter.limit ? btn('more', '再加载 60 笔（剩余 ' + (rs.length - filter.limit) + ' 笔）', 'outline') : '');
}

function ledger() {
  const categories = Array.from(new Set(rows.map(r => majorCat(r.category)))).sort((a, b) => a.localeCompare(b, 'zh-CN'));
  const pendingInScope = selected().filter(r => r.status === 'pending').length;
  const quickTypes = ['', '支出', '收入', '转账'];
  const chipsHtml = quickTypes.map(t =>
    '<button type="button" class="chip' + (filter.type === t && !filter.pending ? ' on' : '') + '" data-do="qtype" data-v="' + esc(t) + '">' + (t || '全部') + '</button>'
  ).join('') + (pendingInScope || filter.pending
    ? '<button type="button" class="chip' + (filter.pending ? ' on' : '') + '" data-do="pending">待分类' + (pendingInScope ? ' (' + pendingInScope + ')' : '') + '</button>'
    : '');

  const addBar = prefs.editMode
    ? '<div class="line" style="margin-bottom:8px"><small>已开启手机记账模式</small>' + btn('new', '＋ 记一笔', 'pill') + '</div>'
    : '';

  return period() + addBar +
    '<div class="search-box"><input type="search" placeholder="搜索商户、备注、分类、账户或金额" aria-label="搜索" id="query" value="' + esc(filter.text) + '">' +
    (filter.text ? '<button type="button" class="search-clear" data-do="clearSearch" aria-label="清空搜索">×</button>' : '') + '</div>' +
    '<div class="chips">' + chipsHtml + '</div>' +
    '<div class="tools">' +
    '<select aria-label="分类" id="cat">' + options(categories, filter.cat, '全部分类') + '</select>' +
    '<select aria-label="账户" id="acc">' + options(snapshot.accounts, filter.acc, '全部账户') + '</select>' +
    '<select aria-label="排序" id="sort">' +
    [['time', '按时间'], ['amt_desc', '金额高→低'], ['amt_asc', '金额低→高']].map(([k, v]) => '<option value="' + k + '" ' + (filter.sort === k ? 'selected' : '') + '>' + v + '</option>').join('') +
    '</select></div><div id="result"></div>';
}

function accountList() {
  const counts = Object.create(null);
  for (const r of rows) {
    if (r.account) counts[r.account] = (counts[r.account] || 0) + 1;
    if (r.target_account) counts[r.target_account] = (counts[r.target_account] || 0) + 1;
  }
  let assets = 0, liabilities = 0, maxAbs = 1;
  const items = snapshot.accounts.map(name => {
    const val = Number(balances[name] || 0);
    if (val >= 0) assets += val; else liabilities += Math.abs(val);
    if (Math.abs(val) > maxAbs) maxAbs = Math.abs(val);
    return { name, val, count: counts[name] || 0 };
  }).sort((a, b) => b.val - a.val);

  const recSum = debts.reduce((s, d) => s + Number(d.receivable_cents || 0), 0);
  const paySum = debts.reduce((s, d) => s + Number(d.payable_cents || 0), 0);
  const netWorth = assets - liabilities + recSum - paySum;

  const hero = '<div class="hero">' +
    '<small>账面净资产　/　元</small>' +
    '<strong class="big">' + net(netWorth) + '</strong>' +
    '<div class="pair"><div><small>正资产合计</small><b>' + money(assets) + '</b></div>' +
    '<div><small>信用卡 / 负余额</small><b>' + (liabilities ? '−' + money(liabilities) : '0.00') + '</b></div></div>' +
    (recSum || paySum ? '<div class="hero-meta"><span>应收 <b>+' + money(recSum) + '</b></span><span>应付 <b>−' + money(paySum) + '</b></span></div>' : '') +
    '</div>';

  const listHtml = items.map(item => {
    const pct = Math.max(4, Math.round(Math.abs(item.val) * 100 / maxAbs));
    return '<button type="button" class="acc-row" data-do="account" data-v="' + esc(item.name) + '">' +
      '<div class="line"><span class="brand" style="font-family:inherit;font-size:15px"><span class="mark">' + esc(item.name.slice(0, 1)) + '</span><span><strong style="display:block;font-weight:550">' + esc(item.name) + '</strong><small>' + item.count + ' 笔记录</small></span></span>' +
      '<strong class="' + (item.val < 0 ? 'danger' : '') + '">' + net(item.val) + ' ›</strong></div>' +
      '<div class="acc-bar"><em class="' + (item.val < 0 ? 'neg' : '') + '" style="width:' + pct + '%"></em></div></button>';
  }).join('');

  const debtsHtml = debts.length
    ? '<div class="panel"><div class="line panel-head"><h2>应收应付</h2><small>' + debts.length + ' 项</small></div>' +
      debts.map(d => {
        const parts = [];
        if (d.receivable_cents) parts.push('<span class="gain">应收 +' + money(d.receivable_cents) + '</span>');
        if (d.payable_cents) parts.push('<span class="expense">应付 −' + money(d.payable_cents) + '</span>');
        return '<div class="detail-row"><span>' + esc(d.name) + '</span><strong>' + parts.join('　') + '</strong></div>';
      }).join('') + '</div>'
    : '';

  return hero +
    '<div class="panel"><div class="line panel-head"><h2>账户余额</h2><small>点击查看流水</small></div>' +
    (listHtml || '<p class="empty">暂无账户数据</p>') + '</div>' +
    debtsHtml +
    '<p class="small" style="padding:0 2px">账面余额以电脑账本为准（含预记款），不代表银行实时可用现金。</p>';
}

function connect() {
  if (code) {
    return '<div class="panel"><h2>核对电脑上的数字</h2><p>请确认电脑「安卓同步」窗口显示了相同的六位核对码，再点击允许配对。</p><strong id="pin">' + esc(code) + '</strong>' + btn('cancel', '取消配对', 'outline') + '</div>';
  }
  const pairing = btn('scan', '扫描电脑配对码', 'primary') + btn('pick', '从相册图片识别配对码', 'outline');
  if (!snapshot) {
    return '<div class="welcome"><div class="hero"><small>账簿　·　随身查账</small><h1>电脑记账，手机随时查。</h1><p>在电脑导入月度或年度账单后，经家庭 Wi-Fi 加密同步到手机。断网也能离线翻查与分析。</p></div>' +
      '<div class="panel"><h2>三步完成首次同步</h2><ol>' +
      '<li>在电脑双击「启动安卓同步」，选择家庭专用网络并开启同步。</li>' +
      '<li>手机连接同一 Wi-Fi，点击下方按钮扫描电脑上的配对二维码。</li>' +
      '<li>在电脑端核对六位数字并允许，账本将自动加密同步到手机。</li></ol>' +
      pairing + (state.host ? btn('refresh', '重新连接电脑', 'outline') : '') +
      '<p style="margin-top:10px;text-align:center">' + esc(link) + '</p></div></div>';
  }

  const last = state.last ? local(new Date(state.last)).replace('T', ' ').slice(0, 16) : '尚未同步';
  const span = rows.length ? rows[rows.length - 1].transaction_time.slice(0, 7) + ' ~ ' + rows[0].transaction_time.slice(0, 7) : '暂无';
  const modePill = state.readOnly === true
    ? '<span class="tag">只读同步（电脑→手机）</span>'
    : state.readOnly === false
      ? '<span class="tag neutral">双向同步</span>'
      : '';

  const settingsCard = '<div class="panel"><h2>显示与偏好</h2>' +
    '<div class="switch-row"><div class="grow"><strong>外观主题</strong><small>支持浅色、深色或跟随手机系统</small></div>' +
    '<div class="seg seg-sm">' +
    [['auto', '自动'], ['light', '浅色'], ['dark', '深色']].map(([k, v]) => btn('theme', v, prefs.theme === k ? 'on' : '', k)).join('') +
    '</div></div>' +
    '<div class="switch-row"><div class="grow"><strong>收支配色</strong><small>按习惯切换收入与支出金额颜色</small></div>' +
    '<div class="seg seg-sm">' +
    btn('invert', '红收绿支', !prefs.invertColors ? 'on' : '', '0') +
    btn('invert', '绿收红支', prefs.invertColors ? 'on' : '', '1') +
    '</div></div>' +
    '<div class="switch-row"><div class="grow"><strong>隐私模式（隐藏金额）</strong><small>在公共场合查看时将所有金额显示为 ****</small></div>' +
    '<button type="button" class="toggle' + (prefs.hideAmounts ? ' on' : '') + '" data-do="mask" aria-label="切换隐私模式"></button></div>' +
    '<div class="switch-row"><div class="grow"><strong>启用手机记账与编辑</strong><small>默认关闭，避免误改电脑导入的账单</small></div>' +
    '<button type="button" class="toggle' + (prefs.editMode ? ' on' : '') + '" data-do="toggleEditMode" aria-label="切换手机记账模式"></button></div>' +
    '</div>';

  const queueCard = (queued.length || prefs.editMode)
    ? '<div class="panel"><div class="line panel-head"><h2>本机待同步修改</h2><small>' + queued.length + ' 笔</small></div>' +
      (queued.map(r => listItem(r, true) + (r.op.error ? '<p class="bad">' + esc(r.op.error) + ' · 点击账目处理</p>' : '')).join('') || '<p>本机没有待提交的修改。</p>') +
      '</div>'
    : '';

  return '<div class="panel"><div class="line panel-head"><h2>' + esc(link) + '</h2>' + modePill + '</div>' +
    '<div class="kv-grid">' +
    '<div class="kv-box"><small>上次同步</small><strong>' + esc(last) + '</strong></div>' +
    '<div class="kv-box"><small>电脑地址</small><strong>' + esc(state.host || '未绑定') + '</strong></div>' +
    '<div class="kv-box"><small>本机账目</small><strong>' + rows.length + ' 笔</strong></div>' +
    '<div class="kv-box"><small>覆盖时间</small><strong>' + esc(span) + '</strong></div></div>' +
    btn('refresh', '立即从电脑同步', 'primary') + '</div>' +
    queueCard + settingsCard +
    '<div class="panel"><h2>设备与连接</h2><p>更换路由器、电脑 IP 变化或授权过期时，重新扫码即可无缝续接，不会丢失数据。</p>' +
    pairing + btn('wipe', '清除本机副本并取消配对', 'outline danger') + '</div>' +
    '<p class="small" style="text-align:center;padding-top:4px">账簿 1.1 · 本地加密存储 · 仅家庭局域网同步</p>';
}

function updateEye() {
  const el = $('eyeBtn');
  if (!el) return;
  el.hidden = !snapshot || !!code;
  el.classList.toggle('on', !!prefs.hideAmounts);
  el.innerHTML = prefs.hideAmounts
    ? '<svg viewBox="0 0 24 24"><path d="M3 3l18 18M10.6 10.6a2 2 0 0 0 2.8 2.8M9.9 5.1A10.9 10.9 0 0 1 12 5c6 0 9.5 7 9.5 7a16 16 0 0 1-3.2 4.1M6.6 6.6C4 8.3 2.5 12 2.5 12s3.5 7 9.5 7c1.6 0 3-.4 4.3-1"/></svg>'
    : '<svg viewBox="0 0 24 24"><path d="M2.5 12S6 5 12 5s9.5 7 9.5 7-3.5 7-9.5 7-9.5-7-9.5-7Z"/><circle cx="12" cy="12" r="2.6"/></svg>';
}

function status() {
  const n = (state.queue || []).filter(x => x.error).length;
  $('link').textContent = code ? '等待核对' : !snapshot ? '连接电脑' : n ? n + ' 笔需处理' : (state.queue && state.queue.length) ? state.queue.length + ' 笔待同步' : online ? '● 已同步' : '○ 离线';
  $('link').className = 'pill' + (n || (state.queue && state.queue.length) ? ' warn' : '');
  updateEye();
}

function triggerAnim(kind) {
  const main = $('main');
  if (!main) return;
  main.classList.remove('anim-right', 'anim-left', 'anim-up', 'anim-fade');
  if (!kind) return;
  void main.offsetWidth;
  main.classList.add('anim-' + kind);
}

function render(animKind = '') {
  const anim = animKind || pendingAnim;
  pendingAnim = '';
  status();
  if (!snapshot || code) {
    $('tabs').hidden = true;
    $('title').textContent = '账簿';
    $('main').innerHTML = connect();
    triggerAnim(anim);
    return;
  }
  $('tabs').hidden = false;
  $('title').textContent = { home: '账簿', rows: '账单', accounts: '账户', sync: '同步' }[page];
  document.querySelectorAll('nav button').forEach(b => b.classList.toggle('on', b.dataset.do === page));
  $('main').innerHTML = page === 'home' ? overview() : page === 'rows' ? ledger() : page === 'accounts' ? accountList() : connect();
  triggerAnim(anim);
  if (page === 'rows') {
    $('query').oninput = e => {
      filter.text = e.target.value;
      filter.limit = 60;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(resultList, 80);
    };
    $('cat').onchange = e => { filter.cat = e.target.value; filter.exactCat = ''; filter.limit = 60; resultList(); };
    $('acc').onchange = e => { filter.acc = e.target.value; filter.limit = 60; resultList(); };
    $('sort').onchange = e => { filter.sort = e.target.value; filter.limit = 60; resultList(); };
    resultList();
  }
}

function detailText(r) {
  return r ? esc([r.transaction_time, r.type + ' ' + signed(r) + ' · ' + catLabel(r.category), r.account + (r.target_account ? ' → ' + r.target_account : ''), r.transaction_object, r.note].filter(Boolean).join('\n')) : '已删除';
}

function viewDetail(r) {
  if (!r) return;
  if (r.op && r.op.error) { edit(r); return; }
  sheetMode = 'view';
  viewingKey = r.key;
  editor = null;
  const d = rowDir(r);
  const amtCls = d > 0 ? 'gain' : d < 0 ? 'expense' : '';
  const dateStr = r.transaction_time.slice(0, 10);
  const fullTime = r.transaction_time + (weekday(dateStr) ? '  ' + weekday(dateStr) : '');
  const infoRows = [
    ['交易对象', r.transaction_object || '—'],
    ['分类', catLabel(r.category)],
    ['账户', r.account + (r.target_account ? ' → ' + r.target_account : '')],
    ['记账时间', fullTime],
    ['参与人', r.participant || '自己'],
  ];
  if (r.note && r.note.trim()) infoRows.push(['备注', r.note.trim()]);

  const statusTag = r.op
    ? '<span class="tag warn">本机待同步</span>'
    : r.status === 'pending'
      ? '<span class="tag warn">待分类</span>'
      : '<span class="tag neutral">已入账</span>';

  const quickBtns = [];
  if (r.transaction_object && r.transaction_object.trim()) {
    quickBtns.push(btn('detailMerchant', '查同商户', 'outline', r.transaction_object.trim()));
  }
  if (r.category) {
    quickBtns.push(btn('detailCat', '查同分类', 'outline', r.category));
  }

  const canEdit = prefs.editMode || !!r.op;
  const head = '<div class="sheet-handle"></div><div class="line">' + btn('close', '关闭', 'link') + '<h2>账单详情</h2>' +
    (canEdit ? btn('toEdit', '编辑', 'link', r.key) : '<span style="width:36px"></span>') + '</div>';

  $('sheet').setAttribute('aria-label', '账单详情');
  $('sheet').innerHTML = head +
    '<div class="detail-hero"><div class="detail-amt ' + amtCls + '">' + signed(r) + '</div>' +
    '<div class="detail-tags"><span class="tag">' + esc(r.type) + '</span>' + statusTag + '</div></div>' +
    '<div class="detail-list">' + infoRows.map(([k, v]) => '<div class="detail-row"><span>' + esc(k) + '</span><strong>' + esc(v) + '</strong></div>').join('') + '</div>' +
    (quickBtns.length ? '<div class="btn-row">' + quickBtns.join('') + '</div>' : '');

  openSheet();
}

function edit(r) {
  sheetMode = 'edit';
  viewingKey = r ? r.key : null;
  const op = r && r.op, clash = !!(op && op.error), remote = r && rowsById.get(r.id);
  const x = r || {
    type: '支出',
    transaction_time: local(nowForEntry()).replace('T', ' '),
    account: (rows.find(i => i.type === '支出' && snapshot.accounts.includes(i.account)) || {}).account || snapshot.accounts[0],
    participant: '自己'
  };
  editor = { id: x.id || 0, base: x.rev || '', key: op ? op.op : '', edit: op ? op.edit : '', seen: remote ? remote.rev : '', action: clash ? 'resolve' : 'save' };
  const title = clash ? '处理同步冲突' : r ? '编辑账目' : '记一笔';
  const head = '<div class="sheet-handle"></div><div class="line">' + btn('close', '取消', 'link') + '<h2>' + title + '</h2><span style="width:36px"></span></div>';
  const roWarn = state.readOnly && !clash ? '<div class="notice">电脑当前处于只读同步模式。手机端修改需在电脑「安卓同步」窗口勾选允许写入后才会上传。</div>' : '';
  const conflict = clash ? '<div class="notice">' + esc(op.error) + '<h3>电脑记录</h3><div class="detail">' + detailText(remote) + '</div><h3>本机记录</h3><div class="detail">' + detailText(r) + '</div>' + btn('discard', remote ? '采用电脑版本' : '放弃本机修改', 'outline') + '</div>' : '';
  const types = Object.keys(snapshot.categories);
  const readOnly = r && (!types.includes(x.type) || x.currency !== 'CNY');
  const pick = (name, id, items, val, hint) => '<label>' + name + '<select id="' + id + '">' + options(items, val, hint) + '</select></label>';
  const field = (name, id, v, t = 'text', props = '') => '<label>' + name + '<input id="' + id + '" type="' + t + '" value="' + esc(v) + '" ' + props + '></label>';
  const time = x.transaction_time.replace(' ', 'T');
  const fields = readOnly ? '<div class="detail">' + detailText(x) + '</div><p>此类记录请在电脑上修改。</p>' :
    '<form id="entryForm">' + field('金额（元）', 'amount', r ? (x.amount_cents / 100).toFixed(2) : '', 'text', 'inputmode="decimal" class="price" placeholder="0.00" required') +
    '<div class="pair">' + pick('类型', 'kind', types, x.type) + pick('账户', 'source', snapshot.accounts, x.account, '请选择') + '</div>' +
    '<div id="categoryField"></div>' + field('商户或交易对象', 'merchant', x.transaction_object || '', 'text', 'maxlength="512"') +
    field('记账时间', 'time', time, 'datetime-local', 'step="1" required') +
    '<label>备注<textarea id="note" rows="2" maxlength="8192">' + esc(x.note) + '</textarea></label>' +
    field('参与人', 'participant', x.participant || '自己') +
    '<button id="submit" class="primary" type="submit">' + (clash ? (remote ? '用当前内容更新电脑记录' : '将当前内容作为新账目提交') : '保存账目') + '</button></form>';
  $('sheet').setAttribute('aria-label', title);
  $('sheet').innerHTML = head + roWarn + conflict + fields;
  openSheet();
  if (readOnly) return;
  function rebuild(first) {
    const kind = $('kind').value;
    $('categoryField').innerHTML = kind === '转账'
      ? pick('转入账户', 'target', snapshot.accounts, first ? x.target_account : '', '请选择')
      : pick('分类', 'category', snapshot.categories[kind] || [], first ? x.category : '', '请选择分类');
  }
  rebuild(true);
  $('kind').onchange = () => rebuild(false);
  $('entryForm').onsubmit = e => {
    e.preventDefault();
    if (saving) return;
    const amount = $('amount').value.trim();
    if (!/^\d{1,9}(\.\d{1,2})?$/.test(amount) || Number(amount) <= 0) return flash('请输入有效金额，最多两位小数');
    const type = $('kind').value, account = $('source').value;
    const target = type === '转账' ? $('target').value : '';
    const category = type === '转账' ? '转账' : $('category').value;
    if (!account || !category) return flash('请选择账户和分类');
    if (type === '转账' && (!target || target === account)) return flash('请选择不同的转入账户');
    const tm = $('time').value.replace('T', ' ');
    editor.data = {
      type, account, target_account: target, category,
      amount_cents: Math.round(Number(amount) * 100),
      transaction_time: tm.length === 16 ? tm + ':00' : tm,
      transaction_object: $('merchant').value.trim(),
      note: $('note').value,
      participant: $('participant').value.trim() || '自己'
    };
    if (clash && !confirm('确认按本机表单处理这笔冲突？')) return;
    saving = true;
    $('submit').disabled = true;
    Book.save(JSON.stringify(editor));
  };
}

function openSheet() {
  clearTimeout(sheetTimer);
  const m = $('mask');
  m.hidden = false;
  document.body.style.overflow = 'hidden';
  $('sheet').scrollTop = 0;
  requestAnimationFrame(() => requestAnimationFrame(() => m.classList.add('open')));
}

function nowForEntry() { return new Date(); }
function closeEdit() {
  if (saving) return;
  sheetMode = null;
  viewingKey = null;
  editor = null;
  const m = $('mask');
  m.classList.remove('open');
  document.body.style.overflow = '';
  clearTimeout(sheetTimer);
  sheetTimer = setTimeout(() => {
    if (!sheetMode) {
      m.hidden = true;
      $('sheet').innerHTML = '';
    }
  }, 260);
}
function go(pageName, animOverride = '') {
  const prevIdx = TAB_ORDER.indexOf(page);
  const nextIdx = TAB_ORDER.indexOf(pageName);
  const anim = animOverride || (pageName === page ? '' : (nextIdx > prevIdx ? 'right' : 'left'));
  page = pageName;
  activeBar = null;
  render(anim);
  window.scrollTo(0, 0);
}
function resetFilters() {
  filter = { text: '', type: '', cat: '', exactCat: '', acc: '', day: '', pending: false, sort: 'time', limit: 60 };
}
function goBack() {
  if (sheetMode) { closeEdit(); return true; }
  if (code) { Book.cancelPair(); return true; }
  if (page !== 'home') { go('home'); return true; }
  return false;
}

$('mask').addEventListener('click', e => { if (e.target === $('mask')) closeEdit(); });

document.addEventListener('click', e => {
  const b = e.target.closest('button[data-do]');
  if (!b) return;
  const a = b.dataset.do, v = b.dataset.v;
  switch (a) {
    case 'home': case 'accounts': case 'sync': go(a); break;
    case 'rows': resetFilters(); go('rows'); break;
    case 'clear': resetFilters(); render(); break;
    case 'clearSearch': filter.text = ''; filter.limit = 60; render(); if ($('query')) $('query').focus(); break;
    case 'qtype': filter.type = v; filter.pending = false; filter.limit = 60; render(); break;
    case 'pending': filter.pending = !filter.pending; if (filter.pending) filter.type = ''; filter.limit = 60; render(); break;
    case 'goPending': resetFilters(); filter.pending = true; go('rows', 'up'); break;
    case 'dropDay': filter.day = ''; filter.limit = 60; resultList(); break;
    case 'dropExactCat': filter.exactCat = ''; filter.limit = 60; resultList(); break;
    case 'account': resetFilters(); scope = 'all'; filter.acc = v; go('rows', 'up'); break;
    case 'period': scope = v; activeBar = null; filter.day = ''; filter.limit = 60; render('fade'); break;
    case 'latest': {
      const lp = latestPeriod();
      year = lp.y; month = lp.m; activeBar = null; filter.day = ''; filter.limit = 60; render('right'); break;
    }
    case 'prev': case 'next': {
      const delta = a === 'next' ? 1 : -1;
      if (scope === 'year') year += delta;
      else { const d = new Date(year, month - 1 + delta, 1); year = d.getFullYear(); month = d.getMonth() + 1; }
      activeBar = null; filter.day = ''; filter.limit = 60; render(delta > 0 ? 'right' : 'left'); break;
    }
    case 'bar': {
      const idx = Number(v);
      activeBar = activeBar === idx ? null : idx;
      render(); break;
    }
    case 'barDrill': {
      resetFilters();
      const [kind, val] = v.split(':');
      if (kind === 'day') { filter.day = val; }
      else if (kind === 'month') {
        const [yy, mm] = val.split('-').map(Number);
        scope = 'month'; year = yy; month = mm;
      } else if (kind === 'year') {
        scope = 'year'; year = Number(val);
      }
      go('rows', 'up'); break;
    }
    case 'kpi': resetFilters(); filter.type = v; go('rows', 'up'); break;
    case 'expense': case 'income': tone = a === 'income' ? 1 : -1; render(); break;
    case 'catLevel': catLevel = v; render(); break;
    case 'topTab': topTab = v; render(); break;
    case 'drill': resetFilters(); filter.cat = v; filter.type = tone > 0 ? '收入' : '支出'; go('rows', 'up'); break;
    case 'drillMinor': resetFilters(); filter.exactCat = v; filter.type = tone > 0 ? '收入' : '支出'; go('rows', 'up'); break;
    case 'merchant': resetFilters(); filter.text = v; filter.type = '支出'; go('rows', 'up'); break;
    case 'detailMerchant': closeEdit(); resetFilters(); filter.text = v; go('rows', 'up'); break;
    case 'detailCat': closeEdit(); resetFilters(); filter.exactCat = v; go('rows', 'up'); break;
    case 'more': filter.limit += 60; resultList(); break;
    case 'view': { const r = rows.find(x => x.key === v); if (r) viewDetail(r); break; }
    case 'toEdit': case 'edit': { const r = rows.find(x => x.key === v); if (r) edit(r); break; }
    case 'new': edit(); break;
    case 'close': closeEdit(); break;
    case 'mask': savePrefs({ hideAmounts: !prefs.hideAmounts }); flash(prefs.hideAmounts ? '已隐藏金额' : '已显示金额'); break;
    case 'theme': savePrefs({ theme: v }); break;
    case 'invert': savePrefs({ invertColors: v === '1' }); break;
    case 'toggleEditMode':
      savePrefs({ editMode: !prefs.editMode });
      flash(prefs.editMode ? '已开启手机记账与编辑' : '已切换回纯查看模式');
      break;
    case 'refresh': online = false; link = '正在同步…'; render(); Book.refresh(); break;
    case 'scan': Book.scanCode(); break;
    case 'pick': Book.pickCode(); break;
    case 'cancel': Book.cancelPair(); break;
    case 'wipe': Book.wipe(); break;
    case 'discard':
      if (editor && !saving && confirm('放弃这笔本机修改并采用电脑当前状态？')) {
        saving = true;
        Book.save(JSON.stringify({ ...editor, action: 'discard' }));
      }
  }
});

function phoneEvent(name, payload) {
  if (name === 'state' || name === 'saved') {
    const old = state;
    const focused = document.activeElement && document.activeElement.id === 'query';
    applyState(JSON.parse(payload));
    if (name === 'saved') { saving = false; closeEdit(); flash('已保存在手机，联网后自动同步'); }
    if ((!old.snapshot && snapshot) || name === 'saved' || old.version !== state.version ||
      old.readOnly !== state.readOnly ||
      JSON.stringify(old.queue) !== JSON.stringify(state.queue) || page === 'sync' || !snapshot) {
      render();
      if (focused && $('query')) $('query').focus();
    } else status();
  } else if (name === 'online' || name === 'status') {
    online = name === 'online';
    if (online) state.last = Number(payload);
    link = online ? '已连接电脑' : payload;
    if (page === 'sync' || !snapshot) render(); else status();
  } else if (name === 'code') {
    code = payload; render();
  } else if (name === 'problem') {
    saving = false;
    if ($('submit')) $('submit').disabled = false;
    link = payload; online = false; flash(payload);
    if (!snapshot || page === 'sync') render();
  }
}

applyTheme();
render();
