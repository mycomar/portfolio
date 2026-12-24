"""SQLite storage: schema and connection helper."""
import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    broker      TEXT NOT NULL DEFAULT '',
    market      TEXT NOT NULL DEFAULT 'US',   -- 'US' or 'BIST': used to complete symbols (THYAO -> THYAO.IS, fund TI2 -> TI2.FON)
    notes       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS transactions (
    id              INTEGER PRIMARY KEY,
    account_id      INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    symbol          TEXT NOT NULL,                 -- AAPL, THYAO.IS, or TI2.FON for a fund
    type            TEXT NOT NULL CHECK (type IN ('BUY', 'SELL', 'DIVIDEND')),
    date            TEXT NOT NULL,                 -- YYYY-MM-DD
    shares          REAL NOT NULL DEFAULT 0,       -- BUY/SELL: number of shares on the trade date
    price           REAL NOT NULL DEFAULT 0,       -- BUY/SELL: price per share, in the stock's currency
    fees            REAL NOT NULL DEFAULT 0,       -- commission + taxes, in the stock's currency
    amount          REAL NOT NULL DEFAULT 0,       -- DIVIDEND: net cash received, in the stock's currency
    split_adjusted  INTEGER NOT NULL DEFAULT 0,    -- 1 = shares/price already reflect splits after the trade date
    notes           TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_txn_account ON transactions(account_id);
CREATE INDEX IF NOT EXISTS idx_txn_symbol ON transactions(symbol);

CREATE TABLE IF NOT EXISTS watchlist (
    symbol       TEXT PRIMARY KEY,              -- AAPL, THYAO.IS or TI2.FON
    added_at     TEXT NOT NULL,                 -- YYYY-MM-DD
    added_price  REAL,                          -- price when added, for "since added"
    notes        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

-- Changes made on the iPhone that are already in the tables above
CREATE TABLE IF NOT EXISTS phone_edits (
    id          TEXT PRIMARY KEY,
    made_at     TEXT NOT NULL,
    applied_at  TEXT NOT NULL,
    label       TEXT NOT NULL
);

-- Market data cache (safe to delete; it is re-downloaded)
CREATE TABLE IF NOT EXISTS symbols (
    symbol      TEXT PRIMARY KEY,
    name        TEXT,
    currency    TEXT,
    exchange    TEXT,
    price       REAL,
    prev_close  REAL,
    quote_time  INTEGER,
    fetched_at  INTEGER
);
CREATE TABLE IF NOT EXISTS funds (       -- every Turkish fund, for searching by name
    code  TEXT PRIMARY KEY,
    name  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS logos (
    symbol      TEXT PRIMARY KEY,
    image       TEXT NOT NULL,       -- data:image/png;base64,... or '' when there is none
    fetched_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS reports (     -- news, company figures and interest rates, as last read
    key         TEXT PRIMARY KEY,        -- news:AAPL, figures:AAPL, feed:TCMB, rate:US
    body        TEXT NOT NULL,           -- JSON
    fetched_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
    symbol  TEXT NOT NULL,
    date    TEXT NOT NULL,
    close   REAL NOT NULL,
    PRIMARY KEY (symbol, date)
);
CREATE TABLE IF NOT EXISTS history_meta (
    symbol      TEXT PRIMARY KEY,
    start_date  TEXT NOT NULL,
    fetched_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS splits (
    symbol  TEXT NOT NULL,
    date    TEXT NOT NULL,
    ratio   REAL NOT NULL,           -- new shares per old share, e.g. 2.0 for a 2:1 split / 100% bonus issue
    PRIMARY KEY (symbol, date)
);
"""


class Store:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        conn = self.connect()
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.commit()
        conn.close()

    def connect(self):
        conn = sqlite3.connect(self.path, timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn
