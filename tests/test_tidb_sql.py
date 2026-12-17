"""The SQLite -> TiDB/MySQL SQL translation (no database needed). Run from v1/:  py -m unittest tests.test_tidb_sql"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))
import store  # noqa: E402


class ToMysql(unittest.TestCase):
    def test_placeholders_and_percent(self):
        self.assertEqual(store._to_mysql("SELECT * FROM users WHERE email=? AND name LIKE '100%'"),
                         "SELECT * FROM users WHERE email=%s AND name LIKE '100%%'")

    def test_upsert(self):
        sql = store._to_mysql("INSERT INTO progress(report_id,skill,done) VALUES(?,?,?) "
                              "ON CONFLICT(report_id,skill) DO UPDATE SET done=excluded.done, proof=excluded.proof")
        self.assertIn("ON DUPLICATE KEY UPDATE done=VALUES(done), proof=VALUES(proof)", sql)
        self.assertNotIn("CONFLICT", sql)

    def test_scalar_max_and_rowid_and_at(self):
        self.assertEqual(store._to_mysql("UPDATE users SET checks_used=MAX(0, checks_used-1) WHERE id=?"),
                         "UPDATE users SET checks_used=GREATEST(0, checks_used-1) WHERE id=%s")
        out = store._to_mysql("SELECT at,score FROM readiness WHERE report_id=? ORDER BY at, rowid DESC")
        self.assertEqual(out, "SELECT `at`,score FROM readiness WHERE report_id=%s ORDER BY `at`, seq DESC")
        self.assertIn("created_at", store._to_mysql("SELECT created_at, updated_at FROM reports"))
        self.assertNotIn("`at`", store._to_mysql("SELECT created_at, updated_at FROM reports"))

    def test_every_schema_statement_survives_translation(self):
        for stmt in store.TIDB_SCHEMA:
            self.assertTrue(stmt.startswith("CREATE TABLE IF NOT EXISTS"))
            self.assertEqual(store._to_mysql(stmt).count("`at`"), stmt.count("`at`"))   # already quoted, not doubled


if __name__ == "__main__":
    unittest.main()
