"""Dream CV: the code checks on the AI's answers (fake AI answers with planted mistakes, no network)."""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
import dream  # noqa: E402
from errors import ApiError  # noqa: E402

RESUME = json.loads((ROOT / "tests/fixtures/fake_analysis.json").read_text(encoding="utf-8"))["resume"]
JOB = (ROOT / "tests/fixtures/sample_job.txt").read_text(encoding="utf-8")


def data():
    return {"resume": RESUME, "targetRole": "Senior Frontend Engineer", "company": "Lumen Labs", "jobExcerpt": JOB[:2000],
            "keywords": [{"keyword": "Jest", "importance": 5, "label": "Not found"}, {"keyword": "React", "importance": 5, "label": "Demonstrated"},
                         {"keyword": "Playwright", "importance": 4, "label": "Not found"}],
            "learningPlan": [], "confirmed": []}


class DreamChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.s = types.SimpleNamespace(fake_ai=True, log_dir=Path(cls.tmp.name), usd_inr=85.0)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_build_keeps_facts_and_drops_inventions(self):
        res = dream.build(self.s, data(), {"extraSkills": ["Jest"]})
        doc, meta = res["doc"], res["meta"]
        # facts come from the profile, not the AI
        self.assertEqual((doc["name"], doc["experience"][0]["company"], doc["experience"][0]["dates"]), ("Aarav Sharma", "Northwind Cloud", "Jan 2022 - Present"))
        self.assertEqual(doc["education"], RESUME["education"])
        self.assertEqual(doc["certifications"], ["AWS Certified Cloud Practitioner"])
        # seniority the profile does not show is not offered as a title
        self.assertEqual(meta["titleOptions"], ["Frontend Engineer", "React Developer"])
        self.assertEqual(doc["title"], "Frontend Engineer")
        # invented numbers and leadership are taken out of the summary and bullets
        self.assertNotIn("12 engineers", doc["summary"])
        self.assertNotIn("Led a team", doc["summary"])
        bullets = doc["experience"][0]["bullets"]
        self.assertEqual(len(bullets), 4)                                  # one bullet per original bullet, nothing added
        self.assertEqual(bullets[0], "Built React and TypeScript dashboards used by 18,000+ monthly users")
        self.assertNotIn("40%", bullets[2])
        self.assertNotIn("Spearheaded", bullets[2])
        self.assertEqual(bullets[3], RESUME["experience"][0]["bullets"][3])   # an AI bullet for a missing original is ignored
        self.assertFalse(any("Mentored" in b for b in bullets))
        # skills: only ones the profile shows (Kubernetes is kept out), plus the skill the user proved in a test
        items = [i for g in doc["skills"] for i in g["items"]]
        self.assertNotIn("Kubernetes", items)
        self.assertIn("React", items)
        self.assertIn("Jest", items)
        # every change is listed as before -> after, so the user can keep it or go back
        self.assertTrue(all(c["before"] != c["after"] for c in meta["changes"]))
        self.assertIn("exp:0:b:0", [c["slot"] for c in meta["changes"]])

    def test_issues_must_quote_the_real_resume(self):
        meta = dream.build(self.s, data(), {})["meta"]
        kinds = {i["kind"]: i for i in meta["issues"]}
        self.assertEqual(kinds["spelling"]["fix"], "experience")
        self.assertIn("unclear", kinds)
        self.assertNotIn("grammar", kinds)                 # its quote is not in the resume
        self.assertNotIn("missing_summary", kinds)         # this resume has a summary
        self.assertTrue(all(i["quote"] in "\n".join([RESUME["summary"]] + RESUME["experience"][0]["bullets"]) for i in meta["issues"]))

    def test_research_has_sources(self):
        r = dream.research(self.s, data())
        names = [c["name"] for c in r["certifications"]]
        self.assertNotIn("AWS Certified Cloud Practitioner", names)                  # already held
        aws = r["certifications"][0]
        self.assertEqual((aws["name"], aws["source"]["url"], aws["source"]["found"]), ("AWS Certified Developer - Associate", "https://aws.amazon.com/certification/", True))
        meta_cert = [c for c in r["certifications"] if c["issuer"] == "Meta"][0]
        self.assertFalse(meta_cert["source"]["found"])                              # "some blog" was not a page the search returned
        self.assertTrue(meta_cert["source"]["url"].startswith("https://www.google.com/search?q="))
        self.assertEqual([p["title"] for p in r["projectIdeas"]], ["Core Web Vitals dashboard"])
        self.assertEqual(r["projectIdeas"][0]["source"]["url"], "https://web.dev/articles/vitals")
        self.assertEqual(len(r["projectIdeas"][0]["steps"]), 5)

    def test_skills_to_develop_are_checked(self):
        meta = dream.build(self.s, data(), {})["meta"]
        self.assertNotIn("certifications", meta)                                    # ideas come from research, with sources
        dev = [d["skill"] for d in meta["skillsToDevelop"]]
        self.assertIn("Jest", dev)
        self.assertNotIn("Cooking", dev)                   # not in the job
        self.assertNotIn("React", dev)                     # already shown
        self.assertIn("Playwright", dev)                   # the job's own gap is added by code

    def test_refresh_parts(self):
        d = data()
        d["dream"] = dream.build(self.s, d, {})["meta"]
        self.assertEqual(dream.refresh(self.s, d, {}, "title", None)["meta"]["titleOptions"], ["Frontend Engineer", "React Developer"])
        self.assertIn("React", dream.refresh(self.s, d, {}, "summary", None)["value"])
        self.assertIn("certifications", dream.refresh(self.s, d, {}, "research", None)["meta"])
        self.assertEqual(dream.blank_doc()["experience"], [])
        with self.assertRaises(ApiError):
            dream.refresh(self.s, d, {}, "everything", None)

    def test_grammar_checks(self):
        doc = dream.build(self.s, data(), {})["doc"]
        doc["achievements"] = ["won the the hackathon"]
        issues = dream.grammar(self.s, doc)
        fixes = {(i["slot"], i["text"]): i["fix"] for i in issues}
        self.assertEqual(fixes.get(("exp:0:b:3", "Github")), "GitHub")
        self.assertNotIn(("exp:0:b:0", "18,000+"), fixes)   # a correction may not change a number
        self.assertEqual(fixes.get(("ach:0", "the the")), "the")
        self.assertEqual(fixes.get(("ach:0", "won")), "Won")
        self.assertTrue(all(i["text"] in i["line"] for i in issues))

    def test_roles_are_top_three_without_synonyms(self):
        f = dream.Facts(data())
        ai = {"roleOptions": [{"title": "Frontend Developer", "reason": "Built React dashboards."}, {"title": "Front-end Engineer", "reason": "same role"},
                              {"title": "Senior React Engineer", "reason": "no"}, {"title": "React Developer", "reason": "React is in every job."},
                              {"title": "Full Stack Developer", "reason": "NodeJS and Postgres."}, {"title": "UI Developer", "reason": "fourth"}]}
        roles = dream.clean_roles(ai, f)
        self.assertEqual([r["title"] for r in roles], ["Frontend Developer", "React Developer", "Full Stack Developer"])
        self.assertTrue(all(r["reason"] for r in roles))

    def test_summary_is_short_and_plain(self):
        f = dream.Facts(data())
        long = ("Passionate and dynamic frontend developer with a proven track record of building React and TypeScript dashboards. "
                "Highly skilled in performance work and CI/CD with GitHub Actions and Docker. Also worked with NodeJS and Postgres.")
        out = dream.clean_summary({"summary": long}, f)
        self.assertLessEqual(len([x for x in out.split(". ") if x]), 2)
        self.assertLessEqual(len(out.split()), 45)
        for w in ("Passionate", "dynamic", "proven", "Highly", "track record"):
            self.assertNotIn(w.lower(), out.lower())
        self.assertTrue(out[0].isupper())

    def test_a_heading_word_is_not_a_summary(self):
        import pipeline
        for heading in ("Summary", "PROFILE", "Professional Summary:", "objective"):
            self.assertEqual(pipeline.tidy_resume({"summary": heading})["summary"], "")
        self.assertEqual(pipeline.tidy_resume({"summary": "Summary of five years in sales."})["summary"], "Summary of five years in sales.")

    def test_build_guide_has_no_code_and_no_made_up_numbers(self):
        d = data()
        d["dream"] = dream.research(self.s, d)
        pid = d["dream"]["projectIdeas"][0]["id"]
        g = dream.guide(self.s, d, pid)
        self.assertTrue(g["what"] and g["problem"] and g["features"] and g["workflow"] and g["architecture"] and g["plan"] and g["outcome"])
        self.assertNotIn("npm", str(g))                                   # the feature with code in it was dropped
        self.assertEqual(len(g["features"]), 3)
        self.assertNotIn("40%", g["resumeLine"])                          # an invented number becomes [X]
        with self.assertRaises(ApiError):
            dream.guide(self.s, d, "nope")

    def test_full_resume_audit_prunes_clutter_fixes_grammar_and_tracks_diff_honestly(self):
        import api
        import scoring
        from textutil import pdf_layout_flags

        pdf_flags = pdf_layout_flags(b"%PDF-1.4\n1 0 obj << /Type /Page /Resources << /XObject << /Im1 << /Subtype /Image >> >> >> >> endobj\n<< /AcroForm <<>> >>")
        self.assertTrue(pdf_flags["imagesGraphics"])
        self.assertTrue(pdf_flags["formsOrAnnotations"])
        self.assertEqual(pdf_flags["pages"], 1)

        messy_orig = {
            "name": "Aarav Sharma",
            "title": "",
            "contact": ["aarav.sharma@example.com", "+91 98765 43210", "N/A", "DOB: 14/05/2001"],
            "summary": "",
            "skills": [
                {"category": "Technical Skills", "items": ["JS", "React", "N/A", "Team player", "MS Paint"]},
                {"category": "Soft Skills", "items": ["Hardworking", "Quick learner"]},
            ],
            "experience": [
                {
                    "role": "Software Engineer",
                    "company": "Northwind Cloud",
                    "location": "N/A",
                    "dates": "August. 2022 - October, 2025",
                    "bullets": [
                        "Responsible for working closely with multiple internal teams on building React and TS dashboards with a passionate and dynamic mindset for 18,000+ monthly users across enterprise accounts",
                        "Worked on optimizing bundle size, page load time reduced by 32% with great experiance",
                        "Helped with migrating REST services to NodeJS and Postgres with team of 5",
                        "Did CI/CD with Github Actions and Docker",
                        "I hereby declare that all the details furnished above are true to the best of my knowledge.",
                    ],
                }
            ],
            "projects": [],
            "education": [{"degree": "B.Tech Computer Science", "school": "NIT", "dates": "2018 - 2022", "details": "Nil"}],
            "certifications": ["Micosoft Certified: AZ-900"],
            "achievements": ["References available upon request", "N/A"],
        }
        jd_kws = [
            {"keyword": "React.js", "importance": 5},
            {"keyword": "TypeScript", "importance": 5},
            {"keyword": "JavaScript", "importance": 5},
            {"keyword": "PostgreSQL", "importance": 4},
            {"keyword": "RESTful APIs", "importance": 4},
            {"keyword": "web performance", "importance": 4},
            {"keyword": "CI/CD", "importance": 4},
            {"keyword": "Docker", "importance": 3},
            {"keyword": "Kubernetes", "importance": 4},
            {"keyword": "Jest", "importance": 5},
        ]
        report_data = {
            "resume": messy_orig,
            "targetRole": "Frontend Engineer",
            "jobExcerpt": JOB[:2000],
            "keywords": jd_kws,
            "core": {
                "targetRole": "Frontend Engineer",
                "jdText": JOB[:2000],
                "keywords": jd_kws,
                "requirements": [
                    {"text": "Strong experience with React.js, TypeScript, and JavaScript", "importance": "must", "status": "partial"},
                    {"text": "Optimizing web performance", "importance": "must", "status": "partial"},
                    {"text": "Integrating RESTful APIs and PostgreSQL", "importance": "must", "status": "partial"},
                    {"text": "Testing with Jest or Playwright", "importance": "must", "status": "missing"},
                ],
                "layoutFlags": {"tables": True, "headersFooters": True},
                "issues": [],
            },
        }
        f = dream.Facts(report_data, {})
        upgraded = json.loads(json.dumps(messy_orig))
        upgraded["title"] = "Frontend Engineer"
        upgraded["summary"] = (
            "Frontend Engineer with 3+ years of experience building scalable React.js, TypeScript, and JavaScript dashboards. "
            "Proven delivery in web performance optimization, RESTful APIs integration with PostgreSQL, and automated CI/CD pipelines with Docker."
        )
        upgraded["skills"] = dream.clean_skills({"skills": [{"category": "Frontend & Web", "items": ["React.js", "TypeScript", "JavaScript", "Kubernetes", "Team player"]}]}, f)
        for idx, b in enumerate(list(upgraded["experience"][0]["bullets"])):
            pol = dream._polish_bullet(b, f)
            if pol:
                upgraded["experience"][0]["bullets"][idx] = pol
        cleaned_dream = dream.prune_and_clean_doc(upgraded)

        # Zero fabrication & clean pruning assertions
        flat_skills = [x for g in cleaned_dream["skills"] for x in g["items"]]
        self.assertNotIn("Kubernetes", flat_skills)
        self.assertNotIn("Jest", flat_skills)
        self.assertNotIn("Team player", flat_skills)
        self.assertNotIn("MS Paint", flat_skills)
        self.assertNotIn("Hardworking", flat_skills)
        self.assertIn("PostgreSQL", flat_skills)
        self.assertIn("RESTful APIs", flat_skills)
        self.assertEqual(cleaned_dream["experience"][0]["location"], "")
        self.assertEqual(cleaned_dream["experience"][0]["dates"], "August 2022 - October 2025")
        self.assertEqual(cleaned_dream["certifications"], ["Microsoft Certified: AZ-900"])
        self.assertEqual(cleaned_dream["achievements"], [])
        self.assertFalse(any("hereby declare" in b.lower() for b in cleaned_dream["experience"][0]["bullets"]))
        self.assertFalse(any("DOB" in c for c in cleaned_dream["contact"]))
        self.assertTrue(any("GitHub" in b for b in cleaned_dream["experience"][0]["bullets"]))
        self.assertTrue(any("experience" in b for b in cleaned_dream["experience"][0]["bullets"]))

        # Recalculate ATS score & inspect exact removed / improved / added audit summary
        live = api._score(report_data, {"dream": cleaned_dream}, [])
        self.assertGreater(live["dreamCvScore"], live["currentCvScore"] + 10)
        audit = live["auditSummary"]
        self.assertTrue(audit["removed"])
        self.assertTrue(audit["improved"])
        self.assertTrue(audit["added"])
        self.assertIn("Kubernetes", audit["missingForJd"])
        self.assertIn("Jest", audit["missingForJd"])
        self.assertTrue(any("Template hazard removed" in r for r in audit["removed"]))
        self.assertTrue(any("boilerplate" in r.lower() or "placeholder" in r.lower() for r in audit["removed"]))
        self.assertTrue(any("summary" in a.lower() for a in audit["added"]))

    def test_summary_grammar_preserves_years_and_strips_blank_metric_clauses(self):
        cfg = {
            "resume": {
                "name": "Rahul Sharma",
                "title": "Senior Marketing Manager",
                "summary": "Results-driven marketing professional with over 12 years of experience in digital marketing and SEO.",
                "skills": [{"category": "Marketing", "items": ["Google Ads", "Meta Ads", "SEO", "Marketing Analytics"]}],
                "experience": [{
                    "role": "Senior Marketing Manager",
                    "company": "ABC Technologies",
                    "dates": "Jun 2014 - Present",
                    "bullets": ["Optimized Google Ads campaigns to improve customer acquisition."],
                }],
            },
            "targetRole": "Senior Marketing Manager",
            "jobExcerpt": "Senior Marketing Manager with Google Ads, Meta Ads, SEO, and Marketing Analytics.",
            "keywords": [{"keyword": "Google Ads", "importance": 5, "label": "Demonstrated"}],
        }
        f = dream.Facts(cfg)
        fixed_sum = dream.clean_summary({
            "summary": "Skilled in Google Ads, Meta Ads, and SEO, with delivering measurable business growth."
        }, f)
        self.assertNotIn("with delivering", fixed_sum.lower())
        self.assertIn("12", fixed_sum)
        self.assertIn("year", fixed_sum.lower())

        kept_sum = dream.clean_summary({
            "summary": "Senior Marketing Manager with 12+ years of experience scaling Google Ads and SEO campaigns."
        }, f)
        self.assertIn("12+", kept_sum)
        self.assertNotIn("[X]", kept_sum)

        exp_out, chg_out, _, _ = dream._bullets([{
            "index": 0,
            "bullets": [{"from": 0, "text": "Scaled Google Ads campaigns, driving a 35% lift in customer acquisition."}],
        }], cfg["resume"]["experience"], f, "exp")
        self.assertFalse(any("[X]" in b for b in exp_out[0]))
        self.assertFalse(any("[X]" in c["after"] for c in chg_out))


if __name__ == "__main__":
    unittest.main()
