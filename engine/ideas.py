"""Which companies stand out (Watchlist), and how the past seven days went for shares (News, Markets).

`look` goes through the companies held or watched and about 120 well-known ones (US and Borsa Istanbul), and sorts them with fixed rules
on their figures (financials.py, remarks.py), their price and the week's headlines (news.py, mood.py):
  look    doing well by its figures, and its price is high neither for the company itself nor next to the others
  wait    doing well too, but something speaks for patience: a high price, a one-time profit, a sharp fall, bad news this week
  watch   held or watched, and something got worse: weak figures, bad news, a sharp fall
Every company comes with what speaks for it and what against it. It is a filter to find what is worth reading about, not advice: it
knows nothing about anybody's money, plans or taste for risk, and says nothing about what to buy or sell.

The figures of a company are read once a week, those of the ones that stand out once a day, a few at a time: `left` says how many
are still to come.
"""
import datetime as dt
import json
import re
import time
from itertools import zip_longest

import financials
import market
import news
import portfolio
import remarks
from market import MarketData, is_fund

WEEK, DAY = 7 * 86400, 86400
SHOWN = 5                   # companies per market in "look" and in "wait", besides the ones held or watched
DEAR = 1.8                  # so many times the price ÷ profit in the middle of its market is a high price
STEP = 24                   # companies read in one go
US = """AAPL MSFT NVDA GOOGL AMZN META AVGO TSLA ORCL CRM ADBE AMD INTC QCOM TXN CSCO IBM NOW AMAT MU PLTR UBER NFLX DIS BKNG BRK-B JPM BAC
WFC GS MS AXP V MA BLK SPGI UNH LLY JNJ ABBV MRK PFE TMO ABT AMGN PG KO PEP COST WMT MCD NKE SBUX HD LOW TGT XOM CVX CAT DE HON GE BA LMT
UPS UNP LIN NEE T VZ TMUS CMCSA""".split()
TR = """AKBNK GARAN ISCTR YKBNK HALKB VAKBN KCHOL SAHOL AGHOL DOHOL ALARK ENKAI TKFEN THYAO PGSUS TAVHL ASELS ASTOR BIMAS MGROS SOKM CCOLA AEFES
ULKER MAVI FROTO TOASO DOAS TTRAK OTKAR EREGL KRDMD BRSAN TUPRS PETKM SASA GUBRF SISE CIMSA OYAKC ARCLK VESTL TCELL TTKOM EKGYO ENJSA""".split()
KNOWN = [s for pair in zip_longest(US, [t + ".IS" for t in TR]) for s in pair if s]          # by turns, so neither market has to wait for the other
PLACES = (("US", "United States", "^GSPC", "the S&P 500"), ("TR", "Türkiye", "XU100.IS", "the BIST 100"))
ABOUT = {"rates": "interest rates", "rules": "new rules", "inflation": "inflation", "jobs": "jobs", "trade": "trade", "energy": "oil and energy",
         "housing": "housing", "budget": "taxes and debt", "growth": "economic growth", "money": "currencies", "shoppers": "what people spend"}


def place(symbol):
    return "TR" if symbol.endswith(".IS") else "US"


def percent(p):
    return "%s%%" % ("%.0f" % (abs(p) * 100) if abs(p) >= 0.0995 else "%.1f" % (abs(p) * 100))


