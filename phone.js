'use strict';
/* iPhone version: the same screens as the Mac app, fed from one encrypted file instead of the Mac's engine.
   The file is public but unreadable; the key is typed once and stays in this phone's storage.
   Changes go the other way: each one is encrypted with the same key and posted as a GitHub issue. The updater
   (phone/update.py) works it into the next file, and the Mac app takes it over the next time it is open. */
window.PT_API = (() => {
  const root = document.documentElement;
  root.classList.add('phone');
  try { if (JSON.parse(localStorage.getItem('pt.blind'))) root.classList.add('blind'); } catch { /* first run */ }

  const KEY = 'ptp.key', BLOB = 'ptp.blob', PASS = 'ptp.pass', SENT = 'ptp.sent', KEY_CHARS = 25;
  const pages = location.hostname.match(/^([\w-]+)\.github\.io$/);
  const OWNER = pages ? pages[1] : 'test', NAME = pages ? location.pathname.split('/')[1] : 'portfolio';
  const SOURCE = pages ? `https://raw.githubusercontent.com/${OWNER}/${NAME}/data/data.bin` : 'data.bin';
  const GITHUB = `${pages ? 'https://api.github.com' : location.origin + '/gh'}/repos/${OWNER}/${NAME}`;   // /gh: a stand-in for testing
  const $id = id => document.getElementById(id);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* storage full or blocked: works until closed */ } },
    del(k) { try { localStorage.removeItem(k); } catch { /* nothing to remove */ } },
  };

  let key = store.get(KEY), snap = null, note = '', checkedAt = 0, dirty = false;
  let pass = store.get(PASS);                       // GitHub access token, only used to send changes
  let sent = [];                                    // changes not in the file yet: [{ id, number, label, at }]
  try { sent = JSON.parse(store.get(SENT)) || []; } catch { /* none */ }
  const dismissed = new Set();
  let isOpen = false, shown = false, open;
  let ready = new Promise(r => { open = r; });   // resolves once the data has been opened

  /* ---- encryption: must match phonecode.py and phone/update.py */
  const cleanKey = s => String(s || '').toUpperCase().replace(/O/g, '0').replace(/[IL]/g, '1').replace(/[^0-9A-HJKMNP-TV-Z]/g, '');
  class WrongKey extends Error {}
  async function aesKey(k, use) {
    const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode('portfolio-phone-1|' + k));
    return crypto.subtle.importKey('raw', hash, 'AES-GCM', false, [use]);
  }
  async function encrypt(obj) {
    const zip = new Blob([JSON.stringify(obj)]).stream().pipeThrough(new CompressionStream('gzip'));
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const body = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, await aesKey(key, 'encrypt'), await new Response(zip).arrayBuffer());
    const out = new Uint8Array(12 + body.byteLength);
    out.set(iv); out.set(new Uint8Array(body), 12);
    return out;
  }
  async function decrypt(bytes, k) {
    const aes = await aesKey(k, 'decrypt');
    let plain;
    try { plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: bytes.slice(0, 12) }, aes, bytes.slice(12)); }
    catch { throw new WrongKey('That key doesn’t open your data. Check it and try again.'); }
    const text = await new Response(new Blob([plain]).stream().pipeThrough(new DecompressionStream('gzip'))).text();
    return JSON.parse(text);
  }
  const toText = b => { let s = ''; for (let i = 0; i < b.length; i += 8192) s += String.fromCharCode(...b.subarray(i, i + 8192)); return btoa(s); };
  const toBytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));

  async function download() {
    let res;
    if (sent.length && pass) {        // waiting for a change: the public copy can be 5 minutes behind, this one isn't
      res = await reach(`${GITHUB}/contents/data.bin?ref=data`, { headers: { Accept: 'application/vnd.github.raw', Authorization: 'Bearer ' + pass } }).catch(() => null);
    }
    if (!res || !res.ok) res = await reach(SOURCE);
    if (res.status === 404) throw new Error('Your data isn’t on GitHub yet. The first update takes a few minutes after you paste the holdings there.');
    if (!res.ok) throw new Error(`GitHub didn’t answer (${res.status}).`);
    return new Uint8Array(await res.arrayBuffer());
  }

  async function reach(url, opts = {}) {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), 15000);
    try { return await fetch(url, { cache: 'no-store', signal: stop.signal, ...opts }); }
    catch { throw new Error('No connection.'); }
    finally { clearTimeout(timer); }
  }

  // Gets the newest file. Returns true when it brought something new.
  async function update(k = key) {
    const bytes = await download();
    const next = await decrypt(bytes, k);
    note = ''; checkedAt = Date.now();
    if (snap && next.generated_at <= snap.generated_at) return false;     // an older copy must not undo a newer one
    snap = next;
    store.set(BLOB, toText(bytes));
    settle();
    return true;
  }
  async function tryUpdate() {
    try { return await update(); }
    catch (e) {
      checkedAt = Date.now();
      if (e instanceof WrongKey) { lock('The key was changed on your Mac. Enter the new one.'); return false; }
      note = `${e.message} Showing the prices saved on this phone.`;
      return true;
    }
  }

  /* ---- sending changes */
  async function github(path, method, body, using = pass) {
    const res = await reach(GITHUB + path, {
      method, body: JSON.stringify(body),
      headers: { Accept: 'application/vnd.github+json', 'Content-Type': 'application/json', Authorization: 'Bearer ' + using },
    });
    if (res.ok) return res.json();
    const e = new Error(res.status === 401 ? 'GitHub doesn’t accept this phone’s token any more.'
      : res.status === 403 || res.status === 404 ? 'The token isn’t allowed to send changes to your portfolio.'
      : `GitHub didn’t take the change (${res.status}). Try again in a minute.`);
    e.status = res.status;
    throw e;
  }
  const saveSent = () => { store.set(SENT, JSON.stringify(sent)); showSentChanges(); };
  let last = null;
  async function send(change, label, stay) {
    // The same change again after a lost connection keeps its id, so it can't be made twice
    const same = JSON.stringify(change), id = last && last.same === same ? last.id : crypto.randomUUID();
    last = { same, id };
    const now = new Date(), date = new Date(now - now.getTimezoneOffset() * 6e4).toISOString().slice(0, 10);
    const text = 'PTE1.' + toText(await encrypt({ id, at: now.toISOString(), date, ...change }));
    let issue;
    try { issue = await github('/issues', 'POST', { title: 'Change from the phone', body: text }); }
    catch (e) {
      if (e.status === 401 || e.status === 403 || e.status === 404) {
        pass = null; store.del(PASS); showInfo();
        e.message += change.op === 'refresh' ? ' Tap + to set it up again.' : ' Nothing was saved. Close this and tap + to set it up again.';
      } else if (!e.status) e.message = 'No connection, so this may not be saved yet. Try again; it won’t be added twice.';
      throw e;
    }
    last = null;
    sent.push({ id, number: issue.number, label, at: Date.now(), prices: change.op === 'refresh' });
    saveSent();
    if (!stay) window.scrollTo(0, 0);        // the note is at the top of the page
    watch();
  }
  // Opening the app and the refresh button also start the updater on GitHub, which doesn't always run on time by itself.
  // Returns false when there is no need: the prices are recent, or this phone has no token.
  let asking = null;
  function askForPrices(opening) {
    return asking || (asking = ask(opening).finally(() => { asking = null; }));
  }
  async function ask(opening) {
    if (sent.some(s => Date.now() - s.at < 3e5)) return true;       // already on its way: every change brings new prices too
    if (!pass || Date.now() / 1000 - snap.generated_at < 600) return false;
    if (opening && !tradedSince(snap.generated_at * 1000)) return false;
    try { await send({ op: 'refresh' }, 'New prices', opening); }
    catch (e) { if (!opening || !pass) toast(e.status ? e.message : 'No connection, so new prices couldn’t be asked for.'); }
    return true;
  }
  // Was Borsa Istanbul or the US market open at some point since then? Weekdays 6:50 to 21:20 UTC covers both, summer and winter.
  function tradedSince(t) {
    const now = Date.now();
    for (let x = Math.max(t, now - 4 * 864e5); ; x = Math.min(x + 6e5, now)) {
      const d = new Date(x), m = d.getUTCHours() * 60 + d.getUTCMinutes();
      if (d.getUTCDay() % 6 && m >= 410 && m <= 1280) return true;
      if (x >= now) return false;
    }
  }
  async function opened() { if (snap && !note && !document.hidden) await askForPrices(true); }
  // Takes off the list what the newest file already includes
  function settle() {
    const known = new Map((snap.changes || []).map(c => [c.id, c])), merged = new Set(snap.merged || []);
    const fresh = sent.filter(s => s.prices && snap.generated_at * 1000 > s.at);
    const done = sent.filter(s => known.has(s.id) || merged.has(s.id));
    sent = sent.filter(s => !done.includes(s) && !fresh.includes(s) && Date.now() - s.at < (s.prices ? 9e5 : 864e5));
    const good = done.filter(s => merged.has(s.id) || known.get(s.id).ok);
    if (fresh.length && !good.length) toast('Prices are up to date');
    if (good.length) toast(good.length === 1 ? `Done: ${good[0].label}` : `Done: ${good.length} changes`);
    saveSent();
  }
  let watching;
  function watch() {
    clearTimeout(watching);
    if (!sent.length || document.hidden) return;
    const waited = Date.now() - Math.max(...sent.map(s => s.at));
    if (waited > 6e5) return;                      // after 10 minutes the usual check is enough
    watching = setTimeout(async () => { await bring(); watch(); showSentChanges(); }, waited < 15000 ? 15000 : 8000);
  }
  function showSentChanges() {
    const el = $id('sentChanges');
    if (!el) return;
    const failed = ((snap && snap.changes) || []).filter(c => !c.ok && !dismissed.has(c.id));
    el.innerHTML = sent.map(s => `<div class="sent"><i class="dot"></i><div><b>${s.prices ? 'Getting new prices' : esc(s.label)}</b><span>${Date.now() - s.at > 3e5
        ? 'Sent. GitHub is slower than usual; it will show here when it’s done.' : s.prices ? 'This takes about a minute.' : 'Sent. Your portfolio updates in about a minute.'}</span></div></div>`).join('') +
      failed.map(c => `<div class="sent bad"><div><b>A change couldn’t be made</b><span>${esc(c.text.charAt(0).toUpperCase() + c.text.slice(1))}</span></div>
        <button type="button" class="link-btn" data-drop="${esc(c.id)}">Dismiss</button></div>`).join('');
    el.querySelectorAll('[data-drop]').forEach(b => { b.onclick = () => drop(failed.find(c => c.id === b.dataset.drop)); });
  }
  async function drop(c) {
    if (!pass) { setup(() => drop(c)); return; }
    dismissed.add(c.id); showSentChanges();
    try { await github(`/issues/${c.number}`, 'PATCH', { state: 'closed' }); }
    catch (e) { dismissed.delete(c.id); showSentChanges(); toast(e.message); }
  }

  /* ---- one-time setup for changes: a GitHub token that can only write issues in this one repository */
  function allow(then) { if (pass) then(); else setup(then); }
  function setup(then) {
    const url = 'https://github.com/settings/personal-access-tokens/new?' + new URLSearchParams({
      name: 'Portfolio iPhone', description: 'Lets the Portfolio app on my iPhone send changes', target_name: OWNER, expires_in: '366', issues: 'write' });
    openModal(`<form id="passForm" autocomplete="off">
      <div class="modal-head"><div><h2>Allow changes from this iPhone</h2><div class="sub">You only do this once a year.</div></div>
        <button type="button" class="close-x" data-close aria-label="Close">×</button></div>
      <div class="modal-body phone-steps">
        <ol>
          <li>Open <a href="${esc(url)}" target="_blank" rel="noopener">GitHub’s token page</a> and sign in if it asks. Most of it is filled in.</li>
          <li>Under <b>Repository access</b>, choose <b>Only select repositories</b> and pick <b>${esc(NAME)}</b>.</li>
          <li>Tap <b>Generate token</b> at the bottom, and confirm if it asks. Then copy the token.</li>
          <li>Come back here and paste it:
            <input id="passBox" type="text" placeholder="github_pat_…" aria-label="GitHub token" autocapitalize="off" autocorrect="off" spellcheck="false"></li>
        </ol>
        <div class="note">The token stays on this phone. It can only post messages in your ${esc(NAME)} repository, and each change is encrypted with your key first.</div>
        <div class="form-error" id="passErr" role="alert"></div>
      </div>
      <div class="modal-foot"><button type="button" class="btn" data-close>Not now</button><button class="btn primary" type="submit">Continue</button></div></form>`);
    $id('passForm').onsubmit = async e => {
      e.preventDefault();
      const t = $id('passBox').value.trim(), err = $id('passErr'), btn = e.target.querySelector('[type=submit]');
      if (!t) { err.textContent = 'Paste the token first.'; return; }
      if (!/^(github_pat_|ghp_)\w{20,}$/.test(t)) { err.textContent = 'That isn’t a whole GitHub token. It starts with github_pat_'; return; }
      btn.disabled = true; err.textContent = '';
      try {
        await github('/issues', 'POST', {}, t);      // an empty message: refused as incomplete if the token is right
      } catch (x) {
        if (x.status !== 422) {
          btn.disabled = false;
          err.textContent = x.status === 401 ? 'GitHub doesn’t know this token. Copy the whole token and paste it again.'
            : x.status === 403 || x.status === 404 ? `This token can’t send changes. On GitHub, check that ${NAME} is selected and that Issues is set to “Read and write”.`
            : x.message;
          return;
        }
      }
      pass = t; store.set(PASS, t); showInfo();
      closeModal();
      if (then) then();
    };
  }

  /* ---- first screen: install, then the key */
  const iosBrowser = navigator.standalone === false && /iPhone|iPad|iPod/.test(navigator.userAgent);
  function lock(message = '', { install = iosBrowser } = {}) {
    snap = null;
    if (isOpen) { isOpen = false; ready = new Promise(r => { open = r; }); }
    const el = $id('lock');
    el.hidden = false;
    behind(true);
    el.innerHTML = `<div class="lock-card">
      <img src="icon-192.png" alt="" width="72" height="72">
      ${install ? `<h1>Add Portfolio to your Home Screen</h1>
        <ol><li>Tap <b>Share</b>. If you don’t see it, tap the menu button beside the address at the bottom first.</li><li>Choose <b>Add to Home Screen</b> (it may be under <b>View More</b>), then <b>Add</b>.</li><li>Open <b>Portfolio</b> from your Home Screen and enter your key there.</li></ol>
        <button type="button" class="link-btn" id="lockSkip">Use it in Safari instead</button>`
      : `<h1>Enter your phone key</h1>
        <p>On your Mac, open Portfolio Tracker and go to <b>Accounts › iPhone</b> to see it. You only need to do this once.</p>
        <form id="lockForm" autocomplete="off">
          <input id="lockKey" type="text" placeholder="XXXXX-XXXXX-XXXXX-XXXXX-XXXXX" aria-label="Phone key" autocapitalize="characters" autocorrect="off" spellcheck="false" enterkeyhint="go">
          <div class="form-error" id="lockErr" role="alert"></div>
          <button class="btn primary" type="submit">Open my portfolio</button>
        </form>`}</div>`;
    if (install) { $id('lockSkip').onclick = () => lock(message, { install: false }); return; }
    $id('lockErr').textContent = message;
    $id('lockForm').onsubmit = async e => {
      e.preventDefault();
      const err = $id('lockErr'), btn = e.target.querySelector('button'), k = cleanKey($id('lockKey').value);
      if (k.length !== KEY_CHARS) { err.textContent = `The key has ${KEY_CHARS} letters and numbers; this has ${k.length}.`; return; }
      btn.disabled = true; btn.textContent = 'Opening…'; err.textContent = '';
      try {
        await update(k);
        key = k; store.set(KEY, k);
        unlock();
      } catch (x) {
        err.textContent = x.message;
        btn.disabled = false; btn.textContent = 'Open my portfolio';
      }
    };
  }
  // The screens under the key screen can't be reached until it is gone
  function behind(off) { document.querySelectorAll('.sidebar, .content').forEach(e => { e.inert = off; }); }
  function unlock() {
    $id('lock').hidden = true; $id('lock').innerHTML = '';
    behind(false);
    window.scrollTo(0, 0);
    isOpen = true; open();
    showSentChanges(); watch();
    if (shown) refreshAll();      // opened again with a new key
    shown = true;
  }

  async function start() {
    if (!key) { lock(); return; }
    const saved = store.get(BLOB);
    if (saved) {
      try { snap = await decrypt(toBytes(saved), key); unlock(); } catch { store.del(BLOB); }
    }
    if (snap) { await bring(); await opened(); return; }
    try { await update(); unlock(); await opened(); }
    catch (e) { lock(e.message); if ($id('lockKey')) $id('lockKey').value = e instanceof WrongKey ? '' : key; }
  }

  /* ---- answers the questions the interface asks the Mac's engine */
  const clock = s => new Date(s * 1000).toLocaleString('en-US', { weekday: 'short', hour: '2-digit', minute: '2-digit' });
  function notices() {
    const out = note ? [note] : [];
    const age = snap.updated ? Date.now() / 1000 - snap.updated : 0;
    if (!note && age > 30 * 3600) out.push(`Prices haven’t updated since ${clock(snap.updated)}. The updater on GitHub may have stopped.`);
    return out;
  }
  async function answer(path, opts = {}) {
    await ready;
    const url = new URL(path, location.origin), q = url.searchParams;
    if (opts.method === 'POST' && url.pathname === '/api/holdings') return addHoldings(opts.body);
    if (opts.method === 'POST' && url.pathname === '/api/position') return setPosition(opts.body);
    if (opts.method === 'POST' && url.pathname === '/api/watchlist') return watchStock(opts.body);
    if (opts.method === 'DELETE' && url.pathname.startsWith('/api/watchlist/')) return unwatchStock(decodeURIComponent(url.pathname.slice(15)));
    if (opts.method && opts.method !== 'GET') throw new Error('This is only in the Mac app.');
    if (url.pathname === '/api/quote') return knownStock(q.get('symbol'), accountOf(q.get('account')));
    if (url.pathname === '/api/portfolio') {
      if (q.get('refresh') === '1') {
        await tryUpdate();
        await ready;
        if (!note && !(await askForPrices())) toast(`Prices from ${clock(snap.views['|USD'].updated_at || snap.generated_at)}`);
      }
      const ccy = q.get('currency') || 'USD', scope = q.get('account') || '';
      const own = snap.views[`${scope}|${ccy}`], v = own || snap.views['|' + ccy] || snap.views['|USD'];
      snap.updated = v.updated_at || snap.generated_at;
      showSent();
      return { ...v, warnings: [...notices(), ...(own ? [] : ['This view comes with the next price update. Showing everything for now.']), ...v.warnings] };
    }
    if (url.pathname === '/api/watchlist') return snap.watchlist;
    if (url.pathname === '/api/logos') return { logos: snap.logos || {} };
    if (url.pathname === '/api/returns') return (snap.returns || {})[q.get('currency') || 'USD'] || {};
    // News, figures and markets come in the same file. One from before the News page doesn't have them yet
    const part = { '/api/news': 'news', '/api/economy': 'economy', '/api/financials': 'financials', '/api/markets': 'markets' }[url.pathname];
    if (part) return snap[part] || { later: true };
    if (url.pathname === '/api/week') return snap.week || (snap.ideas && snap.ideas.week) || { later: true };          // version 2.5 had it in there
    if (url.pathname === '/api/look') return snap.ideas || { later: true };
    if (url.pathname === '/api/company') {
      const s = q.get('symbol');
      return snap.news || snap.financials ? { news: ((snap.news || {}).news || {})[s], figures: ((snap.financials || {}).figures || {})[s] } : { later: true };
    }
    if (url.pathname === '/api/search') return { results: await search(q.get('q'), q.get('market')) };
    if (url.pathname === '/api/symbol') {
      const d = snap.details[q.get('symbol')];
      if (!d) throw new Error('No price history for this stock yet.');
      return d;
    }
    throw new Error('This is only in the Mac app.');
  }

  /* ---- the changes the phone can make; edits.py makes them for real */
  const accountOf = id => snap.views['|USD'].accounts.find(a => String(a.id) === String(id));
  function symbolFor(text, account) {
    const s = String(text || '').toUpperCase().replace(/\s/g, '');
    if (!account || account.market === 'US' || s.includes('.')) return s;
    const own = (funds || []).find(f => f[2] === s);                // Yapı Kredi's own codes: YFBL1 is YLB, YFYSH is YSH
    if (own || /^YF[A-Z0-9]{3}$/.test(s)) return (own ? own[0] : s.slice(2)) + '.FON';
    return s + (account.market === 'FUND' || /^[A-Z0-9]{3}$/.test(s) ? '.FON' : '.IS');      // funds have 3 characters, stocks 4 or more
  }
  // Every Turkish fund's code and name, and its bank's own code when that is another one: a public list that comes with the app (funds.json)
  let funds = null;
  const allFunds = async () => funds || (funds = await fetch('funds.json').then(r => r.json()).catch(() => null)) || [];
  const fold = s => s.replace(/[İI]/g, 'i').toLowerCase().replace(/[ışğçöüâ]/g, c => 'isgcoua'['ışğçöüâ'.indexOf(c)]);
  async function search(text, market) {
    const words = fold(text || '').split(/\s+/).filter(Boolean);
    if (!words.length) { await allFunds(); return []; }
    const match = (code, name, bank = '') => {
      const c = fold(code), n = fold(name), b = fold(bank), joined = n.replace(/ /g, '');           // "yapıkredi" is found too
      return words.every(w => c.startsWith(w) || b.startsWith(w) || 'yf' + c === w
        || (w.length > 2 ? n.includes(w) || joined.includes(w) : (' ' + n).includes(' ' + w)));           // two letters only as the start of a word: "iş" isn't "hisse"
    };
    const known = Object.values(snap.details).filter(d => !/\.FON$/.test(d.symbol) && (market === 'BIST') === /\.IS$/.test(d.symbol) && match(d.display_symbol, d.name))
      .map(d => ({ symbol: d.symbol, name: d.name, exchange: d.exchange }));
    const first = f => (fold(f[0]).startsWith(words[0]) ? 2 : 0) + (fold(f[1]).replace(/ /g, '').startsWith(words.join('')) ? 1 : 0) - (/ ozel fon/.test(fold(f[1])) ? 0.5 : 0);       // funds made for one customer come last
    const list = (await allFunds()).filter(f => match(...f)).sort((a, b) => first(b) - first(a) || fold(a[1]).localeCompare(fold(b[1])));
    return [...(market === 'FUND' ? [] : known), ...list.slice(0, 300).map(([c, n, b]) => ({ symbol: c + '.FON', name: n, exchange: b || 'Fund' }))];
  }
  // Prices can't be looked up from a web page, so only stocks already in the file are recognised right away
  async function knownStock(text, account) {
    await allFunds();
    const symbol = symbolFor(text, account), d = snap.details[symbol];
    if (d) return { symbol, name: d.name, price: d.price, currency: d.currency };
    const fund = /\.FON$/.test(symbol) && (await allFunds()).find(([c]) => c + '.FON' === symbol);
    if (!fund && funds && /\.FON$/.test(symbol)) throw new Error('There is no fund with that code. Check its 3 characters.');
    if (fund) return { symbol, name: fund[1] };
    const meant = account.market === 'US' && funds && funds.find(f => symbolFor(text, { market: 'BIST' }) === f[0] + '.FON');     // some US tickers are a fund's code too
    return { symbol, unknown: true, fund: meant ? meant[1] : '' };
  }
  async function addHoldings(body) {
    const account = accountOf(body.account_id), rows = [], errors = {};
    if (!account) throw new Error('Choose an account.');
    body.rows.forEach((r, i) => {
      if (![r.symbol, r.shares, r.price].some(v => String(v || '').trim())) return;
      const symbol = String(r.symbol || '').toUpperCase().replace(/\s/g, ''), shares = toNum(r.shares), price = toNum(r.price);
      if (!/^[A-Z0-9][A-Z0-9.-]*$/.test(symbol)) errors[i] = account.market === 'BIST' ? 'enter a ticker like THYAO, or a fund’s code like YLB' : 'enter the stock’s ticker, like AAPL';
      else if (!(shares > 0)) errors[i] = 'enter the number of shares';
      else if (!(price > 0)) errors[i] = 'enter the average cost per share';
      else rows.push({ symbol, shares, price });
    });
    if (Object.keys(errors).length) return { ok: false, errors };
    if (!rows.length) throw new Error('Enter at least one stock or fund.');
    await send({ op: 'add', account_id: account.id, rows }, `Add ${rows.map(r => r.symbol).join(', ')} to ${account.name}`);
    return { ok: true, pending: true };
  }
  async function setPosition(body) {
    const { account_id, symbol, shares, price, how, sold_at } = body;
    await send({ op: 'set', account_id, symbol, shares, price, how, sold_at }, `Change ${shortSym(symbol)} in ${accountOf(account_id).name}`);
    return { ok: true, pending: true };
  }

  async function watchStock({ symbol, market }) {
    await allFunds();
    const full = symbolFor(symbol, { market }), name = shortSym(full);
    if (!/^[A-Z0-9][A-Z0-9.-]*$/.test(full)) throw new Error('Enter a ticker or a fund’s code.');
    if (snap.watchlist.items.some(w => w.symbol === full)) throw new Error(`${name} is already on your watchlist`);
    await knownStock(symbol, { market });         // says so right away when there is no such fund
    await send({ op: 'watch', symbol: full, market }, `Watch ${name}`);
    return { pending: true, display_symbol: name };
  }
  async function unwatchStock(symbol) {
    await send({ op: 'unwatch', symbol }, `Stop watching ${shortSym(symbol)}`);
    return { pending: true };
  }

  function showSent() {
    if (snap.sent_at) $id('phoneSent').textContent = `Holdings sent from your Mac on ${new Date(snap.sent_at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}.`;
  }

  /* ---- keep it current while it is on screen */
  async function bring() {
    if (await tryUpdate()) dirty = true;
    if (dirty && snap && !document.querySelector('dialog[open]')) { dirty = false; refreshAll(); }
  }
  async function check() {
    if (document.hidden || !snap) return;
    watch();
    if (dirty || Date.now() - checkedAt >= 120000) await bring();
  }
  function showInfo() {
    $id('phoneEdit').innerHTML = pass
      ? 'Tap <b>+</b> to add a stock or fund, or tap one and choose <b>Edit shares</b>. Your Mac gets the changes the next time the app is open there. <button type="button" class="link-btn" id="passOff">Turn off changes</button>'
      : 'You can add stocks and funds and change shares from this phone. <button type="button" class="link-btn" id="passOn">Set it up</button>';
    if (pass) $id('passOff').onclick = () => {
      if (!confirm('Turn off changes from this phone? Your portfolio stays visible. You’ll need a new GitHub token to turn them on again.')) return;
      pass = null; store.del(PASS); showInfo();
    };
    else $id('passOn').onclick = () => setup(() => toast('You can make changes now'));
  }

  document.addEventListener('DOMContentLoaded', () => {
    start();
    document.addEventListener('visibilitychange', async () => { await check(); await opened(); });
    setInterval(check, 60000);
    const card = document.createElement('div');
    card.className = 'card phone-info';
    card.innerHTML = `<h2>This iPhone</h2><p id="phoneEdit"></p><p>Accounts are added and changed in the Mac app.</p><p id="phoneSent"></p>
      <button type="button" class="link-btn danger" id="phoneForget">Remove the key from this phone</button>`;
    $id('view-accounts').append(card);
    showInfo();
    const add = document.createElement('button');
    add.className = 'icon-btn'; add.id = 'addBtn'; add.dataset.action = 'add-holdings';
    add.setAttribute('aria-label', 'Add a stock or fund');
    add.innerHTML = '<svg class="i"><use href="#i-plus"/></svg>';
    $id('blindBtn').before(add);
    const changes = document.createElement('div');
    changes.id = 'sentChanges'; changes.setAttribute('role', 'status');
    $id('banner').before(changes);
    $id('phoneForget').onclick = () => {
      if (!confirm('Remove the key from this phone? You’ll need to enter it again to see your portfolio.')) return;
      store.del(KEY); store.del(BLOB); store.del(PASS); store.del(SENT); key = null;
      location.reload();
    };
    if ('serviceWorker' in navigator && window.isSecureContext) navigator.serviceWorker.register('sw.js').catch(() => {});
  });
  answer.allow = allow;
  return answer;
})();
