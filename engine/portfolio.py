"""Portfolio math: positions, profit/loss, allocation and value over time.

Cost basis uses the average-cost method. Every amount is tracked both in the
stock's own currency and in each display currency at the exchange rate of the
day it happened, so profit in USD for a Borsa Istanbul stock includes the
lira's move against the dollar.
"""
import bisect
import calendar
import datetime as dt

from market import FUND, FX, MarketData, MarketError, fx_symbol, is_fund, today

TYPE_ORDER = {"BUY": 0, "DIVIDEND": 1, "SELL": 2}
EPS = 1e-7
RANGES = {"1M": 31, "3M": 92, "6M": 183, "1Y": 365, "3Y": 1096, "5Y": 1827}


# What the Returns page compares with
COMPARE = [("GC=F", "Gold"), ("XU100.IS", "BIST 100"), ("^GSPC", "S&P 500")]
PERIODS = ("1W", "1M", "3M", "YTD", "1Y")
# The markets on the News page: group, symbol, name. A yield moves in points, the others in percent
MARKETS = [
    ("Stocks", "^GSPC", "S&P 500"), ("Stocks", "^IXIC", "Nasdaq"), ("Stocks", "^DJI", "Dow Jones"),
    ("Stocks", "XU100.IS", "BIST 100"), ("Stocks", "XU030.IS", "BIST 30"), ("Stocks", "XBANK.IS", "BIST Banks"),
    ("Currencies", "USDTRY=X", "Dollar in lira"), ("Currencies", "EURTRY=X", "Euro in lira"), ("Currencies", "EURUSD=X", "Euro in dollars"),
    ("Gold, oil and more", "GC=F", "Gold, ounce"), ("Gold, oil and more", "GRAM", "Gold, gram in lira"), ("Gold, oil and more", "BZ=F", "Brent oil, barrel"),
    ("Gold, oil and more", "BTC-USD", "Bitcoin"), ("Gold, oil and more", "^TNX", "US 10-year interest"),
]
MARKET_SYMBOLS = [s for _, s, _ in MARKETS if s != "GRAM"]
OUNCE = 31.1034768      # grams


def display_symbol(sym):
    for end in (".IS", FUND):
        if sym.endswith(end):
            return sym[:-len(end)]
    return sym


def home_currency(sym):
    return "TRY" if sym.endswith(".IS") or is_fund(sym) else "USD"


def market_label(sym, exchange=""):
    if is_fund(sym):
        return "Funds"
    if sym.endswith(".IS"):
        return "Borsa Istanbul"
    if "." not in sym:
        return "US"
    return exchange or sym.rsplit(".", 1)[1]


def scope_ids(account_id):
    """The accounts a view covers: None for all, else a set of ids.

    `account_id` is one account id, or a list of ids (e.g. every Borsa Istanbul account together)."""
    if account_id is None:
        return None
    if isinstance(account_id, (list, tuple, set)):
        return set(account_id)
    return {account_id}


def scope(conn, what):
    """What a view covers, as arguments for the functions below: "" for everything, an account's id, "US" or "BIST" for
    that market's stocks in every account, "FUND" for the funds in every account."""
    if what == "FUND":
        return {"account_id": None, "kind": "fund"}
    if what in ("US", "BIST"):
        ids = [r[0] for r in conn.execute("SELECT id FROM accounts WHERE market=?", (what,))]
        return {"account_id": ids, "kind": "stock"}
    return {"account_id": what if isinstance(what, int) else None, "kind": None}


def of_kind(symbol, kind):
    """kind: None for everything, "stock" for all but funds, "fund" for only funds."""
    return kind is None or is_fund(symbol) == (kind == "fund")


