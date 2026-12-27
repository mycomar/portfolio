'use strict';
/* The weekly look on the Watchlist page: how the past week went, and which companies stand out by the fixed rules of ideas.py.
   It shows what speaks for each and what against it; it never says what to buy. Loaded before app.js, whose helpers it uses. */

const SHORT_LISTS = { wait: 'Wait', watch: 'Warnings' };          // three names have to fit next to each other on the phone
const LISTS = [['look', 'Worth a look', 'Doing well by their figures, and the price isn’t high for the company itself or next to others.'],
  ['wait', 'Wait and see', 'Doing well too, but something speaks for patience: a high price, a sharp fall, or bad news this week.'],
  ['watch', 'Warning signs', 'Companies you have or watch where something got worse: weak figures, bad news or a sharp fall.']];
const lookOpen = new Set();            // the companies that are open, until the app is closed
let lookData = null, lookError = '', lookComing = false;
const lookRows = () => (lookData && lookData.look ? LISTS.flatMap(([k]) => lookData[k]) : []);

// The Mac reads the companies' figures a few at a time, so it is asked again until all of them are there
async function loadLook() {
  if (lookComing) return;
  lookComing = true;
  try {
    for (let before = Infinity; ;) {
      lookData = await api('/api/look');
      lookError = '';
      if (state.view !== 'watchlist') break;
      renderLook();
      loadLogos();
      if (PHONE || !lookData.left || lookData.left >= before) break;
      before = lookData.left;
    }
  } catch (e) { lookError = e.message; renderLook(); }
  lookComing = false;
}

const levelChip = m => { const [cls, text] = levelOf(m); return `<b class="level ${cls}">${text}</b>`; };
const dayMonth = iso => parseISO(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });

function weekPart() {
  const w = lookData.week, rows = [...w.markets, ...(w.mine ? [{ ...w.mine, name: 'Your companies' }] : [])].filter(r => r.text);
  if (!rows.length) return '';
  return `<div class="card"><div class="card-head"><h2>The past week</h2><div class="week-dates">${dayMonth(w.start)} to ${dayMonth(w.end)}</div></div>
    <div class="week">${rows.map(r => `<section class="week-row"><h3>${esc(r.name)} ${levelChip(r.level)}</h3><p>${esc(r.text)}</p>
      ${r.main ? `<div class="stories">${story(r.main, '')}</div>` : ''}</section>`).join('')}</div>
  </div>`;
}

function idea(r, kind) {
  const list = (items, cls, sign) => items.map(t => `<li class="${cls}"><svg class="i" aria-hidden="true"><use href="#${sign}"/></svg>${esc(t)}</li>`).join('');
  const move = ([k, name]) => `<div><div class="label">${name}</div><div class="v ${tone(r.moves[k])}">${r.moves[k] == null ? '—' : pct(r.moves[k], { dp: 1 })}</div></div>`;
  const facts = r.remarks.filter(x => x.v && x.v !== '—').map(x => `<div><dt>${esc(x.title)}</dt><dd>${esc(x.v)}${x.chip ? ` <small class="${x.mark === 'good' ? 'up' : x.mark === 'watch' ? 'down' : ''}">${esc(x.chip)}</small>` : ''}</dd></div>`).join('');
  const page = !PHONE || r.held || r.watched;
  return `<details class="idea" data-idea="${esc(r.symbol)}" ${lookOpen.has(r.symbol) ? 'open' : ''}>
    <summary>${logo(r)}<span class="idea-name"><b>${esc(shortName(r.name))}</b>${r.held ? '<span class="tag">You have it</span>' : r.watched ? '<span class="tag">Watching</span>' : ''}<small>${esc(r.why)}</small></span>
      <span class="idea-pe"><b>${r.pe ? r.pe.toFixed(1) : 'Loss'}</b><small>${r.pe ? 'P/E' : ''}</small></span><svg class="i day-arrow" aria-hidden="true"><use href="#i-down"/></svg></summary>
    <div class="idea-body">
      <div class="for-against"><div><h4>What speaks for it</h4><ul>${list(r.good, 'good', 'i-check') || '<li>Nothing stands out.</li>'}</ul></div>
        <div><h4>What speaks against it</h4><ul>${list(r.bad, 'bad', 'i-alert') || '<li>Nothing in its figures stands out. That doesn’t mean there is no risk.</li>'}</ul></div></div>
      <h4>Share price</h4><div class="idea-moves">${[['1W', 'Week'], ['1M', 'Month'], ['3M', '3 months'], ['1Y', 'Year']].map(move).join('')}</div>
      <h4>Its figures</h4><dl class="idea-facts">${facts}</dl>
      ${r.news.main ? `<h4>In this week’s news</h4><div class="stories">${story(r.news.main, '')}</div>` : ''}
      <div class="idea-do">${r.held || r.watched ? '' : `<button type="button" class="btn" data-follow="${esc(r.symbol)}">${icon('watch')}Add to Watchlist</button>`}
        ${page ? `<button type="button" class="btn" data-open="${esc(r.symbol)}">Chart, figures and news</button>` : '<span class="faint">Add it to see its chart and all its news here.</span>'}</div>
    </div></details>`;
}

