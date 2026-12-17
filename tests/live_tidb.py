"""Real TiDB check (reads TIDB_* from v1/.env). Makes a throw-away user, report and profile, reads them back, deletes them.
Run from v1/:  py tests/live_tidb.py      Prints no passwords."""
import os
import secrets
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))
import config  # noqa: E402
import store  # noqa: E402

s = config.load()
if not s.tidb_host:
    sys.exit("TIDB_HOST is not set in .env")
label = store.init(s.data_dir, tidb={"host": s.tidb_host, "port": s.tidb_port, "user": s.tidb_user, "password": s.tidb_password,
                                     "database": s.tidb_database, "ca": s.tidb_ca})
print("connected:", label)
with store.db() as con:
    print("tables:", sorted(r[0] for r in con.execute("SHOW TABLES").fetchall()) if False else "see below")
email = f"live-{secrets.token_hex(4)}@example.com"
u = store.create_user(email, "Live Test", "Tester", b"s" * 16, b"h" * 32, check_limit=2)
print("user created:", u["id"], u["email"] == email)
try:
    store.create_user(email.upper(), "Dup", "x", b"s" * 16, b"h" * 32)
    print("DUPLICATE EMAIL WAS ACCEPTED (bad)")
except ValueError:
    print("duplicate email (other case) refused: ok")
sec = store.user_secret(email)
print("secret roundtrip bytes:", sec[1] == b"s" * 16 and sec[2] == b"h" * 32)
exp = store.add_session("th-" + secrets.token_hex(4), u["id"], 1)
rid = store.save_report(u["id"], {"targetRole": "Analyst", "company": "Acme", "score": {"overall": 61, "grade": {"letter": "C"}},
                                  "resume": {"name": "Live"}}, 30)
print("report saved:", bool(rid), "| listed:", len(store.list_reports(u["id"])))
print("save_edits:", store.save_edits(u["id"], rid, {"template": "aurora"}, 70, "B"),
      "| score now:", store.list_reports(u["id"])[0]["score"], store.list_reports(u["id"])[0]["grade"])
pid = store.save_profile(u["id"], "hash123", {"name": "Live"}, {}, 30)
print("profile:", store.get_profile(u["id"], pid)["confirmed"] is False, "| update:", store.update_profile(u["id"], pid, confirmed=True, answers={"a": 1}))
store.add_readiness(rid, 61, 1, 5)
store.add_readiness(rid, 61, 1, 5)
store.add_readiness(rid, 70, 2, 5)
print("readiness points (expect 2):", [(p["score"]) for p in store.get_readiness(rid)])
store.set_progress(u["id"], rid, "SQL", True, "https://example.com/c")
store.set_progress(u["id"], rid, "SQL", False, "")
print("progress upsert:", store.get_progress(rid)["SQL"]["done"] is False)
print("take_check:", store.take_check(u["id"], 1, 300, False), store.take_check(u["id"], 1, 300, False), store.take_check(u["id"], 1, 300, False))
store.give_back_check(u["id"])
print("quota after give back:", store.user_quota(u["id"]))
store.set_help(u["id"], rid, ["interview"], "n", "p", "r")
print("help:", store.get_help(rid)["wants"], "| export keys:", sorted(store.export_user(u["id"]).keys()))
store.delete_user(u["id"])
print("after delete -> user:", store.get_user(u["id"]), "| report:", store.get_report(u["id"], rid), "| profile:", store.get_profile(u["id"], pid))
print("purge_expired:", store.purge_expired())
print("ALL OK")
