'use strict';

/* ============================================================ helpers */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const prefs = {
  get(k, d) { try { const v = localStorage.getItem('pt.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('pt.' + k, JSON.stringify(v)); } catch { /* private mode */ } },
};
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const todayISO = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
const icon = (id, cls = 'i') => `<svg class="${cls}"><use href="#i-${id}"/></svg>`;

const PHONE = !!window.PT_API;   // the iPhone version: same screens, fed by phone/phone.js
async function api(path, opts = {}) {
  if (PHONE) return window.PT_API(path, opts);
  const res = await fetch(path, {
    method: opts.method || 'GET',
    headers: { 'Content-Type': 'application/json' },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let data = {};
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

/* ============================================================ state */
const VIEWS = { overview: 'Overview', returns: 'Returns', news: 'News', watchlist: 'Watchlist', accounts: 'Accounts' };
const state = {
  view: prefs.get('view', 'overview'),
  currency: prefs.get('currency', 'USD'),
  account: String(prefs.get('scope', '')),   // '' all, 'US' / 'BIST' / 'FUND' every account together, or one account id
  alloc: prefs.get('alloc', 'stocks'),
  group: prefs.get('group', 'combined'),
  sort: prefs.get('sort', { key: 'value', dir: -1 }),
  blind: prefs.get('blind', false),        // hide every amount of money; show percentages only
  watchMarket: prefs.get('watchMarket', 'US'),
  data: null,
  hist: null,
  returns: null,
  period: prefs.get('period', '1M'),
  span: prefs.get('span', 'D'),            // Overview: today, the past week or the past month
  watch: null,
  newsTab: prefs.get('newsTab', 'companies'),
  topic: prefs.get('topic', 'big'),        // News, Economy: which headlines
};
if (!VIEWS[state.view]) state.view = 'overview';
if (!NEWS_NEEDS[state.newsTab]) state.newsTab = 'companies';
if (state.sort.key === 'display_symbol') state.sort = { ...state.sort, key: 'name' };      // the lists show names now, not tickers
const accounts = () => (state.data && state.data.accounts) || [];

/* ============================================================ formatting */
const CCY_SYMBOL = { USD: '$', TRY: '₺', EUR: '€', GBP: '£', ILS: '₪' };
const MINUS = '−';
const MASK = '••••';

// Amounts of the user's money. In hide-amounts mode they are masked unless `always` (prices, form totals).
function money(v, ccy, { dp, sign = false, compact = false, always = false } = {}) {
  if (state.blind && !always) return MASK;
  if (v == null || !isFinite(v)) return '—';
  const a = Math.abs(v);
  if (dp == null) dp = a >= 1000 ? 0 : 2;
  const body = compact
    ? new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: a >= 1e6 ? 2 : 1 }).format(a)
    : new Intl.NumberFormat('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp }).format(a);
  const pre = !/[1-9]/.test(body) ? '' : v < 0 ? MINUS : sign ? '+' : '';    // no sign on something that shows as zero
  return pre + (CCY_SYMBOL[ccy] ?? ccy + ' ') + body;
}
// A share price is public market data, not the user's money, so it always shows.
const price = (v, ccy) => money(v, ccy, { dp: v == null || Math.abs(v) >= 1 ? 2 : Math.abs(v) >= 0.1 ? 4 : 6, always: true });
function pct(v, { sign = true, dp = 2 } = {}) {
  if (v == null || !isFinite(v)) return '—';
  const body = (Math.abs(v) * 100).toFixed(dp);
  return (!/[1-9]/.test(body) ? '' : v < 0 ? MINUS : sign ? '+' : '') + body + '%';
}
const tone = v => (v >= 5e-5 ? 'up' : v <= -5e-5 ? 'down' : '');      // less than 0.005% shows as 0.00%: neither up nor down
const num = (v, dp = 4) => new Intl.NumberFormat('en-US', { maximumFractionDigits: dp }).format(v);
const qty = v => (state.blind ? '••' : num(v));
const plain = (v, dp = 8) => String(+(+v).toFixed(dp));   // for form fields: "1,234" would be read back as 1.234
function toNum(v) {   // reads a typed number by the same rules as parse_num in edits.py; null when empty
  let s = String(v ?? '').trim().replace(/[ $₺]|TL/g, '');
  if (!s) return null;
  if (s.includes(',') && s.includes('.')) s = s.lastIndexOf(',') > s.lastIndexOf('.') ? s.replace(/\./g, '').replace(/,/g, '.') : s.replace(/,/g, '');
  else s = s.replace(/,/g, '.');
  return /^-?(\d+\.?\d*|\.\d+)$/.test(s) ? +s : NaN;
}
function parseISO(d) { const [y, m, dd] = d.split('-').map(Number); return new Date(y, m - 1, dd); }
const fmtDate = d => parseISO(d).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
const shortSym = s => (s || '').replace(/\.(IS|FON)$/, '');   // THYAO.IS -> THYAO, fund TI2.FON -> TI2
const ratio = (a, b) => (b && Math.abs(b) > 1e-9 ? a / b : null);

const isFund = sym => /\.FON$/.test(sym || '');
const isTR = (sym, market) => market === 'Borsa Istanbul' || /\.IS$/.test(sym || '');
const kindOf = (sym, market) => (isFund(sym) ? 'fund' : isTR(sym, market) ? 'tr' : 'us');     // picks the colour: see the tokens in style.css
const tickText = (text, kind, cls = '') => `<span class="tick ${kind} ${cls}${String(text).length > 6 ? ' long' : ''}">${esc(text)}</span>`;
// A company's logo. Its ticker stands in until the picture is there, or when there is none: see loadLogos
function logo(r, cls = '') {
  const t = r.display_symbol || shortSym(r.symbol);
  return `<span class="mark ${kindOf(r.symbol, r.market)} n${Math.min(t.length, 6)} ${cls}" data-logo="${esc(r.symbol)}" title="${esc(t)}">${esc(t)}</span>`;
}
// "Türk Hava Yollari Anonim Ortakligi" -> "Türk Hava Yollari": the legal ending says nothing here; the full name is in the tooltip
const shortName = s => String(s || '')
  .replace(/,?\s+(Inc|Incorporated|Corp|Corporation|Ltd|Limited|PLC|N\.V|S\.A)\.?$/i, '')
  .replace(/\s+(Anonim\s+([SŞ]irketi|Ortakl[iı][gğ][iı])|(T\.\s?)?A\.\s?[SŞOÖ]\.?)$/i, '')
  .replace(/\s+Sanayi(i)?(\s+ve\s+Ticaret)?$/i, '') || String(s || '');
// What a stock or fund is called in the lists. Funds of one bank share its logo and have long names, so their code comes first.
// The logo already says whose it is, so "Yapı Kredi Portföy" is left out: "YLB · Para Piyasası Fonu".
const fundName = s => String(s || '').replace(/^.+?\s(Portföy(\s+Yönetimi)?(\s+A\.Ş\.)?|A\.Ş\.)\s+(?=.{4})/, '');
const label = r => (isFund(r.symbol) ? `${shortSym(r.symbol)} · ${fundName(r.name)}` : shortName(r.name));
const stockCell = (r, sub, extra = '') =>
  `<div class="stock">${logo(r)}<div><div class="name-line"><div class="name" title="${esc(r.name)}">${esc(label(r))}</div>${extra}</div>${sub ? `<span class="nm">${esc(sub)}</span>` : ''}</div></div>`;
const wbar = (r, max) => `<span class="wbar"><i class="${kindOf(r.symbol, r.market)}" style="width:${Math.min(100, (r.weight || 0) / max * 100).toFixed(1)}%"></i></span>`;

/* ============================================================ rows: logo, name, bar, number
   Each row: { mark, name, full, sub, symbol, v (what the bar shows), fill (its colour), val, small, cls }.
   `both` puts gains to the right of a zero line and losses to the left, all on one scale. */
let grow = true;       // the bars grow in once, when a list is new or its period changes, not on every price update
function rowList(rows, { both = false, cls = '' } = {}) {
  const known = rows.map(r => r.v).filter(v => v != null);
  const lo = both ? Math.min(0, ...known) : 0, hi = Math.max(0, ...known), span = hi - lo || 1, at = v => (v - lo) / span * 100;
  return `<div class="rows ${cls}${grow ? ' grow' : ''}">${rows.map(r => `
    <div class="row ${r.cls || ''}" ${r.symbol ? `data-symbol="${esc(r.symbol)}" role="button" tabindex="0"` : ''}>
      ${r.mark || ''}<div class="row-name" title="${esc(r.full || r.name)}">${esc(r.name)}${r.sub ? `<small>${esc(r.sub)}</small>` : ''}</div>
      <div class="row-bar" aria-hidden="true">${r.v && (r.fill || tone(r.v)) ? `<i class="fill ${r.fill || tone(r.v)}" style="left:${at(Math.min(0, r.v)).toFixed(2)}%;width:${(Math.abs(r.v) / span * 100).toFixed(2)}%"></i>` : ''}${both ? `<i class="zero" style="left:${at(0).toFixed(2)}%"></i>` : ''}</div>
      <div class="row-val">${r.val}${r.small ? `<small>${r.small}</small>` : ''}</div>
    </div>`).join('')}</div>`;
}
const openRow = e => { const r = e.target.closest('.row[data-symbol]'); if (r) { e.preventDefault(); openHolding(r.dataset.symbol); } };
document.addEventListener('click', openRow);
document.addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('.row[data-symbol]')) openRow(e); });
const toned = (v, text) => `<b class="${tone(v)}">${text}</b>`;

/* ============================================================ UI bits */
function seg(el, options, value, onChange) {      // options: [value, label, what it means when the label is only a symbol]
  el.innerHTML = options.map(([v, l, t]) => `<button type="button" data-v="${esc(v)}" class="${v === value ? 'active' : ''}" aria-pressed="${v === value}"${t ? ` title="${esc(t)}" aria-label="${esc(t)}"` : ''}>${esc(l)}</button>`).join('');
  el.onclick = e => { const b = e.target.closest('button'); if (b && b.dataset.v !== value) onChange(b.dataset.v); };
}
function toast(msg) {
  const t = $('#toast'); t.textContent = msg; t.classList.add('show');
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove('show'), 2600);
}
function banner(items, kind = 'warn') {
  const el = $('#banner');
  items = [...new Set(items || [])];
  if (!items.length) { el.innerHTML = ''; return; }
  const list = items.length === 1 ? esc(items[0]) : `<ul>${items.map(i => `<li>${esc(i)}</li>`).join('')}</ul>`;
  el.innerHTML = `<div class="banner ${kind === 'error' ? 'error' : ''}">${list}</div>`;
}
function setLoading(on) {
  $('#main').classList.toggle('loading', on && !!state.data);
  $('#refreshBtn').classList.toggle('spinning', on);
}
function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function alpha(hex, a) {
  let h = hex.replace('#', '');
  if (h.length === 3) h = h.split('').map(c => c + c).join('');
  const n = parseInt(h, 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

const modal = $('#modal');
let detailSymbol = null;   // symbol whose detail is open in the modal, to redraw it when amounts are hidden/shown
function openModal(html, { wide = false } = {}) {
  detailSymbol = null;
  $('#modalBody').innerHTML = html;
  modal.classList.toggle('wide', wide);
  if (!modal.open) modal.showModal();
}
function closeModal() { if (modal.open) modal.close(); }
modal.addEventListener('click', e => {
  if (e.target === modal) closeModal();
  if (e.target.closest('[data-close]')) closeModal();
});
modal.addEventListener('close', () => { detailSymbol = null; if (detailChart) { detailChart.destroy(); detailChart = null; } });

/* ============================================================ hide amounts */
function applyBlind() {
  document.documentElement.classList.toggle('blind', state.blind);
  const b = $('#blindBtn');
  b.setAttribute('aria-pressed', String(state.blind));
  b.title = state.blind ? 'Show amounts' : 'Hide amounts (show percentages only)';
  b.setAttribute('aria-label', b.title);
  b.innerHTML = icon(state.blind ? 'eye-off' : 'eye');
}
function toggleBlind() {
  state.blind = !state.blind;
  prefs.set('blind', state.blind);
  applyBlind();
  renderCurrent();
  if (detailSymbol) openHolding(detailSymbol);
  toast(state.blind ? 'Amounts hidden: showing percentages only' : 'Amounts shown');
}
window.ptToggleBlind = toggleBlind;   // called by the Mac app's View › Hide Amounts menu item
$('#blindBtn').addEventListener('click', toggleBlind);

/* ============================================================ data loading */
async function refreshAll({ refresh = false } = {}) {
  setLoading(true);
  try {
    const q = `currency=${state.currency}&account=${state.account}`;
    state.data = await api(`/api/portfolio?${q}${refresh ? '&refresh=1' : ''}`);
    if (state.account && !MARKETS[state.account] && !accounts().some(a => String(a.id) === String(state.account))) state.account = '';
    prefs.set('scope', state.account);
    renderControls();
    const warns = [...(state.data.warnings || []), ...phoneProblems];
    if (state.view === 'watchlist') {
      state.watch = await api('/api/watchlist');
      warns.push(...(state.watch.warnings || []));
    } else if (state.view === 'returns') {
      state.returns = await api(`/api/returns?currency=${state.currency}`);
      warns.push(...(state.returns.warnings || []));
    }
    banner(warns);
    renderHead();
    checkPhone();
    loadLogos();
    if (state.view === 'overview') {
      renderOverview();
      loadMoves();
    } else if (state.view === 'returns') {
      renderReturns();
    } else if (state.view === 'watchlist') {
      renderWatchlist();
      renderLook();
      loadLook();
    } else if (state.view === 'news') {
      renderNews();
      loadNews(refresh);
    } else {
      renderAccounts();
    }
  } catch (e) {
    banner([e.message], 'error');
  } finally {
    setLoading(false);
  }
}

// The week and the month on Overview. After the page is shown: once a day they need older prices, which takes a few seconds.
let movesFailed = false;
async function loadMoves() {
  const ccy = state.currency;
  if (!state.data.holdings.length) return;
  try {
    const r = await api(`/api/returns?currency=${ccy}`);
    if (ccy !== state.currency) return;
    movesFailed = false;
    grow = state.span !== 'D' && !movesKnown();
    state.returns = r;
  } catch { movesFailed = true; }
  if (state.view === 'overview' && !$('#overviewBody').hidden) { renderStats(); renderMovers(); }
  grow = false;
}

/* Logos come once, as pictures in a style sheet: the lists only say whose logo goes where, so nothing flickers when they are redrawn */
let logos = {}, logosComing = false;
const logoSheet = document.head.appendChild(document.createElement('style'));
async function loadLogos() {
  const shown = [...state.data.holdings, ...state.data.closed, ...((state.watch && state.watch.items) || []), ...((newsData.news && newsData.news.companies) || []), ...lookRows()];
  if (logosComing || shown.every(r => r.symbol in logos)) return;
  logosComing = true;
  try {
    logos = (await api(`/api/logos?more=${lookRows().map(r => r.symbol).join(',')}`)).logos || {};
    logoSheet.textContent = Object.entries(logos).filter(([, u]) => /^data:image\/(png|jpeg);base64,[\w+/=]+$/.test(u || ''))
      .map(([s, u]) => `.mark[data-logo="${CSS.escape(s)}"]{background:#141a23 url("${u}") center/cover no-repeat;font-size:0}`).join('\n');
  } catch { /* the tickers stay; asked again with the next prices */ }
  logosComing = false;
}

function renderCurrent() {
  if (!state.data) return;
  renderHead();
  if (state.view === 'overview') renderOverview();
  else if (state.view === 'returns') renderReturns();
  else if (state.view === 'watchlist') renderWatchlist();
  else if (state.view === 'news') renderNews();
  else renderAccounts();
}

/* ============================================================ page head & controls */
// The view filter: '' (everything), 'US' or 'BIST' (that market's stocks in all accounts), 'FUND' (all funds), or one account's id.
const MARKETS = { US: 'US stocks', BIST: 'Borsa Istanbul', FUND: 'Funds' };
const inMarket = (a, m) => a.market === (m === 'FUND' ? 'BIST' : m);     // funds are kept in lira accounts
const scopeName = () => MARKETS[state.account] || (accounts().find(a => String(a.id) === String(state.account)) || {}).name || 'All accounts';
// The account a form should start on: the filtered account, else the first one in the filtered market.
const defaultAccountId = () => (MARKETS[state.account]
  ? (accounts().find(a => inMarket(a, state.account)) || accounts()[0] || {}).id
  : state.account) || (accounts()[0] || {}).id;
function setScope(v) { state.account = v; grow = true; refreshAll(); }

function renderControls() {
  const markets = new Set(accounts().map(a => a.market));
  const kinds = [['', 'All'], ...(markets.has('US') ? [['US', 'US']] : []),
    ...(markets.has('BIST') ? [['BIST', PHONE ? 'BIST' : 'Borsa Istanbul'], ['FUND', 'Funds']] : [])];
  seg($('#marketSeg'), kinds, MARKETS[state.account] || !state.account ? state.account : null, setScope);
  $('#marketSeg').dataset.both = kinds.length > 2 ? '1' : '';
  const sel = $('#accountFilter');
  sel.innerHTML = `<option value="">${MARKETS[state.account] ? 'All ' + MARKETS[state.account] + ' accounts' : 'All accounts'}</option>` +
    accounts().filter(a => !MARKETS[state.account] || inMarket(a, state.account))
      .map(a => `<option value="${a.id}">${esc(a.name)}</option>`).join('');
  sel.value = MARKETS[state.account] ? '' : state.account;
  const ccys = (state.data && state.data.currencies) || ['USD', 'TRY'];
  if (!ccys.includes(state.currency)) state.currency = ccys[0];
  const ccyName = { USD: 'Show in dollars', TRY: 'Show in lira' };
  seg($('#ccySeg'), ccys.map(c => [c, CCY_SYMBOL[c] || c, ccyName[c] || 'Show in ' + c]), state.currency, v => {
    state.currency = v; prefs.set('currency', v); refreshAll();
  });
  updateFilters();
}
function updateFilters() {
  const v = state.view;
  const scoped = v === 'overview' || v === 'returns';
  $('#marketSeg').hidden = !scoped || !$('#marketSeg').dataset.both;
  $('#accountFilter').hidden = !scoped || state.account === 'FUND' || (accounts().length < 2 && !state.account);
  $('#ccySeg').hidden = v === 'watchlist' || v === 'news';
}
$('#accountFilter').addEventListener('change', e => {
  // "All … accounts" keeps the chosen market; picking one account narrows to it
  setScope(e.target.value || (MARKETS[state.account] ? state.account : ''));
});
$('#refreshBtn').addEventListener('click', () => refreshAll({ refresh: true }));
$$('.nav button').forEach(b => b.addEventListener('click', () => showView(b.dataset.view)));

// Just the time for today's prices; older ones also say which day
function priceTime(t) {
  const clock = { hour: '2-digit', minute: '2-digit' };
  if (t.toDateString() === new Date().toDateString()) return t.toLocaleTimeString('en-US', clock);
  return t.toLocaleString('en-US', { month: 'short', day: 'numeric', ...clock });
}

function renderHead() {
  const d = state.data;
  $('#pageTitle').textContent = VIEWS[state.view];
  const upd = d && d.updated_at ? priceTime(new Date(d.updated_at * 1000)) : null;
  const bits = [];
  if (state.view === 'overview' || state.view === 'returns') {
    if (!PHONE || state.account) bits.push(esc(scopeName()));
    if (upd) bits.push('Prices ' + upd);
    if (d && d.fx && d.fx.TRY && !(PHONE && state.account)) bits.push('USD/TRY ' + d.fx.TRY.toFixed(2));
  } else if (state.view === 'watchlist') {
    const n = state.watch ? state.watch.items.length : 0;
    bits.push(`Following ${n}`);
    if (!PHONE) bits.push('Prices in each one’s own currency');
  } else if (state.view === 'news') {
    bits.push(newsTime() ? `${state.newsTab === 'markets' ? 'Prices' : 'Updated'} ${newsTime()}` : 'Companies, economy and markets');
  } else {
    const n = accounts().length;
    bits.push(`${n} ${n === 1 ? 'account' : 'accounts'}`);
  }
  $('#pageSub').innerHTML = bits.map(b => `<span>${b}</span>`).join('<span class="faint">·</span>');
  $('#updated').textContent = upd ? 'Prices updated ' + upd : '';
}

function showView(v) {
  state.view = v;
  prefs.set('view', v);
  $$('.nav button').forEach(b => b.classList.toggle('active', b.dataset.view === v));
  $$('.view').forEach(s => { s.hidden = s.id !== 'view-' + v; });
  $('#pageTitle').textContent = VIEWS[v];
  updateFilters();
  window.scrollTo(0, 0);
  grow = true;
  refreshAll();
}

// On the phone, changes need a one-time setup first (phone/phone.js)
const whenAllowed = fn => (PHONE ? window.PT_API.allow(fn) : fn());

document.addEventListener('click', e => {
  const go = e.target.closest('[data-go]');
  if (go) { closeModal(); showView(go.dataset.go); return; }
  const b = e.target.closest('[data-action]');
  if (!b) return;
  const a = b.dataset.action;
  if (a === 'add-txn') txnForm(null, { symbol: b.dataset.symbol, account_id: b.dataset.account });
  if (a === 'add-holdings') whenAllowed(() => holdingsForm(b.dataset.account, b.dataset.symbol));
  if (a === 'edit-shares') whenAllowed(() => sharesForm(b.dataset.symbol));
  if (a === 'add-account') accountForm(null);
  if (a === 'watch-fund') { state.watchMarket = 'FUND'; prefs.set('watchMarket', 'FUND'); buildWatchMarket(); showView('watchlist'); $('#watchSym').focus(); }
  if (a === 'phone') phonePanel();
});

/* ============================================================ overview */
function renderOverview() {
  const d = state.data;
  const empty = !d.has_transactions;
  $('#onboarding').hidden = !empty;
  $('#overviewBody').hidden = empty;
  $('#noFunds').hidden = true;
  if (empty) { renderOnboarding(); return; }
  if (noFunds('#noFunds')) { $('#overviewBody').hidden = true; return; }
  renderStats();
  seg($('#allocSeg'), [['stocks', 'Holdings'], ['accounts', 'Accounts'], ['markets', 'Markets']], state.alloc, v => {
    state.alloc = v; prefs.set('alloc', v); grow = true; renderOverview();
  });
  seg($('#groupSeg'), [['combined', 'Combined'], ['account', 'By account']], state.group, v => {
    state.group = v; prefs.set('group', v); renderOverview();
  });
  renderAllocation();
  renderMovers();
  renderHoldings();
  renderClosed();
  grow = false;
}

// The Funds view before there is anything in it. Returns true when it was shown.
function noFunds(el) {
  const show = state.account === 'FUND' && !state.data.holdings.length;
  $(el).hidden = !show && el === '#noFunds';
  if (show) $(el).innerHTML = `<div class="card onboard">${icon('returns', 'i big-i')}<h2>Follow your funds here</h2>
    <p>Search for a fund by its name or its code. Type your bank’s name, like <b>Yapı Kredi</b>, to see all of its funds. Prices come from TEFAS once a day.</p>
    <div class="steps"><button class="btn primary" data-action="add-holdings">${icon('plus')}Add a fund</button>
      <button class="btn" data-action="watch-fund">${icon('watch')}Just watch one</button></div></div>`;
  return show;
}

function renderOnboarding() {
  const has = accounts().length > 0;
  if (PHONE) {
    $('#onboarding').innerHTML = `<div class="card onboard">${icon('overview', 'i big-i')}<h2>No holdings yet</h2>
      <p>Add your holdings in the Mac app, then send them again from Accounts › iPhone.</p></div>`;
    return;
  }
  $('#onboarding').innerHTML = `
    <div class="card onboard">
      ${icon(has ? 'overview' : 'accounts', 'i big-i')}
      <h2>${has ? 'Now add your holdings' : 'All your stock accounts in one place'}</h2>
      <p>${has
        ? 'Type in what each account holds today: the stock, number of shares and your average cost. Prices for US stocks, Borsa Istanbul and Turkish funds update automatically.'
        : 'Start by adding your brokerage accounts, in the US and on Borsa Istanbul. Then type in what each one holds. Prices update automatically, and everything stays on this Mac.'}</p>
      <div class="steps">
        ${has ? `<button class="btn primary" data-action="add-holdings">${icon('plus')}Add holdings</button>`
              : `<button class="btn primary" data-action="add-account">${icon('plus')}Add your first account</button>`}
        <button class="btn" data-go="watchlist">${icon('watch')}Start a watchlist</button>
      </div>
      <p class="faint" style="margin:22px auto 0;font-size:12.5px">The ${icon('eye')} button at the top hides every amount and shows only percentages.</p>
    </div>`;
}

/* ---------- today, the past week, the past month: the panel and the list under it always show the same one */
const SPANS = [['D', 'Today', 'Today'], ['1W', 'Week', 'Past week'], ['1M', 'Month', 'Past month']];
const movesKnown = () => !!(state.returns && state.returns.symbols && state.returns.currency === state.currency);
// How much holdings moved together, and what that comes to in money: [{ value, pct }] as they are held now
function together(rows) {
  const known = rows.filter(r => r.pct != null && r.value > 0);
  const now = known.reduce((s, r) => s + r.value, 0), then = known.reduce((s, r) => s + r.value / (1 + r.pct), 0);
  return known.length ? { pct: now / then - 1, amount: now - then } : { pct: null, amount: null };
}
function moveOf(h, span) {
  if (span === 'D') return { pct: h.day_change_pct, amount: h.day_change };
  const p = movesKnown() ? (state.returns.symbols[h.symbol] || {})[span] ?? null : null;
  return { pct: p, amount: p == null ? null : h.value - h.value / (1 + p) };
}
function moveOfAll(span) {
  const s = state.data.summary;
  return span === 'D' ? { pct: s.day_change_pct, amount: s.day_change } : together(state.data.holdings.map(h => ({ value: h.value, pct: moveOf(h, span).pct })));
}
function setSpan(v) {
  if (v === state.span) return;
  state.span = v; prefs.set('span', v); grow = true;
  const keys = $(':is(#stats, #spanSeg) :focus-visible'), box = keys && keys.closest('#stats, #spanSeg').id;    // chosen with the keyboard: stay there
  renderStats(); renderMovers(); grow = false;
  if (box) $(`#${box} [data-v="${v}"]`).focus({ preventScroll: true });
}
$('#stats').addEventListener('click', e => { const b = e.target.closest('[data-v]'); if (b) setSpan(b.dataset.v); });
const MONEY_NAME = { USD: 'dollars', TRY: 'lira' };

function renderStats() {
  const s = state.data.summary, c = state.currency, B = state.blind;
  if (!SPANS.some(x => x[0] === state.span)) state.span = 'D';
  const span = state.span, waiting = span !== 'D' && !movesKnown();
  const fromSales = s.sold_cost > 1e-9 ? s.realized / s.sold_cost : null;
  const moved = state.data.holdings.map(h => ({ ...moveOf(h, span), h })).filter(m => tone(m.pct));
  const up = moved.filter(m => m.pct > 0).length, down = moved.length - up;
  const most = moved.reduce((a, m) => (!a || Math.abs(m.amount) > Math.abs(a.amount) ? m : a), null);
  const say = waiting ? (movesFailed ? 'Couldn’t get the older prices. Tap ↻ to try again.' : 'Getting the older prices…')
    : !moved.length ? (span === 'D' ? 'No price changes yet today.' : 'There is no price that far back for what you hold.')
    : `${moved.length > 1 ? (up && down ? `${up} went up and ${down} went down. ` : `All ${moved.length} that moved went ${up ? 'up' : 'down'}. `) : ''}` +
      `${esc(isFund(most.h.symbol) ? shortSym(most.h.symbol) : shortName(most.h.name))} moved you the most: ${B ? toned(most.pct, pct(most.pct)) : toned(most.amount, money(most.amount, c, { sign: true, dp: 0 }))}.`;
  const since = span === 'D' ? 'Since the previous close.' : waiting ? '' : `Since ${fmtDate(state.returns.starts[span])}, in ${MONEY_NAME[c] || c}, for what you hold now.`;
  const extra = [s.sold_cost > 1e-9 && 'sales', s.dividends > 1e-9 && 'dividends'].filter(Boolean);
  const extras = extra.length ? 'with ' + andList(extra) : '';
  const fig = (label, value, v, more) => `<div class="fig"><dt>${label}</dt><dd class="${v == null ? '' : tone(v)}">${value}</dd><span class="more">${more}</span></div>`;
  const figs = B ? [
    fig('Profit on what you hold', pct(s.unrealized_pct), s.unrealized_pct, 'since you bought'),
    fig('Profit from sales', fromSales == null ? '—' : pct(fromSales), fromSales, fromSales == null ? 'no sales yet' : 'on what you sold'),
    fig('All-time profit', pct(s.total_pct), s.total_pct, extras || 'since you bought'),
  ] : [
    fig('Total value', money(s.value, c, { dp: 0 }), null, `invested ${money(s.cost, c, { dp: 0 })}`),
    fig('Profit on what you hold', money(s.unrealized, c, { sign: true, dp: 0 }), s.unrealized, pct(s.unrealized_pct)),
    fig('All-time profit', money(s.total_pl, c, { sign: true, dp: 0 }), s.total_pl, `${pct(s.total_pct)} ${extras}`),
  ];
  $('#stats').innerHTML = `
    <div>
      <div class="spans" role="group" aria-label="Period">${SPANS.map(([v, , name]) => {
        const m = moveOfAll(v);
        return `<button type="button" data-v="${v}" class="${v === span ? 'active' : ''}" aria-pressed="${v === span}"><span>${name}</span>
          <b class="${tone(m.pct)}">${pct(m.pct, { dp: Math.abs(m.pct) >= 0.0995 ? 1 : 2 })}</b>${B ? '' : `<small class="${tone(m.pct)}">${m.amount == null ? '' : money(m.amount, c, { sign: true, dp: 0 })}</small>`}</button>`;
      }).join('')}</div>
      <p class="band-say">${say}</p>
      <p class="band-foot">${since}</p>
    </div>
    <dl class="figs">${figs.join('')}</dl>`;
}

/* ---------- allocation: the markets in one bar, then every holding, largest first */
function renderAllocation() {
  const d = state.data, c = state.currency;
  let rows = [], top = '', foot = '';
  if (state.alloc === 'stocks') {
    rows = d.holdings.map(h => ({ mark: logo(h), name: label(h), full: h.name, symbol: h.symbol, fill: kindOf(h.symbol, h.market), weight: h.weight, value: h.value }));
    const parts = [['us', 'US'], ['tr', PHONE ? 'BIST' : 'Borsa Istanbul'], ['fund', 'Funds']].map(([k, name]) => [k, name, rows.reduce((s, r) => s + (r.fill === k ? r.weight : 0), 0)]).filter(p => p[2] > 0);
    if (parts.length > 1) top = `<div class="stack" aria-hidden="true">${parts.map(([k, , w]) => `<i class="${k}" style="flex:${w.toFixed(5)}"></i>`).join('')}</div>
      <div class="stack-legend">${parts.map(([k, name, w]) => `<span><i class="${k}"></i>${name} <b>${pct(w, { sign: false, dp: 1 })}</b></span>`).join('')}</div>`;
  } else if (state.alloc === 'accounts') {
    const mkt = MARKETS[state.account] ? state.account : null;   // a market view shows just that market's accounts
    const own = id => d.positions.reduce((s, p) => s + (p.account_id === id ? p.value : 0), 0);
    const list = d.by_account.map(a => (mkt ? { ...a, value: own(a.id) } : a)).filter(a => a.value > 0);
    const total = list.reduce((s, a) => s + a.value, 0);
    rows = list.map(a => ({ mark: marketTick(a.market), name: a.name, fill: a.market === 'BIST' ? 'tr' : 'us', weight: mkt ? ratio(a.value, total) || 0 : a.weight, value: a.value }));
    if (state.account && !mkt) foot = 'Shows all accounts, whatever the account filter is set to.';
  } else {
    rows = d.by_market.map(m => {
      const k = m.name === 'Funds' ? 'FUND' : m.name === 'Borsa Istanbul' ? 'BIST' : 'US';
      return { mark: marketTick(k), name: MARKETS[k], fill: { FUND: 'fund', BIST: 'tr', US: 'us' }[k], weight: m.weight, value: m.value };
    });
  }
  rows.sort((a, b) => b.weight - a.weight);   // every row is listed, smallest included: no "Other" group
  $('#allocList').innerHTML = rows.length ? top + rowList(rows.map(r => ({ ...r, v: r.weight,
    val: `<b>${pct(r.weight, { sign: false, dp: 1 })}</b>`, small: state.blind ? '' : money(r.value, c, { compact: r.value >= 1e6 }) })), { cls: state.alloc === 'stocks' ? '' : 'chips' }) +
    (foot ? `<div class="rows-foot">${foot}</div>` : '') : '<div class="muted">Nothing to show.</div>';
}
const marketTick = m => tickText({ FUND: 'Funds', BIST: 'BIST', US: 'US' }[m], { FUND: 'fund', BIST: 'tr', US: 'us' }[m]);

/* ---------- how each one moved, best first */
function renderMovers() {
  const c = state.currency, day = state.span === 'D';
  seg($('#spanSeg'), SPANS, state.span, setSpan);
  const list = state.data.holdings.map(h => ({ h, m: moveOf(h, state.span) })).sort((a, b) => (b.m.pct ?? -Infinity) - (a.m.pct ?? -Infinity));
  $('#movers').innerHTML = rowList(list.map(({ h, m }) => ({
    mark: logo(h), name: label(h), full: h.name, symbol: h.symbol, v: m.pct,
    val: toned(m.pct, pct(m.pct)), small: state.blind || m.amount == null ? '' : money(m.amount, c, { sign: true, dp: day ? undefined : 0 }),
  })), { both: true });
}

/* ---------- holdings table */
function maxWeight() { return Math.max(...state.data.holdings.map(h => h.weight), 0.0001); }

function holdingCols() {
  const c = state.currency, B = state.blind, mw = maxWeight();
  if (PHONE) return [
    { key: 'name', label: 'Stock', l: true, render: r => stockCell(r, price(r.price, r.currency)) },
    { key: 'value', label: B ? 'Share' : 'Value', render: r => (B ? '' : `<div class="cm">${money(r.value, c, { dp: 0 })}</div>`) +
        `<div class="${B ? 'cm' : 'cs'}">${pct(r.weight, { sign: false, dp: 1 })}</div>` },
    { key: B ? 'unrealized_pct' : 'unrealized', label: 'Profit', render: r => `<div class="cm ${tone(r.unrealized_pct)}">${pct(r.unrealized_pct)}</div>` +
        (B ? '' : `<div class="cs ${tone(r.unrealized)}">${money(r.unrealized, c, { sign: true, dp: 0 })}</div>`) },
  ];
  const cols = [
    { key: 'name', label: 'Stock', l: true, render: r => stockCell(r,
        state.group === 'combined' && r.accounts && r.accounts.length > 1 ? `in ${r.accounts.length} accounts` : '') },
  ];
  if (state.group === 'account') cols.push({ key: 'account', label: 'Account', l: true, render: r => `<span class="muted">${esc(r.account)}</span>` });
  cols.push(
    { key: 'day_change_pct', label: 'Price', render: r => `<div class="cm">${price(r.price, r.currency)}</div><div class="cs ${tone(r.day_change_pct)}">${pct(r.day_change_pct)} today</div>` },
    B ? { key: 'avg_cost', label: 'Avg cost', render: r => `<div class="cm">${price(r.avg_cost, r.currency)}</div><div class="cs">per share</div>` }
      : { key: 'shares', label: 'Position', render: r => `<div class="cm">${num(r.shares)} ${r.shares === 1 ? 'share' : 'shares'}</div><div class="cs">avg ${price(r.avg_cost, r.currency)}</div>` },
    { key: 'value', label: B ? 'Share' : 'Value', render: r => B
        ? `<div class="cm">${pct(r.weight, { sign: false, dp: 1 })}</div><div class="cs">${wbar(r, mw)}</div>`
        : `<div class="cm">${money(r.value, c)}</div><div class="cs">${wbar(r, mw)}${pct(r.weight, { sign: false, dp: 1 })}</div>` },
    { key: B ? 'unrealized_pct' : 'unrealized', label: 'Profit / loss', render: r => {
        const sub = [];
        if (!B) sub.push(`<span class="${tone(r.unrealized)}">${money(r.unrealized, c, { sign: true })}</span>`);
        if (r.currency !== c) sub.push(`<span title="Return measured in ${esc(r.currency)}, the currency the stock trades in">${pct(r.native_return_pct)} in ${esc(r.currency)}</span>`);
        return `<div class="cm ${tone(r.unrealized_pct)}">${pct(r.unrealized_pct)}</div>${sub.length ? `<div class="cs">${sub.join(' · ')}</div>` : ''}`;
      } },
  );
  return cols;
}

function sortRows(rows) {
  const { key, dir } = state.sort;
  return [...rows].sort((a, b) => {
    const x = a[key], y = b[key];
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir;
  });
}

function renderHoldings() {
  const d = state.data, c = state.currency, s = d.summary, B = state.blind;
  const cols = holdingCols();
  const rows = sortRows(state.group === 'combined' ? d.holdings : d.positions);
  const head = cols.map(col => `<th class="sortable ${col.l ? 'l' : ''} ${state.sort.key === col.key ? 'sorted' + (state.sort.dir > 0 ? ' asc' : '') : ''}" data-key="${col.key}">${col.label}</th>`).join('');
  const body = rows.map(r => `<tr class="click" data-symbol="${esc(r.symbol)}">${cols.map(col => `<td class="${col.l ? 'l' : ''}">${col.render(r)}</td>`).join('')}</tr>`).join('');
  const footCells = cols.map((col, i) => {
    if (i === 0) return `<td class="l">Total · ${rows.length} ${rows.length === 1 ? 'position' : 'positions'}</td>`;
    if (col.key === 'value') return `<td>${B ? '100%' : money(s.value, c)}</td>`;
    if (col.key === 'unrealized' || col.key === 'unrealized_pct') return `<td><div class="cm ${tone(s.unrealized_pct)}">${pct(s.unrealized_pct)}</div>${B ? '' : `<div class="cs ${tone(s.unrealized)}">${money(s.unrealized, c, { sign: true })}</div>`}</td>`;
    if (col.key === 'day_change_pct') return `<td><div class="cs ${tone(s.day_change_pct)}">${pct(s.day_change_pct)} today</div></td>`;
    return `<td class="${col.l ? 'l' : ''}"></td>`;
  }).join('');
  const t = $('#holdingsTable');
  t.innerHTML = `<thead><tr>${head}</tr></thead><tbody>${body}</tbody><tfoot><tr>${footCells}</tr></tfoot>`;
  t.querySelectorAll('th.sortable').forEach(th => th.addEventListener('click', () => {
    const k = th.dataset.key;
    state.sort = state.sort.key === k ? { key: k, dir: -state.sort.dir } : { key: k, dir: ['name', 'account'].includes(k) ? 1 : -1 };
    prefs.set('sort', state.sort);
    renderHoldings();
  }));
  t.querySelectorAll('tbody tr').forEach(tr => tr.addEventListener('click', () => openHolding(tr.dataset.symbol)));
}

function renderClosed() {
  const d = state.data, c = state.currency, B = state.blind;
  $('#closedCard').hidden = !d.closed.length;
  if (!d.closed.length) return;
  $('#closedTable').innerHTML = `
    <thead><tr><th class="l">Stock</th><th>Profit from sales</th>${B ? '' : '<th>Dividends</th>'}<th>All-time profit</th></tr></thead>
    <tbody>${d.closed.map(r => `<tr class="click" data-symbol="${esc(r.symbol)}">
      <td class="l">${stockCell(r)}</td>
      <td>${B ? `<div class="cm ${tone(r.realized_pct)}">${pct(r.realized_pct)}</div>`
              : `<div class="cm ${tone(r.realized)}">${money(r.realized, c, { sign: true })}</div><div class="cs ${tone(r.realized_pct)}">${pct(r.realized_pct)}</div>`}</td>
      ${B ? '' : `<td>${money(r.dividends, c)}</td>`}
      <td>${B ? `<div class="cm ${tone(r.total_pct)}">${pct(r.total_pct)}</div>`
              : `<div class="cm ${tone(r.total_pl)}">${money(r.total_pl, c, { sign: true })}</div><div class="cs ${tone(r.total_pct)}">${pct(r.total_pct)}</div>`}</td>
    </tr>`).join('')}</tbody>`;
  $$('#closedTable tbody tr').forEach(tr => tr.addEventListener('click', () => openHolding(tr.dataset.symbol)));
}

/* ============================================================ returns: how everything moved, and against what */
const PERIODS = [['1W', '1W'], ['1M', '1M'], ['3M', '3M'], ['YTD', 'This year'], ['1Y', '1Y']];
const andList = a => (a.length < 2 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1]);

function renderReturns() {
  const el = $('#returnsBody'), d = state.data, R = state.returns;
  if (noFunds('#returnsBody')) return;
  if (!d.holdings.length || !R || !R.symbols) {
    el.innerHTML = `<div class="card"><div class="empty">${icon('returns', 'i big-i')}<h3>${d.holdings.length ? 'Coming with the next price update' : 'Nothing to compare yet'}</h3>
      <div>${d.holdings.length ? 'Check back in a few minutes.' : 'Add what you hold, and this page shows how each one has moved and how that compares with gold, the dollar and the market.'}</div></div></div>`;
    return;
  }
  if (!PERIODS.some(p => p[0] === state.period)) state.period = '1M';
  const p = state.period, since = fmtDate(R.starts[p]);
  const items = d.holdings.map(h => ({ ...h, pct: (R.symbols[h.symbol] || {})[p] ?? null }))
    .sort((a, b) => (b.pct ?? -Infinity) - (a.pct ?? -Infinity));
  const missing = items.filter(h => h.pct == null);
  const mine = together(items).pct;            // as if today's holdings had been held all along
  const you = { '': 'Your portfolio', US: 'Your US stocks', BIST: 'Your BIST stocks', FUND: 'Your funds' }[state.account] || scopeName();
  const others = R.compare.map(x => ({ name: x.name, pct: x.returns[p] ?? null, cls: 'other' })).filter(x => x.pct != null);
  const the = n => ({ Gold: 'gold', 'US dollar': 'the US dollar' }[n] || 'the ' + n);
  const near = x => Math.abs(x.pct - mine) < 0.0005;
  const ahead = others.filter(x => !near(x) && x.pct < mine).map(x => the(x.name)), behind = others.filter(x => !near(x) && x.pct > mine).map(x => the(x.name));
  const whole = s => s.replace(/(BIST|S&P) (?=\d)/g, '$1\u00a0');      // keeps an index's name on one line
  const verdict = mine == null ? 'There is no price that far back for what you hold.'
    : ahead.length && behind.length ? `Did better than ${andList(ahead)}, but not as well as ${andList(behind)}.`
    : ahead.length ? `Did better than ${andList(ahead)}.` : behind.length ? `Didn’t do as well as ${andList(behind)}.` : 'About the same as the others.';
  const compare = [{ name: you, pct: mine, cls: 'you' }, ...others].sort((a, b) => (b.pct ?? -Infinity) - (a.pct ?? -Infinity));
  el.innerHTML = `
    <section class="band compare" aria-label="Summary">
      <div>
        <div class="band-label">${esc(you)}</div>
        <div class="band-big"><span class="${tone(mine)}">${pct(mine, { dp: 1 })}</span></div>
        <p class="band-say">${esc(whole(verdict))}</p>
        <div class="seg" id="periodSeg" role="group" aria-label="Period"></div>
      </div>
      <div>
        ${rowList(compare.map(r => ({ name: r.name, v: r.pct, cls: r.cls, val: `<b>${pct(r.pct, { dp: 1 })}</b>` })), { both: true })}
        <p class="band-foot">Price change since ${since}, in ${esc(MONEY_NAME[R.currency] || R.currency)}, for what you hold now. Dividends aren’t counted.</p>
      </div>
    </section>
    <div class="card">
      <div class="card-head"><h2>Best to worst</h2></div>
      ${rowList(items.map(h => ({ mark: logo(h), name: label(h), full: h.name, symbol: h.symbol, v: h.pct, val: toned(h.pct, pct(h.pct, { dp: 1 })) })), { both: true, cls: 'wide' })}
      ${missing.length ? `<div class="rows-foot">No price on ${since} for ${esc(andList(missing.map(h => (isFund(h.symbol) ? shortSym(h.symbol) : shortName(h.name)))))}, so ${missing.length === 1 ? 'it isn’t' : 'they aren’t'} counted in the total.</div>` : ''}
    </div>`;
  grow = false;
  seg($('#periodSeg'), PERIODS, p, v => { state.period = v; prefs.set('period', v); grow = true; renderReturns(); });
}

/* ---------- charts */
let detailChart = null;
const crosshair = {
  id: 'crosshair',
  afterDatasetsDraw(chart) {
    const act = chart.tooltip && chart.tooltip.getActiveElements();
    if (!act || !act.length) return;
    const x = act[0].element.x, { top, bottom } = chart.chartArea, ctx = chart.ctx;
    ctx.save(); ctx.strokeStyle = cssVar('--axis'); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, bottom); ctx.stroke(); ctx.restore();
  },
};
function chartBase() {
  if (window.Chart) {
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.font.size = 11;
    Chart.defaults.color = cssVar('--ink-3');
  }
}
function tickDate(label, spanDays) {
  const d = parseISO(label);
  return spanDays > 200
    ? d.toLocaleDateString('en-US', { month: 'short', year: '2-digit' }).replace(' ', " '")
    : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}
function tooltipStyle() {
  return {
    backgroundColor: cssVar('--surface'), titleColor: cssVar('--ink'), bodyColor: cssVar('--ink'), footerColor: cssVar('--ink-2'),
    borderColor: cssVar('--border'), borderWidth: 1, padding: 10, cornerRadius: 10, boxPadding: 4,
    usePointStyle: true, titleFont: { weight: '600' }, footerFont: { weight: '500' },
  };
}
// vertical wash under a line: the series colour fading to transparent
const wash = hex => ctx => {
  const a = ctx.chart.chartArea;
  if (!a) return alpha(hex, 0.08);
  const g = ctx.chart.ctx.createLinearGradient(0, a.top, 0, a.bottom);
  g.addColorStop(0, alpha(hex, 0.22));
  g.addColorStop(1, alpha(hex, 0));
  return g;
};

/* ============================================================ stock detail (holding or watchlist) */
let entriesOpen = false;
async function openHolding(symbol) {
  const d0 = state.data || { holdings: [], closed: [] };
  const row = d0.holdings.find(h => h.symbol === symbol) || d0.closed.find(h => h.symbol === symbol);
  const B = state.blind;
  if (!modal.open || detailSymbol !== symbol) {
    openModal(`<div class="modal-head"><h2>${esc(shortSym(symbol))}</h2><button class="close-x" data-close aria-label="Close">×</button></div>
               <div class="modal-body muted">Loading…</div>`, { wide: true });
  }
  detailSymbol = symbol;
  let d;
  try { d = await api(`/api/symbol?symbol=${encodeURIComponent(symbol)}&currency=${state.currency}`); }
  catch (e) { const mb = $('#modalBody .modal-body'); if (mb) mb.textContent = e.message; return; }
  if (detailSymbol !== symbol) return;
  if (detailChart) { detailChart.destroy(); detailChart = null; }
  const c = state.currency, nc = d.currency;
  const owned = d.transactions.length > 0;
  const stat = (label, v) => `<div><div class="label">${label}</div><div class="v">${v}</div></div>`;
  let stats = '';
  if (owned && row) {
    const realizedPct = row.realized_pct;
    stats = (B ? [
      stat('Average cost', price(row.avg_cost, nc)),
      stat('Share of portfolio', row.shares > 0 ? pct(row.weight, { sign: false, dp: 1 }) : '—'),
      stat('Profit', `<span class="${tone(row.unrealized_pct)}">${pct(row.unrealized_pct)}</span>`),
      stat(`Profit in ${esc(nc)}`, `<span class="${tone(row.native_return_pct)}">${pct(row.native_return_pct)}</span>`),
      stat('Profit from sales', `<span class="${tone(realizedPct)}">${pct(realizedPct)}</span>`),
      stat('All-time profit', `<span class="${tone(row.total_pct)}">${pct(row.total_pct)}</span>`),
    ] : [
      stat('Shares', num(row.shares)),
      stat('Average cost', price(row.avg_cost, nc)),
      stat('Value', money(row.value, c)),
      stat('Share of portfolio', row.shares > 0 ? pct(row.weight, { sign: false, dp: 1 }) : '—'),
      stat('Profit', `<span class="${tone(row.unrealized)}">${money(row.unrealized, c, { sign: true })} <small>${pct(row.unrealized_pct)}</small></span>`),
      nc !== c ? stat(`Profit in ${esc(nc)}`, `<span class="${tone(row.native_return_pct)}">${pct(row.native_return_pct)}</span>`)
        : stat('All-time profit', `<span class="${tone(row.total_pl)}">${money(row.total_pl, c, { sign: true })}</span>`),
      stat('Profit from sales', `<span class="${tone(row.realized)}">${money(row.realized, c, { sign: true })}</span>`),
      stat('Dividends', money(row.dividends, c)),
    ]).join('');
  } else {
    const hc = d.history.closes, hd = d.history.dates;
    const yearAgo = new Date(); yearAgo.setFullYear(yearAgo.getFullYear() - 1);
    const from = yearAgo.toISOString().slice(0, 10);
    const year = hc.filter((_, i) => hd[i] >= from);
    const first = year.length ? year[0] : null;
    stats = [
      stat('1 year', `<span class="${tone(d.price - first)}">${pct(ratio(d.price - first, first))}</span>`),
      stat('52-week low', year.length ? price(Math.min(...year, d.price ?? Infinity), nc) : '—'),
      stat('52-week high', year.length ? price(Math.max(...year, d.price ?? -Infinity), nc) : '—'),
    ].join('');
  }
  const splits = d.splits.filter(s => d.transactions.some(t => t.date < s.date));
  const splitNote = splits.length ? `<div class="note" style="margin-top:12px">Splits / bonus issues: ${splits.map(s => `${fmtDate(s.date)} (×${num(s.ratio)})`).join(', ')}. Earlier trades are converted to today's share count automatically, shown as <i>adjusted</i> below.</div>` : '';
  const txRows = d.transactions.map(t => {
    const adj = t.type !== 'DIVIDEND' && Math.abs(t.adj_shares - t.shares) > 1e-9;
    return `<tr>
      <td class="l">${fmtDate(t.date)}</td>
      <td class="l">${esc(t.account_name)}</td>
      <td class="l"><span class="badge">${{ BUY: 'Bought', SELL: 'Sold', DIVIDEND: 'Dividend' }[t.type]}</span></td>
      <td>${t.type === 'DIVIDEND' ? '' : qty(t.shares) + (adj && !B ? `<div class="cs">adj. ${num(t.adj_shares)}</div>` : '')}</td>
      <td>${t.type === 'DIVIDEND' ? '' : price(t.price, nc) + (adj ? `<div class="cs">adj. ${price(t.adj_price, nc)}</div>` : '')}</td>
      <td>${t.type === 'DIVIDEND' ? money(t.amount, nc) : (t.fees ? money(t.fees, nc, { dp: 2 }) : '—')}</td>
      <td class="l faint">${esc(t.notes)}</td>
      <td><span class="row-actions"><button class="link-btn" data-edit="${t.id}">Edit</button><button class="link-btn danger" data-del="${t.id}">Delete</button></span></td>
    </tr>`;
  }).join('');
  const preferAcct = (accounts().find(a => a.market === (isTR(symbol) || isFund(symbol) ? 'BIST' : 'US')) || {}).id || '';
  $('#modalBody').innerHTML = `
    <div class="modal-head">
      <div class="stock">${logo(d, 'lg')}
        <div><h2 title="${esc(d.name)}">${esc(shortName(d.name))}</h2><span id="verdictHere"></span>
        <div class="sub">${esc(d.display_symbol)} · ${esc(d.exchange)} · prices in ${esc(nc)}${row && row.accounts ? ' · ' + esc(row.accounts.join(', ')) : ''}</div></div></div>
      <button class="close-x" data-close aria-label="Close">×</button>
    </div>
    <div class="modal-body">
      <div class="px">
        <div><b>${price(d.price, nc)}</b><span class="today ${tone(d.price - d.prev_close)}">${pct(ratio(d.price - d.prev_close, d.prev_close))} today</span></div>
        <div class="right"><div class="legend" id="costLegend" hidden><span><i class="sw"></i>Your average cost</span></div>
          <div class="seg small" id="rangeSeg" role="group" aria-label="Chart period"></div></div>
      </div>
      <div class="chart-box"><canvas id="detailChart"></canvas></div>
      <div class="stats-grid">${stats}</div>
      ${splitNote}
      <section id="companyPart"></section>
      ${owned ? `<details class="entries" ${entriesOpen ? 'open' : ''}><summary>What you entered (${d.transactions.length})</summary>
      <div class="table-wrap"><table class="data">
        <thead><tr><th class="l">Date</th><th class="l">Account</th><th class="l">Type</th><th>Shares</th><th>Price</th><th>Fees / amount</th><th class="l">Notes</th><th></th></tr></thead>
        <tbody>${txRows}</tbody></table></div>
      <button class="link-btn" data-action="add-txn" data-symbol="${esc(d.symbol)}" data-account="${d.transactions[0].account_id}">Add a dividend, purchase or sale</button></details>` : ''}
    </div>
    <div class="modal-foot">
      ${owned
        ? (row && row.shares > 0 ? `<button class="btn" data-action="edit-shares" data-symbol="${esc(d.symbol)}">Edit shares</button>` : '')
        : `${d.watched === false ? `<button class="btn" data-watch="${esc(d.symbol)}">${icon('watch')}Add to watchlist</button>`
          : `<button class="link-btn danger" data-unwatch="${esc(d.symbol)}">Remove from watchlist</button>`}<span class="spacer"></span>
           <button class="btn" data-action="add-holdings" data-symbol="${esc(d.symbol)}" data-account="${preferAcct}">${icon('plus')}Add to holdings</button>`}
      <button class="btn primary" data-close>Done</button>
    </div>`;
  const entries = $('#modalBody .entries');
  if (entries) entries.addEventListener('toggle', () => { entriesOpen = entries.open; });
  const byId = Object.fromEntries(d.transactions.map(t => [t.id, t]));
  $$('#modalBody [data-edit]').forEach(b => b.addEventListener('click', () => txnForm(byId[b.dataset.edit])));
  $$('#modalBody [data-del]').forEach(b => b.addEventListener('click', () => deleteTxn(byId[b.dataset.del], () => openHolding(symbol))));
  $$('#modalBody [data-unwatch]').forEach(b => b.addEventListener('click', () => whenAllowed(() => { closeModal(); unwatch(b.dataset.unwatch); })));
  $$('#modalBody [data-watch]').forEach(b => b.addEventListener('click', () => whenAllowed(async () => {
    b.disabled = true;
    try {
      const r = await api('/api/watchlist', { method: 'POST', body: { symbol, market: isTR(symbol) ? 'BIST' : 'US' } });
      if (!r.pending) toast(`Watching ${shortName(d.name)}`);
      if (detailSymbol === symbol) openHolding(symbol);
      refreshAll();
    } catch (e) { b.disabled = false; alert(e.message); }
  })));
  renderDetailChart(d, row && row.shares > 0 ? row.avg_cost : null);
  loadCompany(d);
}

function renderDetailChart(d, cost) {
  if (detailChart) { detailChart.destroy(); detailChart = null; }
  if (!window.Chart || !d.history.dates.length) return;
  chartBase();
  const all = d.history.dates, nc = d.currency;
  const ago = months => { const x = new Date(); x.setMonth(x.getMonth() - months); return x.toISOString().slice(0, 10); };
  // Only periods shorter than the saved history are offered
  const ranges = [['3M', '3M', 3], ['1Y', '1Y', 12]].filter(r => all[0] < ago(r[2] + 1));
  const range = ranges.find(r => r[0] === prefs.get('range', '1Y'));
  seg($('#rangeSeg'), [...ranges, ['ALL', 'All']], range ? range[0] : 'ALL', v => { prefs.set('range', v); renderDetailChart(d, cost); });
  $('#rangeSeg').hidden = !ranges.length;
  const first = range ? Math.max(0, all.findIndex(x => x >= ago(range[2]))) : 0;
  const dates = all.slice(first), closes = d.history.closes.slice(first);
  // Your average cost as a line: above it is profit. Left out when it is far from the prices shown, as it would squash them.
  const known = closes.filter(v => v != null), lo = Math.min(...known), hi = Math.max(...known), room = (hi - lo) * 0.35;
  const showCost = cost != null && cost > lo - room && cost < hi + room;
  $('#costLegend').hidden = !showCost;
  const span = (parseISO(dates[dates.length - 1]) - parseISO(dates[0])) / 864e5;
  const s1 = cssVar('--s1');
  detailChart = new Chart($('#detailChart'), {
    type: 'line',
    data: {
      labels: dates,
      datasets: [
        { label: 'Price', data: closes, borderColor: s1, backgroundColor: wash(s1), fill: 'start', borderWidth: 2, pointRadius: 0, pointHoverRadius: 3, tension: 0 },
        ...(showCost ? [{ label: 'Your average cost', data: dates.map(() => cost), borderColor: cssVar('--ink-3'), borderWidth: 1.5, borderDash: [5, 4], pointRadius: 0, pointHoverRadius: 0 }] : []),
      ],
    },
    options: {
      animation: false, responsive: true, maintainAspectRatio: false, spanGaps: true,
      interaction: { mode: 'index', intersect: false },
      scales: {
        x: { grid: { display: false }, border: { color: cssVar('--axis') },
             ticks: { maxTicksLimit: PHONE ? 4 : 7, maxRotation: 0, autoSkipPadding: 16, callback(v) { return tickDate(this.getLabelForValue(v), span); } } },
        y: { position: 'right', grid: { color: cssVar('--line') }, border: { display: false },
             ticks: { maxTicksLimit: 5, padding: 8, callback: v => money(v, nc, { compact: v >= 10000, dp: v === 0 ? 0 : v < 0.1 ? 5 : v < 1 ? 3 : v < 10 ? 2 : 0, always: true }) } },
      },
      plugins: {
        legend: { display: false },
        tooltip: { ...tooltipStyle(), filter: it => it.raw != null, callbacks: {
          title: items => fmtDate(items[0].label),
          label: it => ` ${it.dataset.label}: ${price(it.raw, nc)}`,
        } },
      },
    },
    plugins: [crosshair],
  });
}

/* ============================================================ watchlist */
function buildWatchMarket() {
  seg($('#watchMarket'), [['US', 'US'], ['BIST', PHONE ? 'BIST' : 'Borsa Istanbul'], ['FUND', 'Funds']], state.watchMarket, v => {
    state.watchMarket = v; prefs.set('watchMarket', v); buildWatchMarket();
    $('#watchSym').focus();
  });
  if (state.watchMarket !== 'US') loadFunds();
  const eg = { US: 'stock', BIST: 'stock', FUND: 'fund' }[state.watchMarket], ex = { US: 'NVDA', BIST: 'ASELS', FUND: 'YLB' }[state.watchMarket];
  $('#watchSym').placeholder = `Add a ${eg}${PHONE ? '' : ' to watch'}, e.g. ${ex}`;
}

function sparkline(vals) {
  if (!vals || vals.length < 2) return '<span class="faint">—</span>';
  const W = 92, H = 30, P = 2;
  const lo = Math.min(...vals), hi = Math.max(...vals), sp = hi - lo || 1;
  const pts = vals.map((v, i) => `${(P + i * (W - 2 * P) / (vals.length - 1)).toFixed(1)},${(H - P - (v - lo) / sp * (H - 2 * P)).toFixed(1)}`).join(' ');
  return `<svg class="spark ${tone(vals[vals.length - 1] - vals[0])}" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" aria-hidden="true"><polyline points="${pts}"/></svg>`;
}
function range52(lo, hi, p, ccy) {
  if (lo == null || hi == null || p == null) return '<span class="faint">—</span>';
  const x = hi > lo ? Math.min(1, Math.max(0, (p - lo) / (hi - lo))) : 0.5;
  const f = v => money(v, ccy, { dp: v >= 100 ? 0 : v < 1 ? 3 : 2, always: true });
  return `<span class="range52" title="Where today's price sits between the lowest and highest close of the past year">
    <span class="track"><i style="left:${(x * 100).toFixed(1)}%"></i></span><span class="ends"><span>${f(lo)}</span><span>${f(hi)}</span></span></span>`;
}

function renderWatchlist() {
  const items = (state.watch && state.watch.items) || [];
  const t = $('#watchTable');
  if (!items.length) {
    t.innerHTML = `<tbody><tr><td class="l" style="border:0;white-space:normal"><div class="empty">${icon('watch', 'i big-i')}
      <h3>Your watchlist is empty</h3>
      <div>Add stocks and funds you're following or thinking of buying,<br>to see their price and how they've moved.</div></div></td></tr></tbody>`;
    return;
  }
  const chg = v => `<span class="${tone(v)}">${pct(v, { dp: 1 })}</span>`;
  t.innerHTML = `
    <thead><tr><th class="l">Stock</th><th>Price</th><th>1 month</th><th>1 year</th><th>52-week range</th><th>3 months</th><th>Since added</th><th></th></tr></thead>
    <tbody>${items.map(w => `<tr class="click" data-symbol="${esc(w.symbol)}">
      <td class="l">${stockCell(w, null, w.held ? '<span class="tag" title="You hold this">Owned</span>' : '')}</td>
      <td><div class="cm">${price(w.price, w.currency)}</div><div class="cs ${tone(w.day_pct)}">${pct(w.day_pct)} today</div></td>
      <td>${chg(w.m1_pct)}</td>
      <td>${chg(w.y1_pct)}</td>
      <td>${range52(w.low52, w.high52, w.price, w.currency)}</td>
      <td>${sparkline(w.spark)}</td>
      <td><div class="cm">${w.added_at === todayISO() ? '<span class="faint">—</span>' : chg(w.since_pct)}</div><div class="cs">${w.added_at === todayISO() ? 'Added today' : fmtDate(w.added_at)}</div></td>
      <td><button class="close-x" data-unwatch="${esc(w.symbol)}" title="Remove from watchlist" aria-label="Remove ${esc(w.display_symbol)} from watchlist">×</button></td>
    </tr>`).join('')}</tbody>`;
  $$('#watchTable tbody tr').forEach(tr => tr.addEventListener('click', e => {
    const rm = e.target.closest('[data-unwatch]');
    if (rm) { e.stopPropagation(); unwatch(rm.dataset.unwatch); return; }
    openHolding(tr.dataset.symbol);
  }));
}

async function reloadWatch() {
  state.watch = await api('/api/watchlist');
  if (state.view === 'watchlist') { renderWatchlist(); renderHead(); }
}
async function unwatch(symbol) {
  try {
    const r = await api(`/api/watchlist/${encodeURIComponent(symbol)}`, { method: 'DELETE' });
    if (!r.pending) toast(`Removed ${shortSym(symbol)} from your watchlist`);
    await reloadWatch();
  } catch (e) { alert(e.message); }
}

$('#watchAdd').addEventListener('submit', e => { e.preventDefault(); whenAllowed(addWatch); });
async function addWatch() {
  const inp = $('#watchSym'), s = inp.value.trim(), btn = $('#watchAdd button[type=submit]');
  if (!s) { inp.focus(); return; }
  btn.disabled = true;
  $('#watchErr').textContent = '';
  try {
    const r = await api('/api/watchlist', { method: 'POST', body: { symbol: s, market: state.watchMarket } });
    inp.value = '';
    if (!r.pending) toast(`Watching ${r.display_symbol}`);
    await reloadWatch();
  } catch (err) {
    $('#watchErr').textContent = err.message;
  } finally { btn.disabled = false; }
}

/* ============================================================ symbol suggestions */
// `market` says where to look: 'US', 'BIST' (stocks and funds), 'FUND' or 'ANY' (US and Istanbul stocks)
// Gets the list of funds ready, so the first search doesn't have to wait for it
function loadFunds() {
  if (loadFunds.done || !accounts().some(a => a.market === 'BIST')) return;
  loadFunds.done = true;
  api('/api/search?q=&market=FUND').catch(() => { loadFunds.done = false; });
}
function attachSuggest(input, box, { market, onPick }) {
  let hl = -1, results = [], dismissed = false;
  const search = debounce(async () => {
    const q = input.value.trim();
    if (!q || dismissed) { box.hidden = true; return; }
    let found = [];
    const slow = setTimeout(() => {
      if (input.value.trim() !== q || dismissed || document.activeElement !== input) return;
      results = []; box.innerHTML = '<div class="wait">Searching…</div>'; box.hidden = false;
    }, 700);
    try { found = (await api(`/api/search?q=${encodeURIComponent(q)}&market=${market()}`)).results; } catch { found = []; }
    clearTimeout(slow);
    if (input.value.trim() !== q) return;
    if (market() === 'ANY') results = found.filter(r => isTR(r.symbol) || !r.symbol.includes('.')).slice(0, 7);
    else if (market() === 'US') {
      // Turkish funds too when no US stock fits: picking one chooses a lira account
      const us = found.filter(r => !isFund(r.symbol)).sort((x, y) => x.symbol.includes('.') - y.symbol.includes('.')).slice(0, 7);
      results = us.some(r => !r.symbol.includes('.')) ? us : [...us, ...found.filter(r => isFund(r.symbol))];
    }
    else {
      // The fund with exactly that code (or the bank's own code for it), then a few Istanbul stocks, then all the other funds
      const exact = found.filter(r => isFund(r.symbol) && [shortSym(r.symbol), r.exchange, 'YF' + shortSym(r.symbol)].includes(q.toUpperCase())), funds = found.filter(r => isFund(r.symbol) && !exact.includes(r));
      const stocks = found.filter(r => isTR(r.symbol));
      results = [...exact, ...stocks.slice(0, funds.length ? 4 : 7), ...funds];
    }
    hl = -1;
    box.scrollTop = 0;
    box.innerHTML = results.map((r, i) => `<button type="button" data-i="${i}" class="${isFund(r.symbol) ? 'fund' : ''}"><b>${esc(isFund(r.symbol) ? shortSym(r.symbol) : r.symbol)}</b><span class="nm2">${esc(r.name)}</span><span class="ex">${esc(r.exchange)}</span></button>`).join('');
    box.hidden = !results.length || dismissed || document.activeElement !== input;
  }, 250);
  const pick = i => { const r = results[i]; if (!r) return; box.hidden = true; onPick(r); };
  box.addEventListener('mousedown', e => { const b = e.target.closest('button'); if (b) { e.preventDefault(); pick(+b.dataset.i); } });
  input.addEventListener('input', () => { dismissed = false; search(); });
  input.addEventListener('keydown', e => {
    if (e.key === 'Escape' || e.key === 'Enter') dismissed = true;   // a pending search must not reopen the list
    if (box.hidden) return;
    const btns = $$('button', box);
    if (!btns.length) { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); box.hidden = true; } return; }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      hl = (hl + (e.key === 'ArrowDown' ? 1 : -1) + btns.length) % btns.length;
      btns.forEach((b, i) => b.classList.toggle('hl', i === hl));
      btns[hl].scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter' && hl >= 0) { e.preventDefault(); pick(hl); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); box.hidden = true; }
  });
  input.addEventListener('blur', () => setTimeout(() => { box.hidden = true; }, 120));
}

