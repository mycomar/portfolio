"""Company logos, downloaded once per stock and kept in the database as small square pictures.

They come from public collections on GitHub, always from the same fixed version of each. The stock sets (Borsa Istanbul,
NYSE, NASDAQ) are MIT licensed; the last one, for newer US companies, is CC BY-NC-SA. The logos belong to their companies.
Turkish funds have no logo of their own, so they get the sign of the bank or firm that runs them, when it is known.
"""
import base64
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor

from market import fold, is_fund

RAW = "https://raw.githubusercontent.com/"
BIST = RAW + "ahmeterenodaci/Istanbul-Stock-Exchange--BIST--including-symbols-and-logos/556a793ea1dcd3b31129728880b8f8c3077009f1/logos/%s.png"
NYSE = RAW + "ahmeterenodaci/New-York-Stock-Exchange--NYSE--including-Symbols-and-Logos/26a4ced07f7f402a97dee874d32cb2bdb1b806e3/logos/_%s.png"
NASDAQ = RAW + "ahmeterenodaci/Nasdaq-Stock-Exchange-including-Symbols-and-Logos/9d6e5c100d4e2c1f9282e5d5e766361702027e12/logos/_%s.png"
NEWER = RAW + "nvstly/icons/29787df7fa57585e169b11ceceb9c1997d1731fa/ticker_icons/%s.png"

# How a fund's name starts -> the listed company with the same sign
FUND_SIGNS = {
    "İş Portföy": "ISCTR", "Ak Portföy": "AKBNK", "Garanti Portföy": "GARAN", "Garanti Emeklilik": "GARAN",
    "Yapı Kredi Portföy": "YKBNK", "Ziraat Portföy": "ZRGYO", "Vakıf Portföy": "VAKBN", "Halk Portföy": "HALKB",
    "QNB": "QNBFB", "Albaraka Portföy": "ALBRK", "Anadolu Hayat": "ANHYT", "Agesa Hayat": "AGESA",
    "Hedef Portföy": "HDFGS", "A1 Capital Portföy": "A1CAP", "Ünlü Portföy": "UNLU",
}
SIDE = 96                       # about how many pixels a logo needs
MAX_BYTES = 600_000
TRY_AGAIN = 30 * 86400          # when there was no logo, look again after a month
PNG = b"\x89PNG\r\n\x1a\n"


def places(symbol, name=""):
    """Where to look for a symbol's logo, best first."""
    if is_fund(symbol):
        f = fold(name or "")
        return [BIST % s for start, s in FUND_SIGNS.items() if f.startswith(fold(start) + " ")]
    if symbol.endswith(".IS"):
        return [BIST % urllib.parse.quote(symbol[:-3])]
    if "." in symbol or "=" in symbol or "^" in symbol:       # another country's exchange: the same letters are another company
        return []
    dotted = urllib.parse.quote(symbol.replace("-", "."))      # BRK-B is BRK.B there, and BRKB in the last one
    return [NYSE % dotted, NASDAQ % dotted, NEWER % urllib.parse.quote(symbol.replace("-", ""))]


