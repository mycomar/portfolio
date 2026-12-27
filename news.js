'use strict';
/* The News page (companies, financials, economy, markets), and the figures, comments and news on a stock's own page.
   News is shown day by day: each day is one line that says what mattered, and opens to everything from that day.
   News has five levels from good (green) to bad (red), companies three; the words always say it too.
   Loaded before app.js, whose helpers it uses once the page runs. Everything here is public, so hiding amounts changes nothing. */

const NEWS_TABS = [['companies', 'Companies'], ['financials', 'Financials'], ['economy', 'Economy'], ['markets', 'Markets']];
const NEWS_NEEDS = { companies: ['news', 'financials'], financials: ['financials'], economy: ['economy'], markets: ['markets', 'economy', 'week'] };
const topics = () => [['big', 'Big news'], ['rates', PHONE ? 'Rates' : 'Interest rates'], ['rules', 'Rules'], ['economy', 'Economy']];
const PAGE = 6;                        // financial headlines on a stock's page before "Show more"
const newsData = {}, newsError = {};   // the last answer, and what went wrong, for each of the four
const openDays = new Set();            // the days that are open, until the app is closed
let newsOf = '';                       // the company chosen on Companies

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

/* ---------- good or bad: mood.py decides for a headline, remarks.py for a company */
const LEVELS = { '2': ['good very', 'Good'], '1': ['good', 'Slightly good'], '0': ['neutral', 'Neutral'], '-1': ['bad', 'Slightly bad'], '-2': ['bad very', 'Bad'] };
const levelOf = m => LEVELS[Math.max(-2, Math.min(2, Math.round(m || 0)))];
const moodTag = i => `<span class="mood ${levelOf(i.m)[0]}">${levelOf(i.m)[1]}${i.y ? `: ${esc(i.y)}` : ''}</span>`;
// How many of a day's headlines are good and bad, and the level of them together: the average of those that say something.
// One alone decides only when it is the day's main headline
const tally = (items, main) => { const g = items.filter(i => i.m > 0).length, b = items.filter(i => i.m < 0).length; return { g, b, level: g + b < 2 && !main.m ? 0 : levelTogether(items) }; };
const levelTogether = items => { const v = items.map(i => i.m || 0).filter(Boolean), a = v.reduce((x, y) => x + y, 0) / (v.length || 1); return a > 1.2 ? 2 : a > 0.25 ? 1 : a < -1.2 ? -2 : a < -0.25 ? -1 : 0; };
const VERDICTS = { good: ['Doing well', 'rise'], mixed: ['Mixed', 'dot'], bad: ['Doing badly', 'fall'] };
const verdictTag = (v, text) => (VERDICTS[v] ? `<span class="verdict ${v}">${icon(VERDICTS[v][1])}${text || VERDICTS[v][0]}</span>` : '');
const verdictOf = symbol => (((newsData.financials || {}).figures || {})[symbol] || {}).verdict;
const badge = symbol => { const v = VERDICTS[verdictOf(symbol)] ? verdictOf(symbol) : ''; return v ? `<span class="how ${v}">${icon(VERDICTS[v][1])}</span>` : ''; };
const NEWS_MEANS = '<p class="page-note">From good to bad is meant for someone who owns shares. The app decides it from the words of the headline, with fixed rules, so it can be wrong. Neutral also means that the headline alone doesn’t tell.</p>';

// One headline: opens the publisher's page. `mark` is the logo or the country in front of it
function story(i, mark, { who = '', when = ago(i.at), top = false } = {}) {
  if (!/^https?:\/\//.test(i.u)) return '';
  return `<a class="story ${levelOf(i.m)[0]}" href="${esc(i.u)}" target="_blank" rel="noopener noreferrer">${mark}
    <span class="story-text"><span class="story-title">${esc(i.t)}</span>
    <small>${moodTag(i)}${top ? '<span class="tag">Important</span>' : ''}${i.o ? '<span class="tag">Official</span>' : ''}${[who, i.s, when, i.n > 1 ? `${i.n} sources` : ''].filter(Boolean).map(esc).join(' · ')}</small></span></a>`;
}
const areaMark = i => { const [t, kind, name] = AREAS[i.a] || AREAS.W; return `<span class="tick area ${kind}" title="${name}">${t}</span>`; };

/* ---------- day by day */
const WEEK_DAYS = 7, IMPORTANT = 3;
const midnight = d => new Date(d.getFullYear(), d.getMonth(), d.getDate());
const isoDay = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const clock = at => new Date(at * 1000).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }).replace(' ', '\u00a0');
const matters = i => i.w || 0;