attachSuggest($('#newsSym'), $('#newsSug'), { market: () => 'ANY', onPick: r => { $('#newsSym').value = ''; openHolding(r.symbol); } });
attachSuggest($('#watchSym'), $('#watchSug'), {
  market: () => state.watchMarket,
  onPick: r => {
    const m = isFund(r.symbol) ? 'FUND' : isTR(r.symbol) ? 'BIST' : 'US';
    if (m !== state.watchMarket) { state.watchMarket = m; prefs.set('watchMarket', m); buildWatchMarket(); }
    $('#watchSym').value = m === 'US' ? r.symbol : shortSym(r.symbol);
  },
});

async function deleteTxn(t, after) {
  if (!confirm(`Delete this ${t.type.toLowerCase()} of ${shortSym(t.symbol)} on ${fmtDate(t.date)}? This can't be undone.`)) return;
  try {
    await api(`/api/transactions/${t.id}`, { method: 'DELETE' });
    toast('Transaction deleted');
    await refreshAll();
    if (after) after();
  } catch (e) { alert(e.message); }
}

/* ============================================================ accounts view */
function renderAccounts() {
  const c = state.currency, B = state.blind;
  const list = (state.data && state.data.by_account) || [];
  const grid = $('#acctGrid');
  if (!list.length) {
    grid.innerHTML = `<div class="card onboard" style="grid-column:1/-1">${icon('accounts', 'i big-i')}<h2>No accounts yet</h2>
      <p>Add each brokerage account you hold stocks in: your US brokers and your Borsa Istanbul brokers.</p>
      <button class="btn primary" data-action="add-account">${icon('plus')}Add account</button></div>`;
    return;
  }
  grid.innerHTML = list.map(a => {
    const tr = a.market === 'BIST';
    const realizedPct = a.sold_cost > 1e-9 ? a.realized / a.sold_cost : null;
    return `
    <div class="card acct" data-id="${a.id}">
      <div class="acct-top">
        <div style="min-width:0"><h3>${esc(a.name)}</h3><div class="sub">${esc([a.broker, tr ? 'Borsa Istanbul and funds' : 'US stocks'].filter(Boolean).join(' · '))}</div></div>
        ${marketTick(a.market)}
      </div>
      <div class="value">${B ? `<span class="${tone(a.unrealized_pct)}">${pct(a.unrealized_pct)}</span>` : money(a.value, c, { dp: 0 })}</div>
      <div>${B ? '<span class="muted">profit on what it holds</span>'
               : `<span class="gain ${tone(a.unrealized)}">${money(a.unrealized, c, { sign: true, dp: 0 })} (${pct(a.unrealized_pct)})</span>`}
        ${realizedPct != null ? `<span class="muted">and ${B ? pct(realizedPct) : money(a.realized, c, { sign: true, dp: 0 })} from sales</span>` : ''}</div>
      <div class="share" aria-hidden="true"><i class="${tr ? 'tr' : ''}" style="width:${((a.weight || 0) * 100).toFixed(1)}%"></i></div>
      <div class="stats-line">
        <span>${pct(a.weight, { sign: false, dp: 1 })} of your portfolio</span>
        <span>${a.holdings} ${a.holdings === 1 ? 'holding' : 'holdings'}</span>
      </div>
      <div class="foot">
        <button class="link-btn" data-hold="${a.id}">Add holdings</button>
        <button class="link-btn" data-edit="${a.id}">Edit</button>
      </div>
    </div>`;
  }).join('');
  $$('#acctGrid .acct').forEach(card => card.addEventListener('click', e => {
    const id = card.dataset.id;
    const acct = accounts().find(a => String(a.id) === id);
    if (e.target.closest('[data-edit]')) return accountForm(acct);
    if (e.target.closest('[data-hold]')) return whenAllowed(() => holdingsForm(id));
    state.account = id;
    showView('overview');
  }));
}