# ---------------------------------------------------------------- reading the companies, a few at a time
def study(conn, symbols):
    """{symbol: what the rules need to know about it}. One without figures (an index fund) gives {}."""
    got, _, _ = financials.of(conn, symbols)
    md = MarketData(conn)
    quotes = md.quotes(symbols)
    md.ensure_history(symbols, (dt.date.today() - dt.timedelta(days=372)).isoformat())
    hist = md.history(symbols)
    out = {}
    for s in symbols:
        q, f = quotes.get(s) or {}, got.get(s, "failed")
        if f == "failed" or not q.get("price"):
            continue
        if not f:
            out[s] = {}
            continue
        ago = lambda days, s=s: portfolio._close_at(hist[s], dt.date.today() - dt.timedelta(days=days))
        by = {r["k"]: r for r in f["remarks"]}
        past = [v for _, v in f["pe_past"][-4:] if v]
        out[s] = {"name": q.get("name") or portfolio.display_symbol(s), "price": q["price"], "currency": q.get("currency"),
                  "moves": {k: round(q["price"] / then - 1, 4) if then else None for k, then in (("1W", ago(7)), ("1M", ago(30)), ("3M", ago(91)), ("1Y", ago(365)))},
                  "verdict": f["verdict"], "good": f["good"], "bad": f["bad"], "pe": f["pe"], "usual": (by.get("price") or {}).get("chip", ""),
                  "pe_low": min(past) if past else None, "pe_high": max(past) if past else None,
                  "ratio": round(f["pe"] / remarks.middle(past), 3) if f["pe"] and len(past) > 2 else None,
                  "once": "Careful:" in (by.get("price") or {}).get("text", ""), "remarks": [{k: r[k] for k in ("k", "title", "v", "chip", "mark", "text")} for r in f["remarks"]]}
    return out


def read_some(conn, symbols, wanted, budget):
    """Reads the figures that are due, the oldest first, at most `budget` of them. Returns {symbol: figures} and how many are still to come."""
    saved = {}
    for r in conn.execute("SELECT key, body, fetched_at FROM reports WHERE key LIKE 'look:%'"):
        saved[r[0][5:]] = (json.loads(r[1]), r[2])
    now = time.time()
    due = [s for s in symbols if s not in saved or now - saved[s][1] > (DAY if s in wanted(saved) else WEEK)]
    due.sort(key=lambda s: saved[s][1] if s in saved else 0)
    due = [s for s in due if now >= news.resting.get("look:" + s, 0)]
    mine = {c["symbol"] for c in portfolio.followed(conn)}
    for n in range(0, min(budget, len(due)), STEP):
        batch = due[n:min(n + STEP, budget)]
        try:
            got = study(conn, batch)
        except market.MarketError:
            got = {}
        for s in batch:
            if s not in got:
                news.resting["look:" + s] = now + 1800
                continue
            saved[s] = (got[s], int(now))
            conn.execute("INSERT OR REPLACE INTO reports(key, body, fetched_at) VALUES(?,?,?)", ("look:" + s, json.dumps(got[s], ensure_ascii=False), int(now)))
        # What was only needed to work this out isn't kept for companies nobody follows
        for s in batch:
            if s not in mine:
                conn.execute("DELETE FROM reports WHERE key IN (?,?)", ("company:" + s, "months:" + s))
                for table in ("history", "history_meta", "splits"):
                    conn.execute("DELETE FROM %s WHERE symbol=?" % table, (s,))
        conn.commit()
        if not got:                 # nothing came at all: it isn't answering, so it isn't asked for the rest either
            break
    left = sum(1 for s in symbols if s not in saved)
    return {s: v[0] for s, v in saved.items() if s in symbols and v[0]}, left


# ---------------------------------------------------------------- the week's headlines
def this_week(items):
    return [i for i in items if i["at"] > time.time() - WEEK]


def level(items):
    """The headlines together, from 2 (good) to -2 (bad): the average of those that say something. 0 when there are too few."""
    v = [i["m"] for i in items if i.get("m")]
    if len(v) < 2 and not (v and abs(v[0]) == 2):
        return 0
    a = sum(v) / len(v)
    return 2 if a > 1.2 else 1 if a > 0.25 else -2 if a < -1.2 else -1 if a < -0.25 else 0


def counted(items, whom=""):
    """How many are good, how many bad, and that in words."""
    good, bad = sum((i.get("m") or 0) > 0 for i in items), sum((i.get("m") or 0) < 0 for i in items)
    were = lambda n, what: "%d %s %s" % (n, "headline was" if n == 1 else "headlines were", what)
    return good, bad, were(good, "good" + whom) + (" and %d bad" % bad if bad else ", none bad") if good else were(bad, "bad" + whom) + ", none good" if bad else ""


def main_one(items, sign=0):
    """The headline that matters most: of the good ones, the bad ones, or all that say something."""
    fit = [i for i in items if (i.get("m") or 0) * sign > 0] if sign else [i for i in items if i.get("m")]
    best = max(fit, key=lambda i: (i.get("w") or 0, abs(i["m"]), i["at"]), default=None)
    return {k: best[k] for k in ("t", "u", "s", "at", "m", "y") if k in best} if best else None


# ---------------------------------------------------------------- the rules
def middles(saved):
    """The price ÷ profit in the middle of each market's companies."""
    out = {}
    for area in ("US", "TR"):
        v = [c["pe"] for s, c in saved.items() if c and c.get("pe") and place(s) == area]
        out[area] = remarks.middle(v) if len(v) > 9 else None
    return out


def sort_out(s, c, items, mine, middle):
    """Which list a company belongs in ("look", "wait", "watch" or None), what speaks for it, what against it, and why it is in that list."""
    good, bad, why = list(c["good"]), list(c["bad"]), []
    said = level(items)
    n_good, n_bad, _ = counted(items)
    usual = middle.get(place(s))
    dear = bool(c["pe"] and usual and c["pe"] > DEAR * usual)
    if dear:
        why.append("its price is high: %.0f times its profit, when %.0f is common among the %s companies here" % (c["pe"], usual, "Turkish" if place(s) == "TR" else "US"))
    if c["usual"].startswith("Lower"):
        good.append("its price is lower than usual for its profit")
        if not dear:
            bad.append("people pay less for its profit than they used to, so they may expect it to fall")
    elif c["usual"].startswith("About"):
        good.append("its price is about as usual for its profit")
    elif c["usual"].startswith("Higher"):
        why.append("its price is higher than usual for its profit")
    if c["once"]:
        why.append("part of its profit came from things that may not come back")
    if said > 0:
        good.append("this week's news about it was %s" % ("good" if said == 2 else "slightly good"))
    elif said < 0:
        why.append("this week's news about it was %s" % ("bad" if said == -2 else "slightly bad"))
    w, m = c["moves"].get("1W"), c["moves"].get("1M")
    fell = "its share price fell %s in a week" % percent(w) if w is not None and w <= -0.07 else "its share price fell %s in a month" % percent(m) if m is not None and m <= -0.12 else ""
    y = c["moves"].get("1Y")
    if fell:
        why.append(fell)
    elif y is not None and y <= -0.2:
        bad.append("its share price fell %s in a year" % percent(y))
    weak, bad = list(c["bad"]), bad + why
    if c["verdict"] == "good" and c["ratio"] and c["usual"] and usual:          # without enough companies to compare with, no price can be called fair
        return ("wait", good, bad, why) if why else ("look", good, bad, good[:1] + [t for t in good if t.startswith("its price is")])
    if mine and (c["verdict"] == "bad" or said < 0 and n_bad > 1 or fell):
        return "watch", good, bad, (weak[:1] if c["verdict"] == "bad" else []) + why
    return None, good, bad, why


def row(s, c, good, bad, why, items, mine, held):
    cap = lambda parts: [p[0].upper() + p[1:] for p in parts]
    n_good, n_bad, _ = counted(items)
    return {"symbol": s, "display_symbol": portfolio.display_symbol(s), "name": c["name"], "market": portfolio.market_label(s, ""), "held": s in held, "watched": s in mine and s not in held,
            "price": c["price"], "currency": c["currency"], "moves": c["moves"], "verdict": c["verdict"], "pe": c["pe"], "usual": c["usual"], "pe_low": c["pe_low"], "pe_high": c["pe_high"],
            "good": cap(good), "bad": cap(bad), "why": ". ".join(cap(why[:2])), "remarks": c["remarks"],
            "news": {"good": n_good, "bad": n_bad, "level": level(items), "main": main_one(items, -1 if level(items) < 0 else 1 if level(items) > 0 else 0)}}


