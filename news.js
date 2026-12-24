'use strict';
/* The News page (companies, financials, economy, markets), and the figures and news on a stock's own page.
   Loaded before app.js, whose helpers it uses once the page runs. Everything here is public, so hiding amounts changes nothing. */

const NEWS_TABS = [['companies', 'Companies'], ['financials', 'Financials'], ['economy', 'Economy'], ['markets', 'Markets']];
const NEWS_NEEDS = { companies: ['news'], financials: ['financials'], economy: ['economy'], markets: ['markets', 'economy'] };
const topics = () => [['big', 'Big news'], ['rates', PHONE ? 'Rates' : 'Interest rates'], ['rules', 'Rules'], ['economy', 'Economy']];
const PAGE = 12;                       // headlines shown before "Show more"
const newsData = {}, newsError = {};   // the last answer, and what went wrong, for each of the four
let newsOf = '', newsShown = PAGE;     // the company chosen on Companies, and how many headlines are open

/* ============================================================ small helpers */
const big = (v, ccy) => {      // $479B, ₺3.48T: company figures, short
  if (v == null || !isFinite(v)) return '—';
  const n = v ? new Intl.NumberFormat('en-US', { notation: 'compact', minimumSignificantDigits: 3, maximumSignificantDigits: 3 }).format(Math.abs(v)) : '0';
  return (v < 0 ? MINUS : '') + (CCY_SYMBOL[ccy] ?? ccy + ' ') + n;
};
function ago(at) {
  const d = new Date(at * 1000), now = new Date(), min = Math.round((now - d) / 6e4);
  if (min < 60) return `${Math.max(1, min)}\u00a0min\u00a0ago`;
  if (d.toDateString() === now.toDateString()) return `${Math.round(min / 60)}\u00a0h\u00a0ago`;
  if (d.toDateString() === new Date(now - 864e5).toDateString()) return 'Yesterday';
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', ...(d.getFullYear() !== now.getFullYear() ? { year: 'numeric' } : {}) }).replace(/ /g, '\u00a0');
}
const monthYear = d => parseISO(d).toLocaleDateString('en-US', { month: 'short', year: 'numeric' });
const shortMonth = d => (PHONE ? monthYear(d).replace(/ \d\d(\d\d)$/, ' ’$1') : monthYear(d));     // Sep ’26: four or five of them next to each other
const AREAS = { US: ['US', 'us', 'United States'], TR: ['TR', 'tr', 'Türkiye'], EU: ['EU', 'other', 'Europe'], W: ['World', 'other', 'World'] };

