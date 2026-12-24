"""What companies earn and own: yearly and quarterly figures from Yahoo Finance.

Three things in Yahoo's answers can't be trusted and are worked around here:
- The currency written next to a figure. Turkish Airlines reports in dollars, but some of its years are marked as lira.
  A company keeps one currency, so the newest quarter's is used for all.
- The list of quarters. One is missing now and then, so the last 12 months come from Yahoo's own total of them.
- The price/earnings ratio of companies that report in another currency than their share price.
"""
import datetime as dt
import time

import market
import news
import portfolio
from market import MarketData, fx_symbol, is_fund

TTL = 12 * 3600
YEARS, QUARTERS = 4, 5
FIELDS = {           # ours -> Yahoo's, the first one that has a figure
    "sales": ("TotalRevenue", "OperatingRevenue"), "gross": ("GrossProfit",), "operating": ("OperatingIncome",),
    "profit": ("NetIncomeCommonStockholders", "NetIncome"), "free_cash": ("FreeCashFlow",),
    "cash": ("CashCashEquivalentsAndShortTermInvestments", "CashAndCashEquivalents"), "debt": ("TotalDebt",),
    "equity": ("StockholdersEquity",), "assets": ("TotalAssets",), "interest": ("NetInterestIncome",),
    "interest_in": ("InterestIncome",), "shares": ("OrdinarySharesNumber",), "pe": ("PeRatio",),
}


def fetch(symbol):
    """The figures of a company, or {} for something that has none, like an index fund."""
    names = sorted({n for ns in FIELDS.values() for n in ns})
    types = ",".join([p + n for p in ("annual", "quarterly") for n in names] +
                     ["trailing" + n for k in ("sales", "profit", "interest") for n in FIELDS[k]])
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
        rows = {n: v for n, v in raw.items() if n.startswith(kind) and v and not n.endswith(("PeRatio", "SharesNumber"))}
        last = max((d for v in rows.values() for d in v), default=None)
        marks = [v[last][1] for v in rows.values() if last in v and v[last][1]]
        return max(set(marks), key=marks.count) if marks else None
    currency = label("quarterly") or label("annual") or "USD"

    # Years marked with another currency: kept only when they run on from the next ones, so they really are in the same money
    marked = {d: c for n, v in raw.items() if n.startswith("annual") and not n.endswith(("PeRatio", "SharesNumber")) for d, (_, c) in v.items() if c != currency}
    for i in range(len(years) - 2, -1, -1):
        a, b = years[i], years[i + 1]
        size = next((abs(a[k] / b[k]) for k in ("assets", "sales") if a.get(k) and b.get(k)), None)
        if a["end"] in marked and (size is None or not 1 / 5 < size < 5):
            years = years[i + 1:]
            break

    latest = quarters or years
    bank = sum((q.get("interest_in") or 0) for q in years) > 0.3 * sum((q.get("sales") or 0) for q in years) and \
        any(q.get("interest") for q in years) and not any(q.get("gross") or q.get("operating") for q in years)
    pe = [(q["end"], q["pe"]) for q in latest if q.get("pe")]
    shares = [q["shares"] for q in latest if q.get("shares")]
    for q in quarters + years:
        for k in ("pe", "shares", "gross", "interest_in"):
            q.pop(k, None)
    # The last 12 months, as Yahoo adds them up: only when they end with the newest quarter
    total = {}
    for k in ("sales", "profit", "interest"):
        for name in reversed(FIELDS[k]):
            v = raw.get("trailing" + name, {}).get(quarters[-1]["end"]) if quarters else None
            if v:
                total[k] = v[0]
    return {"currency": currency, "bank": bool(bank), "years": years, "quarters": quarters, "last12": total,
            "shares": shares[-1] if shares else None, "pe_then": pe[-1] if pe else None}


def _months(a, b):
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def last12(f, what):
    """The last 12 months together; the last full year when they aren't known."""
    q = f["quarters"][-4:]
    if f["last12"].get(what) is not None:
        return f["last12"][what]
    if len(q) == 4 and _months(q[0]["end"], q[-1]["end"]) == 9 and all(x.get(what) is not None for x in q):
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


def price_to_profit(symbol, f, price, price_ccy, rate, close_at):
    """How many years of today's profit the price stands for. None when there is no profit, or when it can't be known."""
    profit = last12(f, "profit")
    if not price or not profit or profit <= 0:
        return None
    own = None
    if f.get("shares") and rate(f["currency"], price_ccy):
        own = price * f["shares"] / (profit * rate(f["currency"], price_ccy))
    if symbol.endswith(".IS"):
        return own
    # Abroad a listed share can stand for several (ADRs) or a part of one (share classes): Yahoo's ratio knows that, so it is
    # moved along with the price, and ours is used when both agree because it includes the newest quarter
    then = f.get("pe_then")
    old = close_at(then[0]) if then else None
    theirs = then[1] * price / old if old and then[1] > 0 else None
    if own and theirs:
        return own if 0.7 < own / theirs < 1.4 else theirs
    return theirs or (own if own and own > 2 and f["currency"] == price_ccy else None)


def of(conn, symbols):
    """{symbol: everything the pages show about its figures, None when it has none}, whether some couldn't be renewed, and when they were read"""
    symbols = [s for s in symbols if not is_fund(s)]
    got, failed, at = news.kept(conn, "figures" if len(symbols) > 1 else "figures:" + "".join(symbols),
                            {"figures:" + s: (TTL, lambda s=s: fetch(s)) for s in symbols})
    md = MarketData(conn)
    quotes = md.quotes(symbols)
    ccys = {(got.get("figures:" + s) or {}).get("currency") for s in symbols} | {(quotes.get(s) or {}).get("currency") for s in symbols}
    fxq = md.quotes([fx_symbol(c) for c in ccys if c and c != "USD"])
    md.ensure_history(symbols, (dt.date.today() - dt.timedelta(days=365)).isoformat())
    hist = md.history(symbols)

    def rate(a, b):
        if a == b:
            return 1.0
        per = [1.0 if c == "USD" else (fxq.get(fx_symbol(c)) or {}).get("price") for c in (a, b)]
        return per[1] / per[0] if all(per) else None

    out = {}
    for s in symbols:
        f, q = got.get("figures:" + s), quotes.get(s) or {}
        if f is None:
            continue
        if not f:
            out[s] = None
            continue
        main = "interest" if f["bank"] else "sales"
        sales, profit = last12(f, main), last12(f, "profit")
        pe = price_to_profit(s, f, q.get("price"), q.get("currency") or portfolio.home_currency(s), rate,
                             lambda day, s=s: portfolio._close_at(hist[s], dt.date.fromisoformat(day)))
        out[s] = {"currency": f["currency"], "bank": f["bank"], "years": f["years"], "quarters": f["quarters"],
                  "sales": sales, "profit": profit, "margin": profit / sales if sales and sales > 0 and profit is not None and not f["bank"] else None,
                  "sales_growth": growth(f, main), "profit_growth": growth(f, "profit"),
                  "pe": round(pe, 1) if pe and pe < 1000 else None}
    return out, bool(failed), at
