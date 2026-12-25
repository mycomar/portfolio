"""What companies earn and own: yearly and quarterly figures from Yahoo Finance, and what they say, in plain words (remarks.py).

Some things in Yahoo's answers can't be trusted and are worked around here:
- The currency written next to a figure. Turkish Airlines reports in dollars, but some of its years are marked as lira.
  A company keeps one currency, so the newest quarter's is used for all.
- The list of quarters. One is missing now and then, so the last 12 months come from Yahoo's own total of them.
- The price/earnings ratio of Turkish companies that report in another currency than their share price.
- The number of shares: for some Turkish companies it is 100 times too high or too low.

Inflation: most Turkish companies report in the money of the report's own date, and raise the figures of the year before to it
(TAS 29), so their growth is growth on top of inflation. Banks don't, nor do companies that keep their books in dollars or euros.
Nothing in the answers says which, but it shows: `after_inflation` compares old sales with what Yahoo's ratios say they were then.
"""
import datetime as dt
import time

import market
import news
import portfolio
import remarks
from market import MarketData, fx_symbol, is_fund

TTL = 12 * 3600
YEARS, QUARTERS = 4, 5
FIELDS = {           # ours -> Yahoo's, the first one that has a figure
    "sales": ("TotalRevenue", "OperatingRevenue"), "gross": ("GrossProfit",), "operating": ("OperatingIncome",),
    "profit": ("NetIncomeCommonStockholders", "NetIncome"), "free_cash": ("FreeCashFlow",),
    "cash": ("CashCashEquivalentsAndShortTermInvestments", "CashAndCashEquivalents"), "debt": ("TotalDebt",),
    "equity": ("StockholdersEquity",), "assets": ("TotalAssets",), "interest": ("NetInterestIncome",),
    "interest_in": ("InterestIncome",), "shares": ("OrdinarySharesNumber",), "pe": ("PeRatio",), "pb": ("PbRatio",), "ps": ("PsRatio",),
    "buyback": ("RepurchaseOfCapitalStock",),
}
TOTALS = ("sales", "profit", "interest", "operating", "free_cash", "buyback")       # of which the last 12 months are asked too
RATIOS = ("PeRatio", "PbRatio", "PsRatio", "SharesNumber")


def fetch(symbol):
    """The figures of a company, or {} for something that has none, like an index fund."""
    names = sorted({n for ns in FIELDS.values() for n in ns})
    types = ",".join([p + n for p in ("annual", "quarterly") for n in names] +
                     ["trailing" + n for k in TOTALS for n in FIELDS[k]])
    data = market._get_json("/ws/fundamentals-timeseries/v1/finance/timeseries/" + symbol,
                            {"symbol": symbol, "type": types, "period1": int(time.time()) - 6 * 366 * 86400, "period2": int(time.time())})
    raw = {}
    for r in ((data.get("timeseries") or {}).get("result")) or []:
        kind = r["meta"]["type"][0]
        raw[kind] = {x["asOfDate"]: (float(x["reportedValue"]["raw"]), x.get("currencyCode")) for x in r.get(kind) or []
                     if x and (x.get("reportedValue") or {}).get("raw") is not None}
    return tidy(raw)