/* `list` is [{ i: headline, mark, who, of: the companies it is about }]; `say(items, day)` makes the day's sentence from it.
   The past seven days come one by one, what is older in one line. */
function dayList(list, key, say) {
  const now = midnight(new Date()), days = new Map();
  [...list].sort((a, b) => b.i.at - a.i.at).forEach(s => {
    const d = midnight(new Date(s.i.at * 1000)), back = Math.max(0, Math.round((now - d) / 864e5)), k = back < WEEK_DAYS ? back : 'old';
    if (!days.has(k)) days.set(k, { back: k, date: back ? d : now, items: [] });
    days.get(k).items.push(s);
  });
  return `<div class="days">${[...days.values()].map(day => {
    const old = day.back === 'old', id = `${key}|${old ? 'old' : isoDay(day.date)}`, open = openDays.has(id), n = day.items.length;
    const name = old ? 'Earlier' : day.back === 0 ? 'Today' : day.back === 1 ? 'Yesterday' : day.date.toLocaleDateString('en-US', { weekday: 'long' });
    const date = old ? '' : day.date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
    const best = [...day.items].sort((a, b) => matters(b.i) - matters(a.i) || b.i.at - a.i.at);
    const top = best.slice(0, 3).filter(s => matters(s.i) >= IMPORTANT), main = best[0];
    const when = i => (old || day.back === 0 ? ago(i.at) : clock(i.at));
    const show = s => story(s.i, s.mark, { who: s.who, when: when(s.i), top: top.includes(s) });
    const title = `<span class="day-name">${name}</span><span class="day-date">${[date, n === 1 ? '' : `${n} headlines`].filter(Boolean).join(' · ')}</span>`;
    const { g, b, level } = tally(day.items.map(s => s.i), main.i), [mood, says] = levelOf(level);
    const count = n > 1 ? `<span class="tally"><b class="${mood}">${says}</b>${g + b ? `<span>${[g ? `${g} good` : '', b ? `${b} bad` : ''].filter(Boolean).join(', ')}</span>` : ''}</span>` : '';
    // One headline is its own summary
    if (n === 1) return `<section class="day single ${mood}"><div class="day-head"><span class="day-title">${title}</span></div><div class="stories">${show(main)}</div></section>`;
    const said = say(best, day);
    return `<section class="day ${mood}${open ? ' open' : ''}">
      <button type="button" class="day-head" data-day="${esc(id)}" aria-expanded="${open}">
        <span class="day-title">${title}${count}<svg class="i day-arrow" aria-hidden="true"><use href="#i-down"/></svg></span>
        ${said ? `<span class="day-say">${esc(said)}</span>` : ''}
        <span class="day-main ${levelOf(main.i.m)[0]}"><b>${top.length ? 'Most important' : 'Main headline'}${main.i.m ? `, ${levelOf(main.i.m)[1].toLowerCase()}` : ''}:</b> ${esc(main.i.t)}</span>
      </button>
      ${open ? `<div class="stories">${[...top, ...day.items.filter(s => !top.includes(s))].map(show).join('')}</div>` : ''}
    </section>`;
  }).join('')}</div>`;
}
// The first few of the subjects, in one sentence: "Deals at NVIDIA and ASELSAN, results at JPMorgan."
const sentence = parts => (parts.length ? `${parts[0].charAt(0).toUpperCase()}${andList(parts).slice(1)}.` : '');

const ABOUT = {      // what a headline is about (news.py): for several companies, and for one
  results: [who => `results at ${who}`, 'its results'], value: [(who, many) => `how expensive ${who} ${many ? 'are' : 'is'}`, 'how expensive it is'],
  rating: [who => `the credit rating of ${who}`, 'its credit rating'], dividend: [who => `dividends or buybacks at ${who}`, 'dividends or buybacks'],
  deals: [who => `deals at ${who}`, 'a deal or an order'], legal: [who => `courts or regulators at ${who}`, 'courts or regulators'],
  people: [who => `job changes at ${who}`, 'job changes'], shares: [who => `new shares or bonds at ${who}`, 'new shares or bonds'],
  analysts: [who => `analysts’ views on ${who}`, 'analysts’ views'], price: [who => `the share price of ${who}`, 'its share price'],
};
// "The Coca-Cola Company" -> "Coca-Cola", for in a sentence
const brief = name => shortName(name).replace(/^The\s+(.+)\s+Company$/i, '$1').replace(/\.com$/i, '');
function companySays(items, one) {
  const kinds = new Map(), worth = items.filter(s => matters(s.i) >= 1);        // in order of importance, because the items are
  (worth.length ? worth : items).forEach(s => { if (ABOUT[s.i.e]) kinds.set(s.i.e, [...new Set([...(kinds.get(s.i.e) || []), ...s.of.map(c => brief(c.name))])]); });
  const some = names => (names.length > 3 ? `${names.slice(0, 2).join(', ')} and ${names.length - 2} more` : andList(names));
  const parts = [...kinds].slice(0, 3).map(([k, names]) => (one ? ABOUT[k][1] : ABOUT[k][0](some(names), names.length > 1)));
  if (parts.length) return one ? `About ${andList(parts)}.` : `${parts[0].charAt(0).toUpperCase()}${parts.join('; ').slice(1)}.`;       // names have commas of their own
  return one ? '' : `General stories about ${some([...new Set(items.flatMap(s => s.of.map(c => brief(c.name))))])}.`;
}

