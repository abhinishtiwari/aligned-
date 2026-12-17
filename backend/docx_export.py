"""Word (.docx) file built by hand (standard library). Colours and fonts follow the template picked on screen."""
from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape

from textutil import clean

STYLES = {
    "word": {"accent": "1F2937", "font": "Calibri"},
    "aurora": {"accent": "1D4ED8", "font": "Calibri"},
    "classic": {"accent": "111827", "font": "Calibri"},
    "slate": {"accent": "0F766E", "font": "Calibri"},
    "serif": {"accent": "7C2D12", "font": "Georgia"},
    "mono": {"accent": "111111", "font": "Arial"},
    "ocean": {"accent": "0369A1", "font": "Calibri"},
    # in the style of well-known Overleaf (LaTeX) resumes, rebuilt in Word/HTML so no LaTeX is needed
    "jake": {"accent": "000000", "font": "Times New Roman"},
    "moderncv": {"accent": "3873B3", "font": "Calibri"},
    "awesome": {"accent": "DC3522", "font": "Calibri"},
}


def build(r: dict, template: str = "aurora", section_order: list | None = None) -> bytes:
    st = STYLES.get(template, STYLES["aurora"])
    acc, font = st["accent"], st["font"]

    def run(text, bold=False, size=21, color="1F2937", italic=False):
        rpr = f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:cs="{font}"/>' + ("<w:b/>" if bold else "") + ("<w:i/>" if italic else "")
        rpr += f'<w:color w:val="{color}"/><w:sz w:val="{size}"/>'
        return f'<w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{escape(clean(text))}</w:t></w:r>'

    def para(runs, align=None, after=60, before=0, indent="", rule=False, tab=False):
        ppr = '<w:tabs><w:tab w:val="right" w:pos="10466"/></w:tabs>' if tab else ""
        if rule:
            ppr += f'<w:pBdr><w:bottom w:val="single" w:sz="8" w:space="2" w:color="{acc}"/></w:pBdr>'
        ppr += f'<w:spacing w:before="{before}" w:after="{after}"/>{indent}' + (f'<w:jc w:val="{align}"/>' if align else "")
        return f"<w:p><w:pPr>{ppr}</w:pPr>{''.join(runs)}</w:p>"

    P, ind = [], '<w:ind w:left="360" w:hanging="240"/>'
    P.append(para([run(r.get("name") or "Your Name", True, 40, "0F172A")], "center", 40))
    if r.get("title"):
        P.append(para([run(r["title"], True, 24, acc)], "center", 40))
    if r.get("contact"):
        P.append(para([run("  |  ".join(r["contact"]), size=19, color="475569")], "center", 160))

    def head(t):
        P.append(para([run(t.upper(), True, 22, acc)], before=200, after=80, rule=True))

    def bullets(items):
        for b in items or []:
            P.append(para([run("•  " + b)], indent=ind, after=50))

    def sec_summary():
        if r.get("summary"):
            head("Summary")
            P.append(para([run(r["summary"])]))

    def sec_skills():
        if r.get("skills"):
            head("Skills")
            for g in r["skills"]:
                P.append(para([run(g.get("category", "") + ": ", True), run(", ".join(g.get("items", [])))], after=40))

    def sec_experience():
        if r.get("experience"):
            head("Experience")
            for e in r["experience"]:
                left = e.get("role", "") + (" — " + e["company"] if e.get("company") else "")
                P.append(para([run(left, True, 22, "0F172A"), "<w:r><w:tab/></w:r>", run(e.get("dates", ""), size=20, color="475569")],
                              before=100, after=20, tab=True))
                if e.get("location"):
                    P.append(para([run(e["location"], size=19, color="64748B", italic=True)], after=40))
                bullets(e.get("bullets"))

    def sec_projects():
        if r.get("projects"):
            head("Projects")
            for p in r["projects"]:
                runs = [run(p.get("name", ""), True, 22, "0F172A")] + ([run("  |  " + p["tech"], size=19, color="475569", italic=True)] if p.get("tech") else [])
                P.append(para(runs, before=80, after=30))
                if p.get("link"):
                    P.append(para([run("Link: " + p["link"], size=18, color="475569", italic=True)], after=30))
                bullets(p.get("bullets"))

    def sec_education():
        if r.get("education"):
            head("Education")
            for e in r["education"]:
                has_sub = bool(e.get("school") or e.get("details"))
                P.append(para([run(e.get("degree", ""), True), "<w:r><w:tab/></w:r>", run(e.get("dates", ""), size=20, color="475569")], after=12 if has_sub else 55, tab=True))
                if e.get("school"):
                    P.append(para([run(e["school"], size=20, color="334155")], after=20 if e.get("details") else 55))
                if e.get("details"):
                    P.append(para([run(e["details"], size=19, color="64748B")], after=55))

    def sec_certs():
        if r.get("certifications"):
            head("Certifications")
            bullets(r["certifications"])

    def sec_achievements():
        if r.get("achievements"):
            head("Achievements")
            bullets(r["achievements"])

    emit = {"summary": sec_summary, "experience": sec_experience, "skills": sec_skills,
            "projects": sec_projects, "education": sec_education, "certifications": sec_certs,
            "achievements": sec_achievements}
    exp_count = len([e for e in (r.get("experience") or []) if isinstance(e, dict) and (e.get("role") or e.get("bullets"))])
    if template in ("jake", "moderncv") or exp_count == 0:
        default_order = ["summary", "education", "projects", "skills", "experience", "certifications", "achievements"]
    else:
        default_order = ["summary", "experience", "skills", "projects", "education", "certifications", "achievements"]
    custom_list = list(r.get("customSections") or [])
    emitted_std = set()
    emitted_custom = set()
    if isinstance(section_order, list) and section_order:
        for key in section_order:
            if key in emit and key not in emitted_std:
                emit[key]()
                emitted_std.add(key)
            elif isinstance(key, str) and key.startswith("custom:"):
                try:
                    cidx = int(key.split(":", 1)[1])
                except ValueError:
                    continue
                if 0 <= cidx < len(custom_list) and cidx not in emitted_custom:
                    cs = custom_list[cidx]
                    if cs.get("title") or cs.get("items") or cs.get("link"):
                        head(cs.get("title") or "Additional Section")
                        if cs.get("link"):
                            P.append(para([run("Link: " + cs["link"], size=18, color="475569", italic=True)], after=30))
                        bullets(cs.get("items"))
                    emitted_custom.add(cidx)
    for key in default_order:
        if key not in emitted_std:
            emit[key]()
    for cidx, cs in enumerate(custom_list):
        if cidx in emitted_custom:
            continue
        if cs.get("title") or cs.get("items") or cs.get("link"):
            head(cs.get("title") or "Additional Section")
            if cs.get("link"):
                P.append(para([run("Link: " + cs["link"], size=18, color="475569", italic=True)], after=30))
            bullets(cs.get("items"))

    body = "".join(P) + ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="720" w:right="720" w:bottom="720" '
                         'w:left="720" w:header="0" w:footer="0" w:gutter="0"/></w:sectPr>')
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
           f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" '
             'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
    return buf.getvalue()