// One headline: opens the publisher's page. `mark` is the logo or the country in front of it
function story(i, mark, who = '') {
  if (!/^https?:\/\//.test(i.u)) return '';
  return `<a class="story" href="${esc(i.u)}" target="_blank" rel="noopener noreferrer">${mark}
    <span class="story-text"><span class="story-title">${esc(i.t)}</span>
    <small>${i.o ? '<span class="tag">Official</span>' : ''}${[who, i.s, ago(i.at), i.n > 1 ? `${i.n} sources` : ''].filter(Boolean).map(esc).join(' · ')}</small></span></a>`;
}
const areaMark = i => { const [t, kind, name] = AREAS[i.a] || AREAS.W; return `<span class="tick area ${kind}" title="${name}">${t}</span>`; };
const moreButton = n => (n > newsShown ? '<div class="more"><button type="button" class="btn" data-more>Show more</button></div>' : '');
const waiting = text => `<div class="card"><div class="empty">${esc(text)}</div></div>`;

/* ============================================================ the page */
async function loadNews(refresh) {
  await Promise.all(NEWS_NEEDS[state.newsTab].map(async k => {
    try { newsData[k] = await api(`/api/${k}${refresh ? '?refresh=1' : ''}`); newsError[k] = ''; }
    catch (e) { newsError[k] = e.message; }
    if (state.view === 'news') { renderNews(); renderHead(); }
  }));
  loadLogos();
}

function renderNews() {
  seg($('#newsSeg'), NEWS_TABS, state.newsTab, v => {
    state.newsTab = v; prefs.set('newsTab', v); newsShown = PAGE;
    renderNews(); renderHead(); loadNews();
  });
  $('#newsFind').hidden = PHONE || !['companies', 'financials'].includes(state.newsTab);
  $('#newsBody').innerHTML = { companies: companiesPart, financials: financialsPart, economy: economyPart, markets: marketsPart }[state.newsTab]();
}
// What a part shows until its answer is there, or when it couldn't be had
function missing(k, text) {
  if (newsData[k] && !newsData[k].later) return '';
  if (newsData[k]) return waiting('This comes with the next price update.');       // the phone's file is from before this page existed
  return waiting(newsError[k] ? `This couldn’t be read right now. ${newsError[k]}` : text);
}
const newsTime = () => { const d = newsData[NEWS_NEEDS[state.newsTab][0]]; return d && d.updated_at ? priceTime(new Date(d.updated_at * 1000)) : ''; };
// The user's biggest holdings first, then the rest of what they hold, then what they only follow
function inOrder(companies) {
  const at = new Map(state.data.holdings.map(h => [h.symbol, h.weight || 0]));
  return [...companies].sort((a, b) => (b.held - a.held) || (at.get(b.symbol) || 0) - (at.get(a.symbol) || 0));
}
const follow = '<div class="rows-foot">To follow another company here, <button type="button" class="link-btn inline" data-go="watchlist">add it to your Watchlist</button>.</div>';
const nobody = () => `<div class="card"><div class="empty">${icon('news', 'i big-i')}<h3>No companies yet</h3>
  <div>News about the companies you hold or watch shows up here.</div><br><button type="button" class="btn" data-go="watchlist">Open the Watchlist</button></div></div>`;

/* ---------- companies */
function companiesPart() {
  const wait = missing('news', 'Getting the latest news about your companies…');
  if (wait) return wait;
  const d = newsData.news, list = inOrder(d.companies);
  if (!list.length) return nobody();
  if (!list.some(c => c.symbol === newsOf)) newsOf = '';
  const one = list.find(c => c.symbol === newsOf);
  const pick = (c, inside, name) => `<button type="button" class="pick ${c === newsOf ? 'active' : ''}" data-pick="${esc(c)}" aria-pressed="${c === newsOf}" title="${esc(name)}" aria-label="${esc(name)}">${inside}</button>`;
  const strip = `<div class="picks" role="group" aria-label="Company">${pick('', '<span class="mark all">All</span>', 'All companies')}${list.map(c => pick(c.symbol, logo(c), shortName(c.name))).join('')}</div>`;
  let stories;
  if (one) stories = (d.news[newsOf] || []).map(i => ({ i, of: [one] }));
  else {
    const seen = new Map();             // the same article can be about several companies
    list.forEach(c => (d.news[c.symbol] || []).slice(0, 5).forEach(i => {
      if (seen.has(i.u)) seen.get(i.u).of.push(c); else seen.set(i.u, { i, of: [c] });
    }));
    stories = [...seen.values()].sort((a, b) => b.i.at - a.i.at);
  }
  const names = of => (of.length > 2 ? `${shortName(of[0].name)} and ${of.length - 1} more` : of.map(c => shortName(c.name)).join(', '));
  return `<div class="card">
    ${strip}
    <div class="card-head"><h2>${one ? esc(shortName(one.name)) : 'Latest about your companies'}</h2>
      ${one ? `<button type="button" class="btn" data-open="${esc(one.symbol)}">Chart and figures</button>` : ''}</div>
    ${stories.length ? `<div class="stories">${stories.slice(0, newsShown).map(s => story(s.i, logo(s.of[0]), one ? '' : names(s.of))).join('')}</div>${moreButton(stories.length)}`
      : `<div class="empty">No news${one ? ' about it' : ''} in the past few weeks.</div>`}
    ${follow}
  </div>${d.failed ? '<p class="page-note">Some news couldn’t be renewed just now, so parts of this list may be older.</p>' : ''}`;
}

/* ---------- financials */
// The newest quarter against the same one a year before: a percentage, or in words when one of them was a loss
function change(g, ccy) {
  if (!g) return '<span class="faint">—</span>';
  const when = g.year ? ` in ${g.end.slice(0, 4)}` : '';
  if (g.then <= 0) return g.now > 0 ? `<span class="up">loss a year before</span>` : `<span class="muted">${big(g.then, ccy)} a year before</span>`;
  if (g.now < 0) return `<span class="down">${big(g.then, ccy)} a year before</span>`;
  const p = g.now / g.then - 1;
  return `<span class="${tone(p)}">${p >= 9.995 ? `${num(p + 1, 0)} times as much` : pct(p, { dp: 1 })}${when}</span>`;
}
const PE_MEANS = 'How many years of today’s profit the share price adds up to. A low number means cheap for what it earns, a high one that people expect profits to grow.';

function financialsPart() {
  const wait = missing('financials', 'Getting your companies’ figures…');
  if (wait) return wait;
  const d = newsData.financials, all = inOrder(d.companies);
  if (!all.length) return nobody();
  const rows = all.filter(c => d.figures[c.symbol]), without = all.filter(c => !d.figures[c.symbol]);
  const bank = rows.some(c => d.figures[c.symbol].bank), tr = rows.some(c => isTR(c.symbol));
  return `<div class="card">
    <div class="card-head"><div><h2>How your companies are doing</h2><div class="sub">Their latest quarter, compared with the same quarter a year before. Click one for its history.</div></div></div>
    ${rows.length ? `<div class="table-wrap"><table class="data" id="figTable">
      <thead><tr><th class="l">Company</th><th>Quarter to</th><th>Sales</th><th>Profit</th><th title="How much of each 100 of sales is left as profit">Profit margin</th><th title="${PE_MEANS}">Price ÷ profit</th></tr></thead>
      <tbody>${rows.map(c => {
        const f = d.figures[c.symbol], q = f.quarters[f.quarters.length - 1] || f.years[f.years.length - 1], sales = f.bank ? q.interest : q.sales;
        const margin = !f.bank && sales > 0 && q.profit != null ? q.profit / sales : null;
        return `<tr class="click" data-open="${esc(c.symbol)}" tabindex="0">
          <td class="l">${stockCell(c)}</td>
          <td class="muted">${monthYear(q.end)}</td>
          <td><div class="cm">${big(sales, f.currency)}</div><div class="cs">${change(f.sales_growth, f.currency)}</div></td>
          <td><div class="cm${q.profit < 0 ? ' down' : ''}">${big(q.profit, f.currency)}</div><div class="cs">${change(f.profit_growth, f.currency)}</div></td>
          <td>${margin == null ? '<span class="faint">—</span>' : pct(margin, { sign: false, dp: 1 })}</td>
          <td>${f.pe ? f.pe.toFixed(1) : `<span class="faint">${f.profit < 0 ? 'Loss' : '—'}</span>`}</td></tr>`;
      }).join('')}</tbody></table></div>` : '<div class="empty">None of them has published figures.</div>'}
    <div class="notes-foot">
      ${PHONE ? '<p>These are for the latest quarter, compared with the same quarter a year before. Tap a company for its history.</p>' : ''}
      <p><b>Price ÷ profit</b> ${esc(PE_MEANS.charAt(0).toLowerCase() + PE_MEANS.slice(1).replace('How', 'how'))}</p>
      ${tr ? '<p>Prices rise fast in Türkiye, so part of the growth of Turkish companies is inflation. Some, like Turkish Airlines, report in dollars.</p>' : ''}
      ${bank ? '<p>For banks, sales are what they earn from interest after paying their own.</p>' : ''}
      ${without.length ? `<p>No figures for ${esc(andList(without.map(c => shortName(c.name))))}${without.length === 1 ? '' : ' (index funds don’t have any)'}.</p>` : ''}
    </div>
    ${follow}
  </div>`;
}

/* ---------- economy */
function rateCard(r) {
  const n = v => String(+v.toFixed(3)), say = p => (p[0] === p[1] ? n(p[1]) : `${n(p[0])}–${n(p[1])}`) + '%';
  const up = r.before && r.high > r.before[1];
  return `<div class="rate"><dt>${esc(r.bank)}<span>${esc(r.name)}</span></dt><dd>${say([r.low, r.high])}</dd>
    <span class="more">${r.before ? `${up ? 'Raised' : 'Cut'} from ${say(r.before)} on ${fmtDate(r.since)}` : 'No change for a long time'}</span></div>`;
}
function economyPart() {
  const wait = missing('economy', 'Getting the news about the economy…');
  if (wait) return wait;
  const d = newsData.economy, topic = topics().some(t => t[0] === state.topic) ? state.topic : 'big';
  const items = d.items.filter(i => (topic === 'big' ? i.b && i.k !== 'markets' : i.k === topic));
  return `${d.rates.length ? `<section class="band rates" aria-label="Interest rates">
      <div class="band-label">Central bank interest rates</div>
      <dl>${d.rates.map(rateCard).join('')}</dl>
      <p class="band-foot">When these go up, loans cost more and savings pay more, which often pulls share prices down. When they go down, the opposite.</p>
    </section>` : ''}
    <div class="card">
      <div class="card-head"><div class="seg" id="topicSeg" role="group" aria-label="Topic">${topics().map(([v, l]) => `<button type="button" data-topic="${v}" class="${v === topic ? 'active' : ''}" aria-pressed="${v === topic}">${l}</button>`).join('')}</div></div>
      ${items.length ? `<div class="stories">${items.slice(0, newsShown).map(i => story(i, areaMark(i))).join('')}</div>${moreButton(items.length)}` : '<div class="empty">Nothing new here.</div>'}
    </div>${d.failed.length ? `<p class="page-note">${d.failed.length > 4 ? 'Several sources aren’t answering just now' : `Not answering just now: ${esc(andList(d.failed))}`}. What was read before is still shown.</p>` : ''}`;
}

/* ---------- markets */
function marketsPart() {
  const wait = missing('markets', 'Getting the markets…');
  if (wait) return wait;
  const items = newsData.markets.items, groups = [...new Set(items.map(i => i.group))];
  const move = (i, k, dp) => {
    const v = i.moves[k];
    if (v == null) return '<span class="faint">—</span>';
    if (i.points) return `<span title="percentage points">${v < 0 ? MINUS : v > 0 ? '+' : ''}${Math.abs(v).toFixed(2)}</span>`;
    return `<span class="${tone(v)}">${pct(v, { dp })}</span>`;
  };
  const now = i => (i.price == null ? '—' : i.points ? i.price.toFixed(2) + '%' : i.currency ? price(i.price, i.currency)
    : i.price < 100 ? i.price.toFixed(i.price < 10 ? 4 : 2) : num(Math.round(i.price)));
  const news = newsData.economy && !newsData.economy.later ? newsData.economy.items.filter(i => i.k === 'markets') : [];
  return `<div class="card">
      <div class="card-head"><h2>Markets</h2></div>
      <div class="table-wrap"><table class="data" id="marketTable">
        <thead><tr><th class="l">Name</th><th>Now</th><th>Today</th><th>Week</th><th>Month</th><th>This year</th></tr></thead>
        ${groups.map(g => `<tbody><tr class="group"><th class="l" colspan="${PHONE ? 4 : 6}" scope="rowgroup">${esc(g)}</th></tr>${items.filter(i => i.group === g).map(i => `<tr>
          <td class="l"><span class="name">${esc(i.name)}</span><span class="cs in-name">${now(i)}</span></td><td class="cm">${now(i)}</td>
          <td>${move(i, 'D', 2)}</td><td>${move(i, '1W', 1)}</td><td>${move(i, '1M', 1)}</td><td>${move(i, 'YTD', 1)}</td></tr>`).join('')}</tbody>`).join('')}
      </table></div>
      <div class="rows-foot">“Today” is the last trading day when a market is closed.</div>
    </div>
    <div class="card"><div class="card-head"><h2>Market news</h2></div>
      ${news.length ? `<div class="stories">${news.slice(0, newsShown).map(i => story(i, areaMark(i))).join('')}</div>${moreButton(news.length)}`
        : `<div class="empty">${newsData.economy || newsError.economy ? 'Nothing new here.' : 'Getting the news…'}</div>`}
    </div>`;
}

document.addEventListener('click', e => {
  if (!e.target.closest) return;
  const pick = e.target.closest('[data-pick]'), topic = e.target.closest('[data-topic]'), open = e.target.closest('[data-open]');
  if (pick) { newsOf = pick.dataset.pick; newsShown = PAGE; redraw(`[data-pick="${CSS.escape(newsOf)}"]`); }
  else if (topic) { state.topic = topic.dataset.topic; prefs.set('topic', state.topic); newsShown = PAGE; redraw(`[data-topic="${state.topic}"]`); }
  else if (e.target.closest('[data-more]')) {
    const from = newsShown;
    newsShown += PAGE; renderNews();
    const next = $$('#newsBody .story')[from];
    if (next && e.detail === 0) next.focus();           // by keyboard: go on from the first new one
  } else if (open) openHolding(open.dataset.open);
});
document.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches && e.target.matches('tr[data-open]')) openHolding(e.target.dataset.open); });
// Drawing again would lose the keyboard's place and where the row of logos was scrolled to
function redraw(focus) {
  const x = $('.picks') ? $('.picks').scrollLeft : 0, keys = !!$('#newsBody :focus-visible');
  renderNews();
  if ($('.picks')) $('.picks').scrollLeft = x;
  if (keys && $(focus)) $(focus).focus();
}

