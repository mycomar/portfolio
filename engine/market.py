"""Market data from Yahoo Finance (prices, history, splits, FX), cached in SQLite.

Works for US tickers (AAPL) and Borsa Istanbul tickers (THYAO.IS).
FX rates are fetched as USD<CCY>=X, e.g. USDTRY=X (lira per dollar).
"""
import bisect
import datetime as dt
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HOSTS = ["https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com"]
UA = "Mozilla/5.0"
WORKERS = 3               # parallel requests; kept low so Yahoo doesn't throttle us

QUOTE_TTL = 120           # seconds before a price is re-fetched (the Refresh button forces it)
HISTORY_TTL = 6 * 3600    # seconds before daily history/splits are re-fetched

# Yahoo quotes some markets in minor units (pence, agorot, cents)
MINOR_UNITS = {"GBp": ("GBP", 100.0), "GBX": ("GBP", 100.0), "ILA": ("ILS", 100.0), "ZAc": ("ZAR", 100.0)}


class MarketError(Exception):
    pass


def fx_symbol(ccy):
    return "USD%s=X" % ccy


def is_fx(symbol):
    return symbol.endswith("=X")


def today():
    return dt.date.today().isoformat()


def _get_json(path, params):
    qs = urllib.parse.urlencode(params)
    last_err = None
    waited = False
    hosts = list(HOSTS)
    while hosts:
        url = "%s%s?%s" % (hosts[0], path, qs)
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise MarketError("symbol not found")
            if e.code == 429:
                if waited:
                    raise MarketError("Yahoo Finance is limiting requests right now; try again in a few minutes")
                waited = True
                time.sleep(2.5)   # throttled: wait once and retry, then fall back to saved data
                continue
            last_err = e
        except Exception as e:  # network errors, timeouts: try the alternate host
            last_err = e
        hosts.pop(0)
    raise MarketError("could not reach Yahoo Finance (%s)" % last_err)


def _chart(symbol, params):
    path = "/v8/finance/chart/" + urllib.parse.quote(symbol, safe="=^.-")
    data = _get_json(path, params)
    chart = data.get("chart") or {}
    result = chart.get("result")
    if not result:
        err = (chart.get("error") or {}).get("description") or "no data"
        raise MarketError(err)
    return result[0]


def _currency(meta):
    ccy = meta.get("currency") or "USD"
    if ccy in MINOR_UNITS:
        return MINOR_UNITS[ccy]
    return ccy, 1.0


def fetch_quote(symbol):
    r = _chart(symbol, {"range": "1d", "interval": "1d"})
    m = r["meta"]
    ccy, div = _currency(m)
    price = m.get("regularMarketPrice")
    if price is None:
        raise MarketError("no price")
    prev = m.get("chartPreviousClose") or m.get("previousClose") or price
    return {
        "symbol": symbol,
        "name": m.get("longName") or m.get("shortName") or symbol,
        "currency": ccy,
        "exchange": m.get("fullExchangeName") or m.get("exchangeName") or "",
        "price": price / div,
        "prev_close": prev / div,
        "quote_time": m.get("regularMarketTime") or int(time.time()),
        "fetched_at": int(time.time()),
    }


def fetch_history(symbol, start_date):
    start = dt.date.fromisoformat(start_date) - dt.timedelta(days=10)
    p1 = int(dt.datetime(start.year, start.month, start.day, tzinfo=dt.timezone.utc).timestamp())
    p2 = int(time.time()) + 86400
    r = _chart(symbol, {"period1": p1, "period2": p2, "interval": "1d", "events": "split"})
    m = r["meta"]
    _, div = _currency(m)
    offset = m.get("gmtoffset") or 0
    stamps = r.get("timestamp") or []
    closes = (((r.get("indicators") or {}).get("quote") or [{}])[0].get("close")) or []
    by_date = {}
    for ts, c in zip(stamps, closes):
        if c is None:
            continue
        d = dt.datetime.utcfromtimestamp(ts + offset).date().isoformat()
        by_date[d] = c / div
    splits = []
    for s in ((r.get("events") or {}).get("splits") or {}).values():
        num, den = s.get("numerator"), s.get("denominator")
        if not num or not den:
            continue
        d = dt.datetime.utcfromtimestamp(s["date"] + offset).date().isoformat()
        splits.append((d, float(num) / float(den)))
    return sorted(by_date.items()), sorted(splits)


def search(query):
    data = _get_json("/v1/finance/search", {"q": query, "quotesCount": 10, "newsCount": 0, "listsCount": 0})
    out = []
    for q in data.get("quotes", []):
        if q.get("quoteType") not in ("EQUITY", "ETF", "MUTUALFUND"):
            continue
        out.append({
            "symbol": q.get("symbol"),
            "name": q.get("longname") or q.get("shortname") or q.get("symbol"),
            "exchange": q.get("exchDisp") or q.get("exchange") or "",
            "type": q.get("quoteType"),
        })
    return out


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception as e:
        return e