async function deleteAccount(acct) {
  const n = (await api(`/api/transactions?account=${acct.id}`)).transactions.length;
  if (!confirm(`Delete the account "${acct.name}"${n ? ` and its ${n} transaction${n === 1 ? '' : 's'}` : ''}? This can't be undone.\n\nTip: Backup (CSV) on this page saves a copy first.`)) return;
  try {
    await api(`/api/accounts/${acct.id}`, { method: 'DELETE' });
    closeModal();
    toast('Account deleted');
    refreshAll();
  } catch (e) { alert(e.message); }
}

/* ---------- iPhone: hand over the key and the holdings */
let phoneProblems = [], phonePulled = 0;
async function checkPhone() {
  if (PHONE) return;
  try {
    const p = await api('/api/phone');
    $('#phoneStale').hidden = !p.changed;
    await pullFromPhone(p);
  } catch { /* not important enough to interrupt */ }
}
// Changes made on the iPhone wait on GitHub, encrypted with the phone key, until this app takes them over.
async function pullFromPhone(p) {
  if (!p.sent_at || Date.now() - phonePulled < 120000) return;
  phonePulled = Date.now();
  const res = await fetch(p.changes_url, { headers: { Accept: 'application/vnd.github+json' }, cache: 'no-store' });
  if (!res.ok) return;
  const edits = [];
  for (const i of (await res.json()).sort((a, b) => a.number - b.number)) {
    const text = String(i.body || '').replace(/\s/g, '');
    if (!text.startsWith('PTE1.')) continue;
    try {
      const e = await openSealed(text.slice(5), p.key);
      if (e.op !== 'refresh') edits.push(e);          // the phone asking for new prices: nothing to change here
    } catch { /* not written with this key */ }
  }
  const r = edits.length ? await api('/api/phone/edits', { method: 'POST', body: { edits } }) : { done: [], problems: [] };
  const problems = r.problems.map(x => `A change from your iPhone couldn’t be added here: ${x}`);
  const news = r.done.length || String(problems) !== String(phoneProblems);
  phoneProblems = problems;
  if (r.done.length) toast(state.blind || r.done.length > 3 ? `Added ${r.done.length} ${r.done.length === 1 ? 'change' : 'changes'} from your iPhone` : `From your iPhone: ${r.done.join(' · ')}`);
  if (news && !modal.open) refreshAll();
}
async function openSealed(b64, key) {
  const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode('portfolio-phone-1|' + key.replace(/-/g, '')));
  const aes = await crypto.subtle.importKey('raw', hash, 'AES-GCM', false, ['decrypt']);
  const raw = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: bytes.slice(0, 12) }, aes, bytes.slice(12));
  return JSON.parse(await new Response(new Blob([raw]).stream().pipeThrough(new DecompressionStream('gzip'))).text());
}
if (!PHONE) window.addEventListener('focus', checkPhone);
async function phonePanel() {
  let p;
  try { p = await api('/api/phone'); } catch (e) { alert(e.message); return; }
  const link = (url, text) => `<a href="${esc(url)}" target="_blank" rel="noopener">${text}</a>`;
  const draw = () => {
    const when = p.sent_at ? new Date(p.sent_at).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : null;
    openModal(`
      <div class="modal-head"><div><h2>iPhone</h2><div class="sub">See your portfolio on your phone, with prices that update even when this Mac is off.</div></div>
        <button class="close-x" data-close aria-label="Close">×</button></div>
      <div class="modal-body phone-steps">
        <h3>Send your holdings</h3>
        <div class="note">${!when ? 'Not sent yet.' : p.changed ? `<b>Your holdings changed</b> since you last copied them (${esc(when)}).` : `You last copied them ${esc(when)}. Nothing has changed since.`}</div>
        <ol>
          <li><button class="btn ${p.changed || !when ? 'primary' : ''}" data-copy="holdings">Copy holdings</button></li>
          <li>Open ${link(p.secret_url, 'your private box on GitHub')}. Paste them as the value of the secret named <b>PORTFOLIO</b> and save.</li>
          <li>Open ${link(p.run_url, 'the price updater')} and press <b>Run workflow</b>, or wait for its next run.</li>
        </ol>
        <h3>Open it on the phone</h3>
        <ol>
          <li>In Safari on your iPhone, open <b>${esc(p.app_url.replace('https://', ''))}</b></li>
          <li>Tap <b>Share</b> (in the menu beside the address), then <b>View More › Add to Home Screen</b>. Open it from there.</li>
          <li>Enter this key, once: <div class="phone-key"><code>${esc(p.key)}</code><button class="btn" data-copy="key">Copy key</button></div></li>
        </ol>
        <div class="note">You can add stocks and change shares on the phone too. Those changes come back here by themselves when this app is open.</div>
        <div class="note">Your holdings are only published encrypted. Anyone with this key can read them, so don't share it.</div>
      </div>
      <div class="modal-foot"><button class="btn primary" data-close>Done</button></div>`);
    $$('#modalBody [data-copy]').forEach(b => b.addEventListener('click', async () => {
      try {
        p = await api('/api/phone/copy', { method: 'POST', body: { what: b.dataset.copy } });
        draw();
        checkPhone();
        toast(b.dataset.copy === 'key' ? 'Key copied' : 'Holdings copied. Now paste them on GitHub');
      } catch (e) { alert(e.message); }
    }));
  };
  draw();
}

