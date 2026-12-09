import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS sections(
    name TEXT PRIMARY KEY,
    description TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS channels(ref TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS catalog(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    section TEXT, subject TEXT, title TEXT,
    item_id INTEGER, added_at INTEGER
);
CREATE TABLE IF NOT EXISTS items(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT, kind TEXT,
    chat_id INTEGER, msg_id INTEGER, via TEXT DEFAULT 'user',
    link TEXT, orig_name TEXT, caption TEXT,
    local_path TEXT, file_hash TEXT, size INTEGER,
    status TEXT DEFAULT 'new',
    section TEXT, subject TEXT, title TEXT, grade TEXT,
    ai_section TEXT, ai_title TEXT,
    final_name TEXT, confidence REAL, reason TEXT,
    attempts INTEGER DEFAULT 0, next_try INTEGER DEFAULT 0, error TEXT,
    created_at INTEGER, updated_at INTEGER, published_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_hash ON items(file_hash);
CREATE TABLE IF NOT EXISTS corrections(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    orig_name TEXT, ai_section TEXT, ai_title TEXT,
    fixed_section TEXT, fixed_title TEXT, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS tasks(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT, due TEXT, remind_at INTEGER DEFAULT 0, reminded INTEGER DEFAULT 0,
    done INTEGER DEFAULT 0, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS chat_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT, text TEXT, summarized INTEGER DEFAULT 0, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS events(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT, text TEXT, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS notes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS lessons(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT DEFAULT 'lesson',      -- lesson | proposal
    topic TEXT, text TEXT,
    source TEXT DEFAULT 'agent',     -- owner | agent | reflection | peer
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS skills(
    name TEXT PRIMARY KEY,
    description TEXT, steps TEXT,
    uses INTEGER DEFAULT 0, updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS peer_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    peer TEXT, direction TEXT, text TEXT, created_at INTEGER
);
"""


def now() -> int:
    return int(time.time())


class DB:
    def __init__(self, path):
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()
            self.item_cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(items)")}
            tcols = {r["name"] for r in self.conn.execute("PRAGMA table_info(tasks)")}
            for col, ddl in (("remind_at", "INTEGER DEFAULT 0"), ("reminded", "INTEGER DEFAULT 0")):
                if col not in tcols:  # ترقية قاعدة قديمة
                    self.conn.execute(f"ALTER TABLE tasks ADD COLUMN {col} {ddl}")
            self.conn.commit()

    # ---------- أساسيات ----------
    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    # ---------- إعدادات ----------
    def get(self, key, default=None):
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return r["value"] if r else default

    def set(self, key, value):
        self.x("INSERT INTO settings(key,value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    # ---------- العناصر ----------
    def add_item(self, **f) -> int:
        f.setdefault("status", "new")
        f["created_at"] = f["updated_at"] = now()
        return self._insert("items", f)

    def _insert(self, table, f):
        cols = ", ".join(f)
        marks = ", ".join("?" for _ in f)
        return self.x(f"INSERT INTO {table}({cols}) VALUES({marks})", tuple(f.values()))

    def update_item(self, item_id, **f):
        bad = set(f) - self.item_cols
        if bad:
            raise ValueError(f"أعمدة غير معروفة: {bad}")
        f["updated_at"] = now()
        sets = ", ".join(f"{k}=?" for k in f)
        self.x(f"UPDATE items SET {sets} WHERE id=?", (*f.values(), item_id))

    def item(self, item_id):
        return self.one("SELECT * FROM items WHERE id=?", (item_id,))

    def next_item(self, status):
        return self.one(
            "SELECT * FROM items WHERE status=? AND next_try<=? ORDER BY id LIMIT 1",
            (status, now()),
        )

    # ---------- الكتالوج والتصحيحات ----------
    def add_catalog(self, section, subject, title, item_id=None):
        self.x("INSERT INTO catalog(section,subject,title,item_id,added_at) VALUES(?,?,?,?,?)",
               (section, subject, title, item_id, now()))

    def add_correction(self, orig_name, ai_section, ai_title, fixed_section, fixed_title):
        self.x("INSERT INTO corrections(orig_name,ai_section,ai_title,fixed_section,fixed_title,created_at)"
               " VALUES(?,?,?,?,?,?)",
               (orig_name, ai_section, ai_title, fixed_section, fixed_title, now()))

    # ---------- سجل الأحداث (وعي الـ Agent بنفسه) ----------
    def log_event(self, kind, text):
        self.x("INSERT INTO events(kind,text,created_at) VALUES(?,?,?)", (kind, str(text)[:300], now()))
        self.x("DELETE FROM events WHERE id < (SELECT MAX(id) FROM events) - 500")
