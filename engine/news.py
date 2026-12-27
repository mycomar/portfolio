"""News about companies, the economy and the markets, and the central banks' interest rates.

Only headlines, where they come from and their links are kept: opening one goes to the publisher's own page.

US companies      Yahoo Finance
Turkish companies Google News, searched by ticker (Yahoo has next to nothing about them)
Economy, rules    the central banks and regulators themselves, news agencies, and Google News for what the papers write
Interest rates    New York Fed, the Turkish central bank (TCMB) and the European Central Bank

A site only lists its latest headlines, so what was read before is kept and new ones are added to it: that is how the pages can
show a whole day, and the week behind it. Each headline also gets what it is about (e) and how much it matters (w), from its words,
who wrote it and how many papers told it. The pages build each day's summary from those two. When its words say so clearly, it is
also marked from good (m: 2) to bad (-2) news for someone who owns shares, with the reason (y), see mood.py.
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
import mood
from market import MarketError, fold, is_fund

UA = "portfolio-tracker (personal use)"
WORKERS = 4
COMPANY_TTL = 1800        # seconds before news is asked for again; the Refresh button does it after REFRESH_TTL
MONEY_TTL = 6 * 3600
FEED_TTL = 1200
RATE_TTL = 3 * 3600
REFRESH_TTL = 120
WEEK = 7                  # days shown one by one; what is older is shown together
PER_DAY = 8               # headlines kept for each day, for each company and each topic
OLDER = 12                # and for everything before the past week
TR_TIME = dt.timezone(dt.timedelta(hours=3))

LOCKS = {}
LOCKS_LOCK = threading.Lock()
stumbles = {}             # host -> how many times in a row it didn't answer
resting = {}              # key or host -> until when it isn't asked again, after a failure


# ---------------------------------------------------------------- fetching and keeping
def _get(url, agent=UA):
    host = urllib.parse.urlparse(url).netloc
    if time.time() < resting.get(host, 0):
        raise MarketError("%s isn't answering" % host)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": agent, "Accept": "*/*"}), timeout=12) as r:
            data = r.read(4_000_000)
        stumbles.pop(host, None)
        return data
    except Exception as e:
        code = getattr(e, "code", None)
        if code is None:
            stumbles[host] = stumbles.get(host, 0) + 1
        if code in (429, 503) or stumbles.get(host, 0) > 1:      # it asks for a pause, or didn't answer twice in a row
            resting[host] = time.time() + 120                    # don't wait for the same site again for every company
            stumbles.pop(host, None)
        raise MarketError("%s: %s" % (host, e))


def kept(conn, group, jobs, force=False):
    """For jobs {key: (seconds it stays good, function)}: {key: answer}, the keys that couldn't be renewed, and when the newest was read.
    A third thing in a job is a function (old answer, new answer) that puts the two together.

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
        todo = [k for k, (ttl, *_) in jobs.items()
                if (k not in have or now - have[k][1] > (min(REFRESH_TTL, ttl) if force else ttl)) and now >= resting.get(k, 0)]

        todo.sort(key=lambda k: have[k][1] if k in have else 0)       # a site may stop answering halfway: whoever waited longest goes first

        def attempt(k):
            try:
                body = jobs[k][1]()
                return jobs[k][2](have[k][0], body) if len(jobs[k]) > 2 and k in have else body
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
            # within two days: a central bank decides about its interest rate every month, in the same words
            if shared >= 3 and shared / max(1, min(len(words), len(g[1]))) >= 0.6 and abs(g[0]["at"] - i["at"]) < 2 * 86400:
                g[2].add(i["s"])
                g[3] = max(g[3], i.get("n", 1))
                break
        else:
            groups.append([i, words, {i["s"]}, i.get("n", 1)])
    out = []
    for i, _, papers, n in groups:
        n = max(n, len(papers))
        out.append(dict(i, n=n, **({"b": 1} if n > 2 else {})) if n > 1 else i)
    return out


