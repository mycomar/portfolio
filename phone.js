'use strict';
/* iPhone version: the same screens as the Mac app, fed from one encrypted file instead of the Mac's engine.
   The file is public but unreadable; the key is typed once and stays in this phone's storage. */
window.PT_API = (() => {
  const root = document.documentElement;
  root.classList.add('phone');
  try { if (JSON.parse(localStorage.getItem('pt.blind'))) root.classList.add('blind'); } catch { /* first run */ }

  const KEY = 'ptp.key', BLOB = 'ptp.blob', KEY_CHARS = 25;
  const pages = location.hostname.match(/^([\w-]+)\.github\.io$/);
  const SOURCE = pages ? `https://raw.githubusercontent.com/${pages[1]}/${location.pathname.split('/')[1]}/data/data.bin` : 'data.bin';
  const $id = id => document.getElementById(id);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* storage full or blocked: works until closed */ } },
    del(k) { try { localStorage.removeItem(k); } catch { /* nothing to remove */ } },
  };

  let key = store.get(KEY), snap = null, note = '', checkedAt = 0;
  let isOpen = false, shown = false, open;
  let ready = new Promise(r => { open = r; });   // resolves once the data has been opened

  /* ---- encryption: must match phonecode.py and phone/update.py */
  const cleanKey = s => String(s || '').toUpperCase().replace(/O/g, '0').replace(/[IL]/g, '1').replace(/[^0-9A-HJKMNP-TV-Z]/g, '');
  class WrongKey extends Error {}
  async function decrypt(bytes, k) {
    const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode('portfolio-phone-1|' + k));
    const aes = await crypto.subtle.importKey('raw', hash, 'AES-GCM', false, ['decrypt']);
    let plain;
    try { plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: bytes.slice(0, 12) }, aes, bytes.slice(12)); }
    catch { throw new WrongKey('That key doesn’t open your data. Check it and try again.'); }
    const text = await new Response(new Blob([plain]).stream().pipeThrough(new DecompressionStream('gzip'))).text();
    return JSON.parse(text);
  }
  const toText = b => { let s = ''; for (let i = 0; i < b.length; i += 8192) s += String.fromCharCode(...b.subarray(i, i + 8192)); return btoa(s); };
  const toBytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));

  async function download() {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), 15000);
    let res;
    try { res = await fetch(SOURCE, { cache: 'no-store', signal: stop.signal }); }
    catch { throw new Error('No connection.'); }
    finally { clearTimeout(timer); }
    if (res.status === 404) throw new Error('Your data isn’t on GitHub yet. The first update takes a few minutes after you paste the holdings there.');
    if (!res.ok) throw new Error(`GitHub didn’t answer (${res.status}).`);
    return new Uint8Array(await res.arrayBuffer());
  }

  // Gets the newest file. Returns true when it brought something new.
  async function update(k = key) {
    const bytes = await download();
    const next = await decrypt(bytes, k);
    const changed = !snap || snap.generated_at !== next.generated_at;
    snap = next; note = ''; checkedAt = Date.now();
    store.set(BLOB, toText(bytes));
    return changed;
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
    if (shown) refreshAll();      // opened again with a new key
    shown = true;
  }

  async function start() {
    if (!key) { lock(); return; }
    const saved = store.get(BLOB);
    if (saved) {
      try { snap = await decrypt(toBytes(saved), key); unlock(); } catch { store.del(BLOB); }
    }
    if (snap) { if (await tryUpdate() && snap) refreshAll(); return; }
    try { await update(); unlock(); }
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
    if (opts.method && opts.method !== 'GET') throw new Error('Changes are made in the Mac app.');
    const url = new URL(path, location.origin), q = url.searchParams;
    if (url.pathname === '/api/portfolio') {
      if (q.get('refresh') === '1') {
        await tryUpdate();
        await ready;
        if (!note) toast(`Prices from ${clock(snap.views['|USD'].updated_at || snap.generated_at)}`);
      }
      const ccy = q.get('currency') || 'USD', scope = q.get('account') || '';
      const v = snap.views[`${scope}|${ccy}`] || snap.views['|' + ccy] || snap.views['|USD'];
      snap.updated = v.updated_at || snap.generated_at;
      showSent();
      return { ...v, warnings: [...notices(), ...v.warnings] };
    }
    if (url.pathname === '/api/watchlist') return snap.watchlist;
    if (url.pathname === '/api/transactions') {
      const scope = q.get('account') || '';
      const ids = new Set(snap.views['|USD'].accounts.filter(a => !scope || a.market === scope || String(a.id) === scope).map(a => a.id));
      return { transactions: snap.transactions.filter(t => ids.has(t.account_id)) };
    }
    if (url.pathname === '/api/symbol') {
      const d = snap.details[q.get('symbol')];
      if (!d) throw new Error('No price history for this stock yet.');
      return d;
    }
    throw new Error('This is only in the Mac app.');
  }

  function showSent() {
    if (snap.sent_at) $id('phoneSent').textContent = `Holdings sent from your Mac on ${new Date(snap.sent_at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}.`;
  }

  /* ---- keep it current while it is on screen */
  async function check() {
    if (document.hidden || !snap || Date.now() - checkedAt < 120000) return;
    if (await tryUpdate() && snap && !document.querySelector('dialog[open]')) refreshAll();
  }

  document.addEventListener('DOMContentLoaded', () => {
    start();
    $id('txnSearch').placeholder = 'Filter by stock or account';
    document.addEventListener('visibilitychange', check);
    setInterval(check, 60000);
    const card = document.createElement('div');
    card.className = 'card phone-info';
    card.innerHTML = `<h2>This iPhone</h2><p id="phoneSent"></p><p>Add, change or remove holdings in the Mac app, then send them again from <b>Accounts › iPhone</b>.</p>
      <button type="button" class="link-btn danger" id="phoneForget">Remove the key from this phone</button>`;
    $id('view-accounts').append(card);
    $id('phoneForget').onclick = () => {
      if (!confirm('Remove the key from this phone? You’ll need to enter it again to see your portfolio.')) return;
      store.del(KEY); store.del(BLOB); key = null;
      location.reload();
    };
    if ('serviceWorker' in navigator && window.isSecureContext) navigator.serviceWorker.register('sw.js').catch(() => {});
  });
  return answer;
})();
