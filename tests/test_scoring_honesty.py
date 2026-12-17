"""The score must follow evidence, not pasted keywords. Run from v1/:  py -m unittest tests.test_scoring_honesty  (or discover)"""
import copy
import datetime
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))
import scoring as s  # noqa: E402
import truth  # noqa: E402
from textutil import norm  # noqa: E402

T = datetime.date(2026, 12, 4)
KEYS = ["Python", "SQL", "Tableau", "Excel", "Power BI", "Pandas"]
CORE = {
    "requirements": [
        {"text": "Strong Python and SQL for data analysis", "importance": "must", "status": "missing"},
        {"text": "Build dashboards in Tableau or Power BI", "importance": "must", "status": "missing"},
        {"text": "Advanced Excel reporting", "importance": "nice", "status": "missing"},
    ],
    "keywords": [{"keyword": k, "importance": 4} for k in KEYS],
    "atsChecks": [{"check": "Contact details", "status": "fail", "detail": "AI said so about the original"}],
    "issues": [{"area": "Grammar", "problem": "spelling mistake", "original": "recieved the reports weekly"}],
}
BASE = {
    "name": "Asha Rao", "title": "Data Analyst", "contact": ["asha@example.com", "+91 98765 43210"], "summary": "Analyst who likes clear reports.",
    "skills": [{"category": "Skills", "items": ["Communication", "Teamwork"]}],
    "experience": [{"role": "Analyst", "company": "Acme", "location": "", "dates": "Jan 2023 - Present",
                    "bullets": ["Responsible for weekly reports", "Helped the team with ad hoc requests"]}],
    "projects": [], "education": [{"degree": "B.Com", "school": "Pune University", "dates": "2019 - 2022", "details": ""}],
    "certifications": [], "achievements": [],
}


def score(resume, core=CORE):
    return s.compute(copy.deepcopy(core), resume, today=T)


class Honesty(unittest.TestCase):
    def test_keyword_dump_barely_helps_and_is_flagged(self):
        base = score(BASE)
        dumped = copy.deepcopy(BASE)
        dumped["skills"].append({"category": "Tools", "items": KEYS})
        dumped["summary"] += " " + ", ".join(KEYS)        # repeating the words adds nothing
        after = score(dumped)
        self.assertLessEqual(after["overall"] - base["overall"], 15)
        self.assertTrue(after["stuffing"])
        self.assertIsNone(base["stuffing"])
        self.assertTrue(all(r.get("listedOnly") for r in after["requirements"] if r["status"] == "partial"))

    def test_real_bullets_raise_the_score_clearly(self):
        base = score(BASE)
        dumped = copy.deepcopy(BASE)
        dumped["skills"].append({"category": "Tools", "items": KEYS})
        honest = copy.deepcopy(BASE)
        honest["experience"][0]["bullets"] = [
            "Built 12 Tableau dashboards for 40 sales managers, cutting weekly reporting time by 6 hours",
            "Wrote Python and Pandas scripts to clean 2 million rows of SQL exports every month",
            "Automated Excel and Power BI reports used by 3 teams",
        ]
        up = score(honest)
        self.assertGreaterEqual(up["overall"] - base["overall"], 25)
        self.assertGreater(up["overall"], score(dumped)["overall"] + 10)
        self.assertEqual({k["label"] for k in up["keywords"]}, {"Demonstrated"})

    def test_same_input_same_score(self):
        runs = {score(BASE)["overall"] for _ in range(5)}
        self.assertEqual(len(runs), 1)

    def test_ats_follows_the_edited_resume_not_the_old_ai_answer(self):
        bare = copy.deepcopy(BASE)
        bare["contact"] = []
        low = next(p for p in score(bare)["parts"] if p["key"] == "ats")["score"]
        high = next(p for p in score(BASE)["parts"] if p["key"] == "ats")["score"]
        self.assertGreater(high, low)
        self.assertEqual(high, 100)

    def test_fixed_spelling_issue_stops_counting(self):
        before = copy.deepcopy(BASE)
        before["experience"][0]["bullets"].append("recieved the reports weekly")
        w0 = next(p for p in score(before)["parts"] if p["key"] == "writing")["score"]
        w1 = next(p for p in score(BASE)["parts"] if p["key"] == "writing")["score"]
        self.assertGreater(w1, w0)

    def test_a_requirement_can_reach_full_credit_and_score_can_pass_90(self):
        strong = copy.deepcopy(BASE)
        strong["summary"] = "Data analyst with 3 years of reporting work."
        strong["experience"][0]["dates"] = "Jan 2020 - Present"
        strong["experience"][0]["bullets"] = [
            "Built 12 Tableau and Power BI dashboards for 40 managers, cutting reporting time by 6 hours a week",
            "Wrote Python and Pandas scripts to clean 2 million rows of SQL data each month, saving 10 hours",
            "Automated Excel reports used by 3 teams, raising on-time delivery to 98%",
        ]
        strong["skills"] = [{"category": "Tools", "items": KEYS}]
        res = score(strong)
        self.assertGreaterEqual(res["overall"], 90, [(p["key"], p["score"]) for p in res["parts"]])


class HeadlineAddsUp(unittest.TestCase):
    def test_headline_equals_the_shown_job_match_parts(self):
        honest = copy.deepcopy(BASE)
        honest["experience"][0]["bullets"] = ["Built 12 Tableau dashboards for 40 sales managers, cutting reporting time by 6 hours",
                                              "Wrote Python scripts to clean SQL exports"]
        honest["skills"].append({"category": "Tools", "items": ["Excel", "Power BI"]})
        for r in (BASE, honest):
            res = score(r)
            shown = [p for p in res["jobMatch"]["parts"] if p["counted"]]
            self.assertEqual(sum(p["weight"] for p in shown), 100)
            self.assertEqual(res["overall"], round(sum(p["score"] * p["weight"] for p in shown) / 100))
            self.assertEqual(res["jobMatch"]["score"], res["overall"])

    def test_before_score_uses_the_current_formula(self):
        import api
        data = {"core": copy.deepcopy(CORE), "resume": copy.deepcopy(BASE), "score": {"overall": 63, "parts": []}}
        live = api._score(data, {"applied": [], "manual": {}, "extraSkills": []})
        self.assertEqual(live["beforeScore"], score(BASE)["overall"])   # not the 63 saved by an older formula
        self.assertEqual(live["delta"], 0)                              # no edits, no change


class Wording(unittest.TestCase):
    def test_special_characters_are_found(self):
        found = {norm(t) for t in s.terms_in("Built services in C++ and C#, Node.js, CI/CD pipelines, Power BI")}
        for want in ("c++", "c#", "node.js", "ci/cd", "power bi"):
            self.assertIn(norm(want), found, want)

    def test_light_reword_is_not_an_upgrade(self):
        old = "Built a dashboard for the sales team using Tableau"
        self.assertTrue(truth._same(old, "Built a dashboard for the sales team with Tableau"))
        self.assertFalse(truth._same(old, "Cut weekly reporting time by [X%] by building a Tableau dashboard that 40 sales managers use daily"))


if __name__ == "__main__":
    unittest.main()
