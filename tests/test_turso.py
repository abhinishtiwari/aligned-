from __future__ import annotations

import base64
import json
import os
import secrets
import sqlite3
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import config  # noqa: E402
import store  # noqa: E402


def _decode_hrana_arg(arg: dict):
    t = arg.get("type")
    if t == "null":
        return None
    if t == "integer":
        return int(arg["value"])
    if t == "float":
        return float(arg["value"])
    if t == "text":
        return str(arg["value"])
    if t == "blob":
        return base64.b64decode(arg["base64"])
    return arg.get("value")


def _encode_hrana_cell(val) -> dict:
    if val is None:
        return {"type": "null"}
    if isinstance(val, int):
        return {"type": "integer", "value": str(val)}
    if isinstance(val, float):
        return {"type": "float", "value": val}
    if isinstance(val, (bytes, bytearray, memoryview)):
        return {"type": "blob", "base64": base64.b64encode(bytes(val)).decode("ascii")}
    return {"type": "text", "value": str(val)}


class MockTursoServer:
    """Minimal in-process Turso Hrana v2 /v2/pipeline server backed by a SQLite file."""

    def __init__(self, db_path: Path, expected_token: str):
        self.db_path = db_path
        self.expected_token = expected_token
        self.lock = threading.Lock()
        self.con = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.streams: dict[str, dict] = {}
        self.seen_auth = []
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                if self.path != "/v2/pipeline":
                    self.send_error(404)
                    return
                auth_hdr = self.headers.get("Authorization", "")
                parent.seen_auth.append(auth_hdr)
                if auth_hdr != f"Bearer {parent.expected_token}":
                    raw = json.dumps({"error": "unauthorized"}).encode()
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                length = int(self.headers.get("Content-Length") or "0")
                req_data = json.loads(self.rfile.read(length).decode("utf-8"))
                baton = req_data.get("baton")
                closed = False
                results = []
                with parent.lock:
                    if not baton:
                        baton = secrets.token_hex(8)
                        parent.streams[baton] = {"open": True}
                    elif baton not in parent.streams:
                        raw = json.dumps({"error": "invalid baton"}).encode()
                        self.send_response(400)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return

                    for item in req_data.get("requests") or []:
                        rtype = item.get("type")
                        if rtype == "close":
                            parent.streams.pop(baton, None)
                            closed = True
                            results.append({"type": "ok", "response": {"type": "close"}})
                            continue
                        if rtype != "execute":
                            results.append({"type": "error", "error": {"message": f"unknown request {rtype}", "code": "BAD_REQ"}})
                            continue
                        stmt = item.get("stmt") or {}
                        sql = stmt.get("sql", "")
                        args = [_decode_hrana_arg(a) for a in (stmt.get("args") or ())]
                        try:
                            cur = parent.con.execute(sql, args)
                            cols = [{"name": d[0]} for d in (cur.description or ())]
                            rows = [[_encode_hrana_cell(row[i]) for i in range(len(cols))] for row in cur.fetchall()] if cols else []
                            results.append({
                                "type": "ok",
                                "response": {
                                    "type": "execute",
                                    "result": {
                                        "cols": cols,
                                        "rows": rows,
                                        "affected_row_count": max(0, int(cur.rowcount or 0)),
                                        "last_insert_rowid": str(cur.lastrowid) if cur.lastrowid else None,
                                    },
                                },
                            })
                        except sqlite3.IntegrityError as exc:
                            results.append({"type": "error", "error": {"message": str(exc), "code": "SQLITE_CONSTRAINT"}})
                        except sqlite3.Error as exc:
                            results.append({"type": "error", "error": {"message": str(exc), "code": "SQLITE_ERROR"}})

                resp = {
                    "baton": None if closed else baton,
                    "base_url": f"http://127.0.0.1:{parent.port}",
                    "results": results,
                }
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.con.close()


class TursoStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.prev_url = store._turso_url
        self.prev_tok = store._turso_token
        self.prev_path = store._path
        self.mock = MockTursoServer(Path(self.tmp.name) / "remote.db", expected_token="test-secret-token")
        self.url = self.mock.start()

    def tearDown(self):
        store._turso_url = self.prev_url
        store._turso_token = self.prev_tok
        store._path = self.prev_path
        self.mock.close()
        self.tmp.cleanup()

    def test_config_normalizes_libsql_url(self):
        cfg = config.load(overrides={
            "TURSO_DATABASE_URL": "libsql://aligned-db-user.turso.io/",
            "TURSO_AUTH_TOKEN": "tok-abc",
            "GEMINI_API_KEY": "k",
        })
        self.assertEqual(cfg.turso_url, "https://aligned-db-user.turso.io")
        self.assertEqual(cfg.turso_token, "tok-abc")

    def test_turso_crud_blobs_constraints_and_rollback(self):
        label = store.init(Path(self.tmp.name) / "unused_local", turso_url=self.url, turso_token="test-secret-token")
        self.assertEqual(label, f"Turso (127.0.0.1:{self.mock.port})")
        self.assertTrue(all(h == "Bearer test-secret-token" for h in self.mock.seen_auth))

        salt = os.urandom(16)
        pw_hash = os.urandom(32)
        u = store.create_user("turso@example.com", "Turso Tester", "Backend Engineer", salt, pw_hash, check_limit=3)
        uid = u["id"]
        self.assertGreater(uid, 0)
        self.assertEqual(u["checkLimit"], 3)

        # Duplicate user must raise ValueError("exists") via sqlite3.IntegrityError mapping
        with self.assertRaisesRegex(ValueError, "exists"):
            store.create_user("turso@example.com", "Dup", "Role", salt, pw_hash)

        sec_u, got_salt, got_hash = store.user_secret("turso@example.com")
        self.assertEqual(sec_u["email"], "turso@example.com")
        self.assertEqual(got_salt, salt)
        self.assertEqual(got_hash, pw_hash)

        store.activate_plan(uid, "pro", 5, store.now() + 86400)
        self.assertEqual(store.get_user(uid)["plan"], "pro")

        # Sessions & JSON reports
        tok_hash = secrets.token_hex(16)
        store.add_session(tok_hash, uid, 7)
        sess_u = store.session_user(tok_hash)
        self.assertEqual(sess_u["email"], "turso@example.com")

        rid = store.save_report(
            uid,
            {"targetRole": "Backend Engineer", "company": "Acme", "score": {"overall": 81, "grade": {"letter": "B"}}, "resume": {"name": "A"}},
            90,
        )
        got = store.get_report(uid, rid)
        self.assertEqual(got["data"]["score"]["overall"], 81)

        store.save_edits(
            uid,
            rid,
            {"eduAccepted": True, "dream": {"education": [{"degree": "MBA", "school": "IIM", "dates": "2020", "details": ""}]}},
            score=88,
            grade="A",
        )
        got2 = store.get_report(uid, rid)
        self.assertTrue(got2["edits"]["eduAccepted"])
        self.assertEqual(len(store.list_reports(uid)), 1)

        # Take check credit atomic update
        ok, used, reason = store.take_check(uid, 1, 300, False)
        self.assertTrue(ok)
        self.assertEqual(used, 1)
        self.assertEqual(reason, "")
        self.assertEqual(store.get_user(uid)["checksUsed"], 1)

        # Exception inside transaction rolls back earlier writes cleanly
        with self.assertRaises(RuntimeError):
            with store.db() as con:
                con.execute("UPDATE users SET checks_used=99 WHERE id=?", (uid,))
                raise RuntimeError("boom")
        self.assertEqual(store.get_user(uid)["checksUsed"], 1)


if __name__ == "__main__":
    unittest.main()