const THEMES = { rates: 'interest rates', rules: 'new rules', inflation: 'inflation', jobs: 'jobs', trade: 'trade', energy: 'oil and energy', housing: 'housing',
  budget: 'taxes and debt', growth: 'economic growth', money: 'currencies', shoppers: 'what people spend' };
function economySays(items, day, rates) {
  const iso = isoDay(day.date), say = p => (p[0] === p[1] ? `${p[1]}` : `${p[0]}–${p[1]}`) + '%';
  const moved = day.back === 'old' ? [] : (rates || []).filter(r => r.before && r.since === iso)
    .map(r => `The interest rate of the ${r.bank === 'TCMB' ? 'Turkish central bank' : r.bank} went ${r.high > r.before[1] ? 'up' : 'down'} from ${say(r.before)} to ${say([r.low, r.high])}.`);
  const themes = new Map();
  items.forEach(({ i }) => { if (THEMES[i.e]) themes.set(i.e, new Set([...(themes.get(i.e) || []), i.a])); });
  const where = a => andList(['US', 'TR', 'EU'].filter(x => a.has(x)).map(x => ({ US: 'the US', TR: 'Türkiye', EU: 'Europe' }[x])));
  const places = new Map();              // "Interest rates and new rules in the US; inflation in Türkiye"
  [...themes].slice(0, 3).forEach(([k, a]) => places.set(where(a), [...(places.get(where(a)) || []), THEMES[k]]));
  const parts = [...places].map(([place, what]) => andList(what) + (place ? ` in ${place}` : ''));
  return [...moved, parts.length ? sentence([parts.join('; ')]) : ''].filter(Boolean).join(' ');
}
function marketSays(day) {
  const m = ((newsData.markets || {}).days || {})[isoDay(day.date)];
  if (!m || day.back === 'old') return '';
  const parts = [['XU100.IS', 'the BIST 100'], ['^GSPC', 'the S&P 500'], ['GC=F', 'gold']].filter(([k]) => m[k] != null && (m[k] || k !== 'GC=F'))        // exactly 0: it wasn't traded
    .map(([k, name]) => (Math.abs(m[k]) < 5e-4 ? `${name} hardly moved` : `${name} ${m[k] > 0 ? 'rose' : 'fell'} ${pct(Math.abs(m[k]), { sign: false, dp: 1 })}`));
  return m['XU100.IS'] == null && m['^GSPC'] == null ? '' : sentence(parts);
}
const waiting = text => `<div class="card"><div class="empty">${esc(text)}</div></div>`;

/* ============================================================ the page */
async function loadNews(refresh) {
  await Promise.all(NEWS_NEEDS[state.newsTab].map(async k => {
    try { newsData[k] = await api(`/api/${k}${refresh ? '?refresh=1' : ''}`); newsError[k] = ''; }
    catch (e) { newsError[k] = e.message; }
    if (state.view === 'news') { redraw(); renderHead(); }
  }));
  loadLogos();
}