def tidy(raw):
    def periods(kind, keep):
        cols = {}
        for ours, theirs in FIELDS.items():
            for name in reversed(theirs):                 # the better one is written last
                for day, (v, _) in raw.get(kind + name, {}).items():
                    cols.setdefault(day, {})[ours] = v
        full = [dict(c, end=day) for day, c in sorted(cols.items()) if c.get("profit") is not None or c.get("sales") is not None]
        return full[-keep:]

    quarters, years = periods("quarterly", QUARTERS), periods("annual", YEARS)
    if not quarters and not years:
        return {}

    def label(kind):
        """The currency most figures of the newest period are marked with."""
        rows = {n: v for n, v in raw.items() if n.startswith(kind) and v and not n.endswith(RATIOS)}
        last = max((d for v in rows.values() for d in v), default=None)
        marks = [v[last][1] for v in rows.values() if last in v and v[last][1]]
        return max(set(marks), key=marks.count) if marks else None
    currency = label("quarterly") or label("annual") or "USD"

    # Years marked with another currency: kept only when they run on from the next ones, so they really are in the same money
    marked = {d: c for n, v in raw.items() if n.startswith("annual") and not n.endswith(RATIOS) for d, (_, c) in v.items() if c != currency}
    for i in range(len(years) - 2, -1, -1):
        a, b = years[i], years[i + 1]
        size = next((abs(a[k] / b[k]) for k in ("assets", "sales") if a.get(k) and b.get(k)), None)
        if a["end"] in marked and (size is None or not 1 / 5 < size < 5):
            years = years[i + 1:]
            break

    latest = quarters or years
    bank = sum((q.get("interest_in") or 0) for q in years) > 0.3 * sum((q.get("sales") or 0) for q in years) and \
        any(q.get("interest") for q in years) and not any(q.get("gross") or q.get("operating") for q in years)
    pe, pb = ([(q["end"], q[k]) for q in latest if q.get(k)] for k in ("pe", "pb"))
    past = {k: [[y["end"], y[k]] for y in years if y.get(k)] for k in ("pe", "pb", "ps", "shares")}
    shares = [q["shares"] for q in latest if q.get("shares")]
    for q in quarters + years:
        for k in ("pe", "pb", "ps", "shares", "gross", "interest_in"):
            q.pop(k, None)
    # The last 12 months, as Yahoo adds them up: only when they end with the newest quarter
    total = {}
    for k in TOTALS:
        for name in reversed(FIELDS[k]):
            v = raw.get("trailing" + name, {}).get(quarters[-1]["end"]) if quarters else None
            if v:
                total[k] = v[0]
    return {"currency": currency, "bank": bool(bank), "years": years, "quarters": quarters, "last12": total,
            "shares": shares[-1] if shares else None, "pe_then": pe[-1] if pe else None, "pb_then": pb[-1] if pb else None, "past": past}


def fetch_months(symbol):
    """Five years of month-end prices, and the dividends paid for each share."""
    r = market._chart(symbol, {"range": "5y", "interval": "1mo", "events": "div"})
    _, div = market._currency(r["meta"])
    offset = r["meta"].get("gmtoffset") or 0
    day = lambda t: (dt.datetime(1970, 1, 1) + dt.timedelta(seconds=t + offset)).date().isoformat()
    closes = (((r.get("indicators") or {}).get("quote") or [{}])[0].get("close")) or []
    paid = ((r.get("events") or {}).get("dividends") or {}).values()
    return {"closes": {day(t)[:7]: c / div for t, c in zip(r.get("timestamp") or [], closes) if c},
            "dividends": sorted([day(d["date"]), d["amount"] / div] for d in paid if d.get("amount"))}


def _months(a, b):
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def last12(f, what):
    """The last 12 months together; the last full year when they aren't known.

    In lira the four quarters are added up here: Yahoo's own total takes figures in this year's money from figures in last year's,
    which for a Turkish company comes out too low."""
    q = f["quarters"][-4:]
    whole = len(q) == 4 and _months(q[0]["end"], q[-1]["end"]) == 9 and all(x.get(what) is not None for x in q)
    if f["last12"].get(what) is not None and not (whole and f["currency"] == "TRY"):
        return f["last12"][what]
    if whole:
        return sum(x[what] for x in q)
    return f["years"][-1].get(what) if f["years"] else None


