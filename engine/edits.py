"""Changes to holdings and the watchlist: adding stocks and funds, and setting how many shares an account holds.

Used by the Mac app and by the GitHub job, so a change made on the iPhone means the same thing in both.
Nothing here commits: the caller saves or rolls back the whole change.
"""
import datetime as dt
import re

import portfolio
from market import FUND, MarketData, fund_code, is_fund
from portfolio import EPS, display_symbol

TXN_COLS = ["account_id", "symbol", "type", "date", "shares", "price", "fees", "amount", "split_adjusted", "notes"]


class BadRequest(Exception):
    """The change can't be made as asked; the text is shown to the user."""


class Unavailable(Exception):
    """Prices couldn't be reached, so the change couldn't be checked. Worth trying again later."""


# ---------------------------------------------------------------- reading what was typed
def _fmt(x):
    return ("%f" % x).rstrip("0").rstrip(".")


def parse_num(v, field, required=True, minimum=0.0, allow_equal=True):
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise BadRequest("%s is required" % field)
        return 0.0
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        s = v.strip().replace(" ", "").replace("$", "").replace("₺", "").replace("TL", "")
        if "," in s and "." in s:
            # whichever separator comes last is the decimal mark
            s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
        elif "," in s:
            s = s.replace(",", ".")
        try:
            x = float(s)
        except ValueError:
            raise BadRequest("%s must be a number (got %r)" % (field, v))
    if x != x or x in (float("inf"), float("-inf")):
        raise BadRequest("%s must be a number" % field)
    if x < minimum or (not allow_equal and x == minimum):
        raise BadRequest("%s must be %s %s" % (field, ">=" if allow_equal else ">", _fmt(minimum)))
    return x


def resolve_symbol(raw, account_market):
    s = (raw or "").strip().upper().replace(" ", "")
    if not s:
        raise BadRequest("symbol is required")
    if account_market in ("BIST", "FUND") and fund_code(s):       # the bank's own code for it
        s = fund_code(s) + FUND
    code = s[:-len(FUND)] if is_fund(s) else s
    if account_market == "FUND" or is_fund(s):
        if not re.match(r"^[A-Z0-9]{3}$", code):
            raise BadRequest("a fund's code has 3 characters, like YLB")
        s = code + FUND
    elif account_market == "BIST" and "." not in s:
        s += FUND if re.match(r"^[A-Z0-9]{3}$", s) else ".IS"     # funds have 3 characters, stocks 4 or more
    elif account_market == "US" and re.match(r"^[A-Z]+\.[A-Z]$", s):
        s = s.replace(".", "-")   # BRK.B -> BRK-B (Yahoo's spelling)
    return s


def _unreachable(why):
    return "could not reach" in why or "limiting requests" in why


def lookup_symbol(md, symbol):
    """The price and name of a symbol someone typed, or a clear message."""
    q = md.quote(symbol)
    if q is None:
        why = md.warnings[-1].split(": ", 1)[-1] if md.warnings else "not found"
        if _unreachable(why):
            raise Unavailable(why)
        if is_fund(symbol):
            raise BadRequest("Couldn't find the fund %s on TEFAS. Check its 3-character code." % display_symbol(symbol))
        hint = "" if "." in symbol else " If it's a Borsa Istanbul stock or a fund, choose a Borsa Istanbul account."
        raise BadRequest("Couldn't find %s on Yahoo Finance.%s" % (display_symbol(symbol), hint))
    return q


def get_account(conn, account_id):
    try:
        account_id = int(account_id)
    except (TypeError, ValueError):
        raise BadRequest("account is required")
    row = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    if row is None:
        raise BadRequest("account %s does not exist" % account_id)
    return dict(row)


def insert_txn(conn, t):
    cur = conn.execute("INSERT INTO transactions(%s) VALUES(%s)" % (",".join(TXN_COLS), ",".join("?" * len(TXN_COLS))),
                       [t[c] for c in TXN_COLS])
    return cur.lastrowid


def _trade(account_id, symbol, ttype, date, shares, price, notes=""):
    """A trade in today's share units, as the broker shows it now."""
    return {"account_id": account_id, "symbol": symbol, "type": ttype, "date": date, "shares": shares, "price": price,
            "fees": 0.0, "amount": 0.0, "split_adjusted": 1, "notes": notes}


# ---------------------------------------------------------------- add stocks
def add_rows(conn, account, rows, date, parse_date=None):
    """Each row (symbol, shares, average cost) becomes a BUY. Returns (added transactions, {row index: problem}).

    The numbers are typed as the broker shows them today, so they already include any splits or bonus issues.
    Nothing is added when any row has a problem.
    """
    errors, staged = {}, []
    for i, r in enumerate(rows):
        if not any(str(r.get(k) or "").strip() for k in ("symbol", "shares", "price", "fees")):
            continue  # blank line in the entry table
        try:
            staged.append((i, r, resolve_symbol(r.get("symbol"), account["market"])))
        except BadRequest as e:
            errors[i] = str(e)
    md = MarketData(conn)
    md.quotes([sym for _, _, sym in staged])
    txns = []
    for i, r, sym in staged:
        try:
            lookup_symbol(md, sym)
            t = _trade(account["id"], sym, "BUY", date,
                       parse_num(r.get("shares"), "shares", minimum=0, allow_equal=False),
                       parse_num(r.get("price"), "average cost", minimum=0, allow_equal=False),
                       str(r.get("notes") or "").strip())
            t["fees"] = parse_num(r.get("fees"), "fees", required=False)
            if parse_date and str(r.get("date") or "").strip():
                t["date"] = parse_date(r["date"])
            txns.append(t)
        except BadRequest as e:
            errors[i] = str(e)
    if errors:
        return [], errors
    if not txns:
        raise BadRequest("enter at least one holding")
    for t in txns:
        insert_txn(conn, t)
    return txns, {}