function accountForm(acct) {
  const a = acct || { name: '', broker: '', market: 'US', notes: '' };
  openModal(`
    <form id="acctForm">
      <div class="modal-head"><h2>${acct ? 'Edit account' : 'Add account'}</h2><button type="button" class="close-x" data-close aria-label="Close">×</button></div>
      <div class="modal-body">
        <div class="form">
          <div class="field full"><label for="aName">Account name</label><input id="aName" type="text" required value="${esc(a.name)}" placeholder="e.g. Interactive Brokers, Midas"></div>
          <div class="field"><label for="aBroker">Broker (optional)</label><input id="aBroker" type="text" value="${esc(a.broker)}"></div>
          <div class="field"><label for="aMarket">Market</label>
            <select id="aMarket" class="input">
              <option value="US" ${a.market === 'US' ? 'selected' : ''}>US stocks (NYSE, Nasdaq)</option>
              <option value="BIST" ${a.market === 'BIST' ? 'selected' : ''}>Borsa Istanbul and Turkish funds</option>
            </select>
            <div class="hint">A Borsa Istanbul account can hold stocks (THYAO) and funds (TI2).</div>
          </div>
          <div class="field full"><label for="aNotes">Notes (optional)</label><input id="aNotes" type="text" value="${esc(a.notes)}"></div>
        </div>
        <div class="form-error" id="aErr"></div>
      </div>
      <div class="modal-foot">${acct ? '<button type="button" class="link-btn danger" id="aDelete">Delete account</button><span class="spacer"></span>' : ''}<button type="button" class="btn" data-close>Cancel</button><button class="btn primary" type="submit">${acct ? 'Save' : 'Add account'}</button></div>
    </form>`);
  if (acct) $('#aDelete').onclick = () => deleteAccount(acct);
  $('#aName').focus();
  $('#acctForm').addEventListener('submit', async e => {
    e.preventDefault();
    const body = { name: $('#aName').value, broker: $('#aBroker').value, market: $('#aMarket').value, notes: $('#aNotes').value };
    try {
      const saved = await api(acct ? `/api/accounts/${acct.id}` : '/api/accounts', { method: acct ? 'PUT' : 'POST', body });
      closeModal();
      toast(acct ? 'Account saved' : `Added ${body.name}`);
      await refreshAll();
      if (!acct) holdingsForm(saved.id);
    } catch (err) { $('#aErr').textContent = err.message; }
  });
}

