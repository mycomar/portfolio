"""What a company's figures say, in plain words.

Fixed rules on the figures from financials.py, nothing else: the same figures always give the same words, and every number in a
sentence can be found in the tables. They explain; they never say what to buy or sell.

The verdict ("good", "mixed" or "bad") says how the business is doing. What the shares cost plays no part in it.

Each remark: k (which), title, v (the number), chip (the short answer), mark ("good", "watch" or ""), text.
"""
import re

SIGNS = {"USD": "$", "TRY": "₺", "EUR": "€", "GBP": "£"}
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


# ---------------------------------------------------------------- writing numbers
def money(v, ccy):
    """$346B, ₺3.48T: three digits, like the tables."""
    sign, a = SIGNS.get(ccy, ccy + " "), abs(v)
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K"), (1, "")):
        if a >= size * 0.9995 or size == 1:
            n = a / size
            return ("−" if v < 0 else "") + sign + ("%.0f" % n if n >= 99.95 else "%.1f" % n if n >= 9.995 else "%.2f" % n) + unit


def percent(p):
    """0.1937 -> "19%"; one decimal under 10%, unless it is a round number."""
    p = abs(p) * 100
    return ("%.0f" % p if p >= 9.95 else ("%.1f" % p).replace(".0", "")) + "%"


def month(day):
    return "%s %s" % (MONTHS[int(day[5:7]) - 1], day[:4])