# ---------------------------------------------------------------- change the number of shares
def position(conn, account_id, symbol):
    """(shares, total cost in the stock's currency, trades) of one stock in one account, in today's share units."""
    txns = portfolio.load_txns(conn, account_id=account_id, symbol=symbol)
    md = MarketData(conn)
    if any(not t["split_adjusted"] for t in txns):
        md.ensure_history([symbol], min(t["date"] for t in txns))     # for later splits
    ledger = portfolio.Ledger({"fx": None, "ccys": [], "sym_ccy": {symbol: ""}, "splits": md.splits([symbol])})
    for t in txns:
        ledger.apply(t)
    p = ledger.positions.get((account_id, symbol))
    return (p.shares if p else 0.0), (p.cost_native if p else 0.0), [t for t in txns if t["type"] != "DIVIDEND"]


def set_position(conn, account, symbol, shares, avg_cost, how, sold_at, date):
    """Makes the account hold `shares` of a stock it already has. Returns what was done, in a few words.

    how = "trade": the difference was bought (at the price that gives the new average cost) or sold (at sold_at).
    how = "fix":   the number was wrong, so the earlier entries are corrected and no trade is recorded.
    """
    shares = parse_num(shares, "shares")
    held, cost, trades = position(conn, account["id"], symbol)
    name = display_symbol(symbol)
    if held <= EPS:
        raise BadRequest("%s isn't held in %s any more" % (name, account["name"]))
    if how not in ("trade", "fix"):
        raise BadRequest("choose what changed")
    same = abs(shares - held) <= EPS

    if how == "trade" and shares < held - EPS:
        price = parse_num(sold_at, "the price you sold at", minimum=0, allow_equal=False)
        sold = held if shares <= EPS else held - shares
        insert_txn(conn, _trade(account["id"], symbol, "SELL", date, sold, price))
        return "Sold %s %s" % (_fmt(sold), name)

    if how == "fix" and shares <= EPS:
        conn.execute("DELETE FROM transactions WHERE account_id=? AND symbol=?", (account["id"], symbol))
        return "Removed %s" % name

    avg_cost = parse_num(avg_cost, "average cost", minimum=0, allow_equal=False)
    if how == "trade" and not same:
        bought = shares - held
        paid = (shares * avg_cost - cost) / bought
        if paid <= 0:
            raise BadRequest("With that average cost, the shares you added would have cost less than nothing. "
                             "Check the average cost, or choose \"Fix a mistake\".")
        insert_txn(conn, _trade(account["id"], symbol, "BUY", date, bought, paid))
        return "Bought %s %s" % (_fmt(bought), name)

    if len(trades) == 1:
        conn.execute("UPDATE transactions SET shares=?, price=?, fees=0, split_adjusted=1 WHERE id=?",
                     (shares, avg_cost, trades[0]["id"]))
    else:
        # Several entries: scale them all, which gives exactly the new number and average cost
        by_shares, by_cost = shares / held, avg_cost * held / cost
        for t in trades:
            buy = t["type"] == "BUY"
            conn.execute("UPDATE transactions SET shares=?, price=?, fees=? WHERE id=?",
                         (t["shares"] * by_shares, t["price"] * (by_cost if buy else 1),
                          t["fees"] * by_shares * (by_cost if buy else 1), t["id"]))
    return "Corrected %s to %s shares" % (name, _fmt(shares))


# ---------------------------------------------------------------- watchlist
def watch(conn, raw, market, date, notes=""):
    symbol = resolve_symbol(raw, market)
    q = lookup_symbol(MarketData(conn), symbol)
    if conn.execute("SELECT 1 FROM watchlist WHERE symbol=?", (symbol,)).fetchone():
        raise BadRequest("%s is already on your watchlist" % display_symbol(symbol))
    conn.execute("INSERT INTO watchlist(symbol, added_at, added_price, notes) VALUES(?,?,?,?)",
                 (symbol, date, q.get("price"), notes))
    return {"symbol": symbol, "display_symbol": display_symbol(symbol), "name": q.get("name")}


def unwatch(conn, symbol):
    conn.execute("DELETE FROM watchlist WHERE symbol=?", (symbol,))


# ---------------------------------------------------------------- a change sent from the iPhone
def apply(conn, e):
    """Makes one change sent by phone/phone.js. Returns what was done, in a few words."""
    today = dt.date.today().isoformat()
    date = str(e.get("date") or today)
    if not re.match(r"^\d{4}-\d\d-\d\d$", date):
        raise BadRequest("the change has no date")
    date = min(date, today)          # the phone may already be in tomorrow
    if e.get("op") == "watch":
        return "Watching %s" % watch(conn, e.get("symbol"), str(e.get("market") or "US"), date)["display_symbol"]
    if e.get("op") == "unwatch":
        unwatch(conn, str(e.get("symbol") or ""))
        return "Stopped watching %s" % display_symbol(str(e.get("symbol") or ""))
    account = get_account(conn, e.get("account_id"))
    if e.get("op") == "add":
        txns, errors = add_rows(conn, account, e.get("rows") or [], date)
        if errors:
            raise BadRequest("; ".join(errors[i] for i in sorted(errors)))
        return "Added " + ", ".join("%s %s" % (_fmt(t["shares"]), display_symbol(t["symbol"])) for t in txns)
    if e.get("op") == "set":
        return set_position(conn, account, str(e.get("symbol") or ""), e.get("shares"), e.get("price"),
                            e.get("how"), e.get("sold_at"), date)
    raise BadRequest("this change needs a newer version of the app")
