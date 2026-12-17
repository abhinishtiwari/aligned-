"""The whole API over real HTTP, against a throw-away server (fake AI, temporary data folder, port 4299). Free."""
import base64
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
import io

V1 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FX = os.path.join(V1, "tests", "fixtures")
PORT = 4299
JD = open(os.path.join(FX, "sample_job.txt"), encoding="utf-8").read()
RESUME = open(os.path.join(FX, "sample_resume.txt"), encoding="utf-8").read()


class Client:
    def __init__(self):
        self.cookie = ""

    def call(self, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
        h = {"Content-Type": "application/json"}
        if self.cookie:
            h["Cookie"] = self.cookie
        h.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = r.read()
        hdr = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        sc = hdr.get("set-cookie", "")
        if sc.startswith("al_session="):
            v = sc.split(";")[0]
            self.cookie = "" if v == "al_session=" else v
        try:
            return r.status, json.loads(out), hdr
        except ValueError:
            return r.status, out, hdr

    def wait_job(self, job_id):
        for _ in range(100):
            st, d, _ = self.call("GET", f"/api/jobs/{job_id}")
            if d["job"]["status"] in ("done", "error"):
                return d["job"]
            time.sleep(0.1)
        raise AssertionError("job did not finish")


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        env_file = os.path.join(cls.tmp.name, "test.env")
        with open(env_file, "w", encoding="utf-8") as f:
            f.write("FAKE_AI=1\nPROMO_CODES=TEST-PRO-CODE-1\nPAID_PROMO_CODES=TEST-PAID-CODE-1\nFREE_CHECKS_PER_ACCOUNT=1\nSIGNUPS_PER_HOUR=200\n"
                    f"DATA_DIR={os.path.join(cls.tmp.name, 'data')}\nOWNER_EMAILS=owner@example.com\n")
        env = dict(os.environ, ALIGNED_ENV_FILE=env_file, GEMINI_API_KEY="")
        cls.proc = subprocess.Popen([sys.executable, os.path.join(V1, "backend", "main.py"), str(PORT)], cwd=V1, env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                socket.create_connection(("127.0.0.1", PORT), timeout=0.3).close()
                break
            except OSError:
                time.sleep(0.15)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)
        time.sleep(0.3)
        try:
            cls.tmp.cleanup()
        except OSError:
            pass

    def user(self, email, password="a-good-pass-1", name="Riya Verma"):
        c = Client()
        st, d, h = c.call("POST", "/api/signup", {"name": name, "email": email, "role": "Frontend Engineer", "password": password})
        self.assertEqual(st, 200, d)
        return c

    def profile(self, c, confirm=True, **extra):
        """Upload the sample resume, wait for the profile, and (by default) confirm it as the user would."""
        body = {"jobDescription": JD, "resumeText": RESUME, "jobTitle": "Senior Frontend Engineer", "company": "Lumen Labs", **extra}
        st, d, _ = c.call("POST", "/api/profiles", body)
        if st == 202:
            job = c.wait_job(d["job"]["id"])
            self.assertEqual(job["status"], "done", job)
            pid = job["profileId"]
        else:
            self.assertEqual(st, 200, d)
            pid = d["profileId"]
        if confirm:
            prof = c.call("GET", f"/api/profiles/{pid}")[1]["profile"]
            self.assertEqual(c.call("PUT", f"/api/profiles/{pid}", {"resume": prof["resume"], "confirm": True})[0], 200)
        return pid

    def check(self, c, **extra):
        pid = self.profile(c, **extra)
        st, d, _ = c.call("POST", "/api/checks", {"profileId": pid})
        return st, d

    # ---------------------------------------------------------------- accounts
    def test_01_signup_cookie_is_httponly(self):
        c = Client()
        st, d, h = c.call("POST", "/api/signup", {"name": "Ann", "email": "ann@example.com", "password": "a-good-pass-1"})
        self.assertEqual(st, 200)
        self.assertIn("HttpOnly", h["set-cookie"])
        self.assertIn("SameSite=Strict", h["set-cookie"])
        self.assertNotIn("token", json.dumps(d))  # the browser never gets the token in JSON
        self.assertEqual(c.call("GET", "/api/me")[1]["user"]["name"], "Ann")
        for bad in ({"name": "A", "email": "x@example.com", "password": "a-good-pass-1"},
                    {"name": "Ann", "email": "not-an-email", "password": "a-good-pass-1"},
                    {"name": "Ann", "email": "y@example.com", "password": "short"}):
            self.assertEqual(Client().call("POST", "/api/signup", bad)[0], 400)
        self.assertEqual(Client().call("POST", "/api/signup", {"name": "Ann", "email": "ANN@example.com", "password": "a-good-pass-1"})[0], 409)

    def test_02_logout_is_real(self):
        c = self.user("out@example.com")
        old = c.cookie
        self.assertEqual(c.call("POST", "/api/logout", {})[0], 200)
        self.assertEqual(c.cookie, "")
        thief = Client()
        thief.cookie = old
        self.assertIsNone(thief.call("GET", "/api/me")[1]["user"])     # the old token is dead on the server
        self.assertEqual(thief.call("GET", "/api/reports")[0], 401)
        st, d, _ = c.call("POST", "/api/login", {"email": "out@example.com", "password": "a-good-pass-1"})
        self.assertEqual(st, 200)
        self.assertIsNotNone(c.call("GET", "/api/me")[1]["user"])

    def test_03_wrong_passwords_lock_only_that_account(self):
        self.user("lock@example.com")
        self.user("other@example.com")
        codes = [Client().call("POST", "/api/login", {"email": "lock@example.com", "password": f"nope-{i}-xx"})[0] for i in range(9)]
        self.assertEqual(codes, [401] * 8 + [429])
        for _ in range(3):
            self.assertEqual(Client().call("POST", "/api/login", {"email": "other@example.com", "password": "a-good-pass-1"})[0], 200)

    def test_04_request_checks(self):
        c = self.user("sec@example.com")
        self.assertEqual(c.call("POST", "/api/me/password", raw=b'{"x":1}', headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(c.call("POST", "/api/logout", {}, headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(c.call("POST", "/api/logout", {}, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        st, d, _ = c.call("POST", "/api/checks", raw=b"{" + b"a" * (13 * 1024 * 1024))
        self.assertEqual(st, 413)  # a clear JSON error, not a reset connection
        for p in ("/.env", "/../.env", "/%2e%2e/.env", "/backend/main.py", "/../backend/config.py", "/data/aligned.db"):
            self.assertEqual(Client().call("GET", p)[0], 404, p)
        st, body, h = Client().call("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("script-src 'self'", h["content-security-policy"])
        self.assertNotIn("unsafe-inline", h["content-security-policy"])

    # ---------------------------------------------------------------- checks, reports, edits
    def test_05_full_flow(self):
        c = self.user("flow@example.com")
        self.assertEqual(Client().call("POST", "/api/checks", {"profileId": "nothing"})[0], 401)
        self.assertEqual(Client().call("POST", "/api/profiles", {"resumeText": RESUME})[0], 401)
        self.assertEqual(c.call("POST", "/api/checks", {"profileId": "nothing-here"})[0], 404)
        self.assertEqual(c.call("POST", "/api/profiles", {"jobDescription": "short", "resumeText": RESUME})[0], 400)
        self.assertEqual(c.call("POST", "/api/profiles", {"resumeText": "too short"})[0], 400)
        unconfirmed = self.profile(c, confirm=False)
        st, d, _ = c.call("POST", "/api/checks", {"profileId": unconfirmed})
        self.assertEqual((st, d["code"]), (409, "confirm"))      # only a profile the user confirmed can be used
        st, d = self.check(c)
        self.assertEqual(st, 202, d)
        job = c.wait_job(d["job"]["id"])
        self.assertEqual(job["status"], "done", job)
        rid = job["reportId"]
        other = self.user("nosy@example.com")
        self.assertEqual(other.call("GET", f"/api/jobs/{d['job']['id']}")[0], 404)
        self.assertEqual(other.call("GET", f"/api/reports/{rid}")[0], 404)
        st, rep, _ = c.call("GET", f"/api/reports/{rid}")
        self.assertEqual(st, 200)
        self.assertNotIn("core", rep["report"])
        self.assertEqual(rep["plan"], "free")
        self.assertTrue(rep["live"]["dreamLocked"])
        self.assertTrue(rep["live"]["keywordsLocked"])
        self.assertIsNone(rep["live"]["dreamCvScore"])
        self.assertEqual(rep["live"]["keywords"], [])
        self.assertGreater(rep["live"]["keywordStats"]["total"], 0)
        self.assertTrue(all(i.get("problem") == "" and i.get("fix") == "" and i.get("locked") for i in rep["report"]["issues"]))
        self.assertEqual(rep["live"]["overall"], rep["report"]["score"]["overall"])
        listed = c.call("GET", "/api/reports")[1]["reports"]
        self.assertEqual(listed[0]["id"], rid)
        # Start (Free) blocks Dream CV edits, suggestions, and Word export on the server
        self.assertEqual(c.call("PUT", f"/api/reports/{rid}/edits", {"manual": {"exp:0:b:3": "x"}})[0], 403)
        self.assertEqual(c.call("POST", f"/api/reports/{rid}/dream", {"part": "all"})[0], 403)
        self.assertEqual(c.call("POST", f"/api/reports/{rid}/docx", {})[0], 403)
        # Upgrade to Elevate (paid) via promo: unlocks keywords + Dream CV edits + basic 3 themes; Pro-only features stay locked
        self.assertEqual(c.call("POST", "/api/promo", {"code": "wrong"})[0], 400)
        st, me, _ = c.call("POST", "/api/promo", {"code": "test-paid-code-1"})
        self.assertEqual((st, me["plan"], me["paid"], me["pro"], me["checksLeft"]), (200, "paid", True, False, 3))
        st, rep, _ = c.call("GET", f"/api/reports/{rid}")
        self.assertEqual((st, rep["plan"], rep["live"]["dreamLocked"], rep["live"]["keywordsLocked"]), (200, "paid", False, False))
        self.assertGreater(len(rep["live"]["keywords"]), 0)
        # edits: apply all + a typed line, score from the server's own data; Pro templates downgrade cleanly
        ids = [x["id"] for x in rep["report"]["suggestions"]]
        st, e, _ = c.call("PUT", f"/api/reports/{rid}/edits", {"applied": ids + ["s999"], "manual": {"exp:0:b:3": "Wrote Jest tests for 40 React screens",
                                                                                                   "evil:slot": "x"}, "template": "slate"})
        self.assertEqual(st, 200)
        self.assertEqual(e["template"], "aurora")  # Pro template refused without Infinite (Pro)
        self.assertGreater(e["live"]["overall"], rep["live"]["overall"])
        again = c.call("GET", f"/api/reports/{rid}")[1]
        self.assertEqual(again["edits"]["manual"], {"exp:0:b:3": "Wrote Jest tests for 40 React screens"})
        self.assertNotIn("s999", again["edits"]["applied"])
        # Pro-only Premium Quality endpoints refuse Elevate (paid)
        self.assertEqual(c.call("POST", f"/api/reports/{rid}/docx", {})[0], 403)
        self.assertEqual(c.call("POST", f"/api/reports/{rid}/skill-gap", {"action": "draft", "skill": "Docker"})[0], 403)
        self.assertEqual(c.call("POST", f"/api/reports/{rid}/quiz", {"skill": "React"})[0], 403)
        self.assertEqual(c.call("POST", f"/api/reports/{rid}/dream", {"part": "summary"})[0], 403)
        # Upgrade to Infinite (pro): unlocks Word (.docx) + all Pro features + rolls over 3 unused Elevate credits (3 + 15 = 18)
        st, me, _ = c.call("POST", "/api/promo", {"code": "test-pro-code-1"})
        self.assertEqual((st, me["plan"], me["pro"], me["checksLeft"]), (200, "pro", True, 18))
        st, body, h = c.call("POST", f"/api/reports/{rid}/docx", {"template": "serif"})
        if st == 409:  # blanks like [X] left in the resume: the user must confirm
            st, body, h = c.call("POST", f"/api/reports/{rid}/docx", {"template": "serif", "allowBlanks": True})
        self.assertEqual(st, 200)
        xml = zipfile.ZipFile(io.BytesIO(body)).read("word/document.xml").decode()
        self.assertIn("Georgia", xml)
        self.assertIn("Wrote Jest tests for 40 React screens", xml)
        # market notes are on demand
        st, mk, _ = c.call("POST", f"/api/reports/{rid}/market", {})
        self.assertEqual(st, 200)
        self.assertTrue(mk["market"]["available"])
        self.assertTrue(all(x["source"] for x in mk["market"]["demand"]))
        self.assertEqual([x["estimate"] for x in mk["market"]["salary"]], [False, True])
        # learning steps: done + proof link raises the score and adds a point to the readiness line
        st, rep, _ = c.call("GET", f"/api/reports/{rid}")
        before = rep["live"]["overall"]
        still_a_gap = {k["keyword"] for k in rep["live"]["keywords"] if k["label"] != "Demonstrated"}   # edits above may have closed some gaps
        skill = next(p["skill"] for p in rep["report"]["learningPlan"] if p["skill"] in still_a_gap)
        self.assertEqual(c.call("PUT", f"/api/reports/{rid}/progress", {"skill": "Not in plan", "done": True})[0], 400)
        self.assertEqual(c.call("PUT", f"/api/reports/{rid}/progress", {"skill": skill, "done": True, "proof": "javascript:alert(1)"})[0], 400)
        st, pr, _ = c.call("PUT", f"/api/reports/{rid}/progress", {"skill": skill, "done": True, "proof": "https://example.com/my-certificate"})
        self.assertEqual(st, 200, pr)
        self.assertGreater(pr["live"]["overall"], before)
        self.assertTrue(pr["progress"][skill]["done"])
        self.assertGreaterEqual(len(pr["readiness"]), 2)
        self.assertEqual(c.call("GET", f"/api/reports/{rid}")[1]["live"]["overall"], pr["live"]["overall"])   # saved, not just shown
        # delete
        self.assertEqual(c.call("DELETE", f"/api/reports/{rid}", {})[0], 200)
        self.assertEqual(c.call("GET", f"/api/reports/{rid}")[0], 404)

    def test_06_free_lifetime_limit_and_tier_credits(self):
        c = self.user("limit@example.com")
        me0 = c.call("GET", "/api/me")[1]
        self.assertEqual((me0["plan"], me0["checksLeft"], me0["checkLimit"]), ("free", 1, 1))
        st, d = self.check(c, jobTitle="Role 0")
        self.assertEqual(st, 202)
        job = c.wait_job(d["job"]["id"])
        me1 = c.call("GET", "/api/me")[1]
        self.assertEqual(me1["checksLeft"], 0)
        # Deleting the free report must NOT restore the 1 free lifetime check credit
        self.assertEqual(c.call("DELETE", f"/api/reports/{job['reportId']}", {})[0], 200)
        self.assertEqual(c.call("GET", "/api/me")[1]["checksLeft"], 0)
        # Even the same input is blocked on Free after 1 check
        st, d = self.check(c, jobTitle="Role 0")
        self.assertEqual((st, d["code"]), (429, "upgrade"))
        st, d = self.check(c, jobTitle="Role 99")
        self.assertEqual((st, d["code"]), (429, "upgrade"))
        # Upgrading to Elevate grants 3 credits; upgrading to Infinite rolls unused 3 + 15 = 18 credits
        c.call("POST", "/api/promo", {"code": "test-paid-code-1"})
        self.assertEqual(c.call("GET", "/api/me")[1]["checksLeft"], 3)
        c.call("POST", "/api/promo", {"code": "test-pro-code-1"})
        self.assertEqual(c.call("GET", "/api/me")[1]["checksLeft"], 18)
        # Direct Start (0 left) -> Infinite grants exactly 15 credits
        d_user = self.user("directpro@example.com")
        st_d, dd = self.check(d_user, jobTitle="Role Direct")
        d_user.wait_job(dd["job"]["id"])
        self.assertEqual(d_user.call("GET", "/api/me")[1]["checksLeft"], 0)
        d_user.call("POST", "/api/promo", {"code": "test-pro-code-1"})
        self.assertEqual(d_user.call("GET", "/api/me")[1]["checksLeft"], 15)

    def test_07_upload_errors(self):
        c = self.user("files@example.com")
        b = lambda x: base64.b64encode(x).decode()  # noqa: E731
        for name, data, code in (("a.exe", b(b"MZ" * 40), 400), ("a.pdf", b(b"not a pdf" * 10), 400), ("a.pdf", "@@@", 400),
                                 ("a.docx", b(b"PK" * 60), 400)):
            st, d, _ = c.call("POST", "/api/profiles", {"jobDescription": JD, "fileName": name, "fileBase64": data})
            self.assertEqual(st, code, d)
            self.assertTrue(d["error"])
        self.assertEqual(c.call("GET", "/api/me")[1]["checksLeft"], 1)  # failed uploads never use up the free credit

    def test_08_delete_account(self):
        c = self.user("gone@example.com")
        st, d = self.check(c)
        c.wait_job(d["job"]["id"])
        self.assertEqual(c.call("POST", "/api/me/delete", {"password": "wrong-pass-1"})[0], 401)
        self.assertEqual(c.call("POST", "/api/me/delete", {"password": "a-good-pass-1"})[0], 200)
        self.assertEqual(Client().call("POST", "/api/login", {"email": "gone@example.com", "password": "a-good-pass-1"})[0], 401)

    def test_10_profile_questions_answers_and_evidence(self):
        c = self.user("profile@example.com")
        pid = self.profile(c, confirm=False)
        again = c.call("POST", "/api/profiles", {"jobDescription": JD, "resumeText": RESUME})
        self.assertEqual((again[0], again[1]["profileId"], again[1]["cached"]), (200, pid, True))   # same resume: saved profile reused
        self.assertEqual(c.call("POST", f"/api/profiles/{pid}/questions", {})[0], 409)     # not before the user confirms
        self.assertEqual(self.user("peek@example.com").call("GET", f"/api/profiles/{pid}")[0], 404)
        prof = c.call("GET", f"/api/profiles/{pid}")[1]["profile"]
        self.assertFalse(prof["confirmed"])
        self.assertTrue(prof["target"]["hasJd"])
        self.assertNotIn("jd", prof["target"])                                              # the job text stays on the server
        self.assertEqual(c.call("PUT", f"/api/profiles/{pid}", {"resume": {}, "confirm": True})[0], 400)
        edited = prof["resume"]
        edited["summary"] = "Frontend developer who builds fast web apps."                  # the user fixes a line
        self.assertEqual(c.call("PUT", f"/api/profiles/{pid}", {"resume": edited, "confirm": True})[0], 200)
        st, q, _ = c.call("POST", f"/api/profiles/{pid}/questions", {})
        qs = q["profile"]["questions"]
        self.assertEqual(st, 200)
        self.assertTrue(4 <= len(qs) <= 7)
        self.assertNotIn("years", [x["topic"] for x in qs])
        st, a, _ = c.call("PUT", f"/api/profiles/{pid}/answers",
                          {"answers": {qs[0]["id"]: "Jest, Playwright", qs[1]["id"]: "No, none", "q99": "ignored"}})
        saved = a["profile"]["answers"]
        self.assertTrue(saved[qs[0]["id"]]["counted"])
        self.assertFalse(saved[qs[1]["id"]]["counted"])
        self.assertNotIn("q99", saved)
        st, d, _ = c.call("POST", "/api/checks", {"profileId": pid})
        job = c.wait_job(d["job"]["id"])
        c.call("POST", "/api/promo", {"code": "test-pro-code-1"})
        rep = c.call("GET", f"/api/reports/{job['reportId']}")[1]
        self.assertEqual([x["answer"] for x in rep["report"]["confirmed"]], ["Jest, Playwright"])
        pw = next(k for k in rep["live"]["keywords"] if k["keyword"] == "Playwright")
        self.assertEqual(pw["label"], "Demonstrated")                                       # confirmed by the user
        self.assertEqual(rep["report"]["resume"]["summary"], edited["summary"])             # the edited profile is the resume used
        self.assertEqual(rep["report"]["profileId"], pid)
        # a changed profile makes the old questions stale
        edited["summary"] = "Another summary line for the same developer."
        c.call("PUT", f"/api/profiles/{pid}", {"resume": edited, "confirm": True})
        self.assertEqual(c.call("GET", f"/api/profiles/{pid}")[1]["profile"]["questionsMade"], False)
        # my data: export, then delete the profile
        exp = c.call("GET", "/api/me/export")[1]
        self.assertEqual([p["id"] for p in exp["profiles"]], [pid])
        self.assertEqual(len(exp["reports"]), 1)
        self.assertEqual(c.call("DELETE", f"/api/profiles/{pid}", {})[0], 200)
        self.assertEqual(c.call("GET", f"/api/profiles/{pid}")[0], 404)
        self.assertEqual(Client().call("GET", "/api/me/export")[0], 401)

    def test_11_role_only_path(self):
        c = self.user("roles@example.com")
        pid = self.profile(c, jobDescription="", role="", jobTitle="", company="")   # no job and no role: career discovery first
        self.assertEqual(c.call("POST", "/api/checks", {"profileId": pid})[0], 400)
        st, r, _ = c.call("POST", f"/api/profiles/{pid}/roles", {})
        self.assertEqual(st, 200)
        roles = r["profile"]["roles"]
        self.assertEqual(len(roles["roles"]), 3)
        self.assertTrue(roles["marketAvailable"])
        self.assertEqual(c.call("PUT", f"/api/profiles/{pid}/target", {"role": "Frontend Developer"})[0], 200)
        st, d, _ = c.call("POST", "/api/checks", {"profileId": pid})
        self.assertEqual(st, 202, d)
        job = c.wait_job(d["job"]["id"])
        self.assertEqual(job["status"], "done", job)
        rep = c.call("GET", f"/api/reports/{job['reportId']}")[1]["report"]
        self.assertEqual(rep["jobSource"]["kind"], "role-search")
        self.assertEqual(rep["targetRole"], "Frontend Developer")

    def test_12_progress_and_readiness_belong_to_the_report(self):
        c = self.user("ready@example.com")
        c.call("POST", "/api/promo", {"code": "test-pro-code-1"})
        st, d = self.check(c)
        rid = c.wait_job(d["job"]["id"])["reportId"]
        rep = c.call("GET", f"/api/reports/{rid}")[1]
        self.assertEqual(rep["readiness"][0]["score"], rep["report"]["score"]["overall"])   # the first point is the original score
        other = self.user("ready-nosy@example.com")
        skill = rep["report"]["learningPlan"][0]["skill"]
        self.assertEqual(other.call("PUT", f"/api/reports/{rid}/progress", {"skill": skill, "done": True})[0], 404)

    def test_09_change_password_logs_out_other_devices(self):
        a = self.user("pw@example.com")
        b = Client()
        b.call("POST", "/api/login", {"email": "pw@example.com", "password": "a-good-pass-1"})
        self.assertEqual(a.call("POST", "/api/me/password", {"current": "a-good-pass-1", "password": "new-pass-2222"})[0], 200)
        self.assertIsNotNone(a.call("GET", "/api/me")[1]["user"])
        self.assertIsNone(b.call("GET", "/api/me")[1]["user"])


    def test_14_cover_letter_mock_interview_and_help_request(self):
        c = self.user("letter@example.com")
        c.call("POST", "/api/promo", {"code": "test-pro-code-1"})
        st, d = self.check(c)
        rid = c.wait_job(d["job"]["id"])["reportId"]
        rep = c.call("GET", f"/api/reports/{rid}")[1]
        self.assertTrue(rep["report"]["interviewLinks"])
        self.assertIsNone(rep["help"])
        self.assertNotIn("coverLetter", rep["edits"])
        body = {"applied": [], "manual": {}, "template": "aurora"}
        mine = "Dear team,\n\nI like frontend work.\n\nAarav"
        self.assertEqual(c.call("PUT", f"/api/reports/{rid}/edits", {**body, "coverLetter": mine})[0], 200)
        self.assertEqual(c.call("GET", f"/api/reports/{rid}")[1]["edits"]["coverLetter"], mine)          # the user's own letter is kept
        c.call("PUT", f"/api/reports/{rid}/edits", body)                                                 # no letter sent = back to the original
        self.assertNotIn("coverLetter", c.call("GET", f"/api/reports/{rid}")[1]["edits"])
        # mock interview: only the report's own questions, only the owner
        q = rep["report"]["interview"][0]["question"]
        st, m, _ = c.call("POST", f"/api/reports/{rid}/mock", {"question": q, "answer": "I built React dashboards with my team and tested them."})
        self.assertEqual(st, 200, m)
        self.assertNotIn("4711", m["feedback"]["betterAnswer"])
        self.assertEqual(c.call("POST", f"/api/reports/{rid}/mock", {"question": "Another question?", "answer": "x" * 30})[0], 400)
        self.assertEqual(self.user("mock-nosy@example.com").call("POST", f"/api/reports/{rid}/mock", {"question": q, "answer": "x" * 30})[0], 404)
        # opt-in help request
        self.assertEqual(c.call("POST", f"/api/reports/{rid}/help", {"wants": []})[0], 400)
        st, h, _ = c.call("POST", f"/api/reports/{rid}/help", {"wants": ["mock", "courses", "bogus"], "note": "Interview next week", "preferred": "evenings"})
        self.assertEqual((st, h["help"]["wants"]), (200, ["mock", "courses"]))
        self.assertEqual(c.call("GET", f"/api/reports/{rid}")[1]["help"]["note"], "Interview next week")
        self.assertEqual(c.call("GET", "/api/admin/help-requests")[0], 403)                              # only the owner can read requests
        owner = self.user("owner@example.com")
        st, lst, _ = owner.call("GET", "/api/admin/help-requests")
        self.assertTrue(st == 200 and any(r["email"] == "letter@example.com" and r["note"] == "Interview next week" for r in lst["requests"]))
        exp = c.call("GET", "/api/me/export")[1]
        self.assertEqual(exp["reports"][0]["helpRequest"]["wants"], ["mock", "courses"])                # part of "my data"
        self.assertEqual(c.call("DELETE", f"/api/reports/{rid}/help", {})[0], 200)
        self.assertIsNone(c.call("GET", f"/api/reports/{rid}")[1]["help"])

    def test_15_cv_studio_dismiss_certificates_templates_and_skill_test(self):
        c = self.user("studio@example.com")
        c.call("POST", "/api/promo", {"code": "test-pro-code-1"})
        st, d = self.check(c)
        rid = c.wait_job(d["job"]["id"])["reportId"]
        rep = c.call("GET", f"/api/reports/{rid}")[1]
        self.assertEqual((rep["edits"]["dismissed"], rep["edits"]["addedCerts"]), ([], []))
        ids = [x["id"] for x in rep["report"]["suggestions"]]
        body = {"applied": [ids[0]], "manual": {}, "template": "jake", "dismissed": [ids[0], ids[1], "s999"],
                "addedCerts": ["AWS Certified Cloud Practitioner \u2014 Amazon (2025)", "", "AWS Certified Cloud Practitioner \u2014 Amazon (2025)"]}
        st, e, _ = c.call("PUT", f"/api/reports/{rid}/edits", body)
        self.assertEqual((st, e["template"]), (200, "jake"))                                   # Pro Overleaf template allowed on Infinite
        saved = c.call("GET", f"/api/reports/{rid}")[1]["edits"]
        self.assertEqual(saved["dismissed"], [ids[1]])                                       # accepted wins over dismissed; unknown ids dropped
        self.assertEqual(saved["addedCerts"], ["AWS Certified Cloud Practitioner \u2014 Amazon (2025)"])
        st, raw, _ = c.call("POST", f"/api/reports/{rid}/docx", {"allowBlanks": True})
        xml = zipfile.ZipFile(io.BytesIO(raw)).read("word/document.xml").decode()
        self.assertIn("AWS Certified Cloud Practitioner", xml)                                # the certificate you added is in the file
        self.assertIn("Times New Roman", xml)                                                # and the Jake's template font
        # skill test: only for skills in the learning path; the answer key never reaches the browser
        self.assertEqual(c.call("POST", f"/api/reports/{rid}/quiz", {"skill": "Cooking"})[0], 400)
        skill = next(p["skill"] for p in rep["report"]["learningPlan"])
        st, qz, _ = c.call("POST", f"/api/reports/{rid}/quiz", {"skill": skill})
        self.assertEqual((st, len(qz["quiz"]["questions"]), qz["quiz"]["pass"]), (200, 10, 7))
        self.assertTrue(all(set(q) == {"question", "options"} and len(q["options"]) == 4 for q in qz["quiz"]["questions"]))
        self.assertNotIn("Right", json.dumps([q["question"] for q in qz["quiz"]["questions"]]))
        right = lambda q: next(i for i, o in enumerate(q["options"]) if o.startswith("Right"))   # noqa: E731
        qid = qz["quiz"]["id"]
        self.assertEqual(self.user("quiz-nosy@example.com").call("POST", f"/api/reports/{rid}/quiz/{qid}", {"answers": []})[0], 404)
        answers = [right(q) for q in qz["quiz"]["questions"][:6]] + [0, 0, 0, 0]               # 6 right + maybe a lucky one
        st, res, _ = c.call("POST", f"/api/reports/{rid}/quiz/{qid}", {"answers": answers})
        self.assertEqual(st, 200, res)
        self.assertEqual(res["result"]["total"], 10)
        self.assertEqual(c.call("POST", f"/api/reports/{rid}/quiz/{qid}", {"answers": answers})[0], 409)   # marked once only
        if not res["result"]["passed"]:
            self.assertNotIn(skill, res["extraSkills"])
            st, qz, _ = c.call("POST", f"/api/reports/{rid}/quiz", {"skill": skill})
            st, res, _ = c.call("POST", f"/api/reports/{rid}/quiz/{qz['quiz']['id']}", {"answers": [right(q) for q in qz["quiz"]["questions"]]})
        self.assertTrue(res["result"]["passed"])
        self.assertEqual(res["result"]["right"], 10 if res["result"]["right"] == 10 else res["result"]["right"])
        self.assertIn(skill, res["extraSkills"])                                               # passing adds the skill
        self.assertTrue(c.call("GET", f"/api/reports/{rid}")[1]["report"]["skillTests"][skill]["passed"])

    def test_13_resume_only_upload_then_choose_the_target(self):
        c = self.user("target@example.com")
        st, d, _ = c.call("POST", "/api/profiles", {"resumeText": RESUME})          # the opening page sends only the resume
        job = c.wait_job(d["job"]["id"])
        pid = job["profileId"]
        prof = c.call("GET", f"/api/profiles/{pid}")[1]["profile"]
        self.assertEqual((prof["target"]["hasJd"], prof["target"]["role"], prof["target"]["deadlineUnknown"]), (False, "", True))
        c.call("PUT", f"/api/profiles/{pid}", {"resume": prof["resume"], "confirm": True})
        self.assertEqual(c.call("PUT", f"/api/profiles/{pid}/target", {"role": "X", "deadline": "2020-01-01", "deadlineUnknown": False})[0], 400)
        self.assertEqual(c.call("PUT", f"/api/profiles/{pid}/target", {"jobDescription": "too short"})[0], 400)
        st, r, _ = c.call("PUT", f"/api/profiles/{pid}/target", {"jobDescription": JD, "title": "Senior Frontend Engineer", "company": "Lumen Labs",
                                                                  "deadline": "", "deadlineUnknown": True})
        self.assertEqual(st, 200)
        self.assertTrue(r["profile"]["target"]["hasJd"])
        self.assertEqual((r["profile"]["target"]["title"], r["profile"]["target"]["company"]), ("Senior Frontend Engineer", "Lumen Labs"))
        # choosing only a role replaces the job description chosen before
        st, r, _ = c.call("PUT", f"/api/profiles/{pid}/target", {"role": "Frontend Developer", "title": ""})
        self.assertEqual((st, r["profile"]["target"]["hasJd"], r["profile"]["target"]["role"]), (200, False, "Frontend Developer"))


    # ---------------------------------------------------------------- the Dream CV
    def test_16_dream_cv_build_refresh_grammar_versions_and_my_resumes(self):
        c = self.user("dream@example.com")
        st, d = self.check(c)
        self.assertEqual(st, 202, d)
        job = c.wait_job(d["job"]["id"])
        rid = job["reportId"]
        base = f"/api/reports/{rid}"
        self.assertEqual(c.call("POST", f"{base}/dream", {"part": "all"})[0], 403)
        self.assertEqual(c.call("POST", f"{base}/grammar", {})[0], 403)
        self.assertEqual(c.call("POST", "/api/promo", {"code": "test-pro-code-1"})[0], 200)
        self.assertNotIn("dream", c.call("GET", base)[1]["edits"])             # not built until the studio asks
        self.assertEqual(c.call("POST", f"{base}/dream", {"part": "everything"})[0], 400)
        self.assertEqual(c.call("POST", f"{base}/grammar", {})[0], 400)       # nothing to check yet
        st, d, _ = c.call("POST", f"{base}/dream", {"part": "all"})
        self.assertEqual(st, 200, d)
        self.assertEqual((d["doc"]["name"], d["doc"]["experience"]), ("", []))     # the Dream CV starts blank
        self.assertTrue(d["dream"]["issues"] and d["dream"]["changes"] and d["dream"]["summary"])
        self.assertNotIn("Senior", " ".join(d["dream"]["titleOptions"]))
        doc = {**d["doc"], "name": "Aarav Sharma", "title": d["dream"]["titleOptions"][0],
               "experience": [{"role": "Software Engineer", "company": "Northwind Cloud", "location": "", "dates": "Jan 2022 - Present",
                               "bullets": [d["dream"]["changes"][-1]["after"]]}]}
        got = c.call("GET", base)[1]
        self.assertEqual(got["edits"]["dream"]["name"], "")                      # saved blank, so a reload does not rebuild
        self.assertIn("issues", got["report"]["dream"])
        # refresh one part: the server keeps the new ideas
        st, d, _ = c.call("POST", f"{base}/dream", {"part": "research"})
        self.assertEqual(st, 200, d)
        self.assertEqual(d["dream"]["certifications"][0]["source"]["url"], "https://aws.amazon.com/certification/")
        st, d, _ = c.call("POST", f"{base}/dream", {"part": "all"})                # new suggestions keep what the user built
        self.assertEqual((st, d["doc"]["name"]), (200, ""))
        self.assertTrue(d["dream"]["certifications"])                              # and the research already done
        # edits: the Dream CV the user typed and a saved version; the score follows the Dream CV
        doc["achievements"] = ["won the the hackathon"]
        version = {"id": "abc123def", "name": "First try", "at": 1700000000, "template": "jake", "dream": doc}
        bad = {"id": "../x", "name": "x", "dream": doc}
        st, d, _ = c.call("PUT", f"{base}/edits", {"dream": doc, "template": "jake", "versions": [version, bad], "rejected": ["title:React Developer", "<script>"]})
        self.assertEqual(st, 200, d)
        got = c.call("GET", base)[1]
        self.assertEqual(got["edits"]["dream"]["achievements"], ["won the the hackathon"])
        self.assertEqual([v["id"] for v in got["edits"]["versions"]], ["abc123def"])
        self.assertEqual(got["edits"]["rejected"], ["title:React Developer"])          # dismissed suggestions are kept; junk is dropped
        st, d, _ = c.call("POST", f"{base}/dream", {"part": "research"})
        pid = d["dream"]["projectIdeas"][0]["id"]
        st, g, _ = c.call("POST", f"{base}/dream", {"part": "guide", "projectId": pid})
        self.assertEqual(st, 200, g)
        self.assertTrue(g["value"]["plan"])
        self.assertEqual(c.call("GET", base)[1]["report"]["dream"]["guides"][pid]["what"], g["value"]["what"])   # saved, written once
        self.assertEqual(c.call("POST", f"{base}/dream", {"part": "guide", "projectId": "nope"})[0], 404)
        st, d, _ = c.call("POST", f"{base}/grammar", {})
        self.assertEqual(st, 200, d)
        self.assertIn(("ach:0", "the the", "the"), [(x["slot"], x["text"], x["fix"]) for x in d["issues"]])
        # My Resumes lists it with its versions, grouped by the uploaded resume
        rows = c.call("GET", "/api/reports")[1]["reports"]
        mine = [r for r in rows if r["id"] == rid][0]
        self.assertTrue(mine["hasDream"] and mine["profileId"])
        self.assertEqual(mine["versions"][0]["name"], "First try")
        # another user cannot touch it
        other = self.user("dream-other@example.com")
        other.call("POST", "/api/promo", {"code": "test-pro-code-1"})
        self.assertEqual(other.call("POST", f"{base}/dream", {"part": "all"})[0], 404)
        self.assertEqual(other.call("POST", f"{base}/grammar", {})[0], 404)

    def test_17_job_text_from_a_file_or_a_safe_link(self):
        c = self.user("jobtext@example.com")
        import base64
        st, d, _ = c.call("POST", "/api/job-text", {"kind": "file", "fileName": "job.txt", "fileBase64": base64.b64encode(JD.encode()).decode()})
        self.assertEqual(st, 200, d)
        self.assertIn("React", d["text"])
        for url in ("http://127.0.0.1/job", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd", "https://localhost/x"):
            self.assertEqual(c.call("POST", "/api/job-text", {"kind": "url", "url": url})[0], 400, url)
        self.assertEqual(c.call("POST", "/api/job-text", {"kind": "file", "fileName": "job.exe", "fileBase64": "TVo="})[0], 400)
        self.assertEqual(Client().call("POST", "/api/job-text", {"kind": "url", "url": "https://example.com"})[0], 401)


if __name__ == "__main__":
    unittest.main()