/* ============================================================ transaction form */
function txnForm(t, preset = {}) {
  const accts = accounts();
  if (!accts.length) { toast('Add an account first'); accountForm(null); return; }
  const editing = !!(t && t.id);
  const acctId = String((t && t.account_id) || preset.account_id || defaultAccountId());
  const acctOf = id => accts.find(a => String(a.id) === String(id));
  const v = t || { type: 'BUY', date: todayISO(), shares: '', price: '', fees: '', amount: '', split_adjusted: 0, notes: '' };
  const startSym = t ? t.symbol : (preset.symbol || '');
  const symForInput = s => (acctOf($('#tAcct') ? $('#tAcct').value : acctId)?.market === 'BIST' ? shortSym(s) : s);
  let type = v.type, quote = null;

  openModal(`
    <form id="txnForm" autocomplete="off">
      <div class="modal-head"><h2>${editing ? 'Edit transaction' : 'Add transaction'}</h2><button type="button" class="close-x" data-close aria-label="Close">×</button></div>
      <div class="modal-body">
        <div class="form">
          <div class="field full"><div class="seg" id="tType"></div></div>
          <div class="field"><label for="tAcct">Account</label>
            <select id="tAcct" class="input">${accts.map(a => `<option value="${a.id}" ${String(a.id) === acctId ? 'selected' : ''}>${esc(a.name)}</option>`).join('')}</select></div>
          <div class="field suggest"><label for="tSym">Stock symbol</label>
            <input id="tSym" type="text" required spellcheck="false" autocapitalize="characters">
            <div class="suggest-list" id="tSug" hidden></div>
            <div class="hint" id="tSymHint"></div></div>
          <div class="field"><label for="tDate">Date</label><input id="tDate" type="date" required max="${todayISO()}" value="${esc(v.date)}"></div>
          <div class="field buysell"><label for="tShares">Shares</label><input id="tShares" type="text" inputmode="decimal" value="${v.shares === '' ? '' : plain(v.shares)}"></div>
          <div class="field buysell"><label for="tPrice">Price per share <span class="ccy"></span></label><input id="tPrice" type="text" inputmode="decimal" value="${v.price === '' ? '' : v.price}">
            <div class="hint" id="tPriceHint"></div></div>
          <div class="field buysell"><label for="tFees">Fees &amp; commission <span class="ccy"></span></label><input id="tFees" type="text" inputmode="decimal" value="${v.fees ? v.fees : ''}" placeholder="0"></div>
          <div class="field div"><label for="tAmount">Amount received <span class="ccy"></span></label><input id="tAmount" type="text" inputmode="decimal" value="${v.amount ? v.amount : ''}">
            <div class="hint">Net of withholding tax, in the stock's currency.</div></div>
          <div class="field full buysell" id="tSplitBox" hidden>
            <div class="note warn" id="tSplitNote"></div>
            <label class="check" style="margin-top:8px"><input type="checkbox" id="tSplitAdj" ${v.split_adjusted ? 'checked' : ''}> My shares and price are already adjusted for these splits (as my broker shows them today)</label>
          </div>
          <div class="field full"><label for="tNotes">Notes (optional)</label><input id="tNotes" type="text" value="${esc(v.notes)}"></div>
          <div class="full total-line" id="tTotal"></div>
        </div>
        <div class="form-error" id="tErr"></div>
      </div>
      <div class="modal-foot"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary" type="submit" id="tSave">${editing ? 'Save' : 'Add'}</button></div>
    </form>`);

  const symInput = $('#tSym');
  symInput.value = symForInput(startSym);
  const ccyLabel = () => (quote ? quote.currency : (acctOf($('#tAcct').value)?.market === 'BIST' ? 'TRY' : 'USD'));

  function setType(x) {
    type = x;
    seg($('#tType'), [['BUY', 'Buy'], ['SELL', 'Sell'], ['DIVIDEND', 'Dividend']], type, setType);
    $$('#txnForm .buysell').forEach(el => { el.hidden = type === 'DIVIDEND' || (el.id === 'tSplitBox' && !splitFactor()); });
    $$('#txnForm .div').forEach(el => { el.hidden = type !== 'DIVIDEND'; });
    updateTotal();
  }
  const splitFactor = () => (quote && quote.close_on_date && Math.abs(quote.close_on_date.split_factor - 1) > 1e-9 ? quote.close_on_date.split_factor : 0);
  function updateHints() {
    const m = acctOf($('#tAcct').value)?.market;
    $('#tSymHint').textContent = quote ? `${quote.name} · ${quote.exchange} · ${quote.currency}` : (m === 'BIST' ? 'e.g. THYAO, or a fund’s code like TI2' : 'e.g. AAPL, MSFT, VOO');
    $$('#txnForm .ccy').forEach(el => { el.textContent = `(${CCY_SYMBOL[ccyLabel()] || ccyLabel()})`; });
    const ph = $('#tPriceHint');
    if (quote && quote.close_on_date) {
      const cd = quote.close_on_date;
      ph.innerHTML = `Closing price on ${fmtDate(cd.date)}: ${price(cd.close, quote.currency)} <button type="button" class="link-btn" id="tUseClose">Use</button>`;
      $('#tUseClose').onclick = () => { $('#tPrice').value = +cd.close.toFixed(4); updateTotal(); };
    } else ph.textContent = '';
    const f = splitFactor();
    $('#tSplitBox').hidden = !f || type === 'DIVIDEND';
    if (f) $('#tSplitNote').innerHTML = `${esc(shortSym(quote.symbol))} has had stock splits or bonus issues since this date: every share then is <b>${num(f)}</b> shares today. Enter the shares and price as they were on the trade date and the app converts them. If you're copying today's adjusted numbers from your broker, tick the box.`;
  }
  function updateTotal() {
    const n = s => parseFloat(String(s).replace(',', '.')) || 0;
    const c = ccyLabel();
    if (type === 'DIVIDEND') { $('#tTotal').innerHTML = ''; return; }
    const sh = n($('#tShares').value), p = n($('#tPrice').value), f = n($('#tFees').value);
    if (!sh || !p) { $('#tTotal').innerHTML = ''; return; }
    const tot = type === 'BUY' ? sh * p + f : sh * p - f;
    $('#tTotal').innerHTML = `${type === 'BUY' ? 'Total cost' : 'Proceeds'}: <b>${money(tot, c, { dp: 2, always: true })}</b>`;
  }
  const lookup = debounce(async () => {
    const s = symInput.value.trim();
    if (!s) { quote = null; updateHints(); return; }
    try {
      quote = await api(`/api/quote?symbol=${encodeURIComponent(s)}&account=${$('#tAcct').value}&date=${$('#tDate').value || ''}`);
      $('#tErr').textContent = '';
    } catch (e) { quote = null; $('#tErr').textContent = e.message; }
    updateHints(); updateTotal();
  }, 350);

  attachSuggest(symInput, $('#tSug'), {
    market: () => acctOf($('#tAcct').value)?.market || 'US',
    onPick: r => { symInput.value = symForInput(r.symbol); lookup(); },
  });
  symInput.addEventListener('input', () => { quote = null; });
  symInput.addEventListener('blur', () => lookup());
  $('#tAcct').addEventListener('change', () => { quote = null; updateHints(); if (symInput.value) lookup(); });
  $('#tDate').addEventListener('change', lookup);
  ['#tShares', '#tPrice', '#tFees'].forEach(s => $(s).addEventListener('input', updateTotal));

  setType(type);
  updateHints();
  if (symInput.value) lookup(); else symInput.focus();

  $('#txnForm').addEventListener('submit', async e => {
    e.preventDefault();
    const body = {
      account_id: +$('#tAcct').value, type, symbol: symInput.value, date: $('#tDate').value,
      shares: $('#tShares').value, price: $('#tPrice').value, fees: $('#tFees').value, amount: $('#tAmount').value,
      split_adjusted: $('#tSplitAdj').checked && !!splitFactor(), notes: $('#tNotes').value,
    };
    $('#tSave').disabled = true;
    try {
      const saved = await api(editing ? `/api/transactions/${t.id}` : '/api/transactions', { method: editing ? 'PUT' : 'POST', body });
      closeModal();
      toast(editing ? 'Transaction saved' : `Added ${type.toLowerCase()} of ${shortSym(saved.symbol)}`);
      refreshAll();
    } catch (err) {
      $('#tErr').textContent = err.message;
      $('#tSave').disabled = false;
    }
  });
}

