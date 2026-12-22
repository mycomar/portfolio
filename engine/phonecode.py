"""What the Mac hands over for the iPhone version: a key, and the holdings packed into one line of text.

The packed text is pasted into a GitHub Actions *secret* (private, never shown again by GitHub).
The key is typed once on the iPhone. Only a file encrypted with that key is ever public.
"""
import base64
import gzip
import hashlib
import json
import secrets

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # no I, L, O, U: easy to read and type
KEY_CHARS = 25                                   # 32^25 = 125 bits, far too many to guess
PREFIX = "PT1."
EDIT_PREFIX = "PTE1."                            # one change made on the iPhone, encrypted with the key
TXN_FIELDS = ["id", "account_id", "symbol", "type", "date", "shares", "price", "fees", "amount", "split_adjusted"]


def new_key():
    s = "".join(secrets.choice(ALPHABET) for _ in range(KEY_CHARS))
    return "-".join(s[i:i + 5] for i in range(0, KEY_CHARS, 5))


def normalize_key(text):
    s = str(text or "").upper().replace("O", "0").replace("I", "1").replace("L", "1")
    return "".join(c for c in s if c in ALPHABET)


def aes_key(key):
    """The 256-bit encryption key. The phone derives the same one (phone/phone.js)."""
    return hashlib.sha256(("portfolio-phone-1|" + normalize_key(key)).encode()).digest()


def holdings(conn):
    """Everything the phone needs. Notes are left out: they stay on the Mac."""
    return {
        "accounts": [{k: r[k] for k in ("id", "name", "broker", "market")}
                     for r in conn.execute("SELECT * FROM accounts ORDER BY id")],
        "transactions": [{k: r[k] for k in TXN_FIELDS} for r in conn.execute("SELECT * FROM transactions ORDER BY id")],
        "watchlist": [{k: r[k] for k in ("symbol", "added_at", "added_price")}
                      for r in conn.execute("SELECT * FROM watchlist ORDER BY symbol")],
    }


def fingerprint(h):
    """Changes whenever the holdings change, so the Mac app knows when the phone is out of date."""
    return hashlib.sha256(json.dumps(h, sort_keys=True).encode()).hexdigest()


def pack(h, key, sent_at, merged=()):
    """`merged`: ids of the iPhone changes these holdings already include, so they aren't made twice."""
    raw = json.dumps(dict(h, key=normalize_key(key), sent_at=sent_at, merged=list(merged)), separators=(",", ":")).encode()
    return PREFIX + base64.urlsafe_b64encode(gzip.compress(raw, 9)).decode()


def unpack(text):
    text = "".join(str(text or "").split())
    if not text.startswith(PREFIX):
        raise ValueError("not a Portfolio Tracker code")
    d = json.loads(gzip.decompress(base64.urlsafe_b64decode(text[len(PREFIX):])))
    if len(normalize_key(d.get("key"))) != KEY_CHARS:
        raise ValueError("no key")
    return d