function renderNews() {
  seg($('#newsSeg'), NEWS_TABS, state.newsTab, v => {
    state.newsTab = v; prefs.set('newsTab', v);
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
  const strip = `<div class="picks" role="group" aria-label="Company">${pick('', '<span class="mark all">All</span>', 'All companies')}${list.map(c => pick(c.symbol, logo(c) + badge(c.symbol), shortName(c.name) + (verdictOf(c.symbol) ? `: ${VERDICTS[verdictOf(c.symbol)][0].toLowerCase()}` : ''))).join('')}</div>
    ${list.some(c => verdictOf(c.symbol)) ? `<div class="how-key">How each company is doing, from its latest figures: ${Object.keys(VERDICTS).map(v => verdictTag(v)).join('')}</div>` : ''}`;
  const names = of => (of.length > 2 ? `${shortName(of[0].name)} and ${of.length - 1} more` : of.map(c => shortName(c.name)).join(', '));
  const seen = new Map();             // the same article can be about several companies
  (one ? [one] : list).forEach(c => (d.news[c.symbol] || []).forEach(i => {
    const s = seen.get(i.u);
    if (s) { s.of.push(c); if (matters(i) > matters(s.i)) s.i = i; } else seen.set(i.u, { i, of: [c] });
  }));
  const stories = [...seen.values()].map(s => ({ ...s, mark: logo(s.of[0]), who: one ? '' : names(s.of) }));
  return `<div class="card">
    ${strip}
    <div class="card-head"><h2>${one ? `${esc(shortName(one.name))} ${verdictTag(verdictOf(one.symbol))}` : 'Your companies, day by day'}</h2>
      ${one ? `<button type="button" class="btn" data-open="${esc(one.symbol)}">Chart and figures</button>` : ''}</div>
    ${stories.length ? dayList(stories, `companies ${newsOf}`, items => companySays(items, one)) : `<div class="empty">No news${one ? ' about it' : ''} in the past few weeks.</div>`}
    ${follow}
  </div>${NEWS_MEANS}${d.failed ? '<p class="page-note">Some news couldn’t be renewed just now, so parts of this list may be older.</p>' : ''}`;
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
const usual = f => { const r = (f.remarks || []).find(x => x.k === 'price'); return r && r.v !== '—' ? r.chip : ''; };
const PE_MEANS = 'How many years of today’s profit the share price adds up to. A low number means cheap for what it earns, a high one that people expect profits to grow.';

// Most Turkish companies report with inflation taken out, banks don't: that decides what their growth means
function inflationNote(list) {
  const lira = list.filter(([, f]) => f.currency === 'TRY'), names = x => esc(andList(x.map(([c]) => shortName(c.name))));
  const inside = lira.filter(([, f]) => f.real === false), unsure = lira.filter(([, f]) => f.real == null), out = lira.filter(([, f]) => f.real === true);
  return (inside.length ? `<p>The growth of ${names(inside)} includes Turkish inflation, about 30% a year lately, so it looks bigger than it is.${out.length ? ' For the other companies that report in lira it has already been taken out.' : ''}</p>` : '')
    + (!inside.length && out.length ? '<p>Turkish inflation has already been taken out of the growth of the companies that report in lira.</p>' : '')
    + (unsure.length ? `<p>For ${names(unsure)} it isn’t clear whether the growth includes inflation.</p>` : '');
}

function financialsPart() {
  const wait = missing('financials', 'Getting your companies’ figures…');
  if (wait) return wait;
  const d = newsData.financials, all = inOrder(d.companies);
  if (!all.length) return nobody();
  const rows = all.filter(c => d.figures[c.symbol]), without = all.filter(c => !d.figures[c.symbol]);
  const bank = rows.some(c => d.figures[c.symbol].bank);
  const span = !PHONE ? 6 : matchMedia('(max-width: 350px)').matches ? 3 : 4;       // as many columns as the phone's styles leave
  return `<div class="card">
    <div class="card-head"><div><h2>How your companies are doing</h2><div class="sub">Their latest quarter, compared with the same quarter a year before. Click one for its history.</div></div></div>
    ${rows.some(c => d.figures[c.symbol].verdict) ? `<div class="verdicts">${Object.keys(VERDICTS).map(v => [v, rows.filter(c => d.figures[c.symbol].verdict === v).length]).filter(x => x[1]).map(([v, n]) => verdictTag(v, `${n} ${VERDICTS[v][0].toLowerCase()}`)).join('')}</div>` : ''}
    ${rows.length ? `<div class="table-wrap"><table class="data" id="figTable">
      <thead><tr><th class="l">Company</th><th>Quarter to</th><th>Sales</th><th>Profit</th><th title="How much of each 100 of sales is left as profit">Profit margin</th><th title="${PE_MEANS}">Price ÷ profit</th></tr></thead>
      <tbody>${rows.map(c => {
        const f = d.figures[c.symbol], q = f.quarters[f.quarters.length - 1] || f.years[f.years.length - 1], sales = f.bank ? q.interest : q.sales;
        const margin = !f.bank && sales > 0 && q.profit != null ? q.profit / sales : null;
        return `<tr class="click ${f.verdict || ''}" data-open="${esc(c.symbol)}" tabindex="0">
          <td class="l">${stockCell(c)}</td>
          <td class="muted">${monthYear(q.end)}</td>
          <td><div class="cm">${big(sales, f.currency)}</div><div class="cs">${change(f.sales_growth, f.currency)}</div></td>
          <td><div class="cm${q.profit < 0 ? ' down' : ''}">${big(q.profit, f.currency)}</div><div class="cs">${change(f.profit_growth, f.currency)}</div></td>
          <td>${margin == null ? '<span class="faint">—</span>' : pct(margin, { sign: false, dp: 1 })}</td>
          <td><div class="cm">${f.pe ? f.pe.toFixed(1) : `<span class="faint">${f.profit < 0 ? 'Loss' : '—'}</span>`}</div><div class="cs">${esc(usual(f))}</div></td></tr>
          ${f.short || f.verdict ? `<tr class="click said ${f.verdict || ''}" data-open="${esc(c.symbol)}"><td class="l" colspan="${span}">${verdictTag(f.verdict)} ${esc(PHONE ? f.short : f.short.replace(/ ?Compared with its profit.*$/, ''))}</td></tr>` : ''}`;      // on the Mac how its price compares is in the last column
      }).join('')}</tbody></table></div>` : '<div class="empty">None of them has published figures.</div>'}
    <div class="notes-foot">
      ${PHONE ? '<p>These are for the latest quarter, compared with the same quarter a year before. Tap a company for its history.</p>' : ''}
      ${rows.some(c => d.figures[c.symbol].verdict) ? '<p><b>Doing well, mixed or badly</b> is about the business: whether its sales and profit grow, how much of its sales is left as profit, and its debt and cash. It says nothing about whether the share price is high or low.</p>' : ''}
      <p><b>Price ÷ profit</b> ${esc(PE_MEANS.charAt(0).toLowerCase() + PE_MEANS.slice(1).replace('How', 'how'))}</p>
      <p>“Usual” compares it with the company’s own past four years.</p>
      ${inflationNote(rows.filter(c => isTR(c.symbol)).map(c => [c, d.figures[c.symbol]]))}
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
      ${items.length ? dayList(items.map(i => ({ i, mark: areaMark(i) })), `economy ${topic}`, (list, day) => economySays(topic === 'big' || topic === 'economy' ? list : [], day, topic === 'big' || topic === 'rates' ? d.rates : [])) : '<div class="empty">Nothing new here.</div>'}
    </div>${NEWS_MEANS}${d.failed.length ? `<p class="page-note">${d.failed.length > 4 ? 'Several sources aren’t answering just now' : `Not answering just now: ${esc(andList(d.failed))}`}. What was read before is still shown.</p>` : ''}`;
}

/* ---------- markets */
const levelChip = m => { const [cls, text] = levelOf(m); return `<b class="level ${cls}">${text}</b>`; };
// The past seven days in a few sentences (ideas.py): the US, Türkiye and the user's own companies
function weekPart() {
  const w = newsData.week;
  if (!w || w.later) return w || newsError.week ? '' : waiting('Looking at the past week…');
  const dayMonth = iso => parseISO(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
  const rows = [...w.markets, ...(w.mine ? [{ ...w.mine, name: 'Your stocks' }] : [])].filter(r => r.text);
  return !rows.length ? '' : `<div class="card"><div class="card-head"><h2>The past week</h2><div class="week-dates">${dayMonth(w.start)} to ${dayMonth(w.end)}</div></div>
    <div class="week">${rows.map(r => `<section class="week-row"><h3>${esc(r.name)} ${levelChip(r.level)}</h3><p>${esc(r.text)}</p>
      ${r.main ? `<div class="stories">${story(r.main, '')}</div>` : ''}</section>`).join('')}</div>
  </div>`;
}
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
  return `${weekPart()}<div class="card">
      <div class="card-head"><h2>Markets</h2></div>
      <div class="table-wrap"><table class="data" id="marketTable">
        <thead><tr><th class="l">Name</th><th>Now</th><th>Today</th><th>Week</th><th>Month</th><th>This year</th></tr></thead>
        ${groups.map(g => `<tbody><tr class="group"><th class="l" colspan="${PHONE ? 4 : 6}" scope="rowgroup">${esc(g)}</th></tr>${items.filter(i => i.group === g).map(i => `<tr>
          <td class="l"><span class="name">${esc(i.name)}</span><span class="cs in-name">${now(i)}</span></td><td class="cm">${now(i)}</td>
          <td>${move(i, 'D', 2)}</td><td>${move(i, '1W', 1)}</td><td>${move(i, '1M', 1)}</td><td>${move(i, 'YTD', 1)}</td></tr>`).join('')}</tbody>`).join('')}
      </table></div>
      <div class="rows-foot">“Today” is the last trading day when a market is closed.</div>
    </div>
    <div class="card"><div class="card-head"><h2>Market news, day by day</h2></div>
      ${news.length ? dayList(news.map(i => ({ i, mark: areaMark(i) })), 'markets', (_, day) => marketSays(day)) : `<div class="empty">${newsData.economy || newsError.economy ? 'Nothing new here.' : 'Getting the news…'}</div>`}
    </div>${news.length ? NEWS_MEANS : ''}`;
}

document.addEventListener('click', e => {
  if (!e.target.closest) return;
  const pick = e.target.closest('[data-pick]'), topic = e.target.closest('[data-topic]'), open = e.target.closest('[data-open]');
  const day = e.target.closest('[data-day]');
  if (pick) { newsOf = pick.dataset.pick; redraw(`[data-pick="${CSS.escape(newsOf)}"]`); }
  else if (topic) { state.topic = topic.dataset.topic; prefs.set('topic', state.topic); redraw(`[data-topic="${state.topic}"]`); }
  else if (day) {
    const id = day.dataset.day;
    if (!openDays.delete(id)) openDays.add(id);
    if (day.closest('#companyPart')) drawCompanyNews(); else renderNews();
    const again = $$('[data-day]').find(x => x.dataset.day === id);           // it was drawn anew: keep the keyboard's place
    if (again) again.focus({ preventScroll: true });
    loadLogos();
  } else if (e.target.closest('[data-more]')) {
    companyMore = true; drawCompanyNews();
    const next = $$('#companyNews .financial .story')[PAGE];
    if (next && e.detail === 0) next.focus();           // by keyboard: go on from the first new one
  } else if (open) openHolding(open.dataset.open);
});
document.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches && e.target.matches('tr[data-open]')) openHolding(e.target.dataset.open); });
// Drawing again would lose the keyboard's place and where the row of logos was scrolled to
function redraw(focus) {
  const x = $('.picks') ? $('.picks').scrollLeft : 0, keys = !!$('#newsBody :focus-visible');
  renderNews();
  if ($('.picks')) $('.picks').scrollLeft = x;
  if (keys && focus && $(focus)) $(focus).focus();
}

