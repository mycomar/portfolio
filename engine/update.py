"""Runs on GitHub on a schedule: fetches prices, works out the portfolio and writes one encrypted file.

    python update.py <output folder> [<folder with the previous files>]

The holdings come from the PORTFOLIO secret. The log of a public repository is public, so nothing about
them may be printed here: no symbols, no amounts, no error text that could contain either.

Changes made on the iPhone arrive as GitHub issues with an encrypted text. They are made on top of the secret's
holdings on every run, until the secret itself includes them (the Mac app lists them in "merged").
"""
import base64
import datetime as dt
import gzip
import json
import os
import sys
import tempfile
import time
import urllib.request

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import edits
import financials
import ideas
import logos
import market
import news
import phonecode
import portfolio
from market import MarketData, MarketError, fx_symbol
from store import Store

CACHE_TABLES = {
    "symbols": ["symbol", "name", "currency", "exchange", "price", "prev_close", "quote_time", "fetched_at"],
    "history": ["symbol", "date", "close"],
    "history_meta": ["symbol", "start_date", "fetched_at"],
    "splits": ["symbol", "date", "ratio"],
    "logos": ["symbol", "image", "fetched_at"],
    "reports": ["key", "body", "fetched_at"],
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


def github(path, method="GET", body=None):
    req = urllib.request.Request(
        "%s/repos/%s/%s" % (os.environ.get("GITHUB_API_URL", "https://api.github.com"), os.environ["GITHUB_REPOSITORY"], path),
        data=json.dumps(body).encode() if body is not None else None, method=method,
        headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "portfolio-updater"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode() or "null")


def waiting_changes(key):
    """[(issue number, change)] in the order they were made. Anything not encrypted with the key is ignored."""
    owner = os.environ["GITHUB_REPOSITORY"].split("/")[0]
    out, page = [], 1
    while page <= 10:
        issues = github("issues?creator=%s&state=open&sort=created&direction=asc&per_page=100&page=%d" % (owner, page))
        for i in issues:
            text = "".join((i.get("body") or "").split())
            if not text.startswith(phonecode.EDIT_PREFIX) or i.get("pull_request"):
                continue
            try:
                e = unseal(base64.b64decode(text[len(phonecode.EDIT_PREFIX):]), key)
            except Exception:
                continue
            if isinstance(e, dict) and e.get("id") and e.get("op"):
                out.append((i["number"], e))
        if len(issues) < 100:
            break
        page += 1
    return sorted(out, key=lambda x: x[0])


def make_changes(conn, changes, merged):
    """Makes the waiting changes. Returns what the phone should know about each, and the issues that can be closed."""
    results, finished, seen = [], [], set()
    for number, e in changes:
        if e["op"] == "refresh" or e["id"] in merged:     # "refresh" only asks for new prices: this run brings them
            finished.append(number)
            continue
        if e["id"] in seen:                 # sent twice because the connection dropped
            continue
        seen.add(e["id"])
        r = {"id": e["id"], "number": number, "ok": True}
        try:
            r["text"] = edits.apply(conn, e)
            conn.commit()
        except edits.Unavailable:
            conn.rollback()
            continue                        # still waiting: the next run tries again
        except Exception as x:
            conn.rollback()
            r.update(ok=False, text=str(x) if isinstance(x, edits.BadRequest) else "This change couldn't be made.")
        results.append(r)
    return results, finished


def fetch_everything(conn):
    """One request per price; daily history only when it is more than a few hours old."""
    md = MarketData(conn)
    held = [r[0] for r in conn.execute("SELECT DISTINCT symbol FROM transactions")]
    watched = [r[0] for r in conn.execute("SELECT symbol FROM watchlist")]
    quotes = md.quotes(held + watched, force=True)
    ccys = {"TRY"} | {q["currency"] for q in quotes.values() if q.get("currency")}
    fx = [fx_symbol(c) for c in ccys if c != "USD"]
    compared = [s for s, _ in portfolio.COMPARE]
    md.quotes(fx + compared, force=True)
    first = conn.execute("SELECT MIN(date) FROM transactions").fetchone()[0]
    year = (dt.date.today() - dt.timedelta(days=372)).isoformat()
    md.ensure_history(held + watched + fx + compared, min(first or year, year))
    return md.warnings


def new_version():
    """Does this run follow a change of the app itself? Nobody waits for that one, so it may take a few minutes and read everything."""
    return os.environ.get("GITHUB_EVENT_NAME") == "push"


def read_news(conn):
    """News, company figures, interest rates and markets, in the form the pages ask for. A part that can't be read is left out:
    the phone still gets its prices."""
    companies = portfolio.followed(conn)
    symbols = [c["symbol"] for c in companies]

    def about_companies():
        got, failed, at = news.companies(conn, symbols)
        return {"companies": companies, "news": got, "failed": failed, "updated_at": at}

    def figures():
        got, failed, at = financials.of(conn, symbols)
        return {"companies": companies, "figures": got, "failed": failed, "updated_at": at}

    out = {}
    for name, read in (("news", about_companies), ("economy", lambda: news.economy(conn)), ("financials", figures),
                       ("markets", lambda: portfolio.markets(conn, force=True)), ("week", lambda: ideas.week(conn)), ("ideas", lambda: ideas.look(conn, budget=200 if new_version() else 24))):
        try:
            part = read()
            json.dumps(part, allow_nan=False)        # something unreadable in it would stop the whole file
            out[name] = part
        except Exception:
            conn.rollback()
    return out


def freeze():
    """From here on only the saved prices are used, so every view agrees and nothing is fetched twice."""
    def offline(*_):
        raise MarketError("not available")
    market.fetch_quote = market.fetch_history = offline
    market.QUOTE_TTL = market.HISTORY_TTL = float("inf")


def tidy(warnings):
    if any("TEFAS" in w for w in warnings):        # one sentence instead of several lines for each fund
        funds = {w.split(" for ")[1].split(":")[0].split(".")[0] for w in warnings if "TEFAS" in w and " for " in w}
        warnings = ["Couldn't get fund prices from TEFAS. Showing the last ones, or what you paid when there are none."] + \
                   [w for w in warnings if "TEFAS" not in w and not any(w.startswith("No price available for %s;" % f) for f in funds)]
    stale = [w for w in warnings if w.startswith("Couldn't refresh")]
    if len(stale) > 2:
        warnings = ["Couldn't refresh %d prices; showing the last saved ones." % len(stale)] + \
                   [w for w in warnings if w not in stale]
    return warnings


def snapshot(conn, warnings):
    names = ["", "US", "BIST", "FUND"] + [r[0] for r in conn.execute("SELECT id FROM accounts")]
    first = portfolio.portfolio(conn, "USD")
    warnings = tidy(warnings + [w for w in first["warnings"] if not w.startswith(MARKET_WARNINGS)])
    views = {}
    for name in names:
        for ccy in first["currencies"]:
            views["%s|%s" % (name, ccy)] = dict(portfolio.portfolio(conn, ccy, **portfolio.scope(conn, name)), warnings=warnings)
    returns = {ccy: dict(portfolio.returns(conn, ccy), warnings=[]) for ccy in first["currencies"]}

    details = {}
    for s in sorted(r[0] for r in conn.execute("SELECT symbol FROM transactions UNION SELECT symbol FROM watchlist")):
        try:
            details[s] = portfolio.symbol_detail(conn, s)
        except MarketError:
            pass
    return {"views": views, "returns": returns, "details": details, "watchlist": portfolio.watchlist(conn)}


def check_prices():
    """Can prices and news be read from here? Always asks for the same two indexes, one well-known fund and two companies, whatever is held."""
    for s in ("^GSPC", "XU100.IS", "TI2.FON"):
        try:
            market.fetch_quote(s)
            print("Price check %s: ok" % s)
        except MarketError as e:
            print("::warning::Price check %s failed: %s" % (s, e))


def check_news():
    """The same for the news. Only after the user's own news is in: Google stops answering after some fifteen searches in a row."""
    for name, got in news.check():
        print("News check %s: %s" % (name, got))


def run(out, prev):
    text = os.environ.get("PORTFOLIO", "").strip()
    if not text:
        print("::warning::The PORTFOLIO secret is empty. Copy the holdings in the Mac app and paste them there.")
        check_prices()
        check_news()
        return
    try:
        data = phonecode.unpack(text)
    except Exception:
        print("::warning::The PORTFOLIO secret isn't complete. Copy the holdings again in the Mac app.")
        return
    if new_version():
        check_prices()
    key = data["key"]
    waiting = []
    if os.environ.get("GH_TOKEN"):
        for wait in (3, 10, None):
            try:
                waiting = waiting_changes(key)
                break
            except Exception:
                if wait is None:       # without them the phone's own changes would seem to vanish
                    print("::warning::GitHub didn't list the changes from the phone. The phone keeps the last file.")
                    return
                time.sleep(wait)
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
        merged = set(data.get("merged") or [])
        changes, finished = make_changes(conn, waiting, merged)
        held = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        warnings = fetch_everything(conn)
        fresh = conn.execute("SELECT COUNT(*) FROM symbols WHERE fetched_at >= ?", (began,)).fetchone()[0]
        if held and not fresh:
            print("::warning::No prices could be fetched this time. The phone keeps the last ones.")
            return
        about = read_news(conn)
        shown = [r["symbol"] for k in ("look", "wait", "watch") for r in about.get("ideas", {}).get(k, [])]
        pictures = logos.logos(conn, more=shown)        # inside the encrypted file, so the phone never asks anyone for them
        freeze()
        snap = dict(snapshot(conn, warnings), **about)
        snap["logos"] = pictures
        snap.update(v=1, sent_at=data.get("sent_at"), generated_at=int(time.time()), changes=changes,
                    merged=sorted(merged))
        state = {t: [list(r) for r in conn.execute("SELECT %s FROM %s" % (",".join(c), t))]
                 for t, c in CACHE_TABLES.items()}
        conn.close()
    os.makedirs(out, exist_ok=True)
    for name, obj in (("data.bin", snap), ("state.bin", state)):
        with open(os.path.join(out, name), "wb") as f:
            f.write(seal(obj, key))
    for number in finished:
        try:
            github("issues/%d" % number, "PATCH", {"state": "closed"})
        except Exception:
            pass                            # tried again on the next run
    print("Updated.")
    if new_version():
        check_news()


if __name__ == "__main__":
    try:
        run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "")
    except Exception as e:
        print("::error::The update stopped (%s). Nothing was published." % type(e).__name__)
        sys.exit(1)