# What a headline is about, in English and Turkish (as fold() writes it). The first that fits counts.
EVENTS = [(k, re.compile(words)) for k, words in (
    ("value", r"\b\d+(\.\d+)?x\b|times (its |forward |trailing |expected )*(earnings|sales|profit)|\bp/e\b|valuation|fair value|(under|over)valued|\bf/k\b|iskonto|carpan"),
    ("rating", r"\bfitch\b|\bmoody.?s\b|credit rating|kredi not"),
    ("shares", r"\bbedelli|\bbedelsiz|sermaye art|stock split|\boffering|\bbonds?\b|\bborclanma arac|\btahvil|eurobond|\bihrac et|halka arz|\bipo\b|sendikasyon"),
    ("results", r"\bearnings|\b(financial|quarterly|annual|q[1-4]) results?\b|\bresults\b|\brevenues?\b|\bquarter(ly)?\b|\bq[1-4]\b|\bguidance\b|\beps\b|"
                r"\b(sales|profits?) (rise|rose|fall|fell|grow|grew|jump|drop|miss|beat|warning|up|down|surge|slump)|"
                r"bilanco|net kar|\bkarini\b|\bkar(i)? acikla|zarar(i)? acikla|ceyrek|\bciro|hasilat"),
    ("dividend", r"dividend|buyback|repurchas|temettu|\bkar pay|geri al(im|di)"),
    ("deals", r"\bacqui|\bmerge|buyout|takeover|\bstakes?\b|(?<!year-end )(?<!holiday )(?<!best )(?<!friday )\bdeals?\b(?!.*\bblow\b)|\bcontracts?\b|\borders\b|\border (from|for|worth)|\bpartner|\bagreement|\bto buy \w+ (for|in)\b|"
              r"satin al|sozlesme|\banlasma|\bihale|\bsiparis|\bortaklik (kur|anlas)|devral|imzala|\bimza\b|devret"),
    ("legal", r"lawsuit|\bsue[sd]?\b|\bprobe|antitrust|investigat|\bfine[sd]?\b|\bsettle|\bregulators?\b|\bcourt\b|\bban(s|ned)?\b|\bruling|\bjudge\b|"
              r"\bdava|\bceza|sorusturma|rekabet kurum|\bspk\b|mahkeme"),
    ("people", r"\bresign|steps? down|\bappoint|\bnames? .*\b(ceo|cfo|chief)|\bnew (ceo|cfo)|layoff|\bjob cuts|\bcut(s|ting)? .*\bjobs|"
               r"yeni genel mudur|istifa|\batandi|\batama|isten cikar"),
    ("analysts", r"price target|\bupgrad|\bdowngrad|\banalysts?\b|\boverweight|\boutperform|\bunderweight|\bbuy rating|\brating (cut|raised)|"
                 r"wall street (see|expect|think|love)|hedef fiyat|araci kurum|\btavsiye|analist|model portfoy"),
    ("price", r"\b(stock|shares?)\b.*\b(jump|f[ae]ll|drop|ris|rose|rall|surg|s[ia]nk|slid|soar|plung|tumbl|climb|gain|slip)|all-time high|52-week|"
              r"hisse.*(yuksel|dus|rekor|gerile|deger kay)|\btavan|\btaban (oldu|yapti|fiyat)"))]
THEMES = [(k, re.compile(words)) for k, words in (
    ("inflation", r"inflation|consumer prices|\bcpi\b|enflasyon"),
    ("jobs", r"unemploy|\bjobs?\b|jobless|payroll|\bhiring|labou?r market|\bwages?\b|issizlik|asgari ucret"),
    ("trade", r"tariff|\btrade (truce|deal|war|tension|target|deficit|surplus|talk|gap)|\bexports?\b|\bimports?\b|ihracat|ithalat|sanction"),
    ("energy", r"\boil\b|\bgas\b|energy|\bopec|petrol|dogalgaz"),
    ("housing", r"\bhom(e|es)\b|housing|mortgage|konut"),
    ("budget", r"\btax(es)?\b|budget|deficit|\bdebt\b|shutdown|vergi|butce"),
    ("growth", r"\bgdp\b|economic growth|\beconomy (grew|grow|shr)|recession|industrial|manufactur|production|buyume|\bpmi\b"),
    ("money", r"\bdollar\b|\blira|\beuro\b|\byen\b|currenc|\bdolar|\bkur\b"),
    ("shoppers", r"consumer|shopper|retail|spending"))]
