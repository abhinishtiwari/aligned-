"""Score engine, fact check and pipeline (fake AI, no network). Run from v1/:  py -m unittest discover -s tests"""
import datetime
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "backend"))
import config  # noqa: E402
import pipeline  # noqa: E402
import scoring as s  # noqa: E402
import truth  # noqa: E402
from errors import ApiError  # noqa: E402
from textutil import norm, read_upload  # noqa: E402

T = datetime.date(2026, 12, 4)
FX = os.path.join(HERE, "fixtures")
JD = open(os.path.join(FX, "sample_job.txt"), encoding="utf-8").read()
RESUME_TEXT = open(os.path.join(FX, "sample_resume.txt"), encoding="utf-8").read()
FAKE = json.load(open(os.path.join(FX, "fake_analysis.json"), encoding="utf-8"))
SETTINGS = config.load(overrides={"FAKE_AI": "1", "GEMINI_API_KEY": ""})


def run_fake(answers=None, jd=JD, role=""):
    """The new flow in fake-AI mode: read the resume into a profile, then check the confirmed profile against the job."""
    parsed = pipeline.run_parse(SETTINGS, {"kind": "parse", "text": RESUME_TEXT}, lambda _: None)
    req = {"kind": "check", "profileId": "p1", "resume": parsed["resume"], "answers": answers or [], "jd": jd, "role": role,
           "title": "Senior Frontend Engineer", "company": "Lumen Labs", "deadline": pipeline.parse_deadline(None, True, T)}
    return pipeline.run_check(SETTINGS, req, lambda _: None, T)


class Matching(unittest.TestCase):
    def test_aliases_and_words(self):
        self.assertTrue(s.has_term("React", norm("built apps in React.js")))
        self.assertTrue(s.has_term("Kubernetes", norm("ran k8s clusters")))
        self.assertFalse(s.has_term("Java", norm("JavaScript developer")))
        self.assertTrue(s.has_term("experience", norm("4 years experiance")))  # one small typo in a long word

    def test_specific_proves_general(self):
        self.assertTrue(s.proves("SQL", norm("wrote PostgreSQL queries")))
        self.assertFalse(s.proves("PostgreSQL", norm("wrote SQL queries")))

    def test_vocab_ignores_plain_english(self):
        self.assertEqual(s.terms_in("We rest and express our go-to spark of ideas"), [])
        self.assertEqual(s.terms_in("React Testing Library and React"), ["react testing library", "react"])


class Dates(unittest.TestCase):
    def test_years(self):
        self.assertEqual(s.parse_range("Jan 2022 - Present", T), (2022 * 12, 2026 * 12 + 12))
        self.assertEqual(s.merged_months([(0, 12, 1.0), (6, 18, 1.0)]), 18)
        self.assertEqual(s.years_from_text(RESUME_TEXT, T), 5.3)   # 60 months + 6 months internship at half
        self.assertIsNone(s.years_from_text("I worked 2020 - 2022", T))


class JobParsing(unittest.TestCase):
    def test_lines_skip_duties(self):
        lines = s.job_requirement_lines(JD)
        self.assertEqual(len(lines), 9)
        self.assertFalse(any("ship product" in x["text"] for x in lines))
        self.assertEqual([x["importance"] for x in lines].count("nice"), 3)

    def test_keywords_fixed(self):
        kws = {k["keyword"]: k["importance"] for k in s.job_keywords(JD)}
        self.assertEqual(kws["GraphQL"], 2)
        self.assertEqual(kws["Next.js"], 5)  # in duties and requirements
        self.assertIn("CI/CD", kws)
        self.assertEqual(s.job_keywords(JD), s.job_keywords(JD))