def load_txns(conn, account_id=None, symbol=None, kind=None):
    sql = ("SELECT t.*, a.name AS account_name FROM transactions t "
           "JOIN accounts a ON a.id = t.account_id WHERE 1=1")
    args = []
    ids = scope_ids(account_id)
    if ids is not None:
        sql += " AND t.account_id IN (%s)" % (",".join("?" * len(ids)) or "NULL")
        args.extend(sorted(ids))
    if symbol:
        sql += " AND t.symbol = ?"
        args.append(symbol)
    rows = [dict(r) for r in conn.execute(sql, args) if of_kind(r["symbol"], kind)]
    rows.sort(key=lambda t: (t["date"], TYPE_ORDER[t["type"]], t["id"]))
    return rows


class Position:
    def __init__(self, account_id, symbol, currency, ccys):
        self.account_id = account_id
        self.symbol = symbol
        self.currency = currency
        self.shares = 0.0
        self.cost_native = 0.0
        self.realized_native = 0.0
        self.div_native = 0.0
        self.cost = {c: 0.0 for c in ccys}
        self.realized = {c: 0.0 for c in ccys}
        self.div = {c: 0.0 for c in ccys}
        self.sold_cost = {c: 0.0 for c in ccys}   # cost basis of shares sold, for realized return %
        self.first_date = None


class Ledger:
    """Replays transactions in date order."""

    def __init__(self, ctx):
        self.fx = ctx["fx"]
        self.ccys = ctx["ccys"]
        self.sym_ccy = ctx["sym_ccy"]
        self.splits = ctx["splits"]
        self.positions = {}
        self.warnings = []
        self.flow = {c: 0.0 for c in self.ccys}   # money put in (+) / taken out (-), cumulative

    def split_factor(self, symbol, date):
        f = 1.0
        for d, ratio in self.splits.get(symbol, []):
            if d > date:
                f *= ratio
        return f

    def adjusted(self, t):
        """Shares and price expressed in today's share units (after later splits)."""
        if t["split_adjusted"] or t["type"] == "DIVIDEND":
            return t["shares"], t["price"]
        f = self.split_factor(t["symbol"], t["date"])
        return t["shares"] * f, (t["price"] / f if f else t["price"])

    def apply(self, t):
        key = (t["account_id"], t["symbol"])
        ccy = self.sym_ccy[t["symbol"]]
        p = self.positions.get(key)
        if p is None:
            p = self.positions[key] = Position(t["account_id"], t["symbol"], ccy, self.ccys)
            p.first_date = t["date"]
        conv = lambda amount: {c: self.fx.convert(amount, ccy, c, t["date"]) for c in self.ccys}

        if t["type"] == "BUY":
            shares, price = self.adjusted(t)
            gross = shares * price + t["fees"]
            g = conv(gross)
            p.shares += shares
            p.cost_native += gross
            for c in self.ccys:
                p.cost[c] += g[c]
                self.flow[c] += g[c]

        elif t["type"] == "SELL":
            shares, price = self.adjusted(t)
            if shares > p.shares + EPS:
                self.warnings.append(
                    "%s: sold %s %s on %s but only %s were held in %s at that point. Check this account's transactions."
                    % (display_symbol(t["symbol"]), _num(shares), display_symbol(t["symbol"]), t["date"],
                       _num(p.shares), t.get("account_name", "this account")))
                shares = p.shares
            if shares <= EPS:
                return
            frac = shares / p.shares
            proceeds = shares * price - t["fees"]
            pr = conv(proceeds)
            out_native = p.cost_native * frac
            p.realized_native += proceeds - out_native
            p.cost_native -= out_native
            for c in self.ccys:
                out = p.cost[c] * frac
                p.realized[c] += pr[c] - out
                p.cost[c] -= out
                p.sold_cost[c] += out
                self.flow[c] -= pr[c]
            p.shares -= shares
            if p.shares <= EPS:
                p.shares = 0.0
                p.cost_native = 0.0
                for c in self.ccys:
                    p.cost[c] = 0.0

        elif t["type"] == "DIVIDEND":
            a = conv(t["amount"])
            p.div_native += t["amount"]
            for c in self.ccys:
                p.div[c] += a[c]


def _num(x):
    return ("%.4f" % x).rstrip("0").rstrip(".")