SOFT = re.compile(r"\?|should you|\ba buy\b|better buy|stocks? to (buy|watch|own)|top picks?|\bvs\b|\b(could|might|may)\b|here.s|\breasons?\b|\bwhy\b|"
                  r"what to (know|expect)|\bhow (to|many|much|has|raised)\b|what (it|that|this) means|\bthis is\b|\bpotential\b|\bgrades?\b|\branked\b|better \w+ trend|\btop \d+\b|\b\d+ [\w-]+ stocks\b|ne olacak|\bbeklenti|\bbekleniyor|\bmi\b")
REPORTED = re.compile(r"\bresults?\b|\bquarter|\bq[1-4]\b|\bguidance\b|\bearnings (beat|miss|rise|rose|fall|fell|top|report)|\bbeat|\bmiss(es|ed)?\b|\bprofits? (rise|rose|fall|fell|grew|jump|drop|warn|surge)|"
                      r"bilanco|net kar|acikla|ceyrek")          # its results, not just a word about its earnings
ROUTINE_FILING = re.compile(r"\bbonds?\b|\btahvil|\bbono|\bborclanma arac|eurobond|\bdaily\b|transactions$|geri alim(a)? islem|distribution results")
MATTERS = {"results": 3, "deals": 2.5, "dividend": 2.5, "rating": 2.5, "value": 1, "legal": 2, "people": 2, "shares": 2, "analysts": 1, "price": 1}


PAPERS = re.compile(r"reuters|bloomberg|cnbc|wall street journal|\bwsj\b|financial times|associated press|\bap\b|barron|marketwatch|yahoo finance|new york times|\bbbc\b|"
                    r"anadolu|\btrt\b|\bntv\b|ekonomim|dunya|nikkei")
TIPSTERS = re.compile(r"motley fool|seeking alpha|stocks down under|biggo|\bmexc|webull|primexbt|startup fortune|stockstory|zacks|simply wall|trefis|24/7 wall|tikr|gurufocus|insider monkey|financebuzz|barchart|benzinga|stocktwits|tipranks|finans hatti|yatirimx")


def rated(i):
    """The headline with what it is about and how much it matters."""
    text, k = fold(i["t"]), i.get("k")
    about_ = next((e for e, words in (THEMES if k in ("economy", "markets") else EVENTS) if words.search(text)), None) if k not in ("rates", "rules") else k
    w = min(i.get("n", 1) - 1, 4) + (3 if i.get("o") else 0) + (1 if i.get("b") else 0) - (1.5 if SOFT.search(text) else 0)
    w += 1 if PAPERS.search(fold(i["s"])) else -1 if TIPSTERS.search(fold(i["s"])) else 0
    if not k:
        w += MATTERS.get(about_, 0) - (1.5 if about_ == "results" and not REPORTED.search(text) else 0) - (2 if ROUTINE_FILING.search(text) else 0)
    elif k == "rates":
        w -= 2 if re.match(r"[A-Z][\w.]+( [A-Z]\.)?( [A-Z][\w-]+)+: ", i["t"]) else 0          # a speech: "Philip R. Lane: ..."
        w += 1.5 if re.search(r"(rais|hike|cut|hold|held|lower|unchanged|keep)\w*|decision|karar|indir|artir|sabit", text) else 0
    else:
        w += (1 if BIG.search(i["t"]) else 0) - (1 if k == "economy" and i.get("a") == "W" else 0)
        w -= 2 if re.search(r"\b(gune|gunu|haftaya|haftayi) .*(basladi|tamamladi|kapatti)|stock market today|futures (are|rise|fall|slip|little)", text) else 0      # said by the numbers already
    return dict(i, w=w, **({"e": about_} if about_ else {}))


def coloured(i, is_it=None, name=""):
    """The headline with m (from 2 good to -2 bad) and y (why, in a few words) when its words tell."""
    told = mood.tell(i["t"], is_it, name)
    return dict(i, m=told[0], y=told[1]) if told else i


def by_day(items, days, per_day=PER_DAY):
    """Of each of the past seven days the headlines that matter most, and a few of what came before. Latest first."""
    now, groups = time.time(), {}
    today = int(now + 10800) // 86400             # days as they are in Türkiye
    for i in one_each([i for i in items if now - days * 86400 < i["at"] < now + 3600]):
        day = int(i["at"] + 10800) // 86400
        groups.setdefault(day if today - day < WEEK else None, []).append(i)
    out = []
    for day, list_ in groups.items():
        list_.sort(key=lambda i: (-rated(i)["w"], -i["at"]))
        out += list_[:OLDER if day is None else per_day]
    return sorted(out, key=lambda i: -i["at"])


