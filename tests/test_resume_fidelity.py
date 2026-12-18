"""Regression tests ensuring uploaded resumes render faithfully in Your CV without substitution or dropped sections."""
from __future__ import annotations

import base64
import io
import os
import sys
import unittest
import zipfile
import zlib
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))

import pipeline  # noqa: E402
import prompts  # noqa: E402
import textutil  # noqa: E402


def _make_text_pdf(lines: list[str], compressed: bool = True) -> bytes:
    cmds = ["BT", "/F1 11 Tf", "50 760 Td"]
    for idx, ln in enumerate(lines):
        esc = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx > 0:
            cmds.append("0 -16 Td")
        cmds.append(f"({esc}) Tj")
    cmds.append("ET")
    stream_body = "\n".join(cmds).encode("utf-8")
    if compressed:
        comp = zlib.compress(stream_body)
        stream_obj = b"<< /Length " + str(len(comp)).encode() + b" /Filter /FlateDecode >>\nstream\n" + comp + b"\nendstream"
    else:
        stream_obj = b"<< /Length " + str(len(stream_body)).encode() + b" >>\nstream\n" + stream_body + b"\nendstream"
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n"
        b"4 0 obj " + stream_obj + b"\nendobj\n%%EOF\n"
    )


def _make_docx_with_header(header_lines: list[str], body_lines: list[str]) -> bytes:
    def _doc_xml(lines):
        ps = "".join(f"<w:p><w:r><w:t>{ln}</w:t></w:r></w:p>" for ln in lines)
        return f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{ps}</w:body></w:document>'

    def _hdr_xml(lines):
        ps = "".join(f"<w:p><w:r><w:t>{ln}</w:t></w:r></w:p>" for ln in lines)
        return f'<?xml version="1.0" encoding="UTF-8"?><w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">{ps}</w:hdr>'

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/header1.xml", _hdr_xml(header_lines))
        z.writestr("word/document.xml", _doc_xml(body_lines))
    return buf.getvalue()


class ResumeFidelityTests(unittest.TestCase):
    def test_schema_supports_custom_sections_and_project_links(self):
        schema = prompts.resume_schema()["properties"]
        self.assertIn("customSections", schema)
        self.assertIn("link", schema["projects"]["items"]["properties"])

    def test_fake_ai_pdf_parse_preserves_uploaded_candidate(self):
        pdf_bytes = _make_text_pdf([
            "Priya Nair",
            "Data Analyst",
            "priya.nair@example.com | +91 99887 76655",
            "SKILLS",
            "Analytics: SQL, Python, Power BI, Excel",
            "EXPERIENCE",
            "Business Analyst at FinEdge",
            "Mar 2022 - Present",
            "- Built SQL revenue cohorts for 120,000 monthly active accounts.",
            "EDUCATION",
            "B.Sc. Statistics — Delhi University | 2018 - 2021",
        ])
        req = {"kind": "parse", "pdf": base64.b64encode(pdf_bytes).decode()}
        settings = SimpleNamespace(fake_ai=True, log_dir=textutil.Path(ROOT) / "logs", usd_inr=88.0) if hasattr(textutil, "Path") else SimpleNamespace(fake_ai=True, log_dir=__import__("pathlib").Path(ROOT) / "logs", usd_inr=88.0)
        out = pipeline.run_parse(settings, req, lambda _: None)
        res = out["resume"]
        self.assertEqual(res["name"], "Priya Nair")
        self.assertNotEqual(res["name"], "Aarav Sharma")
        self.assertEqual(res["experience"][0]["role"], "Business Analyst")
        self.assertEqual(res["experience"][0]["company"], "FinEdge")
        self.assertEqual(res["experience"][0]["dates"], "Mar 2022 - Present")
        self.assertEqual(out["layoutFlags"]["rawSectionOrder"][:3], ["skills", "experience", "education"])

    def test_docx_header_contacts_and_custom_sections_recovered(self):
        docx = _make_docx_with_header(
            ["Karan Verma", "karan.verma@example.com | +91 98111 22334"],
            [
                "Backend Engineer",
                "SUMMARY",
                "Backend developer building reliable FastAPI and PostgreSQL services.",
                "LANGUAGES",
                "English, Hindi",
            ],
        )
        extracted = textutil.docx_text(docx)
        self.assertIn("Karan Verma", extracted)
        self.assertIn("karan.verma@example.com", extracted)
        partial_ai = {"name": "", "title": "", "contact": [], "summary": "Backend developer building reliable FastAPI and PostgreSQL services."}
        merged = pipeline._merge_missing_from_text(partial_ai, extracted)
        self.assertEqual(merged["name"], "Karan Verma")
        self.assertIn("karan.verma@example.com", " ".join(merged["contact"]))
        self.assertTrue(any(cs["title"].lower() == "languages" for cs in merged.get("customSections") or []))

    def test_assemble_uses_confirmed_candidate_name(self):
        resume = pipeline.tidy_resume({
            "name": "Meera Kulkarni",
            "title": "Product Analyst",
            "summary": "Product analyst working on SQL funnels and retention.",
            "skills": [{"category": "Tools", "items": ["SQL", "Excel"]}],
            "experience": [{"role": "Analyst", "company": "Acme", "dates": "2023 - Present", "bullets": ["Analyzed retention cohorts across 4 product lines."]}],
        })
        ai = {"candidateName": "Aarav Sharma", "targetRole": "Product Analyst", "requirements": [], "suggestions": []}
        report = pipeline.assemble(ai, pipeline.resume_as_text(resume), {"jd": "Need SQL and Excel skills.", "title": "Product Analyst"}, [], resume=resume)
        self.assertEqual(report["candidateName"], "Meera Kulkarni")
        self.assertEqual(report["resume"]["name"], "Meera Kulkarni")


if __name__ == "__main__":
    unittest.main()