def _get(url):
    """The file, or None when there isn't one. Other problems are raised, so they are tried again next time."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "portfolio-tracker"}), timeout=12) as r:
            data = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    return data if len(data) <= MAX_BYTES and data.startswith((PNG, b"\xff\xd8\xff")) else None


def fetch(symbol, name=""):
    """The logo as a data: address, or "" when there is none."""
    for url in places(symbol, name):
        data = _get(url)
        if data:
            kind = "png" if data.startswith(PNG) else "jpeg"
            if kind == "png":
                try:
                    data = shrink(data)
                except (ValueError, IndexError, KeyError, struct.error, zlib.error):
                    continue                     # a damaged file
            return "data:image/%s;base64,%s" % (kind, base64.b64encode(data).decode())
    return ""


def _pixels(png):
    """(width, height, bytes per pixel, rows) of an ordinary 8-bit PNG, or None for the unusual kinds."""
    w, h, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", png[16:29])
    if depth != 8 or interlace or color not in (2, 3, 6) or not 0 < w * h <= 4_000_000:
        return None
    parts, at = {}, 8
    while at + 8 <= len(png):
        size, name = struct.unpack(">I4s", png[at:at + 8])
        parts[name] = parts.get(name, b"") + png[at + 8:at + 8 + size]
        at += size + 12
    raw = zlib.decompress(parts[b"IDAT"])
    n = {2: 3, 3: 1, 6: 4}[color]
    line, before, rows = w * n, bytearray(w * n), []
    if len(raw) < h * (line + 1):
        raise ValueError("incomplete picture")
    for y in range(h):
        start = y * (line + 1)
        how, row = raw[start], bytearray(raw[start + 1:start + 1 + line])
        if how == 1:
            for i in range(n, line):
                row[i] = (row[i] + row[i - n]) & 255
        elif how == 2:
            row = bytearray((a + b) & 255 for a, b in zip(row, before))
        elif how == 3:
            for i in range(line):
                row[i] = (row[i] + ((row[i - n] if i >= n else 0) + before[i]) // 2) & 255
        elif how == 4:
            for i in range(line):
                a, b, c = (row[i - n], before[i], before[i - n]) if i >= n else (0, before[i], 0)
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(row)
        before = row
    if color == 3:                               # numbered colours -> red, green, blue, opacity
        colors, clear = parts[b"PLTE"], parts.get(b"tRNS", b"")
        table = [colors[i * 3:i * 3 + 3] + bytes([clear[i] if i < len(clear) else 255]) for i in range(len(colors) // 3)]
        rows, n = [b"".join(table[p] for p in row) for row in rows], 4
    return w, h, n, rows


def shrink(png):
    """The same picture at about SIDE pixels, by averaging squares of pixels. Small ones are returned as they are."""
    w, h = struct.unpack(">II", png[16:24])
    k = min(w, h) // SIDE
    pixels = _pixels(png) if k > 1 else None
    if not pixels:
        return png
    w, h, n, rows = pixels
    out, area = [], k * k
    for y in range(h // k):
        block, line = rows[y * k:y * k + k], bytearray()
        for x in range(0, (w // k) * k * n, k * n):
            bits = [b[x:x + k * n] for b in block]
            if n == 3:
                line += bytes((sum(sum(b[c::3]) for b in bits) + area // 2) // area for c in range(3))
            else:                                # see-through pixels must not darken the edge
                opacity = sum(sum(b[3::4]) for b in bits)
                line += bytes((sum(v * a for b in bits for v, a in zip(b[c::4], b[3::4])) + opacity // 2) // opacity if opacity else 0
                              for c in range(3)) + bytes([(opacity + area // 2) // area])
        out.append(line)
    return _write(w // k, h // k, n, out)


def _write(w, h, n, rows):
    packed, before = bytearray(), bytearray(w * n)
    for row in rows:                             # for each line, the form that packs smallest
        left = bytes((v - (row[i - n] if i >= n else 0)) & 255 for i, v in enumerate(row))
        above = bytes((v - b) & 255 for v, b in zip(row, before))
        how, best = min(((0, bytes(row)), (1, left), (2, above)), key=lambda f: sum(min(v, 256 - v) for v in f[1]))
        packed += bytes([how]) + best
        before = row

    def part(name, body):
        return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
    return (PNG + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2 if n == 3 else 6, 0, 0, 0)) +
            part(b"IDAT", zlib.compress(bytes(packed), 9)) + part(b"IEND", b""))


def logos(conn, download=True, more=()):
    """{symbol: picture, or None when it has no logo} for everything held or watched, and for `more`.

    One that couldn't be reached is left out, and tried again the next time."""
    symbols = [r[0] for r in conn.execute("SELECT symbol FROM transactions UNION SELECT symbol FROM watchlist")]
    symbols += [s for s in more if s not in symbols]
    saved = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT symbol, image, fetched_at FROM logos")}
    now = int(time.time())
    names = {r[0]: r[1] for r in conn.execute("SELECT symbol, name FROM symbols")}
    todo = [s for s in symbols if (s not in saved or (not saved[s][0] and now - saved[s][1] > TRY_AGAIN))
            and (not is_fund(s) or names.get(s))]        # a fund is recognised by its name, which comes with its price

    def attempt(s):
        try:
            return fetch(s, names.get(s))
        except Exception:
            return None
    if todo and download:
        with ThreadPoolExecutor(max_workers=4) as ex:
            got = [(s, image, now) for s, image in zip(todo, ex.map(attempt, todo)) if image is not None]
        conn.executemany("INSERT OR REPLACE INTO logos(symbol, image, fetched_at) VALUES(?,?,?)", got)
        conn.commit()
        saved.update({s: (image, at) for s, image, at in got})
    return {s: saved[s][0] or None for s in symbols if s in saved}