/* ============================================================ on a stock's own page */
const companyData = {};
const MONEY = ['results', 'value', 'rating', 'dividend', 'deals', 'shares', 'analysts', 'price'];
let companyOf = null, companyMore = false, figChart = null;       // the stock whose page is open; all its financial headlines shown; its chart
document.addEventListener('close', () => { if (figChart) { figChart.destroy(); figChart = null; } }, true);

async function loadCompany(d) {
  const s = d.symbol;
  if (isFund(s)) return;
  if (!companyOf || companyOf.symbol !== s) companyMore = false;
  companyOf = d;
  if (!companyData[s]) $('#companyPart').innerHTML = '<div class="faint">Getting its figures and news…</div>';
  else drawCompany(d);
  const here = () => detailSymbol === s && $('#companyPart');
  // Its P/E is shown next to those of the user's other companies
  if (!newsData.financials) api('/api/financials').then(r => { newsData.financials = r; if (here() && companyData[s]) drawCompany(d); }, () => {});
  try { companyData[s] = await api(`/api/company?symbol=${encodeURIComponent(s)}`); }
  catch { companyData[s] = companyData[s] || {}; }
  if (here()) drawCompany(d);
}

const MARKS = { good: ['i-check', 'Good'], watch: ['i-alert', 'Not good'] };
function remark(r) {
  const [sign, means] = MARKS[r.mark] || ['i-dot', ''];
  return `<details class="remark ${r.mark}" ${r.k === 'price' ? 'open' : ''}><summary><svg class="i" ${means ? `role="img" aria-label="${means}"` : 'aria-hidden="true"'}><use href="#${sign}"/></svg>
    <span class="remark-head"><span class="remark-name">${esc(r.title)}</span><b>${esc(r.v)}</b>${r.chip ? `<span class="tag">${esc(r.chip)}</span>` : ''}</span><svg class="i day-arrow" aria-hidden="true"><use href="#i-down"/></svg></summary>
    <p>${esc(r.text)}</p></details>`;
}
// Bars for a few numbers: [name, value, is it this one?, logo]
function bars(rows) {
  const v = rows.map(r => r[1]).sort((a, b) => a - b), top = Math.min(v[v.length - 1], 3 * v[Math.floor((v.length - 1) / 2)]);        // one huge number shouldn't flatten the others
  return `<div class="bars">${rows.map(([name, n, on, mark]) => `<div class="bar${on ? ' on' : ''}">${mark || ''}<span class="bar-name">${esc(name)}</span>
    <span class="bar-line"><i${n > top ? ' class="cut"' : ''} style="width:${Math.max(2, Math.min(100, n / top * 100)).toFixed(1)}%"></i></span><b>${n.toFixed(1)}</b></div>`).join('')}</div>`;
}
function priceCompared(f, d) {
  if (!f.pe) return '';
  const past = (f.pe_past || []).slice(-4), name = day => (day.slice(5, 7) === '12' ? `End of ${day.slice(0, 4)}` : monthYear(day));
  const all = newsData.financials && newsData.financials.figures ? newsData.financials : { companies: [], figures: {} };
  const others = all.companies.filter(c => c.symbol !== d.symbol && isTR(c.symbol) === isTR(d.symbol) && (all.figures[c.symbol] || {}).pe).map(c => [brief(c.name), all.figures[c.symbol].pe, false, logo(c)]);
  const next = [...others, [brief(d.name), f.pe, true, logo(d)]].sort((a, b) => a[1] - b[1]);
  const parts = [past.length ? `<div><h4>Price ÷ profit over the years</h4>${bars([...past.map(([day, v]) => [name(day), v]), ['Now', f.pe, true]])}</div>` : '',
    others.length ? `<div><h4>Next to your other ${isTR(d.symbol) ? 'Turkish' : 'US'} companies</h4>${bars(next)}</div>` : ''].filter(Boolean);
  return parts.length ? `<div class="compared">${parts.join('')}</div>` : '';
}

