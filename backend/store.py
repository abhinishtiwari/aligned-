"""Database layer. Local SQLite in DATA_DIR by default (ignored by git); Turso or TiDB Cloud when configured (TiDB wins).
SQLite: one short connection per call, closed every time (Windows file locks)."""
from __future__ import annotations

import decimal
import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

import base64
import urllib.error
import urllib.request
from urllib.parse import urlsplit

_lock = threading.Lock()
_path: Path | None = None
_turso_url: str = ""
_turso_token: str = ""

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  name TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT '',
  pw_salt BLOB NOT NULL,
  pw_hash BLOB NOT NULL,
  pro_until INTEGER NOT NULL DEFAULT 0,
  plan TEXT NOT NULL DEFAULT 'free',
  checks_used INTEGER NOT NULL DEFAULT 0,
  check_limit INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reports(
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL DEFAULT '',
  company TEXT NOT NULL DEFAULT '',
  score INTEGER,
  grade TEXT,
  data_json TEXT NOT NULL,
  edits_json TEXT NOT NULL DEFAULT '{}',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS reports_by_user ON reports(user_id, created_at DESC);
CREATE TABLE IF NOT EXISTS profiles(
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  src_hash TEXT NOT NULL,
  data_json TEXT NOT NULL,
  target_json TEXT NOT NULL DEFAULT '{}',
  questions_json TEXT NOT NULL DEFAULT '[]',
  answers_json TEXT NOT NULL DEFAULT '{}',
  confirmed INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS profiles_by_user ON profiles(user_id, src_hash);
CREATE TABLE IF NOT EXISTS progress(
  report_id TEXT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL,
  skill TEXT NOT NULL,
  done INTEGER NOT NULL DEFAULT 0,
  proof TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL,
  PRIMARY KEY(report_id, skill));
CREATE TABLE IF NOT EXISTS readiness(
  report_id TEXT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
  at INTEGER NOT NULL,
  score INTEGER NOT NULL,
  demonstrated INTEGER NOT NULL DEFAULT 0,
  total INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS readiness_by_report ON readiness(report_id, at);
CREATE TABLE IF NOT EXISTS quizzes(
  id TEXT PRIMARY KEY,
  report_id TEXT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  skill TEXT NOT NULL,
  data_json TEXT NOT NULL,
  n_right INTEGER,
  total INTEGER,
  passed INTEGER,
  created_at INTEGER NOT NULL,
  done_at INTEGER);
CREATE INDEX IF NOT EXISTS quizzes_by_report ON quizzes(report_id, skill);
CREATE TABLE IF NOT EXISTS help_requests(
  report_id TEXT PRIMARY KEY REFERENCES reports(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  wants TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  preferred TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'new',
  created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS usage_daily(
  user_id INTEGER NOT NULL,
  day TEXT NOT NULL,
  checks INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(user_id, day));
"""


def _encode_arg(val) -> dict:
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "integer", "value": "1" if val else "0"}
    if isinstance(val, int):
        return {"type": "integer", "value": str(val)}
    if isinstance(val, float):
        return {"type": "float", "value": val}
    if isinstance(val, (bytes, bytearray, memoryview)):
        return {"type": "blob", "base64": base64.b64encode(bytes(val)).decode("ascii")}
    return {"type": "text", "value": str(val)}


def _decode_cell(cell: dict | None):
    if not cell:
        return None
    kind = cell.get("type")
    if kind == "null":
        return None
    if kind == "integer":
        return int(cell["value"])
    if kind == "float":
        return float(cell["value"])
    if kind == "text":
        return str(cell["value"])
    if kind == "blob":
        return base64.b64decode(cell["base64"])
    return cell.get("value")


def _split_sql(script: str) -> list[str]:
    stmts = []
    for part in script.split(";"):
        cleaned = "\n".join(
            line for line in part.splitlines()
            if line.strip() and not line.lstrip().startswith("--")
        ).strip()
        if cleaned:
            stmts.append(cleaned)
    return stmts


class _Row:
    __slots__ = ("_cols", "_vals", "_map")

    def __init__(self, cols: list[str], vals: list):
        self._cols = tuple(cols)
        self._vals = tuple(vals)
        self._map = dict(zip(cols, vals))

    def keys(self) -> tuple[str, ...]:
        return self._cols

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._vals[key]
        return self._map[key]

    def __len__(self) -> int:
        return len(self._vals)

    def __iter__(self):
        return iter(self._vals)

    def __contains__(self, key) -> bool:
        return key in self._map


class _TursoCursor:
    def __init__(self, result: dict):
        cols = [c.get("name", "") for c in result.get("cols") or ()]
        self._rows = [_Row(cols, [_decode_cell(cell) for cell in raw_row]) for raw_row in (result.get("rows") or ())]
        self._pos = 0
        self.rowcount = int(result.get("affected_row_count") or 0)
        lr = result.get("last_insert_rowid")
        self.lastrowid = int(lr) if lr is not None else None

    def fetchone(self) -> _Row | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[_Row]:
        out = self._rows[self._pos:]
        self._pos = len(self._rows)
        return out


class _TursoConn:
    def __init__(self, base_url: str, token: str):
        self._url = base_url.rstrip("/")
        self._token = token
        self._baton: str | None = None
        self._started = False
        self._in_tx = False

    def __enter__(self) -> _TursoConn:
        return self

    def _pipeline(self, requests: list[dict]) -> list[dict]:
        payload: dict = {"requests": requests}
        if self._baton:
            payload["baton"] = self._baton
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        req = urllib.request.Request(f"{self._url}/v2/pipeline", data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise sqlite3.OperationalError(f"Turso HTTP {exc.code}: {detail}") from exc
        except OSError as exc:
            raise sqlite3.OperationalError(f"Turso request failed: {exc}") from exc
        if data.get("base_url"):
            self._url = str(data["base_url"]).rstrip("/")
        if "baton" in data:
            self._baton = data["baton"]
        results = data.get("results") or []
        for item in results:
            if item.get("type") == "error":
                err = item.get("error") or {}
                msg = str(err.get("message") or "Turso error")
                code = str(err.get("code") or "")
                upper = f"{code} {msg}".upper()
                if "CONSTRAINT" in upper or "UNIQUE" in upper:
                    raise sqlite3.IntegrityError(msg)
                raise sqlite3.OperationalError(msg)
        return results

    def execute(self, sql: str, params=()) -> _TursoCursor:
        stmt: dict = {"sql": sql}
        if isinstance(params, dict):
            stmt["named_args"] = [{"name": str(k), "value": _encode_arg(v)} for k, v in params.items()]
        elif params:
            stmt["args"] = [_encode_arg(v) for v in params]

        reqs: list[dict] = []
        if not self._started:
            reqs.append({"type": "execute", "stmt": {"sql": "PRAGMA foreign_keys=ON"}})
            if not sql.lstrip().upper().startswith(("PRAGMA", "VACUUM")):
                reqs.append({"type": "execute", "stmt": {"sql": "BEGIN"}})
                self._in_tx = True
            self._started = True
        elif not self._in_tx and not sql.lstrip().upper().startswith(("SELECT", "PRAGMA", "VACUUM")):
            reqs.append({"type": "execute", "stmt": {"sql": "BEGIN"}})
            self._in_tx = True

        reqs.append({"type": "execute", "stmt": stmt})
        results = self._pipeline(reqs)
        res = (results[-1].get("response") or {}).get("result") or {}
        return _TursoCursor(res)

    def executescript(self, script: str) -> None:
        stmts = _split_sql(script)
        if not stmts:
            return
        reqs: list[dict] = []
        if not self._started:
            reqs.append({"type": "execute", "stmt": {"sql": "PRAGMA foreign_keys=ON"}})
            self._started = True
        reqs.extend({"type": "execute", "stmt": {"sql": s}} for s in stmts)
        self._pipeline(reqs)

    def __exit__(self, exc_type, *_):
        if not self._baton:
            return
        reqs: list[dict] = []
        if self._in_tx:
            reqs.append({"type": "execute", "stmt": {"sql": "ROLLBACK" if exc_type else "COMMIT"}})
        reqs.append({"type": "close"})
        try:
            self._pipeline(reqs)
        except Exception:
            if not exc_type:
                raise
        finally:
            self._baton = None
            self._in_tx = False


# ---------------------------------------------------------------- TiDB Cloud (MySQL protocol, PyMySQL)
# The rest of this file is written in SQLite SQL. _TidbConn translates each statement on the way out, so one set of
# queries serves SQLite (local), Turso and TiDB. The tables are created from the MySQL-flavoured TIDB_SCHEMA below.
_tidb: dict = {}
_tl = threading.local()
_IDLE_PING = 60   # seconds a pooled connection may sit idle before it is checked again

TIDB_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users(
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  email VARCHAR(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NOT NULL,
  name VARCHAR(255) NOT NULL,
  role VARCHAR(255) NOT NULL DEFAULT '',
  pw_salt BLOB NOT NULL,
  pw_hash BLOB NOT NULL,
  pro_until BIGINT NOT NULL DEFAULT 0,
  plan VARCHAR(32) NOT NULL DEFAULT 'free',
  checks_used INT NOT NULL DEFAULT 0,
  check_limit INT NOT NULL DEFAULT 1,
  created_at BIGINT NOT NULL,
  UNIQUE KEY users_email (email))""",
    """CREATE TABLE IF NOT EXISTS sessions(
  token_hash VARCHAR(128) NOT NULL PRIMARY KEY,
  user_id BIGINT NOT NULL,
  created_at BIGINT NOT NULL,
  expires_at BIGINT NOT NULL,
  KEY sessions_by_user (user_id),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS reports(
  id VARCHAR(64) NOT NULL PRIMARY KEY,
  user_id BIGINT NOT NULL,
  role VARCHAR(255) NOT NULL DEFAULT '',
  company VARCHAR(255) NOT NULL DEFAULT '',
  score INT NULL,
  grade VARCHAR(16) NULL,
  data_json LONGTEXT NOT NULL,
  edits_json LONGTEXT NULL,
  created_at BIGINT NOT NULL,
  updated_at BIGINT NOT NULL,
  expires_at BIGINT NOT NULL,
  KEY reports_by_user (user_id, created_at),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS profiles(
  id VARCHAR(64) NOT NULL PRIMARY KEY,
  user_id BIGINT NOT NULL,
  src_hash VARCHAR(128) NOT NULL,
  data_json LONGTEXT NOT NULL,
  target_json LONGTEXT NULL,
  questions_json LONGTEXT NULL,
  answers_json LONGTEXT NULL,
  confirmed TINYINT NOT NULL DEFAULT 0,
  created_at BIGINT NOT NULL,
  updated_at BIGINT NOT NULL,
  expires_at BIGINT NOT NULL,
  KEY profiles_by_user (user_id, src_hash),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS progress(
  report_id VARCHAR(64) NOT NULL,
  user_id BIGINT NOT NULL,
  skill VARCHAR(255) NOT NULL,
  done TINYINT NOT NULL DEFAULT 0,
  proof VARCHAR(1000) NOT NULL DEFAULT '',
  updated_at BIGINT NOT NULL,
  PRIMARY KEY (report_id, skill),
  FOREIGN KEY (report_id) REFERENCES reports(id) ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS readiness(
  seq BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  report_id VARCHAR(64) NOT NULL,
  `at` BIGINT NOT NULL,
  score INT NOT NULL,
  demonstrated INT NOT NULL DEFAULT 0,
  total INT NOT NULL DEFAULT 0,
  KEY readiness_by_report (report_id, `at`),
  FOREIGN KEY (report_id) REFERENCES reports(id) ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS quizzes(
  id VARCHAR(64) NOT NULL PRIMARY KEY,
  report_id VARCHAR(64) NOT NULL,
  user_id BIGINT NOT NULL,
  skill VARCHAR(255) NOT NULL,
  data_json LONGTEXT NOT NULL,
  n_right INT NULL,
  total INT NULL,
  passed TINYINT NULL,
  created_at BIGINT NOT NULL,
  done_at BIGINT NULL,
  KEY quizzes_by_report (report_id, skill),
  FOREIGN KEY (report_id) REFERENCES reports(id) ON DELETE CASCADE,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS help_requests(
  report_id VARCHAR(64) NOT NULL PRIMARY KEY,
  user_id BIGINT NOT NULL,
  wants VARCHAR(500) NOT NULL,
  note VARCHAR(4000) NOT NULL DEFAULT '',
  preferred VARCHAR(500) NOT NULL DEFAULT '',
  role VARCHAR(255) NOT NULL DEFAULT '',
  status VARCHAR(32) NOT NULL DEFAULT 'new',
  created_at BIGINT NOT NULL,
  FOREIGN KEY (report_id) REFERENCES reports(id) ON DELETE CASCADE,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS usage_daily(
  user_id BIGINT NOT NULL,
  day VARCHAR(10) NOT NULL,
  checks INT NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, day))""",
]


def _to_mysql(sql: str) -> str:
    """SQLite SQL used in this file -> MySQL/TiDB SQL. Only the forms this file really uses."""
    s = sql.replace("%", "%%").replace("?", "%s")
    s = re.sub(r"ON CONFLICT\s*\([^)]*\)\s*DO UPDATE SET", "ON DUPLICATE KEY UPDATE", s, flags=re.I)
    s = re.sub(r"\bexcluded\.(\w+)", r"VALUES(\1)", s, flags=re.I)
    s = re.sub(r"\bMAX\(", "GREATEST(", s)          # this file only uses MAX(a, b) as a two-value maximum
    s = re.sub(r"\browid\b", "seq", s)              # readiness has an auto id called seq
    s = re.sub(r"(?<![\w`])at(?![\w`])", "`at`", s)  # `at` is a column name in readiness
    return s


def _plain(v):
    if isinstance(v, decimal.Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


class _TidbCursor:
    def __init__(self, cur=None):
        self._rows, self._pos, self.rowcount, self.lastrowid = [], 0, 0, None
        if cur is not None:
            self.rowcount = max(0, int(cur.rowcount or 0))
            self.lastrowid = cur.lastrowid or None
            if cur.description:
                cols = [d[0] for d in cur.description]
                self._rows = [_Row(cols, [_plain(x) for x in r]) for r in cur.fetchall()]

    def fetchone(self):
        if self._pos >= len(self._rows):
            return None
        self._pos += 1
        return self._rows[self._pos - 1]

    def fetchall(self):
        out = self._rows[self._pos:]
        self._pos = len(self._rows)
        return out


def _tidb_connect():
    import pymysql
    from pymysql.constants import CLIENT
    kw = dict(host=_tidb["host"], port=int(_tidb.get("port") or 4000), user=_tidb["user"], password=_tidb["password"],
              database=_tidb.get("database") or "aligned", charset="utf8mb4", autocommit=False,
              connect_timeout=10, read_timeout=30, write_timeout=30, client_flag=CLIENT.FOUND_ROWS)
    if _tidb.get("ca"):
        kw.update(ssl_ca=_tidb["ca"], ssl_verify_cert=True, ssl_verify_identity=True)
    else:
        kw.update(ssl={}, ssl_verify_identity=True)     # TiDB Cloud needs TLS; no CA file = the system's CA list
    return pymysql.connect(**kw)


class _TidbConn:
    """One thread keeps one pooled connection. Every 'with' is one transaction (commit on success, rollback on error)."""

    def __enter__(self) -> _TidbConn:
        self._n = 0
        con = getattr(_tl, "con", None)
        if con is not None and time.time() - getattr(_tl, "used", 0) > _IDLE_PING:
            try:
                con.ping(reconnect=True)
            except Exception:
                con = None
        if con is None:
            con = self._open()
        self.con = con
        return self

    def _open(self):
        import pymysql
        try:
            con = _tidb_connect()
        except pymysql.err.MySQLError as exc:
            raise sqlite3.OperationalError(f"TiDB connection failed: {exc}") from exc
        _tl.con = con
        return con

    def _run(self, sql: str, params):
        import pymysql
        cur = self.con.cursor()
        try:
            cur.execute(sql, tuple(params) if params else None)
        except pymysql.err.IntegrityError as exc:
            raise sqlite3.IntegrityError(str(exc)) from exc
        except pymysql.err.OperationalError as exc:
            if self._n == 0 and exc.args and exc.args[0] in (2006, 2013, 2003):   # the pooled connection had gone away
                self.con = self._open()
                cur = self.con.cursor()
                try:
                    cur.execute(sql, tuple(params) if params else None)
                except pymysql.err.MySQLError as exc2:
                    raise sqlite3.OperationalError(str(exc2)) from exc2
            else:
                raise sqlite3.OperationalError(str(exc)) from exc
        except pymysql.err.MySQLError as exc:
            raise sqlite3.OperationalError(str(exc)) from exc
        return cur

    def execute(self, sql: str, params=()) -> _TidbCursor:
        if sql.lstrip().upper().startswith(("PRAGMA", "VACUUM")):
            return _TidbCursor()
        cur = self._run(_to_mysql(sql), params)
        self._n += 1
        return _TidbCursor(cur)

    def executescript(self, script) -> None:
        for stmt in (script if isinstance(script, list) else _split_sql(script)):
            self.execute(stmt)

    def __exit__(self, exc_type, *_):
        _tl.used = time.time()
        try:
            self.con.rollback() if exc_type else self.con.commit()
        except Exception:
            _tl.con = None
            try:
                self.con.close()
            except Exception:
                pass
            if not exc_type:
                raise


class _Conn:
    def __enter__(self) -> sqlite3.Connection:
        if _path is None:
            raise RuntimeError("store.init() was not called")
        self.con = sqlite3.connect(_path, timeout=10)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA foreign_keys=ON")
        return self.con

    def __exit__(self, exc_type, *_):
        try:
            self.con.rollback() if exc_type else self.con.commit()
        finally:
            self.con.close()


def db() -> _Conn | _TursoConn | _TidbConn:
    if _tidb.get("host"):
        return _TidbConn()
    if _turso_url:
        return _TursoConn(_turso_url, _turso_token)
    return _Conn()


def db_label() -> str:
    if _tidb.get("host"):
        return f"TiDB ({_tidb['host']})"
    if _turso_url:
        return f"Turso ({urlsplit(_turso_url).netloc})"
    return str(_path) if _path else "uninitialized"


def init(data_dir: Path, turso_url: str = "", turso_token: str = "", tidb: dict | None = None) -> Path | str:
    """tidb = {host, port, user, password, database, ca}; when it has a host, TiDB is used and the other two are ignored."""
    global _path, _turso_url, _turso_token, _tidb
    _tidb = dict(tidb) if tidb and tidb.get("host") else {}
    _tl.con = None
    _turso_url = turso_url.strip().rstrip("/")
    _turso_token = turso_token.strip()
    if _tidb:
        _path = None
        with _lock, db() as con:
            con.executescript(TIDB_SCHEMA)
        return db_label()
    if _turso_url:
        _path = None
    else:
        data_dir.mkdir(parents=True, exist_ok=True)
        _path = data_dir / "aligned.db"
    with _lock, db() as con:
        if not _turso_url:
            con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        cols = {r["name"] for r in con.execute("PRAGMA table_info(users)").fetchall()}
        migrated_credits = False
        if "plan" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN plan TEXT NOT NULL DEFAULT 'free'")
        if "checks_used" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN checks_used INTEGER NOT NULL DEFAULT 0")
            migrated_credits = True
        if "check_limit" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN check_limit INTEGER NOT NULL DEFAULT 1")
            migrated_credits = True
        if migrated_credits:
            con.execute("UPDATE users SET checks_used=(SELECT COUNT(*) FROM reports WHERE reports.user_id=users.id)")
            con.execute("UPDATE users SET plan='pro', check_limit=MAX(15, checks_used + 15) WHERE pro_until>?", (now(),))
    return db_label() if _turso_url else _path


def now() -> int:
    return int(time.time())


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


# ---------------------------------------------------------------- users
def _user(row) -> dict:
    keys = row.keys()
    return {"id": row["id"], "email": row["email"], "name": row["name"], "role": row["role"],
            "proUntil": row["pro_until"], "plan": row["plan"] if "plan" in keys else "free",
            "checksUsed": row["checks_used"] if "checks_used" in keys else 0,
            "checkLimit": row["check_limit"] if "check_limit" in keys else 1,
            "createdAt": row["created_at"]}


def create_user(email: str, name: str, role: str, salt: bytes, pw_hash: bytes, check_limit: int = 1) -> dict:
    try:
        with _lock, db() as con:
            cur = con.execute("INSERT INTO users(email,name,role,pw_salt,pw_hash,plan,checks_used,check_limit,created_at) VALUES(?,?,?,?,?,'free',0,?,?)",
                              (email, name, role, salt, pw_hash, max(1, int(check_limit or 1)), now()))
            row = con.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
            return _user(row)
    except sqlite3.IntegrityError:
        raise ValueError("exists")


def user_secret(email: str):
    with db() as con:
        row = con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    return (_user(row), bytes(row["pw_salt"]), bytes(row["pw_hash"])) if row else None


def get_user(user_id: int):
    with db() as con:
        row = con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return _user(row) if row else None


def update_user(user_id: int, name: str, role: str) -> dict:
    with _lock, db() as con:
        con.execute("UPDATE users SET name=?, role=? WHERE id=?", (name, role, user_id))
    return get_user(user_id)


def set_password(user_id: int, salt: bytes, pw_hash: bytes) -> None:
    with _lock, db() as con:
        con.execute("UPDATE users SET pw_salt=?, pw_hash=? WHERE id=?", (salt, pw_hash, user_id))


def set_pro_until(user_id: int, until: int) -> None:
    activate_plan(user_id, "pro", 15, until)


def activate_plan(user_id: int, plan: str, add_credits: int, until: int) -> None:
    """Upgrades an account plan ('paid' / 'pro'), extends access duration, and tops up resume credits."""
    clean_plan = "pro" if str(plan).lower() == "pro" else "paid"
    credits = max(1, int(add_credits or 0))
    t = now()
    with _lock, db() as con:
        row = con.execute("SELECT plan, pro_until, checks_used, check_limit FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            return
        cur_plan = row["plan"] or "free"
        # Keep 'pro' if currently active and caller tries redeeming a lower pack
        next_plan = "pro" if (clean_plan == "pro" or (cur_plan == "pro" and row["pro_until"] > t)) else "paid"
        next_limit = max(int(row["check_limit"] or 0), int(row["checks_used"] or 0)) + credits
        con.execute("UPDATE users SET plan=?, pro_until=MAX(pro_until, ?), check_limit=? WHERE id=?",
                    (next_plan, until, next_limit, user_id))


def delete_user(user_id: int) -> None:
    with _lock, db() as con:
        con.execute("DELETE FROM usage_daily WHERE user_id=?", (user_id,))
        con.execute("DELETE FROM users WHERE id=?", (user_id,))  # sessions + reports cascade


# ---------------------------------------------------------------- sessions (only a hash of the token is stored)
def add_session(token_hash: str, user_id: int, days: int) -> int:
    exp = now() + days * 86400
    with _lock, db() as con:
        con.execute("DELETE FROM sessions WHERE expires_at < ?", (now(),))
        con.execute("INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                    (token_hash, user_id, now(), exp))
    return exp


def session_user(token_hash: str):
    with db() as con:
        row = con.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
                          "WHERE s.token_hash=? AND s.expires_at>?", (token_hash, now())).fetchone()
    return _user(row) if row else None


def delete_session(token_hash: str) -> None:
    with _lock, db() as con:
        con.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))


def delete_other_sessions(user_id: int, keep_hash: str) -> None:
    with _lock, db() as con:
        con.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (user_id, keep_hash))


# ---------------------------------------------------------------- reports
def save_report(user_id: int, data: dict, retention_days: int) -> str:
    rid = secrets.token_urlsafe(9)
    t = now()
    sc = data.get("score") or {}  # pipeline.assemble writes data["score"] = {"overall", "grade": {"letter", ...}, ...}
    with _lock, db() as con:
        con.execute("INSERT INTO reports(id,user_id,role,company,score,grade,data_json,created_at,updated_at,expires_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (rid, user_id, str(data.get("targetRole") or "")[:200], str(data.get("company") or "")[:200],
                     sc.get("overall"), (sc.get("grade") or {}).get("letter"),
                     json.dumps(data, ensure_ascii=False, separators=(",", ":")), t, t, t + retention_days * 86400))
    return rid


def list_reports(user_id: int) -> list:
    with db() as con:
        rows = con.execute("SELECT id,role,company,score,grade,created_at,updated_at,expires_at FROM reports "
                           "WHERE user_id=? AND expires_at>? ORDER BY created_at DESC LIMIT 300", (user_id, now())).fetchall()
    return [{"id": r["id"], "role": r["role"], "company": r["company"], "score": r["score"], "grade": r["grade"],
             "createdAt": r["created_at"], "updatedAt": r["updated_at"], "expiresAt": r["expires_at"]} for r in rows]


def list_resumes(user_id: int) -> list:
    """My Resumes: each saved resume with what the list needs (which uploaded resume it came from, template, saved versions)."""
    with db() as con:
        rows = con.execute("SELECT id,role,company,score,grade,created_at,updated_at,expires_at,data_json,edits_json FROM reports "
                           "WHERE user_id=? AND expires_at>? ORDER BY updated_at DESC LIMIT 300", (user_id, now())).fetchall()
    out = []
    for r in rows:
        try:
            data, edits = json.loads(r["data_json"]), json.loads(r["edits_json"] or "{}")
        except ValueError:
            continue
        dream = edits.get("dream") if isinstance(edits.get("dream"), dict) else None
        res = data.get("resume") or {}
        out.append({"id": r["id"], "role": r["role"], "company": r["company"], "score": r["score"], "grade": r["grade"],
                    "createdAt": r["created_at"], "updatedAt": r["updated_at"], "expiresAt": r["expires_at"],
                    "profileId": data.get("profileId", ""), "name": (dream or res).get("name") or res.get("name", ""),
                    "title": (dream or {}).get("title") or res.get("title", ""), "template": edits.get("template") or "aurora",
                    "hasDream": bool(dream), "source": res.get("title") or "",
                    "versions": [{"id": v.get("id"), "name": v.get("name"), "at": v.get("at")} for v in edits.get("versions") or [] if isinstance(v, dict)]})
    return out


def get_report(user_id: int, rid: str):
    with db() as con:
        row = con.execute("SELECT * FROM reports WHERE id=? AND user_id=? AND expires_at>?", (rid, user_id, now())).fetchone()
    if not row:
        return None
    return {"id": row["id"], "data": json.loads(row["data_json"]), "edits": json.loads(row["edits_json"] or "{}"),
            "createdAt": row["created_at"], "updatedAt": row["updated_at"], "expiresAt": row["expires_at"]}


def update_report_data(user_id: int, rid: str, data: dict) -> bool:
    with _lock, db() as con:
        return con.execute("UPDATE reports SET data_json=?, updated_at=? WHERE id=? AND user_id=?",
                           (json.dumps(data, ensure_ascii=False, separators=(",", ":")), now(), rid, user_id)).rowcount > 0


def save_edits(user_id: int, rid: str, edits: dict, score=None, grade: str | None = None) -> bool:
    t = now()
    payload = json.dumps(edits, ensure_ascii=False, separators=(",", ":"))
    with _lock, db() as con:
        if score is not None:
            return con.execute(
                "UPDATE reports SET edits_json=?, score=?, grade=COALESCE(?, grade), updated_at=? WHERE id=? AND user_id=? AND expires_at>?",
                (payload, int(score), grade, t, rid, user_id, t),
            ).rowcount > 0
        return con.execute(
            "UPDATE reports SET edits_json=?, updated_at=? WHERE id=? AND user_id=? AND expires_at>?",
            (payload, t, rid, user_id, t),
        ).rowcount > 0


def delete_report(user_id: int, rid: str) -> bool:
    with _lock, db() as con:
        return con.execute("DELETE FROM reports WHERE id=? AND user_id=?", (rid, user_id)).rowcount > 0


# ---------------------------------------------------------------- profiles (the parsed resume, saved once and reused)
def _profile(row) -> dict:
    return {"id": row["id"], "srcHash": row["src_hash"], "data": json.loads(row["data_json"]),
            "target": json.loads(row["target_json"] or "{}"), "questions": json.loads(row["questions_json"] or "[]"),
            "answers": json.loads(row["answers_json"] or "{}"), "confirmed": bool(row["confirmed"]),
            "createdAt": row["created_at"], "updatedAt": row["updated_at"], "expiresAt": row["expires_at"]}


def _dump(v) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def save_profile(user_id: int, src_hash: str, data: dict, target: dict, retention_days: int) -> str:
    pid, t = secrets.token_urlsafe(9), now()
    with _lock, db() as con:
        con.execute("INSERT INTO profiles(id,user_id,src_hash,data_json,target_json,created_at,updated_at,expires_at)"
                    " VALUES(?,?,?,?,?,?,?,?)", (pid, user_id, src_hash, _dump(data), _dump(target), t, t, t + retention_days * 86400))
    return pid


def find_profile(user_id: int, src_hash: str):
    with db() as con:
        row = con.execute("SELECT * FROM profiles WHERE user_id=? AND src_hash=? AND expires_at>? ORDER BY created_at DESC LIMIT 1",
                          (user_id, src_hash, now())).fetchone()
    return _profile(row) if row else None


def get_profile(user_id: int, pid: str):
    with db() as con:
        row = con.execute("SELECT * FROM profiles WHERE id=? AND user_id=? AND expires_at>?", (pid, user_id, now())).fetchone()
    return _profile(row) if row else None


def update_profile(user_id: int, pid: str, **fields) -> bool:
    cols = {"data": "data_json", "target": "target_json", "questions": "questions_json", "answers": "answers_json"}
    sets, vals = [], []
    for k, v in fields.items():
        if k == "confirmed":
            sets.append("confirmed=?")
            vals.append(1 if v else 0)
        elif k in cols and v is not None:
            sets.append(f"{cols[k]}=?")
            vals.append(_dump(v))
    if not sets:
        return False
    with _lock, db() as con:
        return con.execute(f"UPDATE profiles SET {', '.join(sets)}, updated_at=? WHERE id=? AND user_id=? AND expires_at>?",
                           (*vals, now(), pid, user_id, now())).rowcount > 0


def delete_profile(user_id: int, pid: str) -> bool:
    with _lock, db() as con:
        return con.execute("DELETE FROM profiles WHERE id=? AND user_id=?", (pid, user_id)).rowcount > 0


# ---------------------------------------------------------------- progress on learning steps and readiness over time
def get_progress(rid: str) -> dict:
    with db() as con:
        rows = con.execute("SELECT skill,done,proof,updated_at FROM progress WHERE report_id=?", (rid,)).fetchall()
    return {r["skill"]: {"done": bool(r["done"]), "proof": r["proof"], "at": r["updated_at"]} for r in rows}


def set_progress(user_id: int, rid: str, skill: str, done: bool, proof: str) -> None:
    with _lock, db() as con:
        con.execute("INSERT INTO progress(report_id,user_id,skill,done,proof,updated_at) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(report_id,skill) DO UPDATE SET done=excluded.done, proof=excluded.proof, updated_at=excluded.updated_at",
                    (rid, user_id, skill, 1 if done else 0, proof, now()))


def add_readiness(rid: str, score: int, demonstrated: int, total: int) -> None:
    """One point on the readiness line. A point identical to the last one is not added."""
    with _lock, db() as con:
        last = con.execute("SELECT score,demonstrated,total FROM readiness WHERE report_id=? ORDER BY at DESC, rowid DESC LIMIT 1", (rid,)).fetchone()
        if last and (last["score"], last["demonstrated"], last["total"]) == (score, demonstrated, total):
            return
        con.execute("INSERT INTO readiness(report_id,at,score,demonstrated,total) VALUES(?,?,?,?,?)", (rid, now(), score, demonstrated, total))


def get_readiness(rid: str) -> list:
    with db() as con:
        rows = con.execute("SELECT at,score,demonstrated,total FROM readiness WHERE report_id=? ORDER BY at, rowid", (rid,)).fetchall()
    return [{"at": r["at"], "score": r["score"], "demonstrated": r["demonstrated"], "total": r["total"]} for r in rows]


# ---------------------------------------------------------------- skill tests (the answer key never leaves the server)
def add_quiz(user_id: int, rid: str, skill: str, quiz: dict) -> str:
    qid = secrets.token_urlsafe(9)
    with _lock, db() as con:
        con.execute("INSERT INTO quizzes(id,report_id,user_id,skill,data_json,created_at) VALUES(?,?,?,?,?,?)",
                    (qid, rid, user_id, skill, _dump(quiz), now()))
    return qid


def get_quiz(user_id: int, rid: str, qid: str):
    with db() as con:
        row = con.execute("SELECT * FROM quizzes WHERE id=? AND report_id=? AND user_id=?", (qid, rid, user_id)).fetchone()
    return {"id": row["id"], "skill": row["skill"], "quiz": json.loads(row["data_json"]), "doneAt": row["done_at"]} if row else None


def finish_quiz(qid: str, right: int, total: int, passed: bool) -> bool:
    """Marks a test once. A second submit of the same test is refused (so answers cannot be tried one by one)."""
    with _lock, db() as con:
        return con.execute("UPDATE quizzes SET n_right=?, total=?, passed=?, done_at=? WHERE id=? AND done_at IS NULL",
                           (right, total, 1 if passed else 0, now(), qid)).rowcount > 0


def quiz_results(rid: str) -> dict:
    """The best finished result per skill: {skill: {right, total, passed, at}}."""
    with db() as con:
        rows = con.execute("SELECT skill,n_right,total,passed,done_at FROM quizzes WHERE report_id=? AND done_at IS NOT NULL "
                           "ORDER BY passed DESC, n_right DESC, done_at DESC", (rid,)).fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["skill"], {"right": r["n_right"], "total": r["total"], "passed": bool(r["passed"]), "at": r["done_at"]})
    return out


# ---------------------------------------------------------------- opt-in requests for live interview or course help
def set_help(user_id: int, rid: str, wants: list, note: str, preferred: str, role: str) -> None:
    with _lock, db() as con:
        con.execute("INSERT INTO help_requests(report_id,user_id,wants,note,preferred,role,created_at) VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(report_id) DO UPDATE SET wants=excluded.wants, note=excluded.note, preferred=excluded.preferred, "
                    "role=excluded.role, status='new', created_at=excluded.created_at",
                    (rid, user_id, ",".join(wants), note, preferred, role, now()))


def get_help(rid: str):
    with db() as con:
        r = con.execute("SELECT wants,note,preferred,role,status,created_at FROM help_requests WHERE report_id=?", (rid,)).fetchone()
    return {"wants": r["wants"].split(","), "note": r["note"], "preferred": r["preferred"], "role": r["role"],
            "status": r["status"], "createdAt": r["created_at"]} if r else None


def delete_help(user_id: int, rid: str) -> bool:
    with _lock, db() as con:
        return con.execute("DELETE FROM help_requests WHERE report_id=? AND user_id=?", (rid, user_id)).rowcount > 0


def all_help() -> list:
    """For the owner only: every open request with the person's name and email."""
    with db() as con:
        rows = con.execute("SELECT h.*, u.name, u.email FROM help_requests h JOIN users u ON u.id=h.user_id ORDER BY h.created_at DESC").fetchall()
    return [{"reportId": r["report_id"], "name": r["name"], "email": r["email"], "role": r["role"], "wants": r["wants"].split(","),
             "note": r["note"], "preferred": r["preferred"], "status": r["status"], "createdAt": r["created_at"]} for r in rows]


def export_user(user_id: int) -> dict:
    """Everything stored about one user, so they can take it with them."""
    with db() as con:
        profiles = [_profile(r) for r in con.execute("SELECT * FROM profiles WHERE user_id=?", (user_id,)).fetchall()]
        reports = con.execute("SELECT id FROM reports WHERE user_id=?", (user_id,)).fetchall()
    out_reports = []
    for r in reports:
        got = get_report(user_id, r["id"])
        if got:
            got["progress"], got["readiness"], got["helpRequest"] = get_progress(r["id"]), get_readiness(r["id"]), get_help(r["id"])
            got["skillTests"] = quiz_results(r["id"])
            out_reports.append(got)
    return {"user": get_user(user_id), "profiles": profiles, "reports": out_reports, "exportedAt": now()}


def purge_expired() -> int:
    with _lock, db() as con:
        n = con.execute("DELETE FROM reports WHERE expires_at<=?", (now(),)).rowcount
        con.execute("DELETE FROM profiles WHERE expires_at<=?", (now(),))
        con.execute("DELETE FROM sessions WHERE expires_at<=?", (now(),))
        con.execute("DELETE FROM usage_daily WHERE day < ?", (time.strftime("%Y-%m-%d", time.gmtime(now() - 40 * 86400)),))
    return n


# ---------------------------------------------------------------- account credits & daily site cap
def user_quota(user_id: int) -> tuple[int, int]:
    with db() as con:
        row = con.execute("SELECT checks_used, check_limit FROM users WHERE id=?", (user_id,)).fetchone()
    if not row:
        return 0, 1
    return int(row["checks_used"] or 0), max(1, int(row["check_limit"] or 1))


def take_check(user_id: int, per_user_default: int, total: int, unlimited: bool) -> tuple:
    """Counts one check against the account's lifetime plan credits (or unlimited for owner) and daily site cap."""
    d = today()
    with _lock, db() as con:
        site = con.execute("SELECT COALESCE(SUM(checks),0) AS n FROM usage_daily WHERE day=?", (d,)).fetchone()["n"]
        row = con.execute("SELECT checks_used, check_limit FROM users WHERE id=?", (user_id,)).fetchone()
        used = int(row["checks_used"] or 0) if row else 0
        limit = max(int(per_user_default or 1), int(row["check_limit"] or 1)) if row else max(1, int(per_user_default or 1))
        if total and site >= total:
            return False, used, "site"
        if not unlimited and used >= limit:
            return False, used, "user"
        con.execute("UPDATE users SET checks_used=checks_used+1 WHERE id=?", (user_id,))
        con.execute("INSERT INTO usage_daily(user_id,day,checks) VALUES(?,?,1) "
                    "ON CONFLICT(user_id,day) DO UPDATE SET checks=checks+1", (user_id, d))
        return True, used + 1, ""


def give_back_check(user_id: int) -> None:
    """A check that failed before any AI cost (or hit an exact cache) does not burn the user's credit."""
    with _lock, db() as con:
        con.execute("UPDATE users SET checks_used=MAX(0, checks_used-1) WHERE id=?", (user_id,))
        con.execute("UPDATE usage_daily SET checks=MAX(0, checks-1) WHERE user_id=? AND day=?", (user_id, today()))


def checks_today(user_id: int) -> int:
    return user_quota(user_id)[0]