def shortlist(saved, middle, lists=("look", "wait")):
    """The companies that would stand out by their figures alone, before the news: whose news is worth asking for, and whose figures are renewed daily."""
    out = []
    for market_ in ("US", "TR"):
        fit = [(c["ratio"], s, sort_out(s, c, [], False, middle)[0]) for s, c in saved.items() if c and place(s) == market_ and c["verdict"] == "good" and c["ratio"]]
        for kind in lists:
            out += [s for _, s, k in sorted(fit) if k == kind][:SHOWN + 2]
    return out


# ---------------------------------------------------------------- the week in words
def rate_move(rates, area):
    r = next((r for r in rates if r["area"] == area), None)
    if not r or not r.get("before") or not r.get("since") or (dt.date.today() - dt.date.fromisoformat(r["since"])).days > 7:
        return 0, ""
    say = lambda p: ("%g" % p[1] if p[0] == p[1] else "%g–%g" % tuple(p)) + "%"
    up = r["high"] > r["before"][1]
    return (-1 if up else 1), "The %s %s its interest rate from %s to %s." % ("Turkish central bank" if area == "TR" else r["bank"], "raised" if up else "cut", say(r["before"]), say([r["low"], r["high"]]))


def of_market(area, name, index, called, moves, economy):
    """One market's week: a level, a sentence or two, and its most important headline."""
    items = [i for i in this_week(economy["items"]) if i.get("a") == area]
    move, news_level = (moves.get(index) or {}).get("1W"), level(items)
    rate, rate_said = rate_move(economy["rates"], area)
    text = []
    if move is not None:
        text.append("%s %s in the past week." % (called[0].upper() + called[1:], "hardly moved" if abs(move) < 0.003 else "%s %s" % ("rose" if move > 0 else "fell", percent(move))))
    if rate_said:
        text.append(rate_said)
    good, bad, counts = counted(items, " for shareholders")
    if good + bad:
        themes = {}
        for i in items:
            if i.get("m") and i.get("e") in ABOUT:
                themes[i["e"]] = themes.get(i["e"], 0) + 1
        top = [ABOUT[e] for e, _ in sorted(themes.items(), key=lambda x: -x[1])[:2]]
        text.append("%s%s." % (counts, ", mostly about " + " and ".join(top) if top and good + bad > 2 else ""))
    index_level = 0 if move is None else 2 if move > 0.025 else 1 if move > 0.004 else -2 if move < -0.025 else -1 if move < -0.004 else 0
    total = (2 * index_level + news_level + rate) / 3
    return {"area": area, "name": name, "level": 2 if total >= 1.5 else 1 if total >= 0.5 else -2 if total <= -1.5 else -1 if total <= -0.5 else 0, "move": move,
            "text": " ".join(text), "main": main_one(items)}