def growth(f, what):
    """The newest quarter against the same quarter a year before; full years when that isn't known."""
    for rows, apart in ((f["quarters"], 12), (f["years"], 12)):
        if not rows:
            continue
        old = next((x for x in rows if _months(x["end"], rows[-1]["end"]) == apart), None)
        if old and rows[-1].get(what) is not None and old.get(what) is not None:
            return {"now": rows[-1][what], "then": old[what], "end": rows[-1]["end"], "year": rows is f["years"]}
    return None


def worth(symbol, f, price, price_ccy, rate, close_at):
    """What the whole company costs at today's price, in the money it reports in. None when that can't be known.

    It is the price times the number of shares, but that can be off: abroad a listed share can stand for several (ADRs) or for a part
    of one (share classes), and in Istanbul the number itself is sometimes wrong. Yahoo's ratios know better, so one of them is moved
    along with the price, and the simple sum is only used when both agree, because it knows the newest number of shares."""
    turkish = symbol.endswith(".IS")
    if not price:
        return None
    per = rate(f["currency"], price_ccy)
    own = price * f["shares"] / per if f.get("shares") and per else None
    at = {q["end"]: q for q in f["quarters"] or f["years"]}
    theirs = None
    for then, what in ((None if turkish else f.get("pe_then"), "profit"), (f.get("pb_then"), "equity")):
        old = close_at(then[0]) if then and then[1] > 0 else None
        base = (last12(f, "profit") if what == "profit" else (at.get(then[0]) or {}).get("equity")) if old else None
        if base and base > 0:
            theirs = then[1] * base * price / old
            break
    if own and theirs:
        return own if (0.5 < own / theirs < 2 if turkish else 0.7 < own / theirs < 1.4) else theirs
    if own and turkish:                    # nothing to compare with: at least the number of shares shouldn't have jumped
        usual = [v for _, v in f["past"]["shares"]]
        return own if not usual or 0.5 < f["shares"] / remarks.middle(usual) < 2 else None
    return theirs or (own if own and f["currency"] == price_ccy and not f.get("pe_then") and not f.get("pb_then") else None)


def pe_before(f, months, lira, price_ccy, shares):
    """[year end, price ÷ profit then] for the years that had a profit: Yahoo's own, or worked out when it has none or can't know
    (a company that reports in dollars and is priced in lira)."""
    out = [x for x in f["past"]["pe"] if x[1] > 0]
    if f["currency"] != price_ccy and price_ccy == "TRY" or not f["past"]["pe"]:
        out = []
        for y in f["years"]:
            m = y["end"][:7]
            close = (months or {}).get("closes", {}).get(m)
            per = 1.0 if f["currency"] == price_ccy else (lira or {}).get("closes", {}).get(m) if (f["currency"], price_ccy) == ("USD", "TRY") else None
            if close and per and shares and (y.get("profit") or 0) > 0:
                out.append([y["end"], close * shares / (y["profit"] * per)])
    return [[d, round(v, 1)] for d, v in out if 0.2 < v < 500]


def one_time(dividends, since):
    """A payment far above the usual ones that was followed by a usual one again; 0 when there was none. Not a raised dividend."""
    usual = remarks.middle([v for _, v in dividends]) if len(dividends) > 3 else None
    for n, (day, v) in enumerate(dividends):
        if usual and day > since and v > 3 * usual and any(x < v / 2 for _, x in dividends[n + 1:]):
            return v
    return 0


def after_inflation(f, months):
    """Is inflation already taken out of a Turkish company's growth? True, False, or None when it can't be told."""
    if f["currency"] != "TRY":
        return None
    then = {k: dict(f["past"][k]) for k in ("ps", "shares")}
    raised = []
    for y in f["years"][:-1]:            # the last year is in its own money either way
        close, day = (months or {}).get("closes", {}).get(y["end"][:7]), y["end"]
        if close and then["ps"].get(day) and then["shares"].get(day) and (y.get("sales") or 0) > 0:
            raised.append(y["sales"] / (close * then["shares"][day] / then["ps"][day]))
    raised = [x for x in raised if 0.5 < x < 10]
    if raised and max(raised) > 1.4:
        return True
    return False if f["bank"] or raised and max(raised) < 1.3 else None