def listed(parts):
    return " and ".join([", ".join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)


def middle(values):
    v = sorted(values)
    n = len(v)
    return (v[n // 2] + v[(n - 1) // 2]) / 2


# ---------------------------------------------------------------- the remarks
def compared(now, past):
    """How a ratio stands against its own past year ends: (short answer, sentence). Three years are needed to say what is usual."""
    past = [(d, v) for d, v in past[-4:] if v]
    odd = [d for d, v in past if v > 4 * middle([x for _, x in past])]
    years, past = len(past), [v for d, v in past if d not in odd]
    if len(past) < 3:
        return "", ""
    ratio, form = now / middle(past), "%.1f" if max(past) >= 3 else "%.2f"
    chip = "Lower than usual" if ratio < 0.8 else "Higher than usual" if ratio > 1.25 else "About as usual"
    count = {3: "three", 4: "four"}
    return chip, "At the end of %s it was between %s and %s%s." % (
        "%s of the past four years" % count[len(past)] if odd else "each of the past %s years" % count[years], form % min(past), form % max(past),
        "; in %s it was far higher, because it hardly made a profit" % odd[0][:4] if odd else "")


def ratio_of(g):
    """A growth as a part (0.19), or None when a loss makes that meaningless."""
    return g["now"] / g["then"] - 1 if g and g["then"] > 0 and g["now"] > 0 else None


def profit_words(g):
    if not g:
        return ""
    if g["now"] < 0:
        return "it made a loss, after a profit a year before" if g["then"] > 0 else "it lost money, as it did a year before"
    if g["then"] <= 0:
        return "it made a profit, after a loss a year before"
    p = ratio_of(g)
    if p is None:
        return ""
    return "its profit was about the same" if abs(p) < 0.005 else "its profit was %.0f times as big" % (p + 1) if p >= 1.95 else \
        "its profit was %s %s" % (percent(p), "higher" if p > 0 else "lower")


def shrank(f):
    """Did it earn clearly less lately than before?"""
    g = f["profit_growth"]
    before = f["years"][-1].get("profit") if f["years"] else None
    return bool(g and (g["now"] < 0 or g["then"] > 0 and g["now"] / g["then"] < 0.97) or before and f["profit"] < before * 0.9)


def price_remark(f):
    title, sign = "Price ÷ profit (P/E)", SIGNS.get(f["currency"], f["currency"] + " ")
    if f["profit"] is None or (f["profit"] > 0 and not f["pe"]):
        return None
    if f["profit"] <= 0:
        return {"k": "price", "title": title, "v": "—", "chip": "No profit", "mark": "",
                "text": "It lost money in the past 12 months, so this can't be worked out. Its price rests on what people expect from later years."}
    pe = f["pe"]
    chip, past = compared(pe, f["pe_past"])
    text = ["The share price is %.1f times the profit of the past 12 months: %s%.1f for every %s1 the company earns in a year." % (pe, sign, pe, sign), past]
    p = ratio_of(f["profit_growth"])
    if chip.startswith("Lower"):
        text.append("So people pay less for its profit than they used to. " + (
            "Its profit has been falling, and they may expect more of that." if shrank(f) else
            "Its profit grew faster than its share price: it became cheaper for what it earns, or people doubt that it can keep this up." if p is not None and p > 0.1 else
            "It became cheaper for what it earns, or people expect its profit to fall."))
    elif chip.startswith("Higher"):
        text.append("It is higher because its profit got smaller, not because people became more hopeful." if shrank(f) else
                    "People expect more from it than they used to, which leaves less room for disappointments." + (" So far its profit is growing." if p is not None and p > 0.1 else ""))
    if not f["bank"] and f["operating"] is not None and f["profit"] > max(0, f["operating"]) * 1.15:
        text.append("Careful: its normal business %s %s, and the profit was %s. The rest came from things like investments, exchange rates or a sale, "
                    "and may not come back. Without them this number would be higher." % ("earned" if f["operating"] >= 0 else "lost", money(abs(f["operating"]), f["currency"]), money(f["profit"], f["currency"])))
    return {"k": "price", "title": title, "v": "%.1f" % pe, "chip": chip, "mark": "", "text": " ".join(t for t in text if t)}


def growth_remark(f, inflation):
    g = f["sales_growth"]
    p = ratio_of(g)
    if p is None:
        return None
    lira = f["currency"] == "TRY"
    amount = "about as much as" if abs(p) < 0.005 else "%.0f times as much as" % (p + 1) if p >= 1.95 else "%s %s than" % (percent(p), "more" if p > 0 else "less")
    when = "In %s" % g["end"][:4] if g["year"] else "In the quarter to %s" % month(g["end"])
    text = ["%s it %s %s %s%s." % (when, "earned" if f["bank"] else "sold", amount + (" from interest" if f["bank"] else ""), "in the year before" if g["year"] else "a year before",
                                 ", and " + profit_words(f["profit_growth"]) if profit_words(f["profit_growth"]) else "")]
    if f["bank"]:
        text[0] = text[0].replace("than from interest", "from interest than").replace("as from interest", "from interest as")
    real = p
    if lira and f["real"]:
        text.append("Inflation is already taken out of its figures, so this is %s." % ("growth on top of rising prices" if p > 0.005 else "a real fall" if p < -0.005 else "no real growth"))
    elif lira and f["real"] is False and inflation:
        real = (1 + p) / (1 + inflation[1] / 100) - 1
        text.append("Inflation is still in its figures. Prices in Türkiye rose about %.0f%% in a year, so %s." % (inflation[1], "that is no real growth" if abs(real) < 0.02 else
                    "after inflation it grew about %s" % percent(real) if real > 0 else "after inflation it became about %s smaller" % percent(real)))
    elif lira:
        real = None
        text.append("Some Turkish companies take inflation out of their figures and some don't, so read this with care.")
    years = [y for y in f["years"] if y.get("interest" if f["bank"] else "sales")]
    if not lira and len(years) > 2:
        a, b = years[0], years[-1]
        k, n = "interest" if f["bank"] else "sales", int(b["end"][:4]) - int(a["end"][:4])
        if a[k] > 0 and b[k] > 0 and n:
            each = (b[k] / a[k]) ** (1 / n) - 1
            text.append("Since %s %s %s." % (a["end"][:4], "that income" if f["bank"] else "its sales", "hardly changed" if abs(each) < 0.01 else
                        "%s about %s a year" % ("grew" if each > 0 else "shrank", percent(each))))
    if real is None:
        chip = ""
    elif lira and not f["real"] and p > 0:
        chip = "Faster than prices" if real > 0.03 else "Keeps up with prices" if real > -0.03 else "Slower than prices"
    else:
        chip = "Growing fast" if real > 0.15 else "Growing" if real > 0.03 else "Standing still" if real > -0.03 else "Shrinking"
    return {"k": "growth", "title": "Growth", "v": ("+" if p > 0 else "−" if p < 0 else "") + percent(p), "chip": chip,
            "mark": "" if real is None else "good" if real > 0.03 else "watch" if real < -0.03 else "", "text": " ".join(text)}


def margin_remark(f):
    m, sign = f["margin"], SIGNS.get(f["currency"], f["currency"] + " ")
    if m is None:
        return None
    if m < 0:
        return {"k": "margin", "title": "Profit margin", "v": "−" + percent(m), "chip": "Loses money", "mark": "watch",
                "text": "In the past 12 months it spent more than it sold: a loss of %s." % money(-f["profit"], f["currency"])}
    before = [y["profit"] / y["sales"] for y in f["years"] if (y.get("sales") or 0) > 0 and y.get("profit") is not None]
    text = ["Of every %s100 it sells, %s%s is left as profit." % (sign, sign, percent(m)[:-1])]
    if len(before) > 2:
        usual = sum(before) / len(before)
        text.append("That is %s its average of %s since %s." % ("about" if abs(m - usual) < max(0.01, usual * 0.1) else "more than" if m > usual else "less than",
                    percent(usual) if usual >= 0 else "−" + percent(usual), f["years"][-len(before)]["end"][:4]))
    if m < 0.05:
        text.append("With so little left, small changes in its costs matter a lot.")
    return {"k": "margin", "title": "Profit margin", "v": percent(m), "chip": "High" if m >= 0.2 else "Healthy" if m >= 0.08 else "Thin" if m >= 0.02 else "Very thin",
            "mark": "good" if m >= 0.08 else "watch" if m < 0.02 else "", "text": " ".join(text)}


def debt_remark(f, name):
    last = next((q for q in reversed(f["quarters"] or f["years"]) if q.get("debt") is not None), None)
    if f["bank"] or not last or last.get("cash") is None:
        return None
    debt, cash, ccy = last["debt"], last["cash"], f["currency"]
    out = {"k": "debt", "title": "Debt", "v": money(debt, ccy)}
    if debt <= cash:
        return dict(out, chip="Less than its cash", mark="good", text="It has %s in cash and owes %s, so it could pay everything back." % (money(cash, ccy), money(debt, ccy)))
    left = debt - cash
    text = "It owes %s and has %s in cash." % (money(debt, ccy), money(cash, ccy))
    if not f["operating"] or f["operating"] <= 0:
        return dict(out, chip="High for now", mark="watch", text=text + " Its normal business isn't making money at the moment, so it can't pay that back from what it earns.")
    years = left / f["operating"]
    text += " Paying back the difference would take %s of what its normal business earns." % (
        "less than a year" if years < 0.95 else "about a year" if years < 1.25 else "about %.1f years" % years if years < 9.95 else "about %.0f years" % years)
    if years > 4 and "holding" in name.lower():
        text += " Holdings often own a bank or a lender, whose debts are counted here too."
    return dict(out, chip="Small" if years < 1.5 else "Normal" if years < 4 else "High", mark="good" if years < 1.5 else "" if years < 4 else "watch", text=text)


def cash_remark(f):
    free, profit, ccy = f["free_cash"], f["profit"], f["currency"]
    if f["bank"] or free is None:
        return None
    out = {"k": "cash", "title": "Cash it brings in", "v": money(free, ccy)}
    if free < 0:
        return dict(out, chip="More goes out", mark="watch", text="In 12 months, %s more went out than came in after paying for its business and its investments. "
                    "Fine for a while when it is building something, not for years." % money(-free, ccy))
    text = "After paying for its business and its investments, %s was left in 12 months." % money(free, ccy)
    if not profit or profit <= 0:
        return dict(out, chip="Positive", mark="", text=text + " That is better than its profit suggests.")
    part = free / profit
    if part >= 0.8:
        return dict(out, chip="Strong", mark="good", text=text + (" So its profit really arrives as money." if part < 1.3 else " That is more than its profit."))
    return dict(out, chip="Less than its profit", mark="" if part >= 0.3 else "watch",
                text=text + " That is %s of its profit; the rest went into investments, stock, or bills customers haven't paid yet." % percent(part))


def dividend_remark(f):
    d, sign = f["dividend"], SIGNS.get(f["currency"], f["currency"] + " ")
    if d is None:
        return None
    back = f["buyback"] / f["value"] if f["buyback"] and f["value"] else 0
    extra = " It also bought back its own shares for %s, %s of the company, which leaves a bigger part for every share that remains." % (
        money(f["buyback"], f["currency"]), percent(back)) if back >= 0.005 else ""
    if not d:
        return {"k": "dividend", "title": "Dividend", "v": "None", "chip": "", "mark": "", "text": "It paid no dividend in the past 12 months." + extra}
    text, part = "In the past 12 months it paid out %s of today's share price." % percent(d), d * f["pe"] if f["pe"] else None
    if f["extra"]:
        text += " %s of that was an extra payment, larger than its usual ones, so don't count on it every year." % percent(f["extra"])
        return {"k": "dividend", "title": "Dividend", "v": percent(d), "chip": "With an extra payment", "mark": "", "text": text + extra}
    if part and part > 1.05:
        text += " That is more than it earned, which can't go on for long."
    elif part:
        text += " That is about %s%.0f of every %s100 it earned." % (sign, part * 100, sign)
    elif f["profit"] is not None and f["profit"] < 0:
        text += " It did so while losing money, which can't go on for long."
    over = (part and part > 1.05) or (f["profit"] is not None and f["profit"] < 0)
    return {"k": "dividend", "title": "Dividend", "v": percent(d), "chip": "More than it earns" if over else "", "mark": "watch" if over else "", "text": text + extra}


def bank_remarks(f, name):
    bank = re.search(r"\bban[kc]", name, re.I) or not re.search(r"\bholding", name, re.I)
    out, sign = [], SIGNS.get(f["currency"], f["currency"] + " ")
    if f["pb"]:
        chip, past = compared(f["pb"], f["pb_past"])
        out.append({"k": "book", "title": "Price ÷ own capital (P/B)", "v": "%.2f" % f["pb"], "chip": chip, "mark": "",
                    "text": " ".join(t for t in ("%s costs %.2f times what it would own after paying everyone back. %s people look at this as much as at profit." % (
                        "The bank" if bank else "The company", f["pb"], "For banks" if bank else "With a bank inside it,"), past,
                                                 "Below 1 means people pay less than its books say it is worth." if f["pb"] < 1 else "") if t)})
    if f["roe"] is not None and f["roe"] > 0:
        lira = f["currency"] == "TRY"
        out.append({"k": "capital", "title": "Profit on its own capital", "v": percent(f["roe"]), "chip": "" if lira else "High" if f["roe"] >= 0.14 else "Normal" if f["roe"] >= 0.08 else "Low",
                    "mark": "" if lira or 0.08 <= f["roe"] < 0.14 else "good" if f["roe"] >= 0.14 else "watch",
                    "text": "In 12 months it earned %s%s on every %s100 of its own money.%s" % (
                        sign, percent(f["roe"])[:-1], sign, " With Turkish inflation it has to earn far more than an American bank to really grow." if lira and not f["real"] else "")})
    return out


# ---------------------------------------------------------------- the short version
SHORT = {
    ("growth", "good"): "sales are growing", ("growth", "watch"): "sales are shrinking",
    ("margin", "good"): "it keeps a good part of its sales as profit", ("margin", "watch"): "hardly any of its sales is left as profit",
    ("debt", "good"): "its debt is small", ("debt", "watch"): "its debt is high",
    ("cash", "watch"): "little money is left after its investments", ("dividend", "watch"): "it pays out more than it earns",
    ("capital", "good"): "it earns a lot on its own capital", ("capital", "watch"): "it earns little on its own capital",
}


def profit_trend(f, inflation=None):
    """Its latest profit against the one a year before: "up", "down", "far down", "loss", "back" (after a loss), "" (about the same) or None"""
    g = f["profit_growth"]
    if not g:
        return None
    if g["now"] < 0:
        return "loss"
    if g["then"] <= 0:
        return "back"
    p = g["now"] / g["then"]
    if f["currency"] == "TRY" and not f["real"]:            # rising prices raise it too
        if f["real"] is None or not inflation:
            return None
        p /= 1 + inflation[1] / 100
    return "up" if p > 1.1 else "far down" if p < 0.6 else "down" if p < 0.9 else ""


def short_name(name):
    """"NVIDIA Corporation" -> "NVIDIA", like shortName() on the pages."""
    name = re.sub(r",?\s+(Inc|Incorporated|Corp|Corporation|Ltd|Limited|PLC|N\.V|S\.A)\.?$", "", name or "", flags=re.I)
    name = re.sub(r"\s+(Anonim\s+([SŞ]irketi|Ortakl[iı][gğ][iı])|(T\.\s?)?A\.\s?[SŞOÖ]\.?)$", "", name, flags=re.I)
    return re.sub(r"^The\s+(.+)\s+Company$", r"\1", re.sub(r"\s+Sanayi(i)?(\s+ve\s+Ticaret)?$", "", name, flags=re.I))


def in_short(f, remarks, trend=None):
    """What goes well, what doesn't, and one or two sentences with both."""
    say = dict(SHORT)
    lira = f["currency"] == "TRY"
    if f["bank"]:
        say["growth", "good"], say["growth", "watch"] = "its income from interest is growing", "its income from interest is shrinking"
    if lira and f["real"]:
        say["growth", "good"] += " on top of inflation"
    elif lira:
        say["growth", "good"] += " faster than prices"
        say["growth", "watch"] = ("its income from interest is" if f["bank"] else "sales are") + " growing slower than prices"
    if f["margin"] is not None and f["margin"] < 0:
        say["margin", "watch"] = "it lost money over the past 12 months"
    by = {r["k"]: r for r in remarks}
    if by.get("debt", {}).get("chip") == "Less than its cash":
        say["debt", "good"] = "it has more cash than debt"
    if by.get("cash", {}).get("chip") == "More goes out":
        say["cash", "watch"] = "more money goes out than comes in"
    p = f["sales_growth"] and ratio_of(f["sales_growth"])
    if lira and p is not None and p < 0:
        say["growth", "watch"] = "sales are shrinking" if not f["bank"] else "its income from interest is shrinking"
    good, watch = ([say[r["k"], m] for r in remarks if r["mark"] == m and (r["k"], m) in say] for m in ("good", "watch"))
    slower = lira and f["real"] is False and trend in ("down", "far down") and f["profit_growth"]["now"] > f["profit_growth"]["then"]
    more = {"up": "its profit is growing", "back": "it makes a profit again", "down": "its profit is growing slower than prices" if slower else "its profit got smaller",
            "far down": "its profit got much smaller", "loss": "it made a loss lately"}.get(trend)
    if more and not (trend == "loss" and f["margin"] is not None and f["margin"] < 0):
        list_, sales = (good, say["growth", "good"]) if trend in ("up", "back") else (watch, say["growth", "watch"])
        if trend in ("up", "down") and not slower and sales in list_ and re.match("sales are (growing|shrinking)", sales):       # said together
            list_[list_.index(sales)] = sales.replace("sales are", "sales and profit are")
        else:
            list_.insert(list_.index(sales) + 1 if sales in list_ else 0, more)
    out = []
    if good:
        out.append(listed(good) + ".")
    if watch:
        out.append(("But " if good else "") + listed(watch) + ".")
    chip = by.get("price", {}).get("chip")
    if chip and chip != "No profit":
        out.append("compared with its profit, its price is %s." % {"L": "lower than usual", "H": "higher than usual", "A": "about as usual"}[chip[0]])
    return good, watch, " ".join(t[0].upper() + t[1:] for t in out)


def verdict(f, remarks, trend):
    """Points for what goes well and against what doesn't; growing sales and profits count most. None when too little is known."""
    by = {r["k"]: r["mark"] for r in remarks}
    points = sum({"good": good, "watch": -bad}.get(by.get(k), 0) for k, good, bad in
                 (("growth", 1, 1), ("margin", 1, 1), ("capital", 1, 1), ("debt", 0.5, 0.5), ("cash", 0.5, 0.5), ("dividend", 0, 0.5)))
    points += {"loss": -2, "back": 1, "up": 1, "down": -1, "far down": -1.5}.get(trend, 0)
    if sum(k in by for k in ("growth", "margin", "capital")) + bool(trend) < 2:
        return None
    if points <= -1.5 or by.get("growth") == "watch" and trend in ("loss", "far down"):
        return "bad"
    loses = f["profit"] is not None and f["profit"] < 0
    return "good" if points >= 2 and not loses and trend not in ("loss", "far down", "down") else "mixed"


def about(name, f, inflation=None):
    """{"remarks": [...], "short": one or two sentences, "verdict": how it is doing} for one company of financials.of()."""
    found = [price_remark(f)] + (bank_remarks(f, name) if f["bank"] else []) + \
            [growth_remark(f, inflation), margin_remark(f), debt_remark(f, name), cash_remark(f), dividend_remark(f)]
    found = [r for r in found if r]
    trend = profit_trend(f, inflation)
    good, bad, short = in_short(f, found, trend)
    return {"remarks": found, "short": short, "good": good, "bad": bad, "verdict": verdict(f, found, trend)}