/* ============================================================ on a stock's own page */
const companyData = {};
async function loadCompany(d) {
  const s = d.symbol;
  if (isFund(s)) return;
  if (!companyData[s]) $('#companyPart').innerHTML = '<div class="faint">Getting its figures and news…</div>';
  else drawCompany(d);
  try { companyData[s] = await api(`/api/company?symbol=${encodeURIComponent(s)}`); }
  catch { companyData[s] = companyData[s] || {}; }
  if (detailSymbol === s && $('#companyPart')) drawCompany(d);
}

function figuresSentence(f, d) {
  const end = f.quarters.length ? f.quarters[f.quarters.length - 1].end : f.years[f.years.length - 1].end, c = f.currency;
  if (f.sales == null || f.profit == null) return '';
  const what = f.bank ? 'it earned' : 'it sold for', more = f.bank ? ' from interest' : '';
  const left = f.margin > 0 ? `, ${pct(f.margin, { sign: false, dp: f.margin < 0.1 ? 1 : 0 })} of its sales` : '';
  const g = f.sales_growth, p = g && !g.year && g.then > 0 ? g.now / g.then - 1 : null;
  return `In the 12 months to ${monthYear(end)} ${what} <b>${big(f.sales, c)}</b>${more} and ${f.profit < 0 ? `lost <b class="down">${big(-f.profit, c)}</b>` : `made a profit of <b>${big(f.profit, c)}</b>${left}`}.`
    + (p != null && Math.abs(p) < 10 ? ` ${f.bank ? 'That income' : 'Sales'} in the latest quarter ${f.bank ? 'was' : 'were'} ${Math.abs(p) < 0.005 ? 'about the same as' : `<b class="${tone(p)}">${pct(Math.abs(p), { sign: false, dp: 0 })} ${p > 0 ? 'higher' : 'lower'}</b> than`} a year before${isTR(d.symbol) && c === 'TRY' ? ', inflation included' : ''}.` : '')
    + (f.pe ? ` The share price adds up to <b>${f.pe.toFixed(1)} years</b> of that profit.` : '');
}

