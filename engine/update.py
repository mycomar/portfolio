"""Runs on GitHub on a schedule: fetches prices, works out the portfolio and writes one encrypted file.

    python update.py <output folder> [<folder with the previous files>]

The holdings come from the PORTFOLIO secret. The log of a public repository is public, so nothing about
them may be printed here: no symbols, no amounts, no error text that could contain either.
"""
import datetime as dt
import gzip
import json
import os
import sys
import tempfile
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import market
import phonecode
import portfolio
from market import MarketData, MarketError, fx_symbol
from store import Store

CACHE_TABLES = {
    "symbols": ["symbol", "name", "currency", "exchange", "price", "prev_close", "quote_time", "fetched_at"],
    "history": ["symbol", "date", "close"],
    "history_meta": ["symbol", "start_date", "fetched_at"],
    "splits": ["symbol", "date", "ratio"],
}
MARKET_WARNINGS = ("Couldn't refresh", "No price for", "No price history")


def seal(obj, key):
    nonce = os.urandom(12)
    raw = gzip.compress(json.dumps(obj, separators=(",", ":"), allow_nan=False).encode(), 9)
    return nonce + AESGCM(phonecode.aes_key(key)).encrypt(nonce, raw, None)


def unseal(blob, key):
    return json.loads(gzip.decompress(AESGCM(phonecode.aes_key(key)).decrypt(blob[:12], blob[12:], None)))


def fill(conn, table, cols, rows):
    conn.executemany("INSERT OR REPLACE INTO %s(%s) VALUES(%s)" % (table, ",".join(cols), ",".join("?" * len(cols))),
                     rows)


def load(conn, data, previous):
    for table, cols in (("accounts", ["id", "name", "broker", "market"]), ("transactions", phonecode.TXN_FIELDS),
                        ("watchlist", ["symbol", "added_at", "added_price"])):
        fill(conn, table, cols, [[r[c] for c in cols] for r in data[table]])
    for table, rows in (previous or {}).items():
        if table in CACHE_TABLES:
            fill(conn, table, CACHE_TABLES[table], rows)
    conn.commit()


def fetch_everything(conn):
    """One request per price; daily history only when it is more than a few hours old."""
    md = MarketData(conn)
    held = [r[0] for r in conn.execute("SELECT DISTINCT symbol FROM transactions")]
    watched = [r[0] for r in conn.execute("SELECT symbol FROM watchlist")]
    quotes = md.quotes(held + watched, force=True)
    ccys = {"TRY"} | {q["currency"] for q in quotes.values() if q.get("currency")}
    fx = [fx_symbol(c) for c in ccys if c != "USD"]
    md.quotes(fx, force=True)
    first = conn.execute("SELECT MIN(date) FROM transactions").fetchone()[0]
    year = (dt.date.today() - dt.timedelta(days=372)).isoformat()
    md.ensure_history(held + watched + fx, min(first or year, year))
    return md.warnings


def freeze():
    """From here on only the saved prices are used, so every view agrees and nothing is fetched twice."""
    def offline(*_):
        raise MarketError("not available")
    market.fetch_quote = market.fetch_history = offline
    market.QUOTE_TTL = market.HISTORY_TTL = float("inf")


def tidy(warnings):
    stale = [w for w in warnings if w.startswith("Couldn't refresh")]
    if len(stale) > 2:
        warnings = ["Couldn't refresh %d prices; showing the last saved ones." % len(stale)] + \
                   [w for w in warnings if w not in stale]
    return warnings


def snapshot(conn, warnings):
    ids = {m: [r[0] for r in conn.execute("SELECT id FROM accounts WHERE market=?", (m,))] for m in ("US", "BIST")}
    scopes = {"": None, "US": ids["US"], "BIST": ids["BIST"]}
    scopes.update({str(r[0]): r[0] for r in conn.execute("SELECT id FROM accounts")})
    first = portfolio.portfolio(conn, "USD", None)
    warnings = tidy(warnings + [w for w in first["warnings"] if not w.startswith(MARKET_WARNINGS)])
    views = {}
    for name, scope in scopes.items():
        for ccy in first["currencies"]:
            views["%s|%s" % (name, ccy)] = dict(portfolio.portfolio(conn, ccy, scope), warnings=warnings)

    info = {r["symbol"]: r for r in conn.execute("SELECT symbol, name, currency FROM symbols")}
    txns = []
    for t in reversed(portfolio.load_txns(conn)):
        i = info.get(t["symbol"])
        txns.append(dict(t, display_symbol=portfolio.display_symbol(t["symbol"]),
                         name=i["name"] if i else t["symbol"], currency=i["currency"] if i else None))
    details = {}
    for s in sorted({t["symbol"] for t in txns} | {r[0] for r in conn.execute("SELECT symbol FROM watchlist")}):
        try:
            details[s] = portfolio.symbol_detail(conn, s)
        except MarketError:
            pass
    return {"views": views, "transactions": txns, "details": details, "watchlist": portfolio.watchlist(conn)}


def check_prices():
    """First run, before any holdings are there: can prices be read from here? Uses two public indexes."""
    for s in ("^GSPC", "XU100.IS"):
        try:
            market.fetch_quote(s)
            print("Price check %s: ok" % s)
        except MarketError as e:
            print("::warning::Price check %s failed: %s" % (s, e))


def run(out, prev):
    text = os.environ.get("PORTFOLIO", "").strip()
    if not text:
        print("::warning::The PORTFOLIO secret is empty. Copy the holdings in the Mac app and paste them there.")
        check_prices()
        return
    try:
        data = phonecode.unpack(text)
    except Exception:
        print("::warning::The PORTFOLIO secret isn't complete. Copy the holdings again in the Mac app.")
        return
    key = data["key"]
    previous = None
    try:
        with open(os.path.join(prev, "state.bin"), "rb") as f:
            previous = unseal(f.read(), key)
    except Exception:
        pass       # first run, or a new key: start with an empty price cache

    began = int(time.time())
    with tempfile.TemporaryDirectory() as tmp:
        conn = Store(os.path.join(tmp, "p.db")).connect()
        load(conn, data, previous)
        warnings = fetch_everything(conn)
        fresh = conn.execute("SELECT COUNT(*) FROM symbols WHERE fetched_at >= ?", (began,)).fetchone()[0]
        if data["transactions"] and not fresh:
            print("::warning::No prices could be fetched this time. The phone keeps the last ones.")
            return
        freeze()
        snap = snapshot(conn, warnings)
        snap.update(v=1, sent_at=data.get("sent_at"), generated_at=int(time.time()))
        state = {t: [list(r) for r in conn.execute("SELECT %s FROM %s" % (",".join(c), t))]
                 for t, c in CACHE_TABLES.items()}
        conn.close()
    os.makedirs(out, exist_ok=True)
    for name, obj in (("data.bin", snap), ("state.bin", state)):
        with open(os.path.join(out, name), "wb") as f:
            f.write(seal(obj, key))
    print("Updated.")


if __name__ == "__main__":
    try:
        run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "")
    except Exception as e:
        print("::error::The update stopped (%s). Nothing was published." % type(e).__name__)
        sys.exit(1)