function drawCompany(d) {
  const { figures: f, news, later } = companyData[d.symbol] || {}, el = $('#companyPart');
  if (figChart) { figChart.destroy(); figChart = null; }
  if (later) { el.innerHTML = ''; return; }
  if ($('#verdictHere')) $('#verdictHere').innerHTML = verdictTag((f || {}).verdict);
  const out = [], opened = new Map($$('#companyPart .remark').map(x => [$('.remark-name', x).textContent, x.open]));
  if (f) {
    const by = prefs.get('figBy', 'years'), rows = f[by].length ? by : f.years.length ? 'years' : 'quarters', cols = [...f[rows]].reverse();
    const all = f.bank ? [['interest', 'Net interest income'], ['profit', 'Net profit'], ['assets', 'Total assets'], ['equity', 'Own capital']]
      : [['sales', 'Sales'], ['operating', 'Operating profit'], ['profit', 'Net profit'], ['margin', 'Profit margin'], ['free_cash', 'Free cash flow'], ['cash', 'Cash'], ['debt', 'Debt'], ['equity', 'Own capital']];
    const value = (c, k) => {
      if (k === 'margin') return c.sales > 0 && c.profit != null ? `<span class="${c.profit < 0 ? 'down' : ''}">${pct(c.profit / c.sales, { sign: false, dp: 1 })}</span>` : '—';
      return c[k] == null ? '<span class="faint">—</span>' : `<span class="${c[k] < 0 ? 'down' : ''}">${big(c[k], f.currency)}</span>`;
    };
    const head = c => (rows === 'years' && c.end.slice(5, 7) === '12' ? c.end.slice(0, 4) : shortMonth(c.end));
    const stat = (label, v) => `<div><div class="label">${label}</div><div class="v">${v}</div></div>`, what = f.bank ? 'Interest income' : 'Sales';
    if (f.remarks && f.remarks.length) out.push(`<div class="part-head"><h3>What its numbers say</h3>${verdictTag(f.verdict)}</div>
      ${f.short ? `<p class="short">${esc(f.short)}</p>` : ''}
      ${f.remarks.filter(r => r.k === 'price').map(remark).join('')}${priceCompared(f, d)}
      ${f.remarks.filter(r => r.k !== 'price').map(remark).join('')}
      <p class="page-note">The app writes this from the company’s own figures, with fixed rules. It explains the numbers; it isn’t advice to buy or sell.</p>`);
    out.push(`<div class="part-head"><h3>Financials</h3><div class="seg small" id="figSeg" role="group" aria-label="Figures by"></div></div>
      <div class="stats-grid figs-now">${stat('The whole company costs', big(f.value, f.currency))}${stat(`${what}, 12 months`, big(f.sales, f.currency))}
        ${stat('Profit, 12 months', `<span class="${f.profit < 0 ? 'down' : ''}">${big(f.profit, f.currency)}</span>`)}${stat('Price ÷ own capital', f.pb ? f.pb.toFixed(f.pb < 10 ? 2 : 1) : '—')}</div>
      <div class="legend fig-legend"><span><i class="box pale"></i>${what}</span><span><i class="box"></i>Net profit</span></div>
      <div class="chart-box fig-box"><canvas id="figChart" role="img" aria-label="${what} and net profit; the numbers are in the table below"></canvas></div>
      <div class="table-wrap"><table class="data fin"><thead><tr><th class="l">${rows === 'years' ? 'Year' : 'Quarter to'}</th>${cols.map(c => `<th>${head(c)}</th>`).join('')}</tr></thead>
      <tbody>${all.filter(([k]) => k === 'margin' || cols.some(c => c[k] != null)).map(([k, name]) => `<tr><th class="l" scope="row">${name}</th>${cols.map(c => `<td>${value(c, k)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
      ${isTR(d.symbol) && f.currency === 'TRY' ? `<p class="page-note">${!f.real ? 'Turkish inflation is in these figures, so part of the growth is rising prices.'
        : rows === 'years' ? 'The last two years can be compared. Older ones are in the lira of their time, so part of the growth between them is inflation.'
          : 'Compare the latest quarter with the same one a year before: inflation has been taken out between those two.'}</p>` : ''}`);
  }
  out.push('<div id="companyNews"></div>');
  if (!f && !(news && news.length)) out.push(`<div class="faint">${news ? 'No figures or recent news about it.' : 'Its figures and news couldn’t be read right now.'}</div>`);
  el.innerHTML = out.join('');
  $$('.remark', el).forEach(x => { const was = opened.get($('.remark-name', x).textContent); if (was != null) x.open = was; });
  if (f) {
    const ways = [['years', 'Yearly'], ['quarters', 'Quarterly']].filter(([k]) => f[k].length), by = ways.some(w => w[0] === prefs.get('figBy', 'years')) ? prefs.get('figBy', 'years') : ways[0][0];
    seg($('#figSeg'), ways, by, v => { prefs.set('figBy', v); drawCompany(d); });
    drawFigures(f, f[by], by);
  }
  drawCompanyNews();
  loadLogos();
}

// First what is about money, newest first; then everything, day by day
function drawCompanyNews() {
  const el = $('#companyNews'), d = companyOf, news = (companyData[d.symbol] || {}).news || [];
  if (!el || !news.length) return;
  const money = news.filter(i => MONEY.includes(i.e)), shown = companyMore ? money : money.slice(0, PAGE);
  el.innerHTML = `${money.length ? `<div class="part-head"><h3>Financial news</h3></div>
      <div class="stories financial">${shown.map(i => story(i, '', { top: matters(i) >= IMPORTANT + 1 })).join('')}</div>
      ${money.length > shown.length ? `<div class="more"><button type="button" class="btn" data-more>Show ${money.length - shown.length} more</button></div>` : ''}` : ''}
    <div class="part-head"><h3>All its news, day by day</h3></div>
    ${dayList(news.map(i => ({ i, mark: '', of: [d] })), `page ${d.symbol}`, items => companySays(items, d))}${NEWS_MEANS}`;
}

function drawFigures(f, rows, by) {
  if (!window.Chart || !$('#figChart')) return;
  chartBase();
  const main = f.bank ? 'interest' : 'sales', s1 = cssVar('--s1'), look = { borderRadius: 4, borderSkipped: 'start', maxBarThickness: 34, categoryPercentage: 0.66, barPercentage: 0.94 };
  figChart = new Chart($('#figChart'), {
    type: 'bar',
    data: {
      labels: rows.map(c => (by === 'years' && c.end.slice(5, 7) === '12' ? c.end.slice(0, 4) : monthYear(c.end))),
      datasets: [{ label: f.bank ? 'Interest income' : 'Sales', data: rows.map(c => c[main] ?? null), backgroundColor: alpha(s1, 0.36), ...look },
        { label: 'Net profit', data: rows.map(c => c.profit ?? null), backgroundColor: s1, ...look }],
    },
    options: {
      animation: false, responsive: true, maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
      scales: { x: { grid: { display: false }, border: { display: false }, ticks: { maxRotation: 0 } },
        y: { position: 'right', grid: { color: c => cssVar(c.tick.value === 0 ? '--axis' : '--line') }, border: { display: false }, ticks: { maxTicksLimit: 4, padding: 8, callback: v => (v ? big(v, f.currency).replace(/\.0+(?=\D|$)/, '') : '0') } } },
      plugins: { legend: { display: false }, tooltip: { ...tooltipStyle(), callbacks: { label: it => ` ${it.dataset.label}: ${big(it.raw, f.currency)}` } } },
    },
  });
}