function drawCompany(d) {
  const { figures: f, news, later } = companyData[d.symbol] || {}, el = $('#companyPart');
  const out = [];
  if (later) { el.innerHTML = ''; return; }
  if (f) {
    const by = prefs.get('figBy', 'years'), rows = f[by].length ? by : f.years.length ? 'years' : 'quarters', cols = [...f[rows]].reverse();
    const all = f.bank ? [['interest', 'Net interest income'], ['profit', 'Net profit'], ['assets', 'Total assets'], ['equity', 'Own capital']]
      : [['sales', 'Sales'], ['operating', 'Operating profit'], ['profit', 'Net profit'], ['margin', 'Profit margin'], ['free_cash', 'Free cash flow'], ['cash', 'Cash'], ['debt', 'Debt']];
    const value = (c, k) => {
      if (k === 'margin') return c.sales > 0 && c.profit != null ? `<span class="${c.profit < 0 ? 'down' : ''}">${pct(c.profit / c.sales, { sign: false, dp: 1 })}</span>` : '—';
      return c[k] == null ? '<span class="faint">—</span>' : `<span class="${c[k] < 0 ? 'down' : ''}">${big(c[k], f.currency)}</span>`;
    };
    const head = c => (rows === 'years' && c.end.slice(5, 7) === '12' ? c.end.slice(0, 4) : shortMonth(c.end));
    out.push(`<div class="part-head"><h3>Financials</h3><div class="seg small" id="figSeg" role="group" aria-label="Figures by"></div></div>
      <p class="figures-say">${figuresSentence(f, d)}</p>
      <div class="table-wrap"><table class="data fin"><thead><tr><th class="l">${rows === 'years' ? 'Year' : 'Quarter to'}</th>${cols.map(c => `<th>${head(c)}</th>`).join('')}</tr></thead>
      <tbody>${all.filter(([k]) => k === 'margin' || cols.some(c => c[k] != null)).map(([k, name]) => `<tr><th class="l" scope="row">${name}</th>${cols.map(c => `<td>${value(c, k)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
  }
  if (news && news.length) out.push(`<div class="part-head"><h3>News</h3></div><div class="stories">${news.slice(0, 6).map(i => story(i, '')).join('')}</div>`);
  else if (!f) out.push(`<div class="faint">${news ? 'No figures or recent news about it.' : 'Its figures and news couldn’t be read right now.'}</div>`);
  el.innerHTML = out.join('');
  if (f && $('#figSeg')) {
    const ways = [['years', 'Yearly'], ['quarters', 'Quarterly']].filter(([k]) => f[k].length);
    seg($('#figSeg'), ways, ways.some(w => w[0] === prefs.get('figBy', 'years')) ? prefs.get('figBy', 'years') : ways[0][0], v => { prefs.set('figBy', v); drawCompany(d); });
  }
}