def prepare(conn, txns, display_ccy, force=False, history_from=None):
    """Fetch (or load cached) prices, FX and splits needed to value these transactions."""
    md = MarketData(conn)
    symbols = sorted({t["symbol"] for t in txns})
    quotes = md.quotes(symbols, force)
    sym_ccy = {}
    for s in symbols:
        q = quotes.get(s)
        sym_ccy[s] = (q or {}).get("currency") or home_currency(s)
    ccys = sorted({"USD", display_ccy, "TRY"} | set(sym_ccy.values()))
    fx_syms = [fx_symbol(c) for c in ccys if c != "USD"]
    fx_quotes = md.quotes(fx_syms, force)
    start = min([t["date"] for t in txns] + ([history_from] if history_from else []) + [today()])
    md.ensure_history(symbols + fx_syms, start)
    fx_hist = md.history(fx_syms)
    current = {}
    for c in ccys:
        q = fx_quotes.get(fx_symbol(c))
        if c == "USD":
            continue
        if q and q.get("price"):
            current[c] = q["price"]
        elif fx_hist[fx_symbol(c)][1]:
            current[c] = fx_hist[fx_symbol(c)][1][-1]   # offline/throttled: last saved daily rate
    fx = FX(current, {c: fx_hist[fx_symbol(c)] for c in ccys if c != "USD"})
    for c in ccys:
        fx.rate(c)  # raises MarketError early if a rate is missing entirely
    return {
        "md": md, "quotes": quotes, "sym_ccy": sym_ccy, "ccys": ccys, "fx": fx,
        "splits": md.splits(symbols), "symbols": symbols,
    }


def _price(ctx, symbol, history=None):
    q = ctx["quotes"].get(symbol) or {}
    price, prev = q.get("price"), q.get("prev_close")
    if price is None and history:
        closes = history[1]
        if closes:
            price = closes[-1]
            prev = closes[-2] if len(closes) > 1 else price
    return price, (prev if prev is not None else price)


def _empty_summary():
    return {"value": 0, "cost": 0, "unrealized": 0, "unrealized_pct": None, "realized": 0, "sold_cost": 0,
            "dividends": 0, "total_pl": 0, "total_pct": None, "day_change": 0, "day_change_pct": None}


def _pct(a, b):
    return (a / b) if b and abs(b) > EPS else None