def together(days, per_day=PER_DAY):
    """For kept(): adds the new headlines to the ones read before."""
    def add(old, new):
        have = {i["u"] for i in new}
        return by_day(new + [i for i in old if i["u"] not in have], days, per_day)
    return add


# What papers call a company when it isn't its registered name
NICKNAMES = {
    "GOOGL": "google", "GOOG": "google", "META": "facebook,instagram", "BRK-B": "berkshire,buffett",
    "THYAO": "thy", "BIMAS": "bim", "EREGL": "erdemir", "SISE": "sisecam", "TUPRS": "tupras", "KCHOL": "koc holding",
    "SAHOL": "sabanci holding", "FROTO": "ford otosan", "TOASO": "tofas", "ISCTR": "is bankasi", "AKBNK": "akbank",
    "YKBNK": "yapi kredi", "HALKB": "halkbank", "VAKBN": "vakifbank", "TCELL": "turkcell", "TTKOM": "turk telekom",
    "PGSUS": "pegasus", "ASELS": "aselsan", "KRDMD": "kardemir", "PETKM": "petkim", "ARCLK": "arcelik",
    "GARAN": "garanti bbva,garanti bankasi,garanti hisseleri,garanti hisselerinde", "EKGYO": "emlak konut", "ENKAI": "enka", "HEKTS": "hektas", "MGROS": "migros", "SOKM": "sok market", "TAVHL": "tav",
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
    if own[0] == "garanti":              # an ordinary word too: "guarantee"
        return False
    if own[0] == "target":               # not "price target"
        text = re.sub(r" (price|stock|share|revenue|sales|growth|inflation|takeover|average|its|new|\d+) targets? ", "  ", text)
    if words[0] in ("turk", "turkiye") and len(words) > 1:      # "Türk Hava Yolları": "hava" alone is the weather
        return " %s %s " % (words[0], words[1]) in text
    if len(own[0]) < 4 and len(own) > 1:
        return " %s %s " % (own[0], own[1]) in text
    return " %s " % own[0] in text


# Pages of numbers and chart tips that search results call news
NOT_NEWS = re.compile(r"teknik analiz|al-sat|sirket profili|gecmis fiyat|tarihsel veri|kac lot|fibonacci|\*\*|canli (borsa|grafik)|hisse (senedi )?yorum"
                      r"|(yuklu|net|rekor|yuksek|dev|toplu) (alim|satis)|(alim|satis) hacmi|yogun ilgi|aciga satis|takas orani|ozel emirle|para (giris|cikis)|en fazla (alim|satis|para)|buyuk giris"
                      r"|(hisse|pay)(leri|larin)da (alim|satis)|satis yaparken|topluyor|’(ta|te|da|de) (alim|satis)|yatirim islemleri|islemleri$|yabanci payi|kac puan|(tavan|taban).*lot"
                      r"|hisse senedi (fiyati|grafi)|haberleri ve kap|stock price, news|hisse fiyatlari|temettu (tahmini|verimi|odeme tarihi)")
CLICKBAIT = re.compile(r"no-brainer|unstoppable|prediction:|millionaire|if you.d invested|my honest|jim cramer|before it.s too late|here.s the price i", re.I)
PRESS_RELEASES = ("GlobeNewswire", "TMX Newsfile", "ACCESS Newswire", "PR Newswire", "Business Wire", "Newsfile", "EIN Presswire")


def turkish_company(symbol, name):
    ticker = symbol.split(".")[0]

    def look(words):
        return [i for i in google(words + " when:30d", True)
                if i["s"] != "TradingView" and len(set(re.findall(r"\b[A-ZÇĞİÖŞÜ]{4,6}\b", i["t"]))) < 4
                and not NOT_NEWS.search(fold(i["t"])) and about(i["t"], symbol, name)]
    out = look(ticker)
    if len(out) < 5:                      # the ticker means something else too, or nobody uses it: by name
        called = NICKNAMES.get(ticker, "").split(",")[0] or " ".join((name or "").split()[:2])
        if called:
            out += look('"%s" hisse' % called)
    return by_day(out, 30)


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
    return by_day(named + other[:max(0, 4 - len(named))], 30)


def of_company(symbol, name):
    return turkish_company(symbol, name) if symbol.endswith(".IS") else us_company(symbol, name)


# Banks are also the ones who judge other companies: those headlines are about somebody else
JUDGES = ("JPM", "GS", "MS", "BAC", "C", "WFC", "UBS")
JUDGING = re.compile(r"\b(calls|names|picks?|lowers|raises|upgrades|downgrades|sees|lifts|resets|reiterates|initiates|recommends|research|price target|analysts?|clients)\b", re.I)

# Robots that turn every fund's holdings into a headline
FILINGS = re.compile(r"(position|stake|holdings?|shares|stock) (in|of) .*\b(by|llc|inc|lp|advisors?|management)\b|shares (sold|bought|acquired|purchased) by|"
                     r"\b(acquires|sells|buys|trims|lowers|raises|boosts|cuts|grows|reduces|increases|decreases|takes|has) .*\b(position|holdings?|stake|shares)\b|insider (sold|sells)", re.I)


def money_news(names):
    """What the papers write about US companies' results, dividends, deals and price targets: {symbol: name} -> a function giving the
    headlines of one of them. Yahoo's list is mostly stock tips. One search serves up to four companies, because Google stops
    answering after some fifteen in a row. Turkish companies don't need it: their own search finds these too."""
    found, lock = [], threading.Lock()

    def called(symbol):
        own = [w for w in re.findall(r"[a-z0-9&]+", fold(names[symbol] or "")) if w not in LEGAL]
        return NICKNAMES.get(symbol, "").split(",")[0] or " ".join(own[:2]) or symbol

    def of(symbol):
        with lock:                       # the first one asks for all of them
            if not found:
                try:
                    found.append(google('(%s) stock (earnings OR revenue OR dividend OR acquisition OR "price target") when:%dd' % (
                        " OR ".join('"%s"' % called(s) for s in names), 30 if len(names) == 1 else 14), False))
                except Exception as e:
                    found.append(e)
        if isinstance(found[0], Exception):
            raise found[0]
        return by_day([i for i in found[0] if i["s"] not in ("TradingView", "MarketBeat") and not NOT_NEWS.search(fold(i["t"])) and not CLICKBAIT.search(i["t"])
                       and not FILINGS.search(i["t"]) and about(i["t"], symbol, names[symbol]) and rated(i).get("e")], 30, 5)
    return of


def of_others(conn, symbols):
    """{symbol: this week's headlines} of companies nobody follows here, twice a day at most. All Turkish ones in one Google search."""
    names = {r[0]: r[1] for r in conn.execute("SELECT symbol, name FROM symbols")}
    turkish = sorted(s for s in symbols if s.endswith(".IS"))
    jobs = {"others:" + s: (12 * 3600, lambda s=s: us_company(s, names.get(s)), together(10)) for s in symbols if s not in turkish}

    def search(some):
        found = google("(%s) hisse when:8d" % " OR ".join(s.split(".")[0] for s in some), True)
        return {s: by_day([i for i in found if i["s"] != "TradingView" and len(set(re.findall(r"\b[A-ZÇĞİÖŞÜ]{4,6}\b", i["t"]))) < 4
                           and not NOT_NEWS.search(fold(i["t"])) and about(i["t"], s, names.get(s))], 10) for s in some}
    for n in range(0, len(turkish), 8):
        some = turkish[n:n + 8]
        jobs["others:" + ",".join(s.split(".")[0] for s in some)] = (12 * 3600, lambda some=some: search(some))
    got, _, _ = kept(conn, "others", jobs)
    out = {}
    for k, v in got.items():
        out.update(v if isinstance(v, dict) else {k[7:]: v})
    return {s: [coloured(rated(i), lambda text, s=s: about(text, s, names.get(s)), names.get(s) or "") for i in items] for s, items in out.items()}


def other_ticker(title, symbol):
    """Does it name another share in brackets, like "(CCHGY)", and not this one?"""
    own, named = symbol.split(".")[0], re.findall(r"\((?:[A-Z]+: ?)?([A-Z]{2,5}(?:[.-][A-Z])?)\)", title)
    return bool(named) and not any(n.startswith(own[:4]) or own.startswith(n) for n in named)


def companies(conn, symbols, force=False):
    """{symbol: headlines}, whether some couldn't be renewed, and when they were read. Funds have none."""
    names = {r[0]: r[1] for r in conn.execute("SELECT symbol, name FROM symbols")}
    symbols, jobs = [s for s in symbols if not is_fund(s)], {}
    for s in symbols:
        jobs["news:" + s] = (COMPANY_TTL, lambda s=s: of_company(s, names.get(s)), together(30))
    american = [s for s in symbols if not s.endswith(".IS") and not {"etf", "fund"} & set(fold(names.get(s) or "").split())]
    groups = -(-len(american) // 4)
    for n in range(groups):
        read = money_news({s: names.get(s) for s in american[n::groups]})
        jobs.update({"money:" + s: (MONEY_TTL, lambda s=s, read=read: read(s), together(30, 5)) for s in american[n::groups]})
    got, failed, at = kept(conn, "news" if len(symbols) > 1 else "news:" + "".join(symbols), jobs, force)
    out = {}
    for s in symbols:
        if "news:" + s in got or "money:" + s in got:
            list_ = [rated(i) for i in together(30)(got.get("money:" + s, []), got.get("news:" + s, []))]
            for i in list_:                 # it speaks of this company first, not in passing
                i["w"] += 1 if about(" ".join(i["t"].split()[:4]), s, names.get(s)) else 0
                i["w"] -= 2 if other_ticker(i["t"], s) else 0
            out[s] = [coloured(i, lambda text, s=s: about(text, s, names.get(s)), names.get(s) or "") for i in list_ if not (s in JUDGES and JUDGING.search(i["t"])) and not (s.endswith(".IS") and NOT_NEWS.search(fold(i["t"])))]
    return out, bool(failed), at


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
           if i["s"] not in ("Legal 500", "Quantisnow", "Kalshi News") and not PERSONAL.search(i["t"]) and not NOT_NEWS.search(fold(i["t"])) and re.search(must, i["t"], re.I)]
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
    "US rules": lambda: _search("SEC OR Fed new rule stocks banks when:14d", "rules", False, r"\brules?\b|regulat|requirement|propos|rescind|adopts?\b|surcharge"),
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


def tcmb_inflation():
    """How much prices in Türkiye rose in a year, as the central bank lists it: [month, percent]."""
    page = _get("https://www.tcmb.gov.tr/wps/wcm/connect/EN/TCMB+EN/Main+Menu/Statistics/Inflation+Data/Consumer+Prices").decode("utf-8", "replace")
    rows = []
    for tr in re.findall(r"<tr.*?</tr>", page, re.S):
        m = re.match(r"(\d\d)-(\d{4})\s+(-?[\d.]+)\b", _clean(tr))
        if m and -20 < float(m.group(3)) < 300:
            rows.append(["%s-%s" % (m.group(2), m.group(1)), float(m.group(3))])
    return max(rows)


def ecb_rate():
    text = _get("https://data-api.ecb.europa.eu/service/data/FM/B.U2.EUR.4F.KR.DFR.LEV?lastNObservations=6&format=csvdata").decode()
    return _steps([(r["TIME_PERIOD"], float(r["OBS_VALUE"]), float(r["OBS_VALUE"])) for r in csv.DictReader(io.StringIO(text))])


BANKS = [("US", "United States", "Federal Reserve", fed_rate), ("TR", "Türkiye", "TCMB", tcmb_rate), ("EU", "Euro area", "ECB", ecb_rate)]


def economy(conn, force=False):
    """Interest rates and headlines. Each headline: t(itle), u(rl), s(ource), at, k(ind), a(rea: US, TR, EU or W for the world),
    w (how much it matters), and when they apply m and y (from good to bad news, and why), e (what about), o(fficial), n(umber of papers that told it), b(ig news)."""
    jobs = {"feed:" + k: (FEED_TTL, f, together(45, 20)) for k, f in FEEDS.items()}
    jobs.update({"rate:" + area: (RATE_TTL, f) for area, _, _, f in BANKS})
    got, failed, at = kept(conn, "economy", jobs, force)
    items = []
    every = [i for k, v in got.items() if k.startswith("feed:") for i in v]
    for topic in ("rates", "rules", "economy", "markets"):
        items += by_day([i for i in every if i["k"] == topic], 45 if topic in ("rates", "rules") else WEEK)
    items = [coloured(rated(i)) for i in items]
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