function renderLook() {
  const el = $('#lookPart');
  if (!lookData) { el.innerHTML = lookError ? waiting(`The weekly look couldn’t be read right now. ${lookError}`) : waiting('Looking at the past week…'); return; }
  if (lookData.later) { el.innerHTML = waiting('The weekly look comes with the next price update.'); return; }
  const kind = LISTS.some(l => l[0] === state.list) ? state.list : 'look', [, , means] = LISTS.find(l => l[0] === kind);
  const rows = lookData[kind], part = (name, tr) => { const list = rows.filter(r => isTR(r.symbol) === tr); return list.length ? `<h3 class="idea-market">${name}</h3>${list.map(r => idea(r, kind)).join('')}` : ''; };
  el.innerHTML = `${weekPart()}
    <div class="card"><div class="card-head"><h2>Companies that stand out</h2></div>
      <div class="seg" id="lookSeg" role="group" aria-label="List">${LISTS.map(([k, name]) => `<button type="button" data-list="${k}" class="${k === kind ? 'active' : ''}" aria-pressed="${k === kind}">${(PHONE && SHORT_LISTS[k]) || name} <span class="count">${lookData[k].length}</span></button>`).join('')}</div>
      <p class="list-means">${means}</p>
      ${lookData.left ? `<div class="look-left" role="status"><span>${PHONE ? 'More companies come with the next updates' : 'Reading the figures'}: ${lookData.all - lookData.left} of ${lookData.all}</span><i><i style="width:${((1 - lookData.left / lookData.all) * 100).toFixed(0)}%"></i></i></div>` : ''}
      ${part('US', false)}${part('Borsa Istanbul', true)}
      ${rows.length ? '' : `<div class="empty">${lookData.left && kind !== 'watch' ? 'Not enough companies have been read yet to compare them.' : kind === 'watch' ? 'No warning signs at the companies you have or watch.' : 'No company fits this right now.'}</div>`}
    </div>
    <p class="page-note"><b>This is a filter, not advice.</b> It goes through about 120 well-known companies and the ones you follow, with the same fixed rules for all of them, and shows what is worth reading about.
      It doesn’t know your money or your plans, and good figures can still be followed by a falling price. Before you buy or sell, look closer yourself or ask a licensed adviser.
      Figures are renewed once a week, for the companies shown here once a day.</p>`;
}

document.addEventListener('click', e => {
  if (!e.target.closest) return;
  const list = e.target.closest('[data-list]'), follow = e.target.closest('[data-follow]');
  if (list) {
    state.list = list.dataset.list; prefs.set('list', state.list);
    renderLook(); loadLogos();
    const again = $(`[data-list="${state.list}"]`);
    if (again) again.focus({ preventScroll: true });
  } else if (follow) whenAllowed(async () => {
    follow.disabled = true;
    try {
      const s = follow.dataset.follow, r = await api('/api/watchlist', { method: 'POST', body: { symbol: s, market: isTR(s) ? 'BIST' : 'US' } });
      if (!r.pending) { toast(`Watching ${r.display_symbol}`); lookRows().filter(x => x.symbol === s).forEach(x => { x.watched = true; }); await reloadWatch(); renderLook(); }
    } catch (err) { toast(err.message); follow.disabled = false; }
  });
});
document.addEventListener('toggle', e => {
  const d = e.target.closest && e.target.closest('[data-idea]');
  if (d) lookOpen[d.open ? 'add' : 'delete'](d.dataset.idea);
}, true);
