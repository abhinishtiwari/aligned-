"""One REAL run of the whole flow against a running server (costs a few rupees).
Usage from v1/:  py tests/live_check.py 4200 [full]
Steps: read resume -> confirm profile -> questions -> check. With "full" it also asks for role ideas and market research
(web search, costs more). The throw-away account is deleted at the end. Prints what to look at, saves the report JSON."""
import json
import os
import re
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_http as t  # noqa: E402

t.PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 4291
FULL = "full" in sys.argv[2:]
PASSWORD = "live-check-pass-1"
c = t.Client()
st, d, _ = c.call("POST", "/api/signup", {"name": "Live Check", "email": f"live{int(time.time())}@example.com", "password": PASSWORD})
assert st == 200, d


def wait(job_id):
    for _ in range(600):
        j = c.call("GET", f"/api/jobs/{job_id}")[1]["job"]
        if j["status"] in ("done", "error"):
            return j
        time.sleep(0.5)
    raise SystemExit("job did not finish")


def step(name, fn):
    t0 = time.time()
    out = fn()
    print(f"[{time.time() - t0:5.1f}s] {name}")
    return out


try:
    st, d, _ = c.call("POST", "/api/profiles", {"resumeText": t.RESUME, "jobDescription": t.JD, "jobTitle": "Senior Frontend Engineer", "company": "Lumen Labs"})
    assert st == 202, d
    job = step("read resume", lambda: wait(d["job"]["id"]))
    print("   ", job["status"], job.get("error", ""))
    if job["status"] != "done":
        sys.exit(1)
    pid = job["profileId"]
    prof = c.call("GET", f"/api/profiles/{pid}")[1]["profile"]
    r0 = prof["resume"]
    print("    field:", prof["field"], "| name:", r0["name"], "| jobs:", len(r0["experience"]), "| projects:", len(r0["projects"]),
          "| skill groups:", len(r0["skills"]), "| education:", len(r0["education"]))
    assert c.call("PUT", f"/api/profiles/{pid}", {"resume": r0, "confirm": True})[0] == 200
    qs = step("questions", lambda: c.call("POST", f"/api/profiles/{pid}/questions", {})[1]["profile"]["questions"])
    for q in qs:
        print(f"    [{q['topic']}] {q['question']}")
    if qs:
        c.call("PUT", f"/api/profiles/{pid}/answers", {"answers": {qs[0]["id"]: "Jest and Playwright"}})
    if FULL:
        roles = step("role ideas (web search)", lambda: c.call("POST", f"/api/profiles/{pid}/roles", {})[1]["profile"]["roles"])
        print("    market available:", roles["marketAvailable"], "| sources:", len(roles["sources"]))
        for x in roles["roles"]:
            print(f"    - {x['role']} | {x['reason'][:70]} | demand: {x['demand'][:60] or 'n/a'}")
    st, d, _ = c.call("POST", "/api/checks", {"profileId": pid})
    assert st == 202, d
    job = step("check", lambda: wait(d["job"]["id"]))
    print("   ", job["status"], job.get("error", ""))
    if job["status"] != "done":
        sys.exit(1)
    rep = c.call("GET", f"/api/reports/{job['reportId']}")[1]
    r = rep["report"]
    sc = r["score"]
    print("score:", sc["overall"], "->", sc["projected"], "grade", sc["grade"]["letter"], "|", sc["grade"]["why"], "| years", sc["years"])
    for p in sc["parts"]:
        print(f"   {p['label']:16} {p['score']:3} weight {p['weight']:3} counted={p['counted']}  {p['why']}")
    print("requirements:", [(q["label"], q.get("proofFound"), q["text"][:40]) for q in r["requirements"]])
    print("keywords:", [(k["keyword"], k["label"], k["importance"]) for k in r["keywords"]])
    text = " ".join([r.get("verdict", "")] + [a["action"] + " " + a["why"] for a in r.get("topActions", [])] +
                    [q.get("evidence", "") + " " + q.get("note", "") for q in r["requirements"]] + [r.get("coverLetter", "")])
    print("years mentioned anywhere:", sorted(set(re.findall(r"\b(\d+(?:\.\d+)?)\s*\+?\s*(?:years|yrs)\b", text))))
    print("blanks in cover letter:", re.findall(r"\[[^\]]{0,40}\]", r.get("coverLetter", "")))
    print("suggestions:", len(r["suggestions"]), "| with blanks:", sum("[" in s["after"] for s in r["suggestions"]), "| factCheck:", r.get("factCheck"))
    jd_words = t.JD.lower()
    print("learning (all must be in the job text):", [(p["skill"], p["gain"], p["hours"], p["skill"].lower() in jd_words) for p in r.get("learningPlan", [])])
    print("bullets scored:", len(r.get("bullets", [])), "| ats checks:", len(r.get("atsChecks", [])), "| interview:", len(r.get("interview", [])))
    print("cost of the check:", r.get("cost"), "| cached:", r.get("cached"))
    if FULL:
        mk = step("market research (web search)", lambda: c.call("POST", f"/api/reports/{job['reportId']}/market", {})[1]["market"])
        print("    available:", mk["available"], "| sources:", len(mk["sources"]))
        for k in ("demand", "salary", "companies"):
            for it in mk[k]:
                print(f"    {k}: {json.dumps(it, ensure_ascii=False)[:170]}")
    out = os.path.join(os.environ.get("TEMP", "."), f"aligned-live-{int(time.time())}.json")
    json.dump(r, open(out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("saved:", out)
finally:
    print("delete throw-away account:", c.call("POST", "/api/me/delete", {"password": PASSWORD})[0])
