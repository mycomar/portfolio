"""News about companies, the economy and the markets, and the central banks' interest rates.

Only headlines, where they come from and their links are kept: opening one goes to the publisher's own page.

US companies      Yahoo Finance
Turkish companies Google News, searched by ticker (Yahoo has next to nothing about them)
Economy, rules    the central banks and regulators themselves, news agencies, and Google News for what the papers write
Interest rates    New York Fed, the Turkish central bank (TCMB) and the European Central Bank
"""
import csv
import datetime as dt
import email.utils
import html
import io
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import market
from market import MarketError, fold, is_fund

UA = "portfolio-tracker (personal use)"
WORKERS = 4
COMPANY_TTL = 1800        # seconds before news is asked for again; the Refresh button does it after REFRESH_TTL
FEED_TTL = 1200
RATE_TTL = 3 * 3600
REFRESH_TTL = 120
PER_COMPANY = 10
PER_TOPIC = 14
TR_TIME = dt.timezone(dt.timedelta(hours=3))

LOCKS = {}
LOCKS_LOCK = threading.Lock()
resting = {}              # key or host -> until when it isn't asked again, after a failure


# ---------------------------------------------------------------- fetching and keeping
def _get(url, agent=UA):
    host = urllib.parse.urlparse(url).netloc
    if time.time() < resting.get(host, 0):
        raise MarketError("%s isn't answering" % host)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": agent, "Accept": "*/*"}), timeout=12) as r:
            return r.read(4_000_000)
    except Exception as e:
        if not isinstance(e, urllib.error.HTTPError) or e.code in (429, 503):
            resting[host] = time.time() + 120        # don't wait for the same site again for every company
        raise MarketError("%s: %s" % (host, e))


def kept(conn, group, jobs, force=False):
    """For jobs {key: (seconds it stays good, function)}: {key: answer}, the keys that couldn't be renewed, and when the newest was read.

    An answer that can't be renewed stays as it was, so a page is never empty because one site is down."""
    if not jobs:
        return {}, [], 0
    with LOCKS_LOCK:
        lock = LOCKS.setdefault(group, threading.Lock())
    with lock:                    # two pages asking at once: the second finds what the first brought
        marks = ",".join("?" * len(jobs))
        have = {r[0]: (json.loads(r[1]), r[2]) for r in conn.execute(
            "SELECT key, body, fetched_at FROM reports WHERE key IN (%s)" % marks, list(jobs))}
        now = time.time()
        todo = [k for k, (ttl, _) in jobs.items()
                if (k not in have or now - have[k][1] > (min(REFRESH_TTL, ttl) if force else ttl)) and now >= resting.get(k, 0)]

        def attempt(k):
            try:
                return jobs[k][1]()
            except Exception:         # a site that is down, or that changed its page
                return None
        if todo:
            with ThreadPoolExecutor(max_workers=WORKERS) as ex:
                for k, body in zip(todo, ex.map(attempt, todo)):
                    if body is None:
                        resting[k] = now + REFRESH_TTL
                        continue
                    resting.pop(k, None)
                    have[k] = (body, int(now))
                    conn.execute("INSERT OR REPLACE INTO reports(key, body, fetched_at) VALUES(?,?,?)",
                                 (k, json.dumps(body, ensure_ascii=False), int(now)))
            conn.execute("DELETE FROM reports WHERE fetched_at < ?", (int(now) - 60 * 86400,))       # companies not looked at any more
            conn.commit()
    failed = [k for k in jobs if now < resting.get(k, 0)]
    return {k: v[0] for k, v in have.items()}, failed, max((v[1] for v in have.values()), default=0)


# ---------------------------------------------------------------- reading feeds
def _when(text):
    text = " ".join((text or "").split())
    # The Turkish central bank's way of writing it comes first: the usual reader accepts it too, but loses the time of day
    for form in ("%b %d, %Y, %I:%M:%S %p", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            d = dt.datetime.strptime(text, form)
            return int((d if d.tzinfo else d.replace(tzinfo=TR_TIME)).timestamp())
        except ValueError:
            pass
    try:
        return int(email.utils.parsedate_to_datetime(text).timestamp())
    except (TypeError, ValueError, IndexError):
        return None


def _clean(text):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def read_feed(data):
    """[{t: headline, u: link, s: publisher, at: time}] of an RSS or Atom feed, in the feed's order."""
    if b"<!ENTITY" in data:
        raise ValueError("not an ordinary feed")
    out = []
    for item in ET.fromstring(data.strip()).iter():
        if item.tag.split("}")[-1] not in ("item", "entry"):
            continue
        f = {}
        for c in item:
            tag = c.tag.split("}")[-1]
            f.setdefault(tag, c.get("href") if tag == "link" and c.get("href") else c.text)
        title, source = _clean(f.get("title")), _clean(f.get("source"))
        if source and title.endswith(" - " + source):
            title = title[:-len(source) - 3].rstrip()
        link, at = (f.get("link") or "").strip(), _when(f.get("pubDate") or f.get("published") or f.get("updated"))
        if title and at and re.match(r"https?://[^\s\"'<>]+$", link):
            out.append({"t": title[:240], "u": link, "s": source, "at": at})
    return out


def google(query, turkish):
    where = "&hl=tr&gl=TR&ceid=TR:tr" if turkish else "&hl=en-US&gl=US&ceid=US:en"
    return read_feed(_get("https://news.google.com/rss/search?q=" + urllib.parse.quote(query) + where))


# ---------------------------------------------------------------- choosing
def _stems(title):
    """The words that matter, cut short so Turkish endings don't count: "kararı" and "kararını" are the same word."""
    return {w[:4] for w in re.findall(r"\w+", fold(title)) if len(w) > 2 or w.isdigit()}


def one_each(items):
    """The same event told by several papers becomes one headline; `n` says how many told it."""
    groups = []
    for i in items:
        words = _stems(i["t"])
        for g in groups:
            shared = len(words & g[1])
            if shared >= 3 and shared / max(1, min(len(words), len(g[1]))) >= 0.6:
                g[2].add(i["s"])
                break
        else:
            groups.append((i, words, {i["s"]}))
    return [dict(i, n=len(papers), **({"b": 1} if len(papers) > 2 else {})) if len(papers) > 1 else i for i, _, papers in groups]


def newest(items, limit, days, per_day=1.5):
    """The best of a list that comes in order of importance, latest first. Each day of age counts like `per_day` places lower."""
    now = time.time()
    fresh = one_each([i for i in items if now - days * 86400 < i["at"] < now + 3600])
    best = sorted(range(len(fresh)), key=lambda n: n + per_day * (now - fresh[n]["at"]) / 86400)[:limit]
    return sorted((fresh[n] for n in best), key=lambda i: -i["at"])


# What papers call a company when it isn't its registered name
NICKNAMES = {
    "GOOGL": "google", "GOOG": "google", "META": "facebook,instagram", "BRK-B": "berkshire,buffett",
    "THYAO": "thy", "BIMAS": "bim", "EREGL": "erdemir", "SISE": "sisecam", "TUPRS": "tupras", "KCHOL": "koc holding",
    "SAHOL": "sabanci holding", "FROTO": "ford otosan", "TOASO": "tofas", "ISCTR": "is bankasi", "AKBNK": "akbank",
    "YKBNK": "yapi kredi", "HALKB": "halkbank", "VAKBN": "vakifbank", "TCELL": "turkcell", "TTKOM": "turk telekom",
    "PGSUS": "pegasus", "ASELS": "aselsan", "KRDMD": "kardemir", "PETKM": "petkim", "ARCLK": "arcelik",
    "EKGYO": "emlak konut", "ENKAI": "enka", "HEKTS": "hektas", "MGROS": "migros", "SOKM": "sok market", "TAVHL": "tav",
}
LEGAL = set("the inc incorporated corp corporation company co ltd limited plc sa nv ag se holding holdings group class common stock "
            "anonim sirketi ortakligi as ao san sanayi sanayii tic ticaret ve turkiye turk bankasi etf trust com".split())


def about(title, symbol, name):
    """Does a headline speak of this company?"""
    ticker = symbol.split(".")[0]
    text = " %s " % " ".join(re.findall(r"[a-z0-9&]+", fold(title)))
    # Tickers can be ordinary words (SISE is "bottle"), so they count only in capitals, and not in a headline that is all capitals
    if len(ticker) > 2 and re.search(r"\b%s\b" % re.escape(ticker), title) and not title.isupper():
        return True
    if any(" %s " % n in text for n in NICKNAMES.get(ticker, "").split(",") if n):
        return True
    words = re.findall(r"[a-z0-9&]+", fold(name or ""))
    own = [w for w in words if w not in LEGAL]
    if not own or "etf" in words or "fund" in words:
        return False
    if words[0] in ("turk", "turkiye") and len(words) > 1 and own[0] != "garanti":      # "Türk Hava Yolları": "hava" alone is the weather
        return " %s %s " % (words[0], words[1]) in text
    if len(own[0]) < 4 and len(own) > 1:
        return " %s %s " % (own[0], own[1]) in text
    return " %s " % own[0] in text


# Pages of numbers and chart tips that search results call news
NOT_NEWS = re.compile(r"teknik analiz|al-sat|sirket profili|gecmis fiyat|tarihsel veri|kac lot|fibonacci|\*\*|canli (borsa|grafik)|hisse (senedi )?yorum"
                      r"|hisse senedi (fiyati|grafi)|haberleri ve kap|stock price, news|hisse fiyatlari|temettu (tahmini|verimi|odeme tarihi)")
CLICKBAIT = re.compile(r"no-brainer|unstoppable|prediction:|millionaire|if you.d invested|my honest|jim cramer|before it.s too late|here.s the price i", re.I)
PRESS_RELEASES = ("GlobeNewswire", "TMX Newsfile", "ACCESS Newswire", "PR Newswire", "Business Wire", "Newsfile", "EIN Presswire")


def turkish_company(symbol, name):
    ticker = symbol.split(".")[0]

    def look(words):
        return [i for i in google(words + " when:21d", True)
                if i["s"] != "TradingView" and len(set(re.findall(r"\b[A-ZÇĞİÖŞÜ]{4,6}\b", i["t"]))) < 4
                and not NOT_NEWS.search(fold(i["t"])) and about(i["t"], symbol, name)]
    out = look(ticker)
    if len(out) < 5:                      # the ticker means something else too, or nobody uses it: by name
        called = NICKNAMES.get(ticker, "").split(",")[0] or " ".join((name or "").split()[:2])
        if called:
            out += look('"%s" hisse' % called)
    return newest(out, PER_COMPANY, 21)


def us_company(symbol, name):
    data = market._get_json("/v1/finance/search", {"q": symbol, "quotesCount": 0, "newsCount": 30, "enableFuzzyQuery": "false"})
    named, other = [], []
    for n in data.get("news") or []:
        i = {"t": _clean(n.get("title"))[:240], "u": n.get("link") or "", "s": _clean(n.get("publisher")), "at": n.get("providerPublishTime") or 0}
        if not i["t"] or not re.match(r"https?://[^\s\"'<>]+$", i["u"]):
            continue
        if CLICKBAIT.search(i["t"]):
            continue
        if about(i["t"], symbol, name):
            # a company announces something about itself: its name comes first. Otherwise somebody else is using the name
            if i["s"] not in PRESS_RELEASES or about(" ".join(i["t"].split()[:3]), symbol, name):
                named.append(i)
        elif (n.get("relatedTickers") or [""])[0] == symbol and i["s"] not in PRESS_RELEASES:
            other.append(i)
    return newest(named + other[:max(0, 4 - len(named))], PER_COMPANY, 30)


def of_company(symbol, name):
    return turkish_company(symbol, name) if symbol.endswith(".IS") else us_company(symbol, name)


def companies(conn, symbols, force=False):
    """{symbol: headlines}, whether some couldn't be renewed, and when they were read. Funds have none."""
    names = {r[0]: r[1] for r in conn.execute("SELECT symbol, name FROM symbols")}
    jobs = {"news:" + s: (COMPANY_TTL, lambda s=s: of_company(s, names.get(s))) for s in symbols if not is_fund(s)}
    got, failed, at = kept(conn, "news" if len(jobs) > 1 else "news:" + "".join(symbols), jobs, force)
    return {k[5:]: v for k, v in got.items()}, bool(failed), at


# ---------------------------------------------------------------- the economy
RATES = re.compile(r"interest rate|monetary policy|FOMC|federal open market|economic projections|inflation report", re.I)
RULES = re.compile(r"rule|regulat|prudential|capital (requirement|framework|buffer)|liquidity|reserve requirement|proposal|proposed|exempt|"
                   r"rescind|adopt|amend|supervis|threshold|credit growth", re.I)
ROUTINE = re.compile(r"^SEC (Charges|Obtains|Files)|\bminutes of the board|termination of enforcement|enforcement action|approval of application|"
                     r"interview with|paper contest|conference|tentative schedule|other than|in addition to|dollar threshold|extend comment period|opinions? on", re.I)
BIG = re.compile(r"inflation|\bgdp\b|economic growth|unemployment|jobs report|tariff|trade (truce|deal|war)|recession|central bank|"
                 r"(rate|interest) (hike|cut|rise)|raises rates|cuts rates|sanction|budget|\btax(es)?\b|minimum wage", re.I)
PERSONAL = re.compile(r"\b(my|i|i’m|i'm|we’re|our|should i)\b", re.I)        # readers' letters


def _official(url, source, area, default=None):
    """A central bank's or regulator's own announcements, sorted into interest rates and rules; the routine ones are left out."""
    out = []
    for i in read_feed(_get(url)):
        i["t"] = re.sub(r"^Press Release on (the )?|\s*\(\d{4}-\d+\)$", "", i["t"])
        i["t"] = "Interest rate decision" if i["t"] == "Interest Rates" else i["t"]
        topic = None if ROUTINE.search(i["t"]) else "rates" if RATES.search(i["t"]) else "rules" if RULES.search(i["t"]) else default
        if topic:
            out.append(dict(i, s=source, k=topic, a=area, o=1, b=1))
    return out


PLACES = [("TR", re.compile(r"T[uü]rk|Istanbul|İstanbul|Ankara|\blira\b")),
          ("US", re.compile(r"\bUS\b|U\.S\.|\bFed\b|Federal Reserve|Wall Street|S&P 500|Nasdaq|Dow Jones|Trump|\bSEC\b|White House")),
          ("EU", re.compile(r"\bECB\b|[Ee]uro ?zone|[Ee]uro area|\bEU\b|Europe|German|Dutch|French|France|Ital|Spain|Spanish"))]


def _paper(url, source, topic, turkish=False):
    out = []
    for i in read_feed(_get(url)):
        if PERSONAL.search(i["t"]):
            continue
        area = "TR" if turkish else next((a for a, words in PLACES if words.search(i["t"])), "W")
        out.append(dict(i, s=i["s"] or source, k=topic, a=area, **({"b": 1} if topic == "economy" and BIG.search(i["t"]) else {})))
    return out


def _search(query, topic, turkish, must=""):
    out = [dict(i, k=topic, a="TR" if turkish else "US") for i in google(query, turkish)[:40]
           if not PERSONAL.search(i["t"]) and not NOT_NEWS.search(fold(i["t"])) and re.search(must, i["t"], re.I)]
    for i in out[:3]:           # what the search puts first
        i["b"] = 1
    return out


FEEDS = {
    "Federal Reserve": lambda: _official("https://www.federalreserve.gov/feeds/press_monetary.xml", "Federal Reserve", "US"),
    "Federal Reserve rules": lambda: _official("https://www.federalreserve.gov/feeds/press_bcreg.xml", "Federal Reserve", "US"),
    "SEC": lambda: _official("https://www.sec.gov/news/pressreleases.rss", "SEC", "US"),
    "TCMB": lambda: _official("https://www.tcmb.gov.tr/wps/wcm/connect/EN/TCMB+EN/Bottom+Menu/Other/RSS/Press+Releases", "TCMB", "TR"),
    "ECB": lambda: _official("https://www.ecb.europa.eu/rss/press.html", "ECB", "EU"),
    "US interest rates": lambda: _search("Fed interest rates decision when:10d", "rates", False, r"\bfed\b|federal reserve|fomc"),
    "Turkish interest rates": lambda: _search("TCMB faiz kararı when:21d", "rates", True),
    "US rules": lambda: _search("SEC OR Fed new rule stocks banks when:14d", "rules", False),
    "Turkish rules": lambda: _search("SPK OR BDDK düzenleme when:14d", "rules", True),
    "CNBC economy": lambda: _paper("https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258", "CNBC", "economy"),
    "Anadolu Agency": lambda: _paper("https://www.aa.com.tr/en/rss/default?cat=economy", "Anadolu Agency", "economy"),
    "CNBC markets": lambda: _paper("https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839069", "CNBC", "markets"),
    "MarketWatch": lambda: _paper("https://feeds.content.dowjones.io/public/rss/mw_topstories", "MarketWatch", "markets"),
    "Turkish market": lambda: _search("Borsa İstanbul BIST 100 when:3d", "markets", True),
}


# ---------------------------------------------------------------- interest rates
def _steps(rows):
    """[(day, low, high)] in order -> what it is now, since when, and what it was before."""
    rows = sorted(rows)
    now = rows[-1][1:]
    since = before = None
    for day, *rate in reversed(rows):
        if tuple(rate) != tuple(now):
            before = rate
            break
        since = day
    return {"low": now[0], "high": now[1], "since": since if before else None, "before": before}


def fed_rate():
    start = dt.date.today() - dt.timedelta(days=540)
    data = json.loads(_get("https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json?startDate=%s&endDate=%s"
                           % (start, dt.date.today())).decode())
    return _steps([(r["effectiveDate"], float(r["targetRateFrom"]), float(r["targetRateTo"])) for r in data["refRates"] if r.get("targetRateTo")])


def tcmb_rate():
    page = _get("https://www.tcmb.gov.tr/wps/wcm/connect/EN/TCMB+EN/Main+Menu/Core+Functions/Monetary+Policy/"
                "Central+Bank+Interest+Rates/1+Week+Repo").decode("utf-8", "replace")
    rows = []
    for tr in re.findall(r"<tr.*?</tr>", page, re.S):
        m = re.match(r"(\d\d)\.(\d\d)\.(\d{4})\D+?([\d.]+)\s*$", _clean(tr))
        if m and 0 < float(m.group(4)) < 200:
            rows.append(("%s-%s-%s" % (m.group(3), m.group(2), m.group(1)), float(m.group(4)), float(m.group(4))))
    return _steps(rows)


def ecb_rate():
    text = _get("https://data-api.ecb.europa.eu/service/data/FM/B.U2.EUR.4F.KR.DFR.LEV?lastNObservations=6&format=csvdata").decode()
    return _steps([(r["TIME_PERIOD"], float(r["OBS_VALUE"]), float(r["OBS_VALUE"])) for r in csv.DictReader(io.StringIO(text))])


BANKS = [("US", "United States", "Federal Reserve", fed_rate), ("TR", "Türkiye", "TCMB", tcmb_rate), ("EU", "Euro area", "ECB", ecb_rate)]


def economy(conn, force=False):
    """Interest rates and headlines. Each headline: t(itle), u(rl), s(ource), at, k(ind), a(rea: US, TR, EU or W for the world),
    and when they apply o(fficial), n(umber of papers that told it), b(ig news)."""
    jobs = {"feed:" + k: (FEED_TTL, f) for k, f in FEEDS.items()}
    jobs.update({"rate:" + area: (RATE_TTL, f) for area, _, _, f in BANKS})
    got, failed, at = kept(conn, "economy", jobs, force)
    items = []
    every = [dict(i, feed=k) for k, v in got.items() if k.startswith("feed:") for i in v]
    for topic in ("rates", "rules", "economy", "markets"):
        mine = [i for i in every if i["k"] == topic]
        official = newest([i for i in mine if i.get("o")], 8, 45)
        # The papers: search results come in order of importance, so take turns between the sources instead of only the latest
        papers = {}
        for i in mine:
            if not i.get("o"):
                papers.setdefault(i["feed"], []).append(i)
        turns = [i for row in range(40) for p in papers.values() for i in p[row:row + 1]]
        items += official + newest(turns, PER_TOPIC, 21 if topic in ("rates", "rules") else 4)
    for i in items:
        i.pop("feed")
    rates = [dict(got["rate:" + a], area=a, name=name, bank=bank) for a, name, bank, _ in BANKS if "rate:" + a in got]
    names = {"rate:" + a: bank for a, _, bank, _ in BANKS}
    return {"rates": rates, "items": sorted(items, key=lambda i: -i["at"]), "updated_at": at,
            "failed": sorted({names.get(k) or k.split(":", 1)[1] for k in failed})}


def check():
    """For the updater's public log: can the sources be read from there? The same for everyone, whatever is held."""
    tests = dict(FEEDS)
    tests.update({"%s rate" % bank: f for _, _, bank, f in BANKS})
    tests["news of a US company"] = lambda: us_company("AAPL", "Apple Inc.")
    tests["news of a Turkish company"] = lambda: turkish_company("THYAO.IS", "Türk Hava Yollari")

    def attempt(f):
        try:
            return len(f())
        except Exception as e:
            return "failed (%s)" % str(e)[:80]
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        return list(zip(tests, ex.map(attempt, tests.values())))