class Engine(unittest.TestCase):
    def test_grades(self):
        R = lambda imp, st: {"text": "x", "importance": imp, "status": st}  # noqa: E731
        self.assertEqual(s.grade([R("must", "met"), R("nice", "met")], [])["letter"], "A")
        self.assertEqual(s.grade([R("must", "met"), R("nice", "missing")], [])["letter"], "B")
        self.assertEqual(s.grade([R("must", "met"), R("must", "partial"), R("must", "missing")], [])["letter"], "C")
        self.assertEqual(s.grade([R("must", "missing"), R("must", "missing"), R("must", "met")], [])["letter"], "D")
        self.assertEqual(s.grade([R("must", "met")], [{"status": "fail"}])["letter"], "C")

    def test_quotes(self):
        src = norm("Built React and TS dashboards for 18,000 users. Made a dashboard using Next.js and TypeScript")
        self.assertTrue(s.quote_found("Built React and TS dashboards", src))
        self.assertTrue(s.quote_found("Built React and TS dashboards... Made a dashboard using Next.js", src))
        self.assertFalse(s.quote_found("Led a team of 9 engineers", src))

    def test_cliches_keep_sense(self):
        self.assertEqual(s.swap_cliches("Leveraged a robust, results-driven pipeline")[0], "Used a reliable pipeline")
        self.assertEqual(s.swap_cliches("I am passionate about tests")[1], 0)
        self.assertEqual(s.swap_cliches("Dear X,\n\nThanks")[0], "Dear X,\n\nThanks")

    def test_finish_prose(self):
        out = s.finish_prose("Over [X] years I built apps. I cut cost by [X%]. Thanks.\n[Your Name]", 5.3, "Aarav")
        self.assertEqual(out, "Over 5 years I built apps. Thanks.\nAarav")


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = run_fake()

    def test_deterministic(self):
        again = run_fake()
        self.assertEqual(again["score"], self.d["score"])

    def test_scores(self):
        sc = self.d["score"]
        self.assertTrue(0 < sc["overall"] <= sc["projected"] <= 100)
        self.assertEqual(sc["grade"]["letter"], "C")
        self.assertEqual(sc["years"], 5.3)
        self.assertEqual(sc["knockouts"][0]["status"], "pass")
        self.assertEqual(sum(p["weight"] for p in sc["parts"]), 100)

    def test_fake_quote_does_not_count(self):
        aws = next(r for r in self.d["requirements"] if "Amazon" in r["text"])
        self.assertFalse(aws["proofFound"])  # the AI's quote is invented ...
        self.assertEqual(aws["evidence"], "")  # ... so it is never shown as proof ...
        self.assertEqual(aws["checkedBy"], "rules")  # ... but the work bullets really show AWS + CI/CD
        self.assertIn("Your work shows", aws["note"])

    def test_fact_check(self):
        sug = {x["slot"]: x for x in self.d["suggestions"]}
        self.assertNotIn("title:-1:-1", sug)                       # would add "Senior"
        self.assertNotIn("experience:0:3", sug)                    # only a full stop added
        self.assertNotIn("Led", sug["experience:0:2"]["after"])    # helped -> led is softened
        self.assertNotIn("helped", sug["experience:0:2"].get("warning", "").lower())  # "contributed to" keeps the helper meaning
        self.assertNotIn("45", sug["experience:0:0"]["after"])     # invented number
        self.assertNotIn("Jest", sug["skills:0:-1"]["after"])      # skill not in the resume
        self.assertNotIn("leveraging", sug["projects:0:0"]["after"])
        self.assertFalse(any(x["slot"].startswith("experience:7") for x in self.d["suggestions"]))
        blanks = sum("[" in x["after"] for x in self.d["suggestions"])
        self.assertLessEqual(blanks, -(-len(self.d["suggestions"]) // 3))

    def test_helper_turned_doer_is_flagged(self):
        resume = {"experience": [{"role": "Engineer", "bullets": ["Helped with migrating REST services to Node.js"]}]}
        data = {"resume": resume, "keywords": [], "coverLetter": "", "interview": [],
                "suggestions": [{"section": "experience", "itemIndex": 0, "bulletIndex": 0, "type": "Impact",
                                 "before": "Helped with migrating REST services to Node.js", "after": "Migrated REST services to Node.js"}]}
        out = truth.check_edits("Helped with migrating REST services to Node.js", data)
        self.assertIn("keep 'Helped'", out["suggestions"][0]["warning"])

    def test_cover_letter_ready_to_send(self):
        cl = self.d["coverLetter"]
        self.assertNotIn("[", cl)
        self.assertIn("5 years", cl)
        self.assertTrue(cl.endswith("Aarav Sharma"))
        self.assertNotIn("spearheaded", cl)
        self.assertIn("\n\n", cl)

    def test_keywords_only_from_job(self):
        names = [k["keyword"].lower() for k in self.d["keywords"]]
        self.assertNotIn("blockchain", names)
        self.assertIn("real-time data", names)

    def test_learning_points_are_calculated(self):
        pw = next(p for p in self.d["learningPlan"] if p["skill"] == "Playwright")
        self.assertGreater(pw["gain"], 0)
        self.assertEqual(pw["gainSource"], "calculated")
        for gone in ("hours", "hoursRange", "hoursSource"):     # no hours anywhere: they cannot be known for one person
            self.assertNotIn(gone, pw)

    def test_three_labels_everywhere(self):
        labels = {"Demonstrated", "Mentioned only", "Not found"}
        self.assertTrue(all(k["label"] in labels for k in self.d["keywords"]))
        self.assertTrue(all(r["label"] in labels for r in self.d["requirements"]))
        for k in self.d["keywords"]:
            self.assertEqual(k["label"], s.LABEL_OF_WHERE[k["where"]])

    def test_radar_comes_from_labels_not_ai(self):
        credit = {"Demonstrated": 100, "Mentioned only": 50, "Not found": 0}
        self.assertTrue(self.d["skillRadar"])
        for row in self.d["skillRadar"]:
            self.assertEqual(row["you"], credit[row["label"]])
            self.assertEqual(row["job"], 100)
        self.assertNotEqual([r["you"] for r in self.d["skillRadar"]], [r["you"] for r in FAKE["skillRadar"]])

    def test_plan_only_has_job_skills_and_code_links(self):
        jd_norm = norm(JD)
        gaps = {k["keyword"] for k in self.d["keywords"] if k["label"] != "Demonstrated"}
        self.assertTrue(self.d["learningPlan"])
        for p in self.d["learningPlan"]:
            self.assertIn(p["skill"], gaps)                     # only skills the resume does not demonstrate ...
            self.assertTrue(s.has_term(p["skill"], jd_norm))    # ... and that the job really names
            self.assertTrue(p["links"][0]["url"].startswith("https://www.udemy.com/courses/search/?q="))
            self.assertNotIn("resources", p)
            self.assertNotIn("price", json.dumps(p).lower())

    def test_short_plan_follows_days_left(self):
        self.assertEqual(self.d["deadline"], {"days": 2, "assumed": True, "date": ""})   # no date given = "I don't know" = 2 days
        flags = [p["inQuickPlan"] for p in self.d["learningPlan"]]
        self.assertEqual(sum(flags), min(2, len(flags)))
        self.assertEqual(flags, sorted(flags, reverse=True))   # the short plan is the top of the list


    def test_edits_rescore(self):
        import api
        base = api._score(self.d, {"applied": [], "manual": {}, "extraSkills": []})
        self.assertEqual(base["overall"], self.d["score"]["overall"])
        allin = api._score(self.d, {"applied": [x["id"] for x in self.d["suggestions"]], "manual": {}, "extraSkills": []})
        self.assertEqual(allin["overall"], self.d["score"]["projected"])
        typed = api._score(self.d, {"applied": [], "manual": {"exp:0:b:3": "Wrote Jest and Playwright tests for 40 React screens"},
                                    "extraSkills": []})
        self.assertGreater(typed["overall"], base["overall"])


class NonTechAndSaving(unittest.TestCase):
    JD_DATA = ("Data Entry Executive\n\nRequirements\n- Good typing speed and accuracy in data entry\n"
               "- Working knowledge of MS Excel and Google Sheets\n- Basic knowledge of Tally\n- Clear written English\n\n"
               "Nice to have\n- Experience with CRM tools\n")
    AI = {"resume": {"name": "Riya Das", "title": "Data Entry Operator", "contact": [], "summary": "Fresher with a data entry internship.",
                     "skills": [{"category": "Tools", "items": ["MS Excel", "Tally"]}],
                     "experience": [{"role": "Data Entry Intern", "company": "ABC Traders", "location": "", "dates": "Jun 2025 - Aug 2025",
                                     "bullets": ["Entered 200 records a day into MS Excel with few errors", "Checked data entry sheets for mistakes"]}],
                     "projects": [], "education": [], "certifications": [], "achievements": []},
          "requirements": [], "extraKeywords": [{"keyword": "written English"}, {"keyword": "Blockchain"}], "atsChecks": [], "issues": [],
          "suggestions": [], "coverLetter": "", "interview": [],
          "learningPlan": [{"skill": "CRM", "hours": 6, "why": "The job lists CRM tools as a bonus.", "project": "Log 20 sample leads"},
                           {"skill": "Blockchain", "hours": 50, "why": "x", "project": "y"}]}

    def _assemble(self, deadline=None):
        text = "Riya Das\nEntered 200 records a day into MS Excel with few errors. Skills: MS Excel, Tally. Data Entry Intern at ABC Traders."
        req = {"jd": self.JD_DATA, "title": "Data Entry Executive", "company": "", "deadline": deadline or pipeline.parse_deadline(None, True, T)}
        return pipeline.assemble(json.loads(json.dumps(self.AI)), text, req, s.job_requirement_lines(self.JD_DATA), T)

    def test_non_tech_job_gets_real_keywords_and_no_free_points(self):
        d = self._assemble()
        by = {k["keyword"].lower(): k for k in d["keywords"]}
        self.assertEqual(by["data entry"]["label"], "Demonstrated")      # shown in a real work line
        self.assertEqual(by["tally"]["label"], "Mentioned only")         # only in the skills list
        self.assertEqual(by["crm"]["label"], "Not found")
        self.assertEqual(by["crm"]["importance"], 2)                      # "Nice to have" section, calculated by code
        self.assertIn("written english", by)                              # AI extra term kept because the job writes it ...
        self.assertNotIn("blockchain", by)                                # ... and a term the job does not write is dropped
        kw = next(p for p in d["score"]["parts"] if p["key"] == "keywords")
        self.assertTrue(kw["counted"])
        self.assertLess(kw["score"], 100)
        self.assertEqual([p["skill"].lower() for p in d["learningPlan"] if p["skill"].lower() == "blockchain"], [])
        crm = next(p for p in d["learningPlan"] if p["skill"] == "CRM")
        self.assertEqual(crm["why"], "The job lists CRM tools as a bonus.")

    def test_no_keywords_means_the_part_is_left_out(self):
        core = {"requirements": [{"text": "Hard worker", "importance": "must", "status": "missing"}], "keywords": [], "atsChecks": [], "issues": []}
        res = s.compute(core, {"experience": [{"role": "Intern", "dates": "Jun 2025 - Aug 2025", "bullets": ["Entered data daily"]}]}, None, T)
        kw = next(p for p in res["parts"] if p["key"] == "keywords")
        self.assertFalse(kw["counted"])
        self.assertEqual(kw["weight"], 0)
        counted = [p for p in res["parts"] if p["counted"]]
        self.assertEqual(sum(p["weight"] for p in counted), 100)
        jm_shown = [p for p in res["jobMatch"]["parts"] if p["counted"]]
        self.assertEqual(sum(p["weight"] for p in jm_shown), 100)
        self.assertEqual(res["overall"], round(sum(p["score"] * p["weight"] for p in jm_shown) / 100))

    def test_deadline_rules(self):
        self.assertEqual(pipeline.parse_deadline(None, True, T), {"days": 2, "assumed": True, "date": ""})
        self.assertEqual(pipeline.parse_deadline("", False, T)["days"], 2)
        self.assertEqual(pipeline.parse_deadline("2026-12-11", False, T), {"days": 7, "assumed": False, "date": "2026-12-11"})
        self.assertEqual(pipeline.parse_deadline("2026-12-04", False, T)["days"], 1)    # today counts as one day
        for bad in ("2026-12-01", "not-a-date"):
            with self.assertRaises(ApiError):
                pipeline.parse_deadline(bad, False, T)
        self.assertEqual(s.plan_skill_count(2), 2)
        self.assertEqual(s.plan_skill_count(90), s.MAX_PLAN_SKILLS)

    def test_report_saves_score_and_grade(self):
        import tempfile
        import store
        old = store._path
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store.init(__import__("pathlib").Path(tmp))
                user = store.create_user("t@example.com", "Test", "", b"s" * 16, b"h" * 32)
                d = self._assemble()
                store.save_report(user["id"], d, 90)
                row = store.list_reports(user["id"])[0]
                self.assertEqual(row["score"], d["score"]["overall"])
                self.assertEqual(row["grade"], d["score"]["grade"]["letter"])
        finally:
            store._path = old


class FlowSteps(unittest.TestCase):
    """Profile, question bot, role discovery, market research, user evidence (all with fake AI answers)."""

    def test_profile_is_read_once_and_has_a_field(self):
        parsed = pipeline.run_parse(SETTINGS, {"kind": "parse", "text": RESUME_TEXT}, lambda _: None)
        self.assertEqual(parsed["field"], "software")
        self.assertTrue(parsed["resume"]["experience"])
        # what the AI later sees has labels instead of the real phone, email and links
        seen = pipeline.profile_for_ai(parsed["resume"])["contact"]
        self.assertIn("[email address]", seen)
        self.assertIn("[phone number]", seen)
        self.assertIn("[link]", seen)
        self.assertIn("Bengaluru", seen)     # a city is not private enough to hide, and it helps the ATS check
        self.assertFalse(any("@" in c or "98765" in c or "github" in c for c in seen))
        self.assertEqual(pipeline.profile_for_ai(parsed["resume"])["name"], "")
        self.assertNotIn("@", pipeline.profile_summary(parsed["resume"], "software"))

    def test_questions_are_filtered_by_code(self):
        resume = pipeline.run_parse(SETTINGS, {"kind": "parse", "text": RESUME_TEXT}, lambda _: None)["resume"]
        qs = pipeline.make_questions(SETTINGS, resume, "software")
        topics = [q["topic"] for q in qs]
        self.assertNotIn("years", topics)      # the resume has dated jobs, so it is not asked
        self.assertNotIn("sales", topics)      # not a sales resume
        self.assertEqual(len(qs), len({q["question"] for q in qs}))   # no repeated question
        self.assertIn("cloud", topics)         # a software resume may be asked about cloud
        by = {q["topic"]: q for q in qs}       # answer buttons come with each question
        self.assertEqual((by["internship"]["kind"], by["internship"]["options"]), ("choice", ["Paid", "Unpaid"]))
        self.assertEqual(by["tools"]["kind"], "multi")
        self.assertEqual((by["certificates"]["kind"], by["certificates"]["options"]), ("text", []))   # one option is not a real choice
        junk = pipeline.clean_questions([{"topic": "tools", "question": "Which tools did you use?", "kind": "multi",
                                          "options": ["Jest", "jest", "", "x " * 20, "Cypress", "A", "B", "C", "D"]}], resume, "software")
        self.assertEqual(junk[0]["options"], ["Jest", "Cypress", "A", "B", "C", "D"])      # repeats, empty and long ones dropped, 6 at most
        self.assertEqual(pipeline.clean_questions([{"topic": "tools", "question": "Which tools did you use?"}], resume, "software")[0]["kind"], "text")
        self.assertEqual([q["id"] for q in qs], [f"q{i}" for i in range(1, len(qs) + 1)])
        self.assertNotIn("cloud", [q["topic"] for q in pipeline.make_questions(SETTINGS, resume, "hr")])

    def test_no_answers_are_not_evidence(self):
        qs = [{"id": "q1", "topic": "tools", "question": "Which tools?"}, {"id": "q2", "topic": "cloud", "question": "Cloud?"},
              {"id": "q3", "topic": "other", "question": "Anything?"}, {"id": "q4", "topic": "other", "question": "Skipped?"}]
        ans = pipeline.clean_answers(qs, {"q1": "Jest, Playwright", "q2": "No, I have not used any", "q3": "  Tally  ", "q9": "ignored"})
        self.assertTrue(ans["q1"]["counted"])
        self.assertFalse(ans["q2"]["counted"])        # a "no" is kept but never counted as proof
        self.assertEqual(ans["q3"]["answer"], "Tally")
        self.assertFalse(ans["q4"]["counted"])         # skipped
        self.assertEqual([a["answer"] for a in pipeline.confirmed_answers(ans)], ["Jest, Playwright", "Tally"])

    def test_confirmed_answer_makes_a_skill_demonstrated(self):
        base = run_fake()
        pw = next(k for k in base["keywords"] if k["keyword"] == "Playwright")
        self.assertEqual(pw["label"], "Not found")
        d = run_fake(answers=[{"question": "Which testing tools have you used?", "answer": "Jest, Playwright"}])
        pw2 = next(k for k in d["keywords"] if k["keyword"] == "Playwright")
        self.assertEqual((pw2["label"], pw2["where"]), ("Demonstrated", "user"))
        self.assertGreater(d["score"]["overall"], base["score"]["overall"])
        self.assertNotIn("Playwright", [p["skill"] for p in d["learningPlan"]])   # no longer a gap
        self.assertEqual(d["confirmed"][0]["answer"], "Jest, Playwright")
        self.assertEqual(d["evidence"], ["Jest, Playwright"])
        # the question text itself must never count as proof (it also names tools)
        q_only = run_fake(answers=[{"question": "Have you used Playwright?", "answer": "Yes"}])
        self.assertEqual(next(k for k in q_only["keywords"] if k["keyword"] == "Playwright")["label"], "Not found")

    def test_roles_have_demand_only_with_sources(self):
        resume = pipeline.run_parse(SETTINGS, {"kind": "parse", "text": RESUME_TEXT}, lambda _: None)["resume"]
        out = pipeline.discover_roles(SETTINGS, resume, "software")
        self.assertEqual([r["role"] for r in out["roles"]], ["Frontend Developer", "UI Engineer", "QA Automation Engineer"])   # duplicate dropped
        self.assertTrue(out["marketAvailable"])
        self.assertTrue(out["roles"][0]["demand"])
        self.assertEqual(out["roles"][1]["demand"], "")          # "no data found" is never shown as demand

    def test_role_only_check_uses_searched_skills_and_says_so(self):
        d = run_fake(jd="", role="Frontend Developer")
        self.assertEqual(d["jobSource"]["kind"], "role-search")
        self.assertTrue(d["jobSource"]["sources"])
        names = {k["keyword"].lower() for k in d["keywords"]}
        self.assertTrue({"react", "typescript"} <= names)        # only words that are in the searched job text
        self.assertNotIn("blockchain", names)
        self.assertIn(d["score"]["grade"]["letter"], "ABCD")
        with self.assertRaises(ApiError):                          # no role and no job: nothing to check against
            run_fake(jd="", role="")

    def test_market_items_have_source_and_estimate_flag(self):
        m = pipeline.market(SETTINGS, {"targetRole": "Frontend Developer", "company": "", "jobExcerpt": JD})
        self.assertTrue(m["available"])
        self.assertEqual(len(m["salary"]), 2)
        named, unnamed = m["salary"]
        self.assertTrue(named["named"] and not named["estimate"])      # source is a page the search returned
        self.assertTrue(unnamed["estimate"])                            # unknown blog = estimate
        self.assertEqual(unnamed["asOf"], "not stated")
        self.assertTrue(all(x["source"] for x in m["demand"] + m["companies"]))

    def test_no_job_requirements_means_no_free_points_and_no_grade(self):
        res = s.compute({"requirements": [], "keywords": [], "atsChecks": [], "issues": []},
                        {"experience": [{"role": "Intern", "dates": "Jun 2025 - Aug 2025", "bullets": ["Entered data daily"]}]}, None, T)
        left_out = {p["key"] for p in res["parts"] if not p["counted"]}
        self.assertEqual(left_out, {"requirements", "keywords", "experience"})
        self.assertEqual(sum(p["weight"] for p in res["parts"]), 100)
        self.assertEqual(res["grade"]["label"], "Not enough job detail")


class PersonalPathAndInterview(unittest.TestCase):
    def test_learning_step_is_personal_only_when_the_skill_is_really_on_the_resume(self):
        resume = pipeline.run_parse(SETTINGS, {"kind": "parse", "text": RESUME_TEXT}, lambda _: None)["resume"]
        kws = [{"keyword": "Playwright", "importance": 5, "label": "Not found"}, {"keyword": "GraphQL", "importance": 4, "label": "Not found"},
               {"keyword": "Kubernetes", "importance": 2, "label": "Not found"}]
        ai = [{"skill": "Playwright", "why": "Testing matters here.", "buildOn": "React", "firstStep": "Test one screen you already built.", "project": "p", "hours": 9},
              {"skill": "GraphQL", "buildOn": "Rust"},            # Rust is not on the resume
              {"skill": "Kubernetes", "buildOn": "Kubernetes"}]   # the same skill is not "what you already know"
        plan = pipeline.build_learning_plan(ai, kws, resume)
        self.assertEqual([p["buildOn"] for p in plan], ["React", "", ""])
        self.assertEqual(plan[0]["firstStep"], "Test one screen you already built.")
        self.assertTrue(all("hours" not in p for p in plan))
        self.assertTrue(plan[1]["why"].startswith("The job asks for GraphQL"))     # a plain fallback, nothing invented

    def test_one_skill_per_day_and_interview_links_are_built_in_code(self):
        d = run_fake()
        quick = [p for p in d["learningPlan"] if p["inQuickPlan"]]
        self.assertEqual([p["day"] for p in quick], list(range(1, len(quick) + 1)))
        self.assertTrue(all(p["day"] == 0 for p in d["learningPlan"] if not p["inQuickPlan"]))
        links = d["interviewLinks"]
        self.assertTrue(links and all(x["url"].startswith("https://") for x in links))
        self.assertTrue(any("Senior Frontend Engineer" in x["label"] for x in links))

    def test_score_parts_explain_themselves(self):
        d = run_fake()
        for p in d["score"]["parts"]:
            self.assertTrue(p["means"] and p["improve"])

    def test_mock_feedback_cannot_add_facts(self):
        d = run_fake()
        q = d["interview"][0]["question"]
        fb = pipeline.mock_feedback(SETTINGS, d, q, "I built React dashboards with my team and tested them carefully.")
        self.assertTrue(fb["strengths"] and fb["improve"])
        self.assertNotIn("4711", fb["betterAnswer"])             # the invented number is removed ...
        self.assertNotIn("[", fb["betterAnswer"])                # ... and so is the sentence that held it
        self.assertIn("React", fb["betterAnswer"])
        self.assertGreaterEqual(fb["removed"], 1)
        with self.assertRaises(ApiError):
            pipeline.mock_feedback(SETTINGS, d, "A question that is not on the list?", "x" * 40)
        with self.assertRaises(ApiError):
            pipeline.mock_feedback(SETTINGS, d, q, "short")


class SkillTest(unittest.TestCase):
    def test_quiz_is_checked_shuffled_and_marked_by_code(self):
        d = run_fake()
        skill = d["learningPlan"][0]["skill"]
        q = pipeline.make_quiz(SETTINGS, d, skill)
        self.assertEqual((len(q["questions"]), q["pass"]), (10, 7))               # broken and repeated questions dropped
        for item, k in zip(q["questions"], q["key"]):
            self.assertTrue(item["options"][k].startswith("Right"))             # the key follows the shuffle
        right = q["key"]
        self.assertTrue(pipeline.grade_quiz(q, right)["passed"])
        self.assertEqual(pipeline.grade_quiz(q, right[:7] + [None, None, None])["right"], 7)
        self.assertTrue(pipeline.grade_quiz(q, right[:7] + [None, None, None])["passed"])
        self.assertFalse(pipeline.grade_quiz(q, right[:6] + [None] * 4)["passed"])
        self.assertFalse(pipeline.grade_quiz(q, "not a list")["passed"])
        with self.assertRaises(ApiError):
            pipeline.make_quiz(SETTINGS, d, "A skill that is not in the plan")


class Uploads(unittest.TestCase):
    def test_bad_files(self):
        import base64
        b = lambda x: base64.b64encode(x).decode()  # noqa: E731
        for name, data in [("a.exe", b(b"MZ" * 50)), ("a.pdf", b(b"hello" * 30)), ("a.pdf", "@@@"), ("a.docx", b(b"PK" * 40)),
                           ("a.txt", b(b"short"))]:
            with self.assertRaises(ApiError):
                read_upload(name, data)
        kind, text = read_upload("r.txt", b(RESUME_TEXT.encode("utf-8")))
        self.assertEqual(kind, "text")
        self.assertIn("Aarav", text)


if __name__ == "__main__":
    unittest.main()