def of_mine(companies, saved, heads):
    """The week of the stocks held, in a sentence or two."""
    held = [c for c in companies if c["held"]]
    moves = sorted(((saved[c["symbol"]]["moves"]["1W"], c) for c in held if saved.get(c["symbol"]) and saved[c["symbol"]]["moves"].get("1W") is not None), key=lambda x: x[0])
    if not moves:
        return None
    up, down = sum(m > 0.0005 for m, _ in moves), sum(m < -0.0005 for m, _ in moves)
    text = ["Of your %d stocks, %d rose and %d fell in the past week." % (len(moves), up, down) if len(moves) > 1 else ""]
    if len(moves) > 1:
        text.append("%s did best (%s%s) and %s worst (%s%s)." % (remarks.short_name(moves[-1][1]["name"]), "+" if moves[-1][0] > 0 else "−", percent(moves[-1][0]),
                                                                remarks.short_name(moves[0][1]["name"]), "+" if moves[0][0] > 0 else "−", percent(moves[0][0])))
    items = {i["u"]: i for c in held for i in this_week(heads.get(c["symbol"]) or [])}.values()
    good, bad, counts = counted(items)
    if good + bad:
        text.append("In their news, %s." % counts)
    average = sum(m for m, _ in moves) / len(moves)
    a = (2 if average > 0.025 else 1 if average > 0.004 else -2 if average < -0.025 else -1 if average < -0.004 else 0) * 2 + level(list(items))
    return {"level": 2 if a >= 4.5 else 1 if a >= 1.5 else -2 if a <= -4.5 else -1 if a <= -1.5 else 0, "text": " ".join(t for t in text if t)}


def week(conn):
    """The past seven days of the markets and of the companies held, for News, Markets."""
    companies = portfolio.followed(conn)
    held = [c["symbol"] for c in companies if c["held"]]
    md = MarketData(conn)
    quotes, start = md.quotes(held), dt.date.today() - dt.timedelta(days=7)
    md.ensure_history(held, (dt.date.today() - dt.timedelta(days=372)).isoformat())
    hist = md.history(held)
    own = {}
    for s in held:
        now, then = (quotes.get(s) or {}).get("price"), portfolio._close_at(hist[s], start)
        own[s] = {"moves": {"1W": round(now / then - 1, 4) if now and then else None}}
    heads, _, _ = news.companies(conn, sorted(c["symbol"] for c in companies))
    economy, markets = news.economy(conn), portfolio.markets(conn)
    moves = {i["symbol"]: i["moves"] for i in markets["items"]}
    return {"start": start.isoformat(), "end": dt.date.today().isoformat(), "markets": [of_market(*p, moves, economy) for p in PLACES],
            "mine": of_mine(companies, own, heads)}


# ---------------------------------------------------------------- the companies that stand out, for the Watchlist
def look(conn, budget=STEP):
    companies = portfolio.followed(conn)
    mine, held = {c["symbol"] for c in companies}, {c["symbol"] for c in companies if c["held"]}
    symbols = list(dict.fromkeys([c["symbol"] for c in companies] + KNOWN))

    def wanted(saved):
        have = {s: v[0] for s, v in saved.items() if s in symbols}
        return mine | set(shortlist(have, middles(have)))
    saved, left = read_some(conn, symbols, wanted, budget)
    middle = middles(saved)
    first = shortlist(saved, middle)
    heads, _, _ = news.companies(conn, sorted(mine))
    if not left:                # until all are read the list keeps changing, and each change would be another search
        heads.update(news.of_others(conn, [s for s in first if s not in mine]))
    lists = {"look": [], "wait": [], "watch": []}
    for s, c in saved.items():
        if s not in mine and s not in first:
            continue
        items = this_week(heads.get(s) or [])
        kind, good, bad, why = sort_out(s, c, items, s in mine, middle)
        if kind:
            lists[kind].append((c["ratio"] or 9, row(s, c, good, bad, why, items, mine, held)))
    out = {}
    for kind, rows in lists.items():
        rows = [r for _, r in sorted(rows, key=lambda x: (x[0], x[1]["symbol"]))]
        if kind == "watch":
            rows.sort(key=lambda r: -len(r["bad"]))
        out[kind] = []
        for area in ("US", "TR"):
            here = [r for r in rows if place(r["symbol"]) == area]
            others = [r for r in here if r["symbol"] not in mine][:SHOWN]
            out[kind] += [r for r in here if r["symbol"] in mine or r in others]
    return dict(out, left=left, all=len(symbols), studied=len(saved), updated_at=int(time.time()))