def portfolio(conn, display_ccy="USD", account_id=None, force=False, kind=None):
    accounts = [dict(r) for r in conn.execute("SELECT * FROM accounts ORDER BY id")]
    txns = load_txns(conn)
    base = {"currency": display_ccy, "currencies": ["USD", "TRY"], "accounts": accounts,
            "summary": _empty_summary(), "holdings": [], "positions": [], "closed": [],
            "by_account": [], "by_market": [], "warnings": [], "fx": {}, "updated_at": None,
            "has_transactions": bool(txns)}
    if not txns:
        return base

    ctx = prepare(conn, txns, display_ccy, force)
    fx, D = ctx["fx"], display_ccy
    ledger = Ledger(ctx)
    for t in txns:
        ledger.apply(t)
    hist = ctx["md"].history(ctx["symbols"])
    acct_name = {a["id"]: a["name"] for a in accounts}

    rows = []
    for p in ledger.positions.values():
        q = ctx["quotes"].get(p.symbol) or {}
        price, prev = _price(ctx, p.symbol, hist.get(p.symbol))
        if price is None:
            price = prev = (p.cost_native / p.shares) if p.shares > EPS else 0.0
            ledger.warnings.append("No price available for %s; valuing it at cost." % display_symbol(p.symbol))
        value_native = p.shares * price
        rows.append({
            "account_id": p.account_id,
            "account": acct_name.get(p.account_id, "?"),
            "symbol": p.symbol,
            "display_symbol": display_symbol(p.symbol),
            "name": q.get("name") or display_symbol(p.symbol),
            "market": market_label(p.symbol, q.get("exchange", "")),
            "currency": p.currency,
            "shares": p.shares,
            "price": price,
            "prev_close": prev,
            "cost_native": p.cost_native,
            "value_native": value_native,
            "value": fx.convert(value_native, p.currency, D),
            "cost": p.cost[D],
            "day_change": fx.convert(p.shares * (price - prev), p.currency, D),
            "realized": p.realized[D],
            "dividends": p.div[D],
            "sold_cost": p.sold_cost[D],
            "first_date": p.first_date,
            "quote_time": q.get("quote_time"),
        })

    def finish(r):
        r["avg_cost"] = r["cost_native"] / r["shares"] if r["shares"] > EPS else None
        r["unrealized"] = r["value"] - r["cost"]
        r["unrealized_pct"] = _pct(r["unrealized"], r["cost"])
        r["native_return_pct"] = _pct(r["value_native"] - r["cost_native"], r["cost_native"])
        r["day_change_pct"] = _pct(r["price"] - r["prev_close"], r["prev_close"])
        r["total_pl"] = r["unrealized"] + r["realized"] + r["dividends"]
        r["realized_pct"] = _pct(r["realized"], r["sold_cost"])
        r["total_pct"] = _pct(r["total_pl"], r["cost"] + r["sold_cost"])
        return r

    def summarize(rs):
        s = _empty_summary()
        for r in rs:
            for k in ("value", "cost", "realized", "dividends", "day_change", "sold_cost"):
                s[k] = s.get(k, 0.0) + r[k]
        s["unrealized"] = s["value"] - s["cost"]
        s["unrealized_pct"] = _pct(s["unrealized"], s["cost"])
        s["total_pl"] = s["unrealized"] + s["realized"] + s["dividends"]
        s["total_pct"] = _pct(s["total_pl"], s["cost"] + s.get("sold_cost", 0.0))
        s["day_change_pct"] = _pct(s["day_change"], s["value"] - s["day_change"])
        return s

    # By account (always all accounts, so the allocation-by-account view is complete)
    total_all = sum(r["value"] for r in rows)
    by_account = []
    for a in accounts:
        ar = [r for r in rows if r["account_id"] == a["id"]]
        s = summarize(ar)
        s.update({"id": a["id"], "name": a["name"], "broker": a["broker"], "market": a["market"],
                  "holdings": sum(1 for r in ar if r["shares"] > EPS),
                  "weight": _pct(s["value"], total_all) or 0})
        by_account.append(s)

    ids = scope_ids(account_id)
    scoped = [r for r in rows if (ids is None or r["account_id"] in ids) and of_kind(r["symbol"], kind)]
    open_rows = [finish(dict(r)) for r in scoped if r["shares"] > EPS]
    total = sum(r["value"] for r in open_rows)
    for r in open_rows:
        r["weight"] = _pct(r["value"], total) or 0

    # Combine the same stock across accounts
    combined = {}
    for r in scoped:
        c = combined.get(r["symbol"])
        if c is None:
            c = combined[r["symbol"]] = dict(r, accounts=[], account_id=None, account=None)
            for k in ("shares", "cost_native", "value_native", "value", "cost", "day_change", "realized", "dividends", "sold_cost"):
                c[k] = 0.0
        c["accounts"].append(r["account"])
        for k in ("shares", "cost_native", "value_native", "value", "cost", "day_change", "realized", "dividends", "sold_cost"):
            c[k] += r[k]
        c["first_date"] = min(c["first_date"], r["first_date"])
    holdings, closed = [], []
    for c in combined.values():
        finish(c)
        if c["shares"] > EPS:
            c["weight"] = _pct(c["value"], total) or 0
            holdings.append(c)
        elif abs(c["realized"]) > EPS or abs(c["dividends"]) > EPS:
            closed.append(c)

    by_market = {}
    for r in open_rows:
        m = by_market.setdefault(r["market"], {"name": r["market"], "value": 0.0, "cost": 0.0})
        m["value"] += r["value"]
        m["cost"] += r["cost"]
    for m in by_market.values():
        m["weight"] = _pct(m["value"], total) or 0
        m["unrealized"] = m["value"] - m["cost"]
        m["unrealized_pct"] = _pct(m["unrealized"], m["cost"])

    stamps = [q.get("fetched_at") for q in ctx["quotes"].values() if q and q.get("fetched_at")]
    base.update({
        "currencies": sorted(set(ctx["ccys"]), key=lambda c: (c != "USD", c)),
        "summary": summarize(scoped),
        "holdings": sorted(holdings, key=lambda r: -r["value"]),
        "positions": sorted(open_rows, key=lambda r: -r["value"]),
        "closed": sorted(closed, key=lambda r: -(r["realized"] + r["dividends"])),
        "by_account": by_account,
        "by_market": sorted(by_market.values(), key=lambda m: -m["value"]),
        "warnings": ctx["md"].warnings + ledger.warnings,
        "fx": {c: fx.rate(c) for c in ctx["ccys"] if c != "USD"},
        "updated_at": max(stamps) if stamps else None,
    })
    return base