def of(conn, symbols):
    """{symbol: everything the pages show about its figures, None when it has none}, whether some couldn't be renewed, and when they were read"""
    symbols = [s for s in symbols if not is_fund(s)]
    turkish = any(s.endswith(".IS") for s in symbols)
    jobs = {}
    for s in symbols:
        jobs["company:" + s] = (TTL, lambda s=s: fetch(s))
        jobs["months:" + s] = (TTL, lambda s=s: fetch_months(s))
    if turkish:
        jobs["months:lira"] = (TTL, lambda: fetch_months(fx_symbol("TRY")))
        jobs["inflation:TR"] = (TTL, news.tcmb_inflation)
    got, failed, at = news.kept(conn, "figures" if len(symbols) > 1 else "figures:" + "".join(symbols), jobs)
    failed = [k for k in failed if k.startswith("company:")]
    names = {r[0]: r[1] for r in conn.execute("SELECT symbol, name FROM symbols")}
    md = MarketData(conn)
    quotes = md.quotes(symbols)
    ccys = {(got.get("company:" + s) or {}).get("currency") for s in symbols} | {(quotes.get(s) or {}).get("currency") for s in symbols}
    fxq = md.quotes([fx_symbol(c) for c in ccys if c and c != "USD"])
    md.ensure_history(symbols, (dt.date.today() - dt.timedelta(days=365)).isoformat())
    hist = md.history(symbols)

    def rate(a, b):
        if a == b:
            return 1.0
        per = [1.0 if c == "USD" else (fxq.get(fx_symbol(c)) or {}).get("price") for c in (a, b)]
        return per[1] / per[0] if all(per) else None

    year_ago = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    out = {}
    for s in symbols:
        f, q, months = got.get("company:" + s), quotes.get(s) or {}, got.get("months:" + s)
        if f is None:
            continue
        if not f:
            out[s] = None
            continue
        main, ccy = "interest" if f["bank"] else "sales", q.get("currency") or portfolio.home_currency(s)
        total = {k: last12(f, k) for k in TOTALS}
        value = worth(s, f, q.get("price"), ccy, rate, lambda day, s=s: portfolio._close_at(hist[s], dt.date.fromisoformat(day)))
        equity = (f["quarters"] or f["years"])[-1].get("equity")
        profit, sales = total["profit"], total[main]
        pe = value / profit if value and profit and profit > 0 else None
        every = (months or {}).get("dividends", [])
        paid = [d[1] for d in every if d[0] > year_ago]
        extra = one_time(every, year_ago)
        price = q.get("price")
        out[s] = {"currency": f["currency"], "bank": f["bank"], "years": f["years"], "quarters": f["quarters"],
                  "sales": sales, "profit": profit, "margin": profit / sales if sales and sales > 0 and profit is not None and not f["bank"] else None,
                  "sales_growth": growth(f, main), "profit_growth": growth(f, "profit"),
                  "operating": total["operating"], "free_cash": total["free_cash"], "buyback": -total["buyback"] if total["buyback"] else None,
                  "value": value, "pe": round(pe, 1) if pe and pe < 1000 else None,
                  "pe_past": pe_before(f, months, got.get("months:lira"), ccy, value * rate(f["currency"], ccy) / price if value else None),
                  "pb": round(value / equity, 2) if value and equity and equity > 0 else None, "pb_past": [[d, round(v, 2)] for d, v in f["past"]["pb"] if v > 0],
                  "roe": profit / equity if profit is not None and equity and equity > 0 else None,
                  "dividend": sum(paid) / price if months is not None and price else None, "extra": extra / price if extra and price else None,
                  "real": after_inflation(f, months)}
        out[s].update(remarks.about(names.get(s) or "", out[s], got.get("inflation:TR")))
    return out, bool(failed), at
