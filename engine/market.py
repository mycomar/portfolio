"""Market data (prices, history, splits, FX), cached in SQLite.

Stocks come from Yahoo Finance: US tickers (AAPL) and Borsa Istanbul tickers (THYAO.IS).
FX rates are fetched as USD<CCY>=X, e.g. USDTRY=X (lira per dollar).
Turkish investment and pension funds come from TEFAS, one price a day in lira. The app writes them as TI2.FON.
"""
import bisect
import datetime as dt
import json
import re
import threading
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

TEFAS = "https://www.tefas.gov.tr/api/funds/"
TEFAS_UA = "portfolio-tracker (personal use)"
FUND = ".FON"
FUND_TTL = 3600           # funds have one price a day, so even the Refresh button doesn't ask more often than this
FUND_LIST_TTL = 7 * 86400
FUND_LIST_LOCK = threading.Lock()
# Yapı Kredi's app and website call its funds by codes of their own (YFBL1 is YLB on TEFAS): TEFAS code, then the bank's. For its newer
# funds that is simply YF and the TEFAS code: YFYSH is YSH. From yapikredi.com.tr/yatirimci-kosesi/fon-bilgileri, December 2026.
_own = """YCP BANK1 YCK CHNGR YGM EMTIA YP4 FRKOY YUN ISTNY YZK KALMS YUB KRKOY YSL KSKPO YLY KYKPO YMD MASLK YNK NTKPO YKS SER01 YPK SER02 YPF SER03 YPL SERDZ YPT SERLF YVG SRYR1 YTY TARBY YUK USKDR YJY YNKOY
YHK KTYHK YHB YFAE4 YTV TARIM YPC ESG04 YVD YFBL7 YLO ESG03 YLE ESG02 YZC FTBC1 YJK SPT04 YJH ESG01 YHZ TEKN1 YZG GUMUS YPV SPT03 YAC SPT02 YAN SPT01 YFV KIRAS YSU ULKEM YDK YFBL5 YDP YFPY3 YDI YFAH2 YBS YFBD4
YKT YFBA1 YTD YFDF1 YHT YFBL2 YEF YFAE2 YBE YFBT4 YLB YFBL1 YAS YFAI1 YAK YFAK2 YHS YFAH1 YOT YFBT1 YAY YFAY1""".split()
BANK_CODES = dict(zip(_own[1::2], _own[::2]))
tefas_down = 0.0          # until when TEFAS is taken to be out of reach
FUND_MONTHS = (1, 3, 6, 12, 36, 60)   # how far back TEFAS can be asked for prices

# Yahoo quotes some markets in minor units (pence, agorot, cents)
MINOR_UNITS = {"GBp": ("GBP", 100.0), "GBX": ("GBP", 100.0), "ILA": ("ILS", 100.0), "ZAc": ("ZAR", 100.0)}


class MarketError(Exception):
    pass


def fx_symbol(ccy):
    return "USD%s=X" % ccy


def is_fx(symbol):
    return symbol.endswith("=X")


def is_fund(symbol):
    return symbol.endswith(FUND)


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


# ---------------------------------------------------------------- funds (TEFAS)
def _tefas(what, body):
    global tefas_down
    if time.time() < tefas_down:       # just failed: don't wait again for every fund
        raise MarketError("could not reach TEFAS")
    req = urllib.request.Request(TEFAS + what, data=json.dumps(body).encode(), headers={
        "User-Agent": TEFAS_UA, "Content-Type": "application/json", "Accept": "application/json"})
    for wait in (2, None):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8")).get("resultList") or []
        except Exception as e:
            if wait is None:
                tefas_down = time.time() + 120
                raise MarketError("could not reach TEFAS (%s)" % e)
            time.sleep(wait)


KEEP = set("TL ABD USD EUR BIST BYF OKS TCMB S&P QNB HDI TEB HSBC BNP AXA EMAA BV MT MD ING NASDAQ RE PIE".split())


def fund_title(name):
    """TEFAS writes names in capitals: "İŞ PORTFÖY ALTIN FONU" -> "İş Portföy Altın Fonu"."""
    def word(m):
        w = m.group(0)
        if w in KEEP:
            return w
        low = w.replace("I", "ı").replace("İ", "i").lower()
        return low if w in ("VE", "VEYA", "İLE") else w[0] + low[1:]
    name = re.sub(r"\s*\(H[İI]SSE SENED[İI] YO[ĞG]UN FON\)", "", " ".join((name or "").split()))
    return re.sub(r"[^\W\d_]+(?:&[^\W\d_]+)?", word, name)


def _fund_prices(symbol, months):
    rows = [r for r in _tefas("fonFiyatBilgiGetir", {"fonKodu": symbol[:-len(FUND)], "dil": "TR", "periyod": months})
            if r.get("fiyat") and r.get("tarih")]
    if not rows:
        raise MarketError("symbol not found")
    return sorted((r["tarih"][:10], float(r["fiyat"])) for r in rows), fund_title(rows[-1].get("fonUnvan"))


def fetch_fund_quote(symbol):
    prices, name = _fund_prices(symbol, 1)
    day = dt.datetime.fromisoformat(prices[-1][0]).replace(tzinfo=dt.timezone(dt.timedelta(hours=3)))
    return {"symbol": symbol, "name": name or symbol[:-len(FUND)], "currency": "TRY", "exchange": "TEFAS",
            "price": prices[-1][1], "prev_close": prices[-2][1] if len(prices) > 1 else prices[-1][1],
            "quote_time": int(day.timestamp()), "fetched_at": int(time.time())}