def _weekdays(start, end):
    d = dt.date.fromisoformat(start)
    e = dt.date.fromisoformat(end)
    out = []
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    if not out or out[-1] != end:
        out.append(end)  # always end on today, even on a weekend
    return out


def range_start(rng, first_date):
    end = dt.date.today()
    if rng == "YTD":
        s = dt.date(end.year, 1, 1)
    elif rng in RANGES:
        s = end - dt.timedelta(days=RANGES[rng])
    else:
        return first_date
    return max(s.isoformat(), first_date)


def history(conn, display_ccy="USD", account_id=None, rng="1Y", kind=None):
    txns = load_txns(conn, account_id=account_id, kind=kind)
    empty = {"currency": display_ccy, "dates": [], "value": [], "cost": [], "pl": [], "period": None}
    if not txns:
        return empty
    ctx = prepare(conn, txns, display_ccy)
    fx, D = ctx["fx"], display_ccy
    hist = ctx["md"].history(ctx["symbols"])
    ledger = Ledger(ctx)

    first, end = txns[0]["date"], today()
    out_start = range_start(rng, first)
    dates = _weekdays(first, end)
    ti = 0
    last_trade_price = {}
    res = {"dates": [], "value": [], "cost": [], "pl": [], "ret": []}
    prev_value = 0.0
    index = 1.0          # time-weighted return index: growth of 1 unit, unaffected by money added or taken out
    start_index = None
    for d in dates:
        flow_before = ledger.flow[D]
        div_before = sum(p.div[D] for p in ledger.positions.values())
        while ti < len(txns) and txns[ti]["date"] <= d:
            t = txns[ti]
            ledger.apply(t)
            if t["type"] != "DIVIDEND":
                last_trade_price[t["symbol"]] = ledger.adjusted(t)[1]
            ti += 1
        live = d == end
        value = cost = gains = divs = 0.0
        for p in ledger.positions.values():
            cost += p.cost[D]
            gains += p.realized[D] + p.div[D]
            divs += p.div[D]
            if p.shares <= EPS:
                continue
            px = None
            if live:
                px = _price(ctx, p.symbol, hist.get(p.symbol))[0]
            if px is None:
                hd, hc = hist.get(p.symbol, ([], []))
                if hd:
                    i = bisect.bisect_right(hd, d) - 1
                    px = hc[max(i, 0)]
            if px is None:
                px = last_trade_price.get(p.symbol, 0.0)
            value += fx.convert(p.shares * px, p.currency, D, None if live else d)
        flow = ledger.flow[D] - flow_before          # bought (+) / sold (-) today
        div_today = divs - div_before                 # dividends paid out count as return
        if prev_value > EPS:
            r = (value + div_today - flow) / prev_value - 1
        elif flow > EPS:
            r = (value + div_today) / flow - 1        # first day: from purchase price to close
        else:
            r = 0.0
        index *= 1 + r
        prev_value = value
        if d < out_start:
            continue
        if start_index is None:
            start_index = index
        res["dates"].append(d)
        res["value"].append(round(value, 2))
        res["cost"].append(round(cost, 2))
        res["pl"].append(round(value - cost + gains, 2))
        res["ret"].append(round(index / start_index - 1, 6))

    period = None
    if len(res["dates"]) >= 2:
        period = {"gain": res["pl"][-1] - res["pl"][0], "pct": res["ret"][-1],
                  "start": res["dates"][0], "end": res["dates"][-1]}
    res.update({"currency": D, "period": period, "range": rng})
    return res