class MarketData:
    """Cached access to quotes, history and splits for one request (one DB connection)."""

    def __init__(self, conn):
        self.conn = conn
        self.warnings = []

    # ---- quotes -------------------------------------------------------
    def quotes(self, symbols, force=False):
        symbols = sorted(set(symbols))
        if not symbols:
            return {}
        rows = self._load_quotes(symbols)
        now = time.time()
        stale = [s for s in symbols
                 if force or s not in rows or not rows[s]["fetched_at"] or now - rows[s]["fetched_at"] > QUOTE_TTL]
        if stale:
            with ThreadPoolExecutor(max_workers=WORKERS) as ex:
                results = list(ex.map(lambda s: _safe(fetch_quote, s), stale))
            for sym, res in zip(stale, results):
                if isinstance(res, Exception):
                    if sym in rows and rows[sym]["price"] is not None:
                        self.warnings.append("Couldn't refresh %s (%s); showing the last saved price." % (sym, res))
                    else:
                        self.warnings.append("No price for %s: %s" % (sym, res))
                    continue
                self.save_quote(res)
                rows[sym] = res
            self.conn.commit()
        return rows

    def quote(self, symbol, force=False):
        return self.quotes([symbol], force).get(symbol)

    def save_quote(self, q):
        self.conn.execute(
            """INSERT INTO symbols(symbol, name, currency, exchange, price, prev_close, quote_time, fetched_at)
               VALUES(:symbol, :name, :currency, :exchange, :price, :prev_close, :quote_time, :fetched_at)
               ON CONFLICT(symbol) DO UPDATE SET name=excluded.name, currency=excluded.currency,
                 exchange=excluded.exchange, price=excluded.price, prev_close=excluded.prev_close,
                 quote_time=excluded.quote_time, fetched_at=excluded.fetched_at""", q)

    def _load_quotes(self, symbols):
        marks = ",".join("?" * len(symbols))
        cur = self.conn.execute("SELECT * FROM symbols WHERE symbol IN (%s)" % marks, symbols)
        return {r["symbol"]: dict(r) for r in cur}

    # ---- history + splits ----------------------------------------------
    def ensure_history(self, symbols, start_date):
        symbols = sorted(set(symbols))
        if not symbols:
            return
        marks = ",".join("?" * len(symbols))
        meta = {r["symbol"]: r for r in self.conn.execute(
            "SELECT * FROM history_meta WHERE symbol IN (%s)" % marks, symbols)}
        now = time.time()
        stale = [s for s in symbols
                 if s not in meta or meta[s]["start_date"] > start_date or now - meta[s]["fetched_at"] > HISTORY_TTL]
        if not stale:
            return
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            results = list(ex.map(lambda s: _safe(fetch_history, s, start_date), stale))
        for sym, res in zip(stale, results):
            if isinstance(res, Exception):
                if sym not in meta:
                    self.warnings.append("No price history for %s: %s" % (sym, res))
                continue
            closes, splits = res
            self.conn.execute("DELETE FROM history WHERE symbol=?", (sym,))
            self.conn.executemany("INSERT INTO history(symbol, date, close) VALUES(?,?,?)",
                                  [(sym, d, c) for d, c in closes])
            self.conn.execute("DELETE FROM splits WHERE symbol=?", (sym,))
            self.conn.executemany("INSERT INTO splits(symbol, date, ratio) VALUES(?,?,?)",
                                  [(sym, d, r) for d, r in splits])
            self.conn.execute(
                "INSERT INTO history_meta(symbol, start_date, fetched_at) VALUES(?,?,?) "
                "ON CONFLICT(symbol) DO UPDATE SET start_date=excluded.start_date, fetched_at=excluded.fetched_at",
                (sym, start_date, int(now)))
        self.conn.commit()

    def history(self, symbols):
        out = {s: ([], []) for s in symbols}
        if not symbols:
            return out
        marks = ",".join("?" * len(symbols))
        for r in self.conn.execute(
                "SELECT symbol, date, close FROM history WHERE symbol IN (%s) ORDER BY date" % marks, list(symbols)):
            dates, closes = out[r["symbol"]]
            dates.append(r["date"])
            closes.append(r["close"])
        return out

    def splits(self, symbols):
        out = {s: [] for s in symbols}
        if not symbols:
            return out
        marks = ",".join("?" * len(symbols))
        for r in self.conn.execute(
                "SELECT symbol, date, ratio FROM splits WHERE symbol IN (%s) ORDER BY date" % marks, list(symbols)):
            out[r["symbol"]].append((r["date"], r["ratio"]))
        return out


class FX:
    """Exchange rates expressed as units of a currency per 1 USD, current or on a past date."""

    def __init__(self, current, history):
        self.current = dict(current)     # ccy -> rate now
        self.history = history           # ccy -> (dates, rates)
        self.current["USD"] = 1.0

    def rate(self, ccy, date=None):
        if ccy == "USD":
            return 1.0
        if date is not None and ccy in self.history:
            dates, rates = self.history[ccy]
            if dates:
                i = bisect.bisect_right(dates, date) - 1
                return rates[max(i, 0)]
        if ccy in self.current:
            return self.current[ccy]
        raise MarketError("no exchange rate for %s" % ccy)

    def convert(self, amount, from_ccy, to_ccy, date=None):
        if from_ccy == to_ccy or amount == 0:
            return amount
        return amount / self.rate(from_ccy, date) * self.rate(to_ccy, date)