/* ============================================================ quick holdings entry */
function holdingsForm(presetAccount, presetSymbol) {
  const accts = accounts();
  if (!accts.length) { toast('Add an account first'); accountForm(null); return; }
  const acctId = String(presetAccount || defaultAccountId());
  openModal(`
    <form id="hForm" autocomplete="off">
      <div class="modal-head">
        <div><h2>Add holdings</h2><div class="sub">Type what your broker or bank shows today, one stock or fund per line.</div></div>
        <button type="button" class="close-x" data-close aria-label="Close">×</button>
      </div>
      <div class="modal-body">
        <div class="field" style="max-width:280px;margin-bottom:14px"><label for="hAcct">Account</label>
          <select id="hAcct" class="input">${accts.map(a => `<option value="${a.id}" ${String(a.id) === acctId ? 'selected' : ''}>${esc(a.name)}</option>`).join('')}</select></div>
        <div class="table-wrap" style="margin:0;padding:0"><table class="entry" id="hTable">
          <thead><tr><th>Stock or fund</th><th>Shares</th><th>Avg cost per share <span class="ccy"></span></th><th></th></tr></thead>
          <tbody></tbody>
        </table></div>
        <button type="button" class="link-btn" id="hAdd" style="margin-top:4px">+ Add line</button>
        <div class="note" style="margin-top:12px">
          <b>Avg cost</b> is the average price you paid per share, in ₺ for Borsa Istanbul and funds and in $ for US stocks, as your broker shows it.
          Bonus issues and splits are already included in what your broker shows, so nothing is adjusted.
          <br><b>For a fund</b>, search by its name or code, and type how many units you have (<i>adet</i>) and the average price you paid for one (<i>maliyet</i>). Funds go in a lira account.
        </div>
        <div class="form-error" id="hErr"></div>
      </div>
      <div class="modal-foot"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary" type="submit" id="hSave">Save holdings</button></div>
    </form>`, { wide: true });

  const tbody = $('#hTable tbody');
  const market = () => accts.find(a => String(a.id) === $('#hAcct').value)?.market;
  let held = [];     // what each account already has, to say so instead of silently adding to it
  api(`/api/portfolio?currency=${state.currency}&account=`).then(d => { held = d.positions.filter(p => p.shares > 0); }).catch(() => {});
  const symHint = () => (market() !== 'BIST' ? 'e.g. AAPL, or a fund’s name' : state.account === 'FUND' ? 'Name or code of the fund' : 'e.g. THYAO, or a fund’s name');
  const ccyHint = () => {
    const c = market() === 'BIST' ? '₺' : '$';
    $('#hTable .ccy').textContent = `(${c})`;
    $$('#hTable .h-px').forEach(i => { i.placeholder = c; });
  };

  function addRow() {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><div class="suggest"><input type="text" class="h-sym" placeholder="${symHint()}" spellcheck="false" autocapitalize="characters" autocorrect="off" aria-label="Stock or fund"><div class="suggest-list" hidden></div></div><span class="h-status"></span><span class="h-status muted h-sum"></span></td>
      <td><input type="text" class="h-sh" inputmode="decimal" aria-label="Shares"></td>
      <td><input type="text" class="h-px" inputmode="decimal" aria-label="Average cost per share"></td>
      <td><button type="button" class="close-x h-del" aria-label="Remove line" title="Remove line">×</button></td>`;
    tbody.appendChild(tr);
    ccyHint();
    attachSuggest($('.h-sym', tr), $('.suggest-list', tr), {
      market: () => market() || 'US',
      onPick: r => {
        const lira = accts.find(a => a.market === 'BIST');
        if (isFund(r.symbol) && market() !== 'BIST' && lira && rowsEls().every(x => x === tr || isBlank(x))) {
          $('#hAcct').value = lira.id;                 // a fund can't be in a dollar account
          toast(`Funds go in a lira account, so ${lira.name} is chosen`);
          rowsEls().forEach(x => { $('.h-sym', x).placeholder = symHint(); });
          ccyHint();
        }
        $('.h-sym', tr).value = market() === 'BIST' ? shortSym(r.symbol) : r.symbol; lookupRow(tr); $('.h-sh', tr).focus();
      },
    });
    return tr;
  }
  const rowsEls = () => $$('tr', tbody);
  const isBlank = tr => $$('input', tr).every(i => !i.value.trim());

  async function lookupRow(tr) {
    const inp = $('.h-sym', tr), st = $('.h-status', tr);
    const s = inp.value.trim();
    if (!s) { st.textContent = ''; st.className = 'h-status'; return; }
    st.textContent = 'Looking up…'; st.className = 'h-status faint';
    try {
      const q = await api(`/api/quote?symbol=${encodeURIComponent(s)}&account=${$('#hAcct').value}`);
      if (inp.value.trim() !== s) return;
      const has = held.find(p => String(p.account_id) === $('#hAcct').value && p.symbol === q.symbol);
      st.textContent = (q.unknown ? 'This is checked after you save' + (q.fund ? `. If you mean the fund “${q.fund}”, choose a lira account.` : '') : q.name + (q.price ? ` · now ${price(q.price, q.currency)}` : '')) +
        (has ? `. You already hold ${qty(has.shares)} here; this adds more.` : '');
      st.className = 'h-status muted';
      tr.classList.remove('bad');
    } catch (err) {
      if (inp.value.trim() !== s) return;
      st.textContent = err.message; st.className = 'h-status down';
    }
  }

  // Repeats what was typed, so a misread comma or point is noticed before saving
  function sumRow(tr) {
    const n = toNum($('.h-sh', tr).value), p = toNum($('.h-px', tr).value);
    $('.h-sum', tr).textContent = n > 0 && p > 0 ? `${num(n)} ${n === 1 ? 'share' : 'shares'} · ${money(n * p, market() === 'BIST' ? 'TRY' : 'USD', { always: true })} in total` : '';
  }
  tbody.addEventListener('input', e => {
    const tr = e.target.closest('tr');
    tr.classList.remove('bad');
    sumRow(tr);
    if (tr === tbody.lastElementChild && !isBlank(tr)) addRow();   // always keep one empty line at the end
  });
  tbody.addEventListener('change', e => { if (e.target.classList.contains('h-sym')) lookupRow(e.target.closest('tr')); });
  tbody.addEventListener('click', e => {
    if (!e.target.closest('.h-del')) return;
    e.target.closest('tr').remove();
    if (!rowsEls().length || !isBlank(tbody.lastElementChild)) addRow();
  });
  $('#hAdd').onclick = () => $('.h-sym', addRow()).focus();
  $('#hAcct').addEventListener('change', () => {
    ccyHint();
    rowsEls().forEach(sumRow);
    rowsEls().forEach(tr => { $('.h-sym', tr).placeholder = symHint(); if ($('.h-sym', tr).value.trim()) lookupRow(tr); });
  });

  for (let i = 0; i < (PHONE ? 1 : 4); i++) addRow();
  ccyHint();
  loadFunds();
  if (presetSymbol) {
    const tr = rowsEls()[0];
    $('.h-sym', tr).value = market() === 'BIST' ? shortSym(presetSymbol) : presetSymbol;
    lookupRow(tr);
    $('.h-sh', tr).focus();
  } else {
    $('.h-sym', tbody).focus();
  }

  $('#hForm').addEventListener('submit', async e => {
    e.preventDefault();
    const trs = rowsEls();
    const rows = trs.map(tr => ({ symbol: $('.h-sym', tr).value, shares: $('.h-sh', tr).value, price: $('.h-px', tr).value }));
    $('#hErr').textContent = '';
    $('#hSave').disabled = true;
    try {
      const r = await api('/api/holdings', { method: 'POST', body: { account_id: +$('#hAcct').value, rows } });
      if (!r.ok) {
        const bad = Object.entries(r.errors);
        for (const [i, msg] of bad) {
          const tr = trs[+i]; tr.classList.add('bad');
          const st = $('.h-status', tr); st.textContent = msg; st.className = 'h-status down';
        }
        $('#hErr').textContent = `Fix the ${bad.length === 1 ? 'highlighted line' : bad.length + ' highlighted lines'}. Nothing has been saved yet.`;
        return;
      }
      closeModal();
      if (!r.pending) toast(`Added ${r.added} holding${r.added === 1 ? '' : 's'} to ${r.account}`);
      refreshAll();
    } catch (err) {
      $('#hErr').textContent = err.message;
    } finally {
      if ($('#hSave')) $('#hSave').disabled = false;
    }
  });
}

/* ============================================================ change the number of shares */
async function sharesForm(symbol) {
  let rows;
  try { rows = (await api(`/api/portfolio?currency=${state.currency}&account=`)).positions.filter(p => p.symbol === symbol && p.shares > 0); }
  catch (e) { alert(e.message); return; }
  if (!rows.length) { toast(`You don’t hold ${shortSym(symbol)} any more`); return; }
  let r = rows.find(p => String(p.account_id) === String(state.account)) || rows[0], how = 'trade';

  const draw = () => {
    const c = CCY_SYMBOL[r.currency] || r.currency, dp = v => (v < 1 ? 6 : 4), shares0 = plain(r.shares), avg0 = plain(r.avg_cost, dp(r.avg_cost));
    openModal(`
      <form id="sForm" autocomplete="off">
        <div class="modal-head"><div><h2>Edit ${esc(r.display_symbol)}</h2><div class="sub">${esc(r.name)}</div></div>
          <button type="button" class="close-x" data-close aria-label="Close">×</button></div>
        <div class="modal-body">
          <div class="form">
            <div class="field full"><label for="sAcct">Account</label>${rows.length > 1
              ? `<select id="sAcct" class="input">${rows.map(p => `<option value="${p.account_id}" ${p === r ? 'selected' : ''}>${esc(p.account)}</option>`).join('')}</select>`
              : esc(r.account)}</div>
            <div class="field"><label for="sShares">Shares</label><input id="sShares" type="text" inputmode="decimal" value="${shares0}"></div>
            <div class="field"><label for="sAvg">Avg cost per share (${esc(c)})</label><input id="sAvg" type="text" inputmode="decimal" value="${avg0}">
              <div class="hint" id="sAvgHint"></div></div>
            <div class="field full" id="sHowBox" hidden><label>What changed?</label><div class="seg" id="sHow" role="group" aria-label="What changed"></div>
              <div class="hint" id="sHowHint"></div></div>
            <div class="field full" id="sSoldBox" hidden><label for="sSold">Price you sold at (${esc(c)})</label><input id="sSold" type="text" inputmode="decimal" value="${plain(r.price, dp(r.price))}">
              <div class="hint">Filled in with the latest price. Change it to what you got.</div></div>
            <div class="full total-line" id="sTotal"></div>
          </div>
          <div class="form-error" id="sErr" role="alert"></div>
        </div>
        <div class="modal-foot"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary" type="submit" id="sSave">Save</button></div>
      </form>`);

    const read = () => {
      const n = $('#sShares').value.trim() === shares0 ? r.shares : toNum($('#sShares').value);
      const same = n != null && Math.abs(n - r.shares) < 1e-7, less = n != null && !same && n < r.shares, more = n > r.shares && !same;
      const selling = less && how === 'trade';
      const avg = selling || $('#sAvg').value.trim() === avg0 ? r.avg_cost : toNum($('#sAvg').value);
      return { n, same, less, more, selling, avg, sold: toNum($('#sSold').value), remove: less && how === 'fix' && n === 0 };
    };
    const cash = v => `<b>${money(v, r.currency, { always: true })}</b>`;
    let typedAvg = avg0;
    const update = () => {
      if (!$('#sAvg').disabled) typedAvg = $('#sAvg').value;
      // A half-typed share count can look like a sale for a moment: that must not lose the average already typed
      const show = read().selling ? avg0 : typedAvg;
      if ($('#sAvg').value !== show) $('#sAvg').value = show;
      const { n, less, more, selling, avg, sold, remove } = read();
      $('#sHowBox').hidden = !(less || more) || n < 0;
      seg($('#sHow'), [['trade', less ? (n === 0 ? 'I sold them all' : 'I sold some') : 'I bought more'], ['fix', 'Fix a mistake']], how, v => { how = v; update(); });
      $('#sHowHint').textContent = remove ? `Deletes ${r.display_symbol} and its transactions from ${r.account}.`
        : how === 'fix' ? 'Corrects what was entered before. No purchase or sale is recorded.'
        : less ? 'Records the sale, so the profit you made is kept.' : 'Records the extra shares as bought today.';
      $('#sSoldBox').hidden = !selling;
      $('#sAvg').disabled = selling || remove;
      $('#sAvgHint').textContent = selling ? 'Selling doesn’t change it.' : more && how === 'trade' ? 'Your new average, as your broker shows it now.' : '';
      $('#sSave').textContent = remove ? `Remove ${r.display_symbol}` : 'Save';
      let line = '';
      if (selling && sold > 0) line = `Selling ${num(r.shares - n)} for ${cash((r.shares - n) * sold)}`;
      else if (more && how === 'trade' && avg > 0) {
        const paid = (n * avg - r.shares * r.avg_cost) / (n - r.shares);
        line = paid > 0 ? `${num(n - r.shares)} more at about ${cash(paid)} each. Total cost ${cash(n * avg)}`
          : 'That average cost is too low for the shares you added. Check it, or choose “Fix a mistake”.';
      } else if (n > 0 && avg > 0) line = `${num(n)} ${n === 1 ? 'share' : 'shares'}. Total cost ${cash(n * avg)}`;
      $('#sTotal').innerHTML = line;
      $('#sErr').textContent = '';
    };
    ['#sShares', '#sAvg', '#sSold'].forEach(s => $(s).addEventListener('input', update));
    if ($('#sAcct')) $('#sAcct').addEventListener('change', e => { r = rows.find(p => String(p.account_id) === e.target.value); how = 'trade'; draw(); });
    update();

    $('#sForm').addEventListener('submit', async e => {
      e.preventDefault();
      const { n, same, selling, avg, sold, remove } = read(), err = $('#sErr');
      if (n == null || !(n >= 0)) { err.textContent = 'Enter the number of shares.'; return; }
      if (same && n === 0) { err.textContent = 'Enter the number of shares.'; return; }
      if (!remove && !(avg > 0)) { err.textContent = 'Enter the average cost per share.'; return; }
      if (selling && !(sold > 0)) { err.textContent = 'Enter the price you sold at.'; return; }
      if (same && Math.abs(avg - r.avg_cost) < 1e-9) { closeModal(); return; }
      if (remove && !confirm(`Remove ${r.display_symbol} and its transactions from ${r.account}? This can't be undone.`)) return;
      $('#sSave').disabled = true;
      try {
        const res = await api('/api/position', { method: 'POST', body: { account_id: r.account_id, symbol, shares: n, price: avg, how: same ? 'fix' : how, sold_at: selling ? sold : null } });
        closeModal();
        if (!res.pending) toast(state.blind ? 'Saved' : res.done);
        refreshAll();
      } catch (x) { err.textContent = x.message; $('#sSave').disabled = false; }
    });
  };
  draw();
}

/* ============================================================ start */
applyBlind();
buildWatchMarket();
showView(state.view);