def period_start(period, day=None):
    """The day whose closing price a period is measured from."""
    d = day or dt.date.today()
    if period == "YTD":
        return dt.date(d.year - 1, 12, 31)
    if period == "1W":
        return d - dt.timedelta(days=7)
    y, m = divmod(d.year * 12 + d.month - 1 - {"1M": 1, "3M": 3, "1Y": 12}[period], 12)
    return dt.date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def _close_at(hist, start):
    """Closing price on that day, or the last one before it. None when it wasn't traded yet."""
    dates, closes = hist
    i = bisect.bisect_right(dates, start.isoformat()) - 1
    if i >= 0:
        return closes[i]
    if dates and dates[0] <= (start + dt.timedelta(days=7)).isoformat():
        return closes[0]           # e.g. a year of prices that starts just after a holiday
    return None


def returns(conn, display_ccy="USD"):
    """How much each holding, and what the page compares with, moved over each period, in the display currency.

    Prices only: dividends aren't counted. The page weighs these by what is held today."""
    D = display_ccy
    held = sorted({r[0] for r in conn.execute("SELECT DISTINCT symbol FROM transactions")})
    md = MarketData(conn)
    quotes = md.quotes(held + [s for s, _ in COMPARE])
    ccy = {s: (quotes.get(s) or {}).get("currency") or home_currency(s) for s in held + [s for s, _ in COMPARE]}
    fx_syms = [fx_symbol(c) for c in sorted({D, "TRY"} | set(ccy.values())) if c != "USD"]
    fxq = md.quotes(fx_syms)
    md.ensure_history(list(ccy) + fx_syms, (dt.date.today() - dt.timedelta(days=372)).isoformat())
    hist = md.history(list(ccy) + fx_syms)
    starts = {p: period_start(p) for p in PERIODS}

    def per_usd(c, start=None):       # units of a currency per dollar, now or back then
        if c == "USD":
            return 1.0
        s = fx_symbol(c)
        return _close_at(hist[s], start) if start else (fxq.get(s) or {}).get("price") or (hist[s][1] or [None])[-1]

    def moves(price_now, series, c):
        out = {}
        for p, start in starts.items():
            then, rates = series(start), (per_usd(D), per_usd(c), per_usd(D, start), per_usd(c, start))
            out[p] = round(price_now / then * rates[0] / rates[1] / (rates[2] / rates[3]) - 1, 6) \
                if price_now and then and all(rates) else None
        return out

    def of(s):
        price = _price({"quotes": quotes}, s, hist[s])[0]
        return moves(price, lambda start: _close_at(hist[s], start), ccy[s])

    compare = [{"name": name, "returns": of(s)} for s, name in COMPARE]
    if D != "USD":
        compare.append({"name": "US dollar", "returns": moves(1.0, lambda start: 1.0, "USD")})
    return {"currency": D, "starts": {p: d.isoformat() for p, d in starts.items()},
            "symbols": {s: of(s) for s in held}, "compare": compare, "warnings": md.warnings}