def fetch_fund_history(symbol, start_date):
    days = (dt.date.today() - dt.date.fromisoformat(start_date)).days
    months = next((m for m in FUND_MONTHS if days <= m * 30.5 + 12), FUND_MONTHS[-1])
    return _fund_prices(symbol, months)[0], []


def fetch_funds():
    """Every fund: investment funds, pension funds and exchange-traded ones, as [(code, name)]. Also those that only their own bank
    sells, like Yapı Kredi's YLB: "islem" 1 would be the ones every bank sells, 0 the others, and nothing means both."""
    def of_type(kind):
        body = {"dil": "TR", "fonTipi": kind, "islem": None, "calismaTipi": 2, "getiriOrani": "1"}
        body.update({"donemGetiri" + p: "1" for p in ("1a", "3a", "6a", "1y", "yb", "3y", "5y")})
        body.update(dict.fromkeys(("kurucuKodu", "sfonTurKod", "fonTurAciklama", "fonTurKod", "fonGrubu", "basTarih", "bitTarih")))
        return _tefas("fonGetiriBazliBilgiGetir", body)
    with ThreadPoolExecutor(max_workers=3) as ex:
        rows = [r for part in ex.map(of_type, ("YAT", "EMK", "BYF")) for r in part]
    return sorted({r["fonKodu"]: fund_title(r.get("fonUnvan")) for r in rows if r.get("fonKodu")}.items())


def fund_code(text):
    """The TEFAS code for one of a bank's own codes ("YFBL1" -> "YLB"), or None when it isn't one."""
    s = (text or "").strip().upper()
    return BANK_CODES.get(s) or (s[2:] if re.match(r"^YF[A-Z0-9]{3}$", s) else None)


def fold(s):
    """For searching: lower case, and Turkish letters as their plain ones, so "altin" finds "Altın"."""
    return s.replace("İ", "i").replace("I", "i").lower().translate(str.maketrans("ışğçöüâ", "isgcoua"))


# ---------------------------------------------------------------- stocks (Yahoo)
def fetch_quote(symbol):
    if is_fund(symbol):
        return fetch_fund_quote(symbol)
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
    if is_fund(symbol):
        return fetch_fund_history(symbol, start_date)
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
                 if s not in rows or not rows[s]["fetched_at"]
                 or (now - rows[s]["fetched_at"] > max(FUND_TTL, QUOTE_TTL) if is_fund(s)
                     else force or now - rows[s]["fetched_at"] > QUOTE_TTL)]
        if stale:
            with ThreadPoolExecutor(max_workers=WORKERS) as ex:
                results = list(ex.map(lambda s: _safe(fetch_quote, s), stale))
            for sym, res in zip(stale, results):
                if isinstance(res, Exception):
                    name = sym[:-len(FUND)] if is_fund(sym) else sym
                    if sym in rows and rows[sym]["price"] is not None:
                        self.warnings.append("Couldn't refresh %s (%s); showing the last saved price." % (name, res))
                    else:
                        self.warnings.append("No price for %s: %s" % (name, res))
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
        # Never replace a longer saved history with a shorter one
        starts = {s: min(start_date, meta[s]["start_date"]) if s in meta else start_date for s in stale}
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            results = list(ex.map(lambda s: _safe(fetch_history, s, starts[s]), stale))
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
                (sym, starts[sym], int(now)))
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


    # ---- finding funds by code or name ----------------------------------
    def find_funds(self, query, limit=300):
        """Funds matching a code (also a bank's own) or words of the name. The list is saved, and renewed once a week."""
        with FUND_LIST_LOCK:        # a search made during the first download waits for it instead of starting another
            r = self.conn.execute("SELECT value FROM settings WHERE key='all_funds_at'").fetchone()
            if not r or time.time() - float(r[0]) > FUND_LIST_TTL:
                try:
                    funds = fetch_funds()
                    if funds:
                        self.conn.executemany("INSERT OR REPLACE INTO funds(code, name) VALUES(?,?)", funds)
                        self.conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('all_funds_at', ?)", (str(time.time()),))
                        self.conn.commit()
                except MarketError:
                    pass            # keep using the saved list
        words, own, hits = fold(query).split(), fold(fund_code(query) or ""), []
        theirs = {code: bank for bank, code in BANK_CODES.items()}
        for code, name in self.conn.execute("SELECT code, name FROM funds"):
            c, n, bank = fold(code), fold(name), fold(theirs.get(code) or "")
            joined = n.replace(" ", "")            # "yapıkredi" is found too; two letters only as the start of a word: "iş" isn't "hisse"
            named = lambda w: w in n or w in joined if len(w) > 2 else " " + w in " " + n
            if words and (c in (words[0], own) or all(c.startswith(w) or bank.startswith(w) or named(w) for w in words)):
                hits.append((c not in (words[0], own), not c.startswith(words[0]), not joined.startswith("".join(words)), " ozel fon" in n, n, code, name))       # funds made for one customer come last
        return [{"symbol": code + FUND, "name": name, "exchange": theirs.get(code) or "Fund", "type": "FUND"}
                for *_, code, name in sorted(hits)[:limit]]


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