def markets(conn, force=False):
    """Indexes, currencies, gold and the like: the price now and how it moved, each in its own currency."""
    md = MarketData(conn)
    quotes = md.quotes(MARKET_SYMBOLS, force=force)
    md.ensure_history(MARKET_SYMBOLS, (dt.date.today() - dt.timedelta(days=372)).isoformat())
    hist = md.history(MARKET_SYMBOLS)
    starts = {p: period_start(p) for p in ("1W", "1M", "YTD", "1Y")}

    def prices(s):
        """Now, at the previous close, and at the start of each period."""
        if s == "GRAM":
            gold, lira = prices("GC=F"), prices("USDTRY=X")
            return {k: gold[k] * lira[k] / OUNCE if gold[k] and lira[k] else None for k in gold}
        q = quotes.get(s) or {}
        return dict({p: _close_at(hist[s], d) for p, d in starts.items()}, now=q.get("price"), D=q.get("prev_close"))

    items = []
    for group, s, name in MARKETS:
        p = prices(s)
        points = s == "^TNX"
        change = lambda then: None if not p["now"] or not then else round(p["now"] - then if points else p["now"] / then - 1, 6)
        ccy = {"GRAM": "TRY", "GC=F": "USD", "BZ=F": "USD", "BTC-USD": "USD"}.get(s)
        items.append({"group": group, "symbol": s, "name": name, "price": p["now"], "currency": ccy, "points": points,
                      "moves": {k: change(p[k]) for k in ("D", "1W", "1M", "YTD", "1Y")}})
    return {"items": items, "days": market_days(quotes, hist), "updated_at": max((q.get("fetched_at") or 0 for q in quotes.values()), default=0),
            "warnings": md.warnings}


def market_days(quotes, hist):
    """{day: {symbol: how much it moved that day}} for the past week or so, for the summary of each day's news."""
    out = {}
    for s in ("^GSPC", "XU100.IS", "GC=F", "USDTRY=X"):
        dates, closes = hist[s]
        for i in range(max(1, len(dates) - 9), len(dates)):
            if closes[i - 1]:
                out.setdefault(dates[i], {})[s] = round(closes[i] / closes[i - 1] - 1, 5)
        q = quotes.get(s) or {}
        if q.get("price") and q.get("prev_close") and q.get("quote_time"):          # the newest day, up to now
            day = dt.datetime.fromtimestamp(q["quote_time"], dt.timezone(dt.timedelta(hours=-5 if s == "^GSPC" else 3))).date()
            if day.weekday() < 5:
                out.setdefault(day.isoformat(), {})[s] = round(q["price"] / q["prev_close"] - 1, 5)
    return out


def symbol_detail(conn, symbol, display_ccy="USD"):
    txns = load_txns(conn, symbol=symbol)
    one_year_ago = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    if not txns:
        return _watch_detail(conn, symbol, one_year_ago)
    ctx = prepare(conn, txns, display_ccy, history_from=one_year_ago)
    ledger = Ledger(ctx)
    tx_out = []
    for t in txns:
        shares, price = ledger.adjusted(t)
        tx_out.append(dict(t, adj_shares=shares, adj_price=price))
        ledger.apply(t)
    q = ctx["quotes"].get(symbol) or {}
    hd, hc = ctx["md"].history([symbol])[symbol]
    start = min(txns[0]["date"], one_year_ago)
    i = bisect.bisect_left(hd, start)
    i = max(0, i - 5)
    return {
        "symbol": symbol,
        "display_symbol": display_symbol(symbol),
        "name": q.get("name") or display_symbol(symbol),
        "exchange": q.get("exchange", ""),
        "currency": ctx["sym_ccy"][symbol],
        "price": q.get("price"),
        "prev_close": q.get("prev_close"),
        "history": {"dates": hd[i:], "closes": [round(c, 6) for c in hc[i:]]},
        "splits": [{"date": d, "ratio": r} for d, r in ctx["splits"].get(symbol, [])],
        "transactions": list(reversed(tx_out)),
    }


def _watch_detail(conn, symbol, since):
    md = MarketData(conn)
    q = md.quote(symbol)
    if not q:
        raise MarketError("no data for %s" % symbol)
    md.ensure_history([symbol], since)
    hd, hc = md.history([symbol])[symbol]
    i = max(0, bisect.bisect_left(hd, since) - 1)
    return {
        "symbol": symbol, "display_symbol": display_symbol(symbol), "name": q.get("name") or display_symbol(symbol),
        "exchange": q.get("exchange", ""), "currency": q.get("currency") or "USD",
        "price": q.get("price"), "prev_close": q.get("prev_close"),
        "history": {"dates": hd[i:], "closes": [round(c, 6) for c in hc[i:]]},
        "splits": [], "transactions": [],
        "watched": conn.execute("SELECT 1 FROM watchlist WHERE symbol=?", (symbol,)).fetchone() is not None,
    }


def followed(conn):
    """The companies held now or watched, for news and figures. Funds aren't companies."""
    left, splits = {}, {}
    for r in conn.execute("SELECT symbol, date, ratio FROM splits"):
        splits.setdefault(r["symbol"], []).append((r["date"], r["ratio"]))
    for r in conn.execute("SELECT symbol, type, shares, split_adjusted, date FROM transactions"):
        n = r["shares"] * {"BUY": 1, "SELL": -1}.get(r["type"], 0)
        for day, ratio in splits.get(r["symbol"], []):
            if day > r["date"] and not r["split_adjusted"]:
                n *= ratio
        left[r["symbol"]] = left.get(r["symbol"], 0) + n
    held = sorted(s for s, n in left.items() if n > 1e-6)
    watched = [r[0] for r in conn.execute("SELECT symbol FROM watchlist ORDER BY added_at, symbol")]
    info = {r["symbol"]: r for r in conn.execute("SELECT symbol, name, exchange FROM symbols")}
    out = []
    for s in dict.fromkeys(held + watched):
        if is_fund(s):
            continue
        q = info.get(s)
        out.append({"symbol": s, "display_symbol": display_symbol(s), "name": (q and q["name"]) or display_symbol(s),
                    "market": market_label(s, (q and q["exchange"]) or ""), "held": s in held})
    return out


def watchlist(conn):
    rows = [dict(r) for r in conn.execute("SELECT * FROM watchlist ORDER BY added_at, symbol")]
    if not rows:
        return {"items": [], "warnings": []}
    md = MarketData(conn)
    syms = [r["symbol"] for r in rows]
    quotes = md.quotes(syms)
    today_d = dt.date.today()
    md.ensure_history(syms, (today_d - dt.timedelta(days=372)).isoformat())
    hist = md.history(syms)
    held = {r[0] for r in conn.execute("SELECT DISTINCT symbol FROM transactions")}

    items = []
    for r in rows:
        sym = r["symbol"]
        q = quotes.get(sym) or {}
        hd, hc = hist.get(sym, ([], []))
        price = q.get("price") if q.get("price") is not None else (hc[-1] if hc else None)
        prev = q.get("prev_close") if q.get("prev_close") is not None else price

        def change(days):
            if price is None or not hd:
                return None
            target = (today_d - dt.timedelta(days=days)).isoformat()
            i = bisect.bisect_right(hd, target) - 1
            if i < 0:
                return None
            return _pct(price - hc[i], hc[i])

        year_from = (today_d - dt.timedelta(days=365)).isoformat()
        j = bisect.bisect_left(hd, year_from)
        year = hc[j:] + ([price] if price is not None else [])
        k = bisect.bisect_left(hd, (today_d - dt.timedelta(days=92)).isoformat())
        spark = hc[k:] + ([price] if price is not None else [])
        if len(spark) > 70:
            step = len(spark) / 70.0
            spark = [spark[int(n * step)] for n in range(70)] + [spark[-1]]
        items.append({
            "symbol": sym, "display_symbol": display_symbol(sym), "name": q.get("name") or sym,
            "currency": q.get("currency") or home_currency(sym),
            "market": market_label(sym, q.get("exchange", "")),
            "price": price, "prev_close": prev,
            "day_pct": _pct(price - prev, prev) if price is not None and prev else None,
            "m1_pct": change(30), "m3_pct": change(91), "y1_pct": change(365),
            "low52": min(year) if year else None, "high52": max(year) if year else None,
            "spark": [round(x, 6) for x in spark],
            "added_at": r["added_at"], "added_price": r["added_price"],
            "since_pct": _pct(price - r["added_price"], r["added_price"]) if price is not None and r["added_price"] else None,
            "held": sym in held,
        })
    return {"items": items, "warnings": md.warnings}
