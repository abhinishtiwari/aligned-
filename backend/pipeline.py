"""The whole flow, from the upload to a finished report. Called from worker threads (jobs.py) with a progress callback.

1. run_parse      resume file or text -> structured profile (saved once, the user edits and confirms it)
2. make_questions the question bot (only things the resume does not make clear)
3. discover_roles roles that fit the profile, when there is no job description
4. run_check      confirmed profile + answers + job -> checked, scored report
5. market         demand, salary and hiring companies with a source and date for each
The AI judges and writes; Python checks every claim and calculates every number."""
from __future__ import annotations

import base64
import copy
import datetime
import hashlib
import json
import re
import threading
import time
import urllib.parse
from collections import OrderedDict

import catalog
import prompts
import scoring
import truth
from ai import Gemini, Usage
from errors import AIError, ApiError
from textutil import MAX_JD_CHARS, MAX_RESUME_CHARS, clean, docx_layout_flags, fence, norm, one_line, pdf_layout_flags, pdf_text, read_upload

DEADLINE = 240
STEPS_PARSE = [("read", "Reading your resume"), ("structure", "Building your profile")]
STEPS_CHECK = [("job", "Reading the job"), ("judge", "Checking each requirement"), ("check", "Fact-checking every edit"),
               ("score", "Calculating your score")]
STEPS = STEPS_CHECK
_cache: "OrderedDict[str, tuple]" = OrderedDict()   # AI answers only, in memory, 24 h, never on disk
_cache_lock = threading.Lock()


def steps_for(kind: str) -> list:
    return STEPS_PARSE if kind == "parse" else STEPS_CHECK


QUESTIONS_VERSION = 2   # 2 = questions with answer buttons; older saved questions are asked again in the new form
ASSUMED_DAYS = 2      # "I don't know" means 2 days
MAX_DAYS = 365


def parse_deadline(date_value, unknown, today=None) -> dict:
    """Interview date or last date to apply -> {"days", "assumed", "date"}.
    No date, or "I don't know" -> 2 days, marked as assumed so the report says so."""
    today = today or datetime.date.today()
    text = one_line(date_value, 20)
    if unknown or not text:
        return {"days": ASSUMED_DAYS, "assumed": True, "date": ""}
    try:
        day = datetime.date.fromisoformat(text)
    except ValueError:
        raise ApiError(400, "Please pick a valid date, or choose \"I don't know\".")
    if day < today:
        raise ApiError(400, "That date has already passed. Pick today or a later date, or choose \"I don't know\".")
    return {"days": max(1, min((day - today).days, MAX_DAYS)), "assumed": False, "date": day.isoformat()}


def deadline_of(target: dict, today=None) -> dict:
    """The deadline saved with a profile. A date that has passed since then counts as unknown (2 days, marked assumed)."""
    try:
        return parse_deadline(target.get("deadline"), target.get("deadlineUnknown"), today)
    except ApiError:
        return parse_deadline(None, True, today)


# ---------------------------------------------------------------- input (validated before a job starts, so errors are instant)
def validate_target(body: dict) -> dict:
    """What the user wants to be matched against: a job description, or only a role, or nothing yet (career discovery)."""
    jd = clean(body.get("jobDescription")).strip()[:MAX_JD_CHARS]
    if jd and len(jd) < 80:
        raise ApiError(400, "That job description is very short. Paste the full text, or clear it and type only a role.")
    dl = parse_deadline(body.get("deadline"), body.get("deadlineUnknown"))
    return {"jd": jd, "role": one_line(body.get("role"), 120), "title": one_line(body.get("jobTitle"), 120),
            "company": one_line(body.get("company"), 120), "deadline": dl["date"], "deadlineUnknown": dl["assumed"]}


def validate_upload(body: dict) -> dict:
    req = {"kind": "parse", "target": validate_target(body)}
    if body.get("fileBase64"):
        fname = one_line(body.get("fileName"), 120)
        kind, value = read_upload(body.get("fileName"), body.get("fileBase64"))
        req.update({"pdf": value} if kind == "pdf" else {"text": value})
        req["fileName"] = fname
        if fname.lower().endswith(".docx"):
            try:
                req["layoutFlags"] = docx_layout_flags(base64.b64decode(str(body.get("fileBase64") or ""), validate=False))
            except Exception:
                req["layoutFlags"] = {}
        elif fname.lower().endswith(".pdf"):
            try:
                req["layoutFlags"] = pdf_layout_flags(base64.b64decode(str(body.get("fileBase64") or ""), validate=False))
            except Exception:
                req["layoutFlags"] = {}
        basis = value
    else:
        text = clean(body.get("resumeText")).strip()[:MAX_RESUME_CHARS]
        if len(text) < 80:
            raise ApiError(400, "Please upload your resume or paste its text.")
        req["text"] = basis = text
    req["hash"] = hashlib.sha256((prompts.PROMPT_VERSION + "\x00" + " ".join(basis.split())).encode("utf-8", "ignore")).hexdigest()
    return req


# ---------------------------------------------------------------- resume shape
def _s(v, n=2000):
    return clean(v).strip()[:n] if isinstance(v, (str, int, float)) else ""


def _sl(v, n=60, size=1000):
    return [x for x in (_s(i, size) for i in (v if isinstance(v, list) else [])[:n]) if x]


def _dl(v, n=40):
    return [x for x in (v if isinstance(v, list) else [])[:n] if isinstance(x, dict)]


_HEADING_ONLY = re.compile(r"^(summary|profile|objective|about|about me|professional summary|career objective|profile summary|career summary)[:.]?$", re.I)


def tidy_resume(r) -> dict:
    r = r if isinstance(r, dict) else {}
    out = _tidy(r)
    if _HEADING_ONLY.match(out["summary"].strip()):    # the parser copied a section heading ("Summary") as if it were the text
        out["summary"] = ""
    return out


def _tidy(r: dict) -> dict:
    out = {
        "name": _s(r.get("name"), 120), "title": _s(r.get("title"), 200), "contact": _sl(r.get("contact"), 10, 200),
        "summary": _s(r.get("summary"), 3000),
        "skills": [{"category": _s(g.get("category"), 80) or "Skills", "items": _sl(g.get("items"), 60, 80)} for g in _dl(r.get("skills"))],
        "experience": [{"role": _s(e.get("role"), 200), "company": _s(e.get("company"), 200), "location": _s(e.get("location"), 120),
                        "dates": _s(e.get("dates"), 80), "bullets": _sl(e.get("bullets"), 25)} for e in _dl(r.get("experience"))],
        "projects": [{"name": _s(p.get("name"), 200), "tech": _s(p.get("tech"), 300), "bullets": _sl(p.get("bullets"), 15),
                      **({"link": _s(p.get("link"), 400)} if _s(p.get("link"), 400) and re.match(r"^https?://", _s(p.get("link"), 400), re.I) else {})}
                     for p in _dl(r.get("projects"))],
        "education": [{"degree": _s(e.get("degree"), 200), "school": _s(e.get("school"), 200), "dates": _s(e.get("dates"), 80),
                       "details": _s(e.get("details"), 500)} for e in _dl(r.get("education"))],
        "certifications": _sl(r.get("certifications"), 30, 300), "achievements": _sl(r.get("achievements"), 30, 500),
    }
    custom = [{"title": _s(c.get("title"), 80) or "Additional Section", "items": _sl(c.get("items"), 25, 500),
               **({"link": _s(c.get("link"), 400)} if _s(c.get("link"), 400) and re.match(r"^https?://", _s(c.get("link"), 400), re.I) else {})}
              for c in _dl(r.get("customSections"), 10)
              if _s(c.get("title"), 80) or _sl(c.get("items"), 25, 500) or _s(c.get("link"), 400)]
    if custom:
        out["customSections"] = custom
    return out


def resume_as_text(r: dict) -> str:
    out = [r.get("name"), r.get("title"), " | ".join(r.get("contact") or []), r.get("summary")]
    for g in r.get("skills") or []:
        out.append(f"{g['category']}: {', '.join(g['items'])}")
    for e in r.get("experience") or []:
        out += [f"{e['role']} - {e['company']} ({e['dates']})"] + e["bullets"]
    for p in r.get("projects") or []:
        out += [f"{p['name']} {p['tech']}"] + p["bullets"]
    for e in r.get("education") or []:
        out += [f"{e['degree']} - {e['school']} ({e['dates']}) {e['details']}"]
    extra_custom = [item for cs in (r.get("customSections") or []) for item in ([cs.get("title")] + (cs.get("items") or [])) if item]
    return "\n".join(str(x) for x in out + (r.get("certifications") or []) + (r.get("achievements") or []) + extra_custom if x)


def apply_edits(resume: dict, suggestions, applied=None, manual=None) -> dict:
    """The resume after chosen suggestions (all if applied is None) and lines typed by the user."""
    r = copy.deepcopy(resume)
    chosen = [s for s in suggestions or [] if applied is None or s.get("id") in applied]
    for s in chosen:
        sec, ii, bi, text = s.get("section"), s.get("itemIndex", -1), s.get("bulletIndex", -1), s.get("after", "")
        try:
            if sec in ("summary", "title"):
                r[sec] = text
            elif sec == "skills":
                r["skills"][ii]["items"] = [x.strip() for x in text.split(",") if x.strip()]
            elif sec in ("experience", "projects"):
                r[sec][ii]["bullets"][bi] = text
            elif sec in ("certifications", "achievements"):
                r[sec][ii] = text
        except (KeyError, IndexError, TypeError):
            continue
    for slot, text in (manual or {}).items():
        set_slot(r, str(slot), _s(text, 3000))
    return r


def set_slot(r: dict, slot: str, text: str) -> bool:
    """Slot names: name title summary contact skill:i exp:i:role|company|dates|location exp:i:b:j proj:i:name|tech
    proj:i:b:j edu:i:degree|school|dates|details cert:i ach:i"""
    p = slot.split(":")
    try:
        i = int(p[1]) if len(p) > 1 else -1
        if slot in ("name", "title", "summary"):
            r[slot] = text
        elif slot == "contact":
            r["contact"] = [x.strip() for x in text.replace("|", "•").split("•") if x.strip()]
        elif p[0] == "skill":
            r["skills"][i]["items"] = [x.strip() for x in text.split(",") if x.strip()]
        elif p[0] == "cert":
            r["certifications"][i] = text
        elif p[0] == "ach":
            r["achievements"][i] = text
        elif p[0] in ("exp", "proj") and len(p) == 4 and p[2] == "b":
            r["experience" if p[0] == "exp" else "projects"][i]["bullets"][int(p[3])] = text
        elif p[0] == "exp" and p[2] in ("role", "company", "dates", "location"):
            r["experience"][i][p[2]] = text
        elif p[0] == "proj" and p[2] in ("name", "tech"):
            r["projects"][i][p[2]] = text
        elif p[0] == "edu" and p[2] in ("degree", "school", "dates", "details"):
            r["education"][i][p[2]] = text
        elif p[0] == "custom" and len(p) == 3:
            r["customSections"][i]["items"][int(p[2])] = text
        else:
            return False
        return True
    except (KeyError, IndexError, TypeError, ValueError):
        return False


# ---------------------------------------------------------------- requirements: the job's own lines, judged by the AI
def _sim(a: str, b: str) -> float:
    x, y = set(norm(a).split()) - scoring._GENERIC, set(norm(b).split()) - scoring._GENERIC
    return len(x & y) / min(len(x), len(y)) if x and y else 0.0


def build_requirements(ai_reqs: list, lines: list, resume: dict, source_norm: str) -> list:
    ai_reqs = [r for r in ai_reqs if isinstance(r, dict)]
    out = []
    if lines:
        used = set()
        for i, ln in enumerate(lines):
            best = i if i < len(ai_reqs) and _sim(ai_reqs[i].get("text"), ln["text"]) >= 0.5 else None
            if best is None:
                scored = [(_sim(r.get("text"), ln["text"]), j) for j, r in enumerate(ai_reqs) if j not in used]
                top = max(scored, default=(0, -1))
                best = top[1] if top[0] >= 0.5 else None
            if best is not None:
                used.add(best)
                r = dict(ai_reqs[best])
                r.update({"text": ln["text"], "importance": ln["importance"]})
            else:
                terms = scoring.terms_in(ln["text"])
                shown = any(scoring.proves(t, source_norm) for t in terms)
                r = {"text": ln["text"], "importance": ln["importance"], "status": "partial" if shown else "missing",
                     "evidence": "", "checkedBy": "rules"}
            out.append(r)
        out += [dict(r) for j, r in enumerate(ai_reqs) if j not in used and r.get("knockout")][:3]
    else:
        out = [dict(r) for r in ai_reqs[:25]]
    clean_out = []
    for r in out:
        st = {"matched": "met"}.get(str(r.get("status")), str(r.get("status") or "missing"))
        item = {"text": _s(r.get("text"), 300), "importance": "nice" if r.get("importance") == "nice" else "must",
                "status": st if st in ("met", "partial", "missing") else "missing", "evidence": _s(r.get("evidence"), 400),
                "yearsRequired": int(r.get("yearsRequired") or 0) if str(r.get("yearsRequired") or "0").isdigit() else 0,
                "knockout": bool(r.get("knockout")), "checkedBy": r.get("checkedBy", "ai")}
        if not item["text"]:
            continue
        if item["status"] in ("met", "partial") and item["evidence"]:
            item["proofFound"] = scoring.quote_found(item["evidence"], source_norm)
            if not item["proofFound"]:
                item["evidence"] = ""  # an invented quote is never shown or stored as proof
                item["note"] = "No supporting evidence found in your resume."
                item["status"] = "missing"
        elif item["status"] in ("met", "partial") and not item["evidence"] and item.get("checkedBy") == "ai":
            terms = scoring.terms_in(item["text"])
            if not any(scoring.proves(t, source_norm) for t in terms):
                item["proofFound"] = False
                item["note"] = "No supporting evidence found in your resume."
                item["status"] = "missing"
        clean_out.append(item)
    return clean_out


def build_keywords(jd: str, extra: list) -> list:
    kws = scoring.job_keywords(jd)
    have = {scoring.norm(k["keyword"]) for k in kws}
    jd_norm = scoring.norm(jd)
    for k in extra or []:
        word = one_line((k or {}).get("keyword"), 60)
        n = scoring.norm(word)
        if not word or n in have or len(kws) >= 30 or f" {n} " not in f" {jd_norm} " or not scoring.is_valid_skill_keyword(word):
            continue  # only real skills/tools the job uses, excluding generic duty filler phrases
        if any(scoring.aliases(word) & {scoring.norm(x["keyword"])} for x in kws):
            continue
        imp = scoring.importance_of(word, jd)  # importance is calculated from the job text, not taken from the AI
        if imp is None:
            continue
        kws.append({"keyword": word, "importance": imp})
        have.add(n)
    return kws


# ---------------------------------------------------------------- AI calls with a plain-text fallback for strict schemas
def _ai_json(gem, usage, deadline, purpose, parts, schema_fn, system, timeout_cap=150) -> dict:
    cfg = {"temperature": 0, "responseMimeType": "application/json", "responseSchema": schema_fn(True)}
    try:
        return gem.generate(purpose, parts, cfg, usage, deadline, system=system, want_json=True, timeout_cap=timeout_cap)[1]
    except AIError as e:
        if e.http_status != 400:
            raise
        cfg["responseSchema"] = schema_fn(False)  # some models reject enum schemas
        return gem.generate(purpose, parts, cfg, usage, deadline, system=system, want_json=True, timeout_cap=timeout_cap)[1]


def _grounding_sources(raw: dict) -> list:
    meta = (raw.get("candidates") or [{}])[0].get("groundingMetadata") or {}
    sources, seen = [], set()
    for ch in meta.get("groundingChunks", [])[:12]:
        web = ch.get("web") or {}
        uri, title = str(web.get("uri") or ""), one_line(web.get("title"), 160)
        if uri.startswith("https://") and (title or uri) not in seen:
            seen.add(title or uri)
            sources.append({"title": title or uri, "url": uri})
    return sources[:8]


def _named_in(source: str, sources: list) -> bool:
    """True when the source the AI names is one of the pages the web search really returned."""
    n = norm(source)
    if len(n) < 3:
        return False
    for s in sources:
        title, host = norm(s["title"]), norm(urllib.parse.urlsplit(s["url"]).netloc)
        if n in f"{title} {host}" or (title and title in n) or (host and host in n):
            return True
    return False


# ---------------------------------------------------------------- step 2: the resume becomes a profile
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
_LINK_RE = re.compile(r"(?:https?://\S+|(?:www\.)?(?:github|linkedin|gitlab|behance|medium)\.\w+/\S*|\b[\w-]+\.(?:com|in|io|dev|me|net|org)(?:/\S*)?)", re.I)


def redact_contact(entry: str) -> str:
    """'aarav@x.com' -> '[email address]'. The AI can still see that contact details exist (its ATS check needs that)
    without ever seeing the real phone number, email or links."""
    s = _EMAIL_RE.sub("[email address]", str(entry))
    s = _PHONE_RE.sub("[phone number]", s)
    return _LINK_RE.sub("[link]", s)


def profile_for_ai(resume: dict, keep_name: bool = False) -> dict:
    """The profile as the AI sees it: contact details replaced by labels, name only when it is writing a letter."""
    r = copy.deepcopy(resume)
    r["contact"] = [redact_contact(c) for c in r.get("contact") or []]
    if not keep_name:
        r["name"] = ""
    return r


def profile_summary(resume: dict, field: str) -> str:
    """Short text about the person for role discovery. No name and no contact details."""
    out = [f"Field: {field}", f"Title: {resume.get('title')}" if resume.get("title") else ""]
    out += [f"Skills ({g['category']}): {', '.join(g['items'])}" for g in resume.get("skills") or []]
    out += [f"Education: {e['degree']} - {e['school']}" for e in resume.get("education") or []]
    out += [f"Experience: {e['role']} ({e['dates']}): " + "; ".join(e["bullets"][:3]) for e in resume.get("experience") or []]
    out += [f"Project: {p['name']} {p['tech']}" for p in resume.get("projects") or []]
    out += [f"Certificate: {c}" for c in resume.get("certifications") or []]
    return "\n".join(x for x in out if x)


_SECTION_HEAD_MAP = {
    "summary": "summary", "professional summary": "summary", "profile": "summary", "profile summary": "summary",
    "career summary": "summary", "objective": "summary", "about": "summary",
    "executive summary": "summary", "career profile": "summary", "summary of qualifications": "summary",
    "skills": "skills", "technical skills": "skills", "core skills": "skills", "key skills": "skills", "skills & tools": "skills",
    "technical expertise": "skills", "skills summary": "skills",
    "experience": "experience", "work experience": "experience", "professional experience": "experience", "employment": "experience",
    "work history": "experience", "employment history": "experience", "experience summary": "experience",
    "internships": "experience", "internship": "experience",
    "projects": "projects", "key projects": "projects", "academic projects": "projects", "personal projects": "projects",
    "relevant projects": "projects",
    "education": "education", "academic background": "education", "academic qualifications": "education", "education & credentials": "education",
    "certifications": "certifications", "certificates": "certifications", "licenses & certifications": "certifications", "courses & certifications": "certifications",
    "achievements": "achievements", "awards": "achievements", "honors & awards": "achievements", "awards & honors": "achievements", "honors": "achievements",
}
_BULLET_PFX_RE = re.compile(r"^\s*(?:[•●▪◦\-*]|\d+[.)])\s+")
_DATE_HINT_RE = re.compile(r"\b(?:19\d\d|20\d\d|present|current)\b", re.I)
_CREATIVE_HEAD_MAP = {
    "my journey": "experience", "career journey": "experience", "work trajectory": "experience",
    "what i do": "skills", "core competencies": "skills", "toolbox": "skills",
    "career snapshot": "summary", "personal profile": "summary", "about me": "summary",
    "academic credentials": "education", "scholastics": "education",
    "hobbies": "clutter", "hobbies & interests": "clutter", "interests": "clutter",
    "personal details": "clutter", "personal information": "clutter", "declaration": "clutter",
    "references": "clutter", "strengths": "clutter",
}


def detect_section_order(text: str) -> tuple[list[str], list[str]]:
    """Captures the original resume section sequence and flags non-standard or creative headings."""
    order: list[str] = []
    non_std: list[str] = []
    for raw_ln in clean(text or "").splitlines():
        ln = raw_ln.strip()
        if not ln or len(ln) > 48 or _BULLET_PFX_RE.match(ln):
            continue
        key_cand = re.sub(r"[:\-–—|]+$", "", ln).strip().lower()
        if key_cand in _SECTION_HEAD_MAP:
            sec_k = _SECTION_HEAD_MAP[key_cand]
            if sec_k not in order:
                order.append(sec_k)
        elif key_cand in _CREATIVE_HEAD_MAP:
            sec_k = _CREATIVE_HEAD_MAP[key_cand]
            if sec_k not in order:
                order.append(sec_k)
            if ln not in non_std:
                non_std.append(ln)
        elif ln.isupper() and 3 <= len(ln) <= 42 and "@" not in ln and not re.search(r"\d{4}", ln) and order:
            sec_k = "clutter" if re.search(r"hobb|interest|personal|declar|refer|strength|marital|bio", ln, re.I) else "custom"
            if sec_k not in order:
                order.append(sec_k)
            if ln not in non_std:
                non_std.append(ln)
    return order, non_std


def parse_resume_text(text: str) -> dict:
    """Deterministic section-aware parser for plain-text and DOCX-extracted resumes (used in offline/test round-trips)."""
    raw_lines = [ln.strip() for ln in clean(text or "").splitlines() if ln.strip()]
    out = {
        "name": "", "title": "", "contact": [], "summary": "",
        "skills": [], "experience": [], "projects": [], "education": [],
        "certifications": [], "achievements": [], "customSections": [],
    }
    if not raw_lines:
        return out
    sec = "header"
    custom_cur = None
    for ln in raw_lines:
        key_cand = re.sub(r"[:\-–—|]+$", "", ln).strip().lower()
        if key_cand in _SECTION_HEAD_MAP and len(ln) <= 48:
            sec = _SECTION_HEAD_MAP[key_cand]
            custom_cur = None
            continue
        if key_cand in _CREATIVE_HEAD_MAP and len(ln) <= 48:
            mapped = _CREATIVE_HEAD_MAP[key_cand]
            if mapped == "clutter":
                sec = "custom"
                custom_cur = {"title": ln.title() if ln.isupper() else ln, "link": "", "items": []}
                out["customSections"].append(custom_cur)
            else:
                sec = mapped
                custom_cur = None
            continue
        if ln.isupper() and 3 <= len(ln) <= 42 and not _BULLET_PFX_RE.match(ln) and "@" not in ln and not re.search(r"\d{4}", ln):
            if sec != "header" or out["name"]:
                sec = "custom"
                custom_cur = {"title": ln.title(), "link": "", "items": []}
                out["customSections"].append(custom_cur)
                continue
        if sec == "header":
            if "@" in ln or re.search(r"\+?\d[\d\s\-()]{7,}", ln) or "linkedin.com" in ln.lower() or "github.com" in ln.lower() or "  |  " in ln:
                parts = [p.strip() for p in re.split(r"\s*\|\s*|\s*•\s*", ln) if p.strip()]
                out["contact"].extend(parts)
            elif not out["name"]:
                out["name"] = ln[:120]
            elif not out["title"]:
                out["title"] = ln[:200]
            else:
                out["summary"] = (out["summary"] + " " + ln).strip()
            continue
        is_bul = bool(_BULLET_PFX_RE.match(ln))
        body = _BULLET_PFX_RE.sub("", ln).strip()
        if sec == "summary":
            out["summary"] = (out["summary"] + " " + body).strip()
        elif sec == "skills":
            if ":" in body and len(body.split(":", 1)[0]) <= 45:
                cat, rest = body.split(":", 1)
                items = [x.strip() for x in re.split(r"[,;|•]", rest) if x.strip()]
                if items:
                    out["skills"].append({"category": cat.strip() or "Skills", "items": items})
            else:
                items = [x.strip() for x in re.split(r"[,;|•]", body) if x.strip()]
                if items:
                    if out["skills"]:
                        out["skills"][-1]["items"].extend(items)
                    else:
                        out["skills"].append({"category": "Skills", "items": items})
        elif sec == "experience":
            if not is_bul and out["experience"] and not out["experience"][-1]["dates"] and not out["experience"][-1]["bullets"] and _DATE_HINT_RE.search(ln) and len(ln) <= 45 and " — " not in ln and " | " not in ln and not re.search(r"\s+at\s+", ln, re.I):
                out["experience"][-1]["dates"] = ln.strip()
            elif not is_bul and ("—" in ln or " - " in ln or " | " in ln or "\t" in ln or re.search(r"\s+at\s+", ln, re.I) or (_DATE_HINT_RE.search(ln) and (not out["experience"] or out["experience"][-1]["bullets"]))):
                parts_tab = [p.strip() for p in ln.split("\t") if p.strip()]
                dates = ""
                head_str = ln
                if len(parts_tab) >= 2 and _DATE_HINT_RE.search(parts_tab[-1]):
                    head_str, dates = " ".join(parts_tab[:-1]), parts_tab[-1]
                else:
                    m_dt = re.search(r"\s+(?:[|·]\s+)?((?:[A-Za-z]{3,9}\s+)?(?:19|20)\d{2}\s*[-–—]\s*(?:[A-Za-z]{3,9}\s+)?(?:(?:19|20)\d{2}|Present|Current))$", ln, re.I)
                    if m_dt:
                        head_str, dates = ln[:m_dt.start()].strip(), m_dt.group(1).strip()
                if " — " in head_str:
                    role, comp = head_str.split(" — ", 1)
                elif " | " in head_str:
                    role, comp = head_str.split(" | ", 1)
                elif re.search(r"\s+at\s+", head_str, re.I):
                    role, comp = re.split(r"\s+at\s+", head_str, maxsplit=1, flags=re.I)
                else:
                    role, comp = head_str, ""
                out["experience"].append({"role": role.strip(), "company": comp.strip(), "location": "", "dates": dates, "bullets": []})
            elif out["experience"]:
                if not is_bul and not out["experience"][-1]["bullets"] and not out["experience"][-1]["location"] and len(body) <= 50 and not re.search(r"[.!]", body):
                    out["experience"][-1]["location"] = body
                else:
                    out["experience"][-1]["bullets"].append(body)
            else:
                out["experience"].append({"role": "Experience", "company": "", "location": "", "dates": "", "bullets": [body]})
        elif sec == "projects":
            if body.lower().startswith("link:") and out["projects"]:
                out["projects"][-1]["link"] = body.split(":", 1)[1].strip()
            elif not is_bul and (not out["projects"] or "|" in ln or " — " in ln or " – " in ln or (len(ln) <= 85 and not ln.endswith(".") and bool(out["projects"][-1]["bullets"]))):
                if "|" in ln:
                    pname, ptech = ln.split("|", 1)
                elif " — " in ln:
                    pname, ptech = ln.split(" — ", 1)
                elif " – " in ln:
                    pname, ptech = ln.split(" – ", 1)
                else:
                    pname, ptech = ln, ""
                out["projects"].append({"name": pname.strip(), "tech": ptech.strip(), "link": "", "bullets": []})
            elif out["projects"]:
                out["projects"][-1]["bullets"].append(body)
            else:
                out["projects"].append({"name": "Project", "tech": "", "link": "", "bullets": [body]})
        elif sec == "education":
            if not is_bul and ("—" in ln or _DATE_HINT_RE.search(ln) or any(w in ln.lower() for w in ("b.tech", "b.sc", "m.tech", "mba", "bachelor", "master", "phd", "university", "institute", "college", "degree"))):
                parts_tab = [p.strip() for p in ln.split("\t") if p.strip()]
                head_str, dates = (parts_tab[0], parts_tab[-1]) if len(parts_tab) >= 2 and _DATE_HINT_RE.search(parts_tab[-1]) else (ln, "")
                if " — " in head_str:
                    deg, sch = head_str.split(" — ", 1)
                elif " | " in head_str:
                    deg, sch = head_str.split(" | ", 1)
                else:
                    deg, sch = head_str, ""
                out["education"].append({"degree": deg.strip(), "school": sch.strip(), "dates": dates, "details": ""})
            elif out["education"]:
                prev = out["education"][-1]["details"]
                out["education"][-1]["details"] = (prev + " " + body).strip()
        elif sec == "certifications":
            out["certifications"].append(body)
        elif sec == "achievements":
            out["achievements"].append(body)
        elif sec == "custom" and custom_cur is not None:
            if body.lower().startswith("link:"):
                custom_cur["link"] = body.split(":", 1)[1].strip()
            else:
                custom_cur["items"].append(body)
    return tidy_resume(out)


def _merge_missing_from_text(resume: dict, raw_text: str) -> dict:
    """Fills any sections or top-level details present in the uploaded raw text that the AI parser omitted."""
    fallback = parse_resume_text(raw_text)
    if not resume.get("name") and fallback.get("name"):
        resume["name"] = fallback["name"]
    if not resume.get("title") and fallback.get("title"):
        resume["title"] = fallback["title"]
    if not resume.get("summary") and fallback.get("summary"):
        resume["summary"] = fallback["summary"]
    have_contacts = {norm(c) for c in (resume.get("contact") or [])}
    for c in fallback.get("contact") or []:
        if norm(c) and norm(c) not in have_contacts and len(resume.get("contact") or []) < 10:
            resume.setdefault("contact", []).append(c)
            have_contacts.add(norm(c))
    for key in ("skills", "experience", "projects", "education"):
        if not resume.get(key) and fallback.get(key):
            resume[key] = fallback[key]
    for list_key in ("certifications", "achievements"):
        seen = {norm(x) for x in (resume.get(list_key) or [])}
        for item in fallback.get(list_key) or []:
            if norm(item) and norm(item) not in seen and len(resume.get(list_key) or []) < 30:
                resume.setdefault(list_key, []).append(item)
                seen.add(norm(item))
    if fallback.get("customSections"):
        existing_cs = {norm(cs.get("title")) for cs in (resume.get("customSections") or [])}
        for cs in fallback["customSections"]:
            if norm(cs.get("title")) not in existing_cs:
                resume.setdefault("customSections", []).append(cs)
                existing_cs.add(norm(cs.get("title")))
    return resume


def run_parse(settings, req: dict, progress) -> dict:
    """Resume file or text -> {"field", "resume"}. One AI call; the user then edits and confirms the result."""
    usage, deadline, status = Usage(), time.time() + DEADLINE, "failed"
    try:
        progress("read")
        progress("structure")
        extracted_pdf_text = ""
        if req.get("pdf"):
            try:
                extracted_pdf_text = pdf_text(base64.b64decode(str(req["pdf"]), validate=False)).strip()
            except Exception:
                extracted_pdf_text = ""
        if settings.fake_ai:
            txt = (req.get("text") or extracted_pdf_text or "").strip()
            if txt and "aarav sharma" not in txt.lower():
                ai = {"field": "software", "resume": parse_resume_text(txt)}
            else:
                ai = {"field": "software", "resume": _fake("analysis")["resume"]}
        else:
            if req.get("pdf"):
                parts = [{"inline_data": {"mime_type": "application/pdf", "data": req["pdf"]}}, {"text": prompts.PARSE_FROM_PDF}]
            else:
                parts = [{"text": prompts.PARSE_FROM_TEXT + fence(req["text"]).strip() + "\n>>>"}]
            ai = _ai_json(Gemini(settings), usage, deadline, "parse", parts, prompts.parse_schema, prompts.PARSE_SYSTEM)
        raw_text_basis = req.get("text") or extracted_pdf_text
        resume = tidy_resume(ai.get("resume"))
        if raw_text_basis and not settings.fake_ai:
            resume = _merge_missing_from_text(resume, raw_text_basis)
        if not (resume["experience"] or resume["projects"] or resume["summary"] or resume["skills"] or resume["education"]):
            raise ApiError(422, "We could not read text from this PDF. If it is a scan or a photo, please paste the text instead."
                           if req.get("pdf") else "We could not find resume content in this file. Please try another file or paste the text.")
        field = str(ai.get("field") or "other")
        status = "ok"
        flags = dict(req.get("layoutFlags") or {})
        if raw_text_basis:
            raw_ord, non_std = detect_section_order(raw_text_basis)
            if raw_ord:
                flags["rawSectionOrder"] = raw_ord
            if non_std:
                flags["nonStandardHeadings"] = non_std
        return {"field": field if field in prompts.FIELDS else "other", "resume": resume, "layoutFlags": flags}
    except AIError as e:
        raise ApiError(502, "The AI service is busy right now. Please try again in a minute.", "ai") from e
    finally:
        usage.write(settings.log_dir, status, settings.usd_inr)


# ---------------------------------------------------------------- step 6: the question bot
NEGATIVE_RE = re.compile(r"\b(no|not|never|none|nil|n/?a|nahi|nope|haven'?t|don'?t|didn'?t|dont|didnt|without)\b", re.I)


def make_questions(settings, resume: dict, field: str) -> list:
    usage, deadline, status = Usage(), time.time() + 60, "failed"
    try:
        if settings.fake_ai:
            ai = _fake("questions")
        else:
            body = prompts.questions_prompt(json.dumps(profile_for_ai(resume), ensure_ascii=False), field)
            ai = _ai_json(Gemini(settings), usage, deadline, "questions", [{"text": body}], prompts.questions_schema,
                          prompts.QUESTIONS_SYSTEM, timeout_cap=60)
        status = "ok"
    except AIError as e:
        raise ApiError(502, "We could not prepare your questions right now. Please try again.", "ai") from e
    finally:
        usage.write(settings.log_dir, status, settings.usd_inr)
    return clean_questions(ai.get("questions"), resume, field)


def clean_questions(raw, resume: dict, field: str) -> list:
    """5 to 7 short questions. Code drops the ones the resume already answers or that do not fit the field."""
    has_dated_jobs = scoring.years_in(resume) > 0
    out, seen = [], set()
    for q in raw if isinstance(raw, list) else []:
        if not isinstance(q, dict):
            continue
        topic = str(q.get("topic") or "other")
        topic = topic if topic in prompts.TOPICS else "other"
        text = one_line(q.get("question"), 220)
        if len(text) < 8 or norm(text) in seen:
            continue
        if (topic == "years" and has_dated_jobs) or (topic == "cloud" and field not in ("software", "data")) \
                or (topic == "sales" and field not in ("sales", "marketing")):
            continue
        seen.add(norm(text))
        kind = str(q.get("kind") or "text")
        options, picked = [], set()
        for o in q.get("options") if isinstance(q.get("options"), list) else []:
            o = one_line(o, 40)
            if o and norm(o) not in picked and len(o.split()) <= 6:
                picked.add(norm(o))
                options.append(o)
        options = options[:6]
        if kind not in ("choice", "multi") or len(options) < 2:   # buttons only make sense with at least two options
            kind, options = "text", []
        out.append({"id": f"q{len(out) + 1}", "topic": topic, "question": text, "why": one_line(q.get("why"), 200),
                    "hint": one_line(q.get("hint"), 120), "kind": kind, "options": options})
        if len(out) == 7:
            break
    return out


def clean_answers(questions: list, raw) -> dict:
    """Saves what the user typed. An answer that says no / none / not used is kept but NOT counted as evidence."""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for q in questions:
        a = one_line(raw.get(q["id"]), 300)
        out[q["id"]] = {"topic": q["topic"], "question": q["question"], "answer": a, "counted": bool(a) and not NEGATIVE_RE.search(a)}
    return out


def confirmed_answers(answers: dict) -> list:
    return [{"question": a["question"], "answer": a["answer"]} for a in (answers or {}).values() if a.get("counted") and a.get("answer")]


# ---------------------------------------------------------------- step 4: roles that fit the profile
def _lines(text: str, word: str) -> list:
    return [[p.strip() for p in ln.split("|")] for ln in clean(text).splitlines() if ln.strip().upper().startswith(word + " |")]


def discover_roles(settings, resume: dict, field: str) -> dict:
    usage, deadline, status = Usage(), time.time() + 90, "failed"
    try:
        if settings.fake_ai:
            text, sources = _fake("roles"), [{"title": "Sample job board (test data)", "url": "https://example.com/jobs"}]
        else:
            body = prompts.roles_prompt(profile_summary(resume, field))
            _, text, raw = Gemini(settings).generate("roles", [{"text": body}], {"temperature": 0.2}, usage, deadline,
                                                     tools=[{"google_search": {}}], timeout_cap=75)
            sources = _grounding_sources(raw)
        status = "ok"
    except AIError as e:
        raise ApiError(502, "We could not suggest roles right now. Please try again in a minute.", "ai") from e
    finally:
        usage.write(settings.log_dir, status, settings.usd_inr)
    roles, seen = [], set()
    for p in _lines(text, "ROLE"):
        name = one_line(p[1] if len(p) > 1 else "", 80)
        if len(name) < 2 or norm(name) in seen:
            continue
        seen.add(norm(name))
        demand = one_line(p[3] if len(p) > 3 else "", 200)
        # demand is only shown when the web search returned sources, and never when the AI says it found no data
        demand = "" if (not sources or re.search(r"no data found|not found|unknown|n/a", demand, re.I)) else demand
        roles.append({"role": name, "reason": one_line(p[2] if len(p) > 2 else "", 220), "demand": demand})
        if len(roles) == 10:
            break
    if not roles:
        raise ApiError(502, "We could not suggest roles right now. Please try again in a minute.", "ai")
    return {"roles": roles, "sources": sources[:6], "at": int(time.time()), "marketAvailable": bool(sources)}


def _role_job_text(settings, gem, usage, deadline, role: str):
    """No job description: the skills employers ask for in real job posts for this role, from a web search with sources.
    If nothing reliable comes back we say so; we never make a skill list up."""
    unavailable = ApiError(422, "We could not find reliable job data for this role right now. Please paste a job description instead.")
    if settings.fake_ai:
        text, sources = _fake("role_skills"), [{"title": "Sample job board (test data)", "url": "https://example.com/jobs"}]
    else:
        # Google's web search sometimes answers without any source links; that answer is not trusted, so ask again (up to 3 times).
        bullets, sources = [], []
        for attempt in range(3):
            if attempt and time.time() > deadline - 30:
                break
            try:
                _, text, raw = gem.generate("role-skills", [{"text": prompts.role_skills_prompt(role)}], {"temperature": 0.2}, usage,
                                            deadline, tools=[{"google_search": {}}], timeout_cap=75)
            except AIError as e:
                if attempt == 2:
                    raise unavailable from e
                continue
            sources = _grounding_sources(raw)
            bullets = [re.sub(r"^\s*[-•*]\s+", "", ln).strip() for ln in clean(text).splitlines() if re.match(r"^\s*[-•*]\s+\S", ln)]
            if len(bullets) >= 3 and sources:
                break
    if settings.fake_ai:
        bullets = [re.sub(r"^\s*[-•*]\s+", "", ln).strip() for ln in clean(text).splitlines() if re.match(r"^\s*[-•*]\s+\S", ln)]
    if len(bullets) < 3 or not sources:
        raise unavailable
    jd = "Requirements\n" + "\n".join("- " + one_line(b, 250) for b in bullets[:15])
    return jd, {"kind": "role-search", "role": role, "at": int(time.time()), "sources": sources[:6]}


# ---------------------------------------------------------------- step 7: the check
def _cache_key(parts: list, model: str) -> str:
    h = hashlib.sha256()
    for part in [prompts.PROMPT_VERSION, model] + parts:
        h.update(str(part).encode("utf-8", "ignore") + b"\x00")
    return h.hexdigest()


def run_check(settings, req: dict, progress, today=None) -> dict:
    """req: resume (the confirmed profile), answers (confirmed ones), jd or role, title, company, deadline, profileId."""
    usage, deadline, status = Usage(), time.time() + DEADLINE, "failed"
    gem = Gemini(settings)
    try:
        progress("job")
        jd, job_source = req.get("jd") or "", None
        if not jd:
            if not req.get("role"):
                raise ApiError(400, "Please choose a target role or paste a job description first.")
            jd, job_source = _role_job_text(settings, gem, usage, deadline, req["role"])
        lines = scoring.job_requirement_lines(jd)
        resume = tidy_resume(req["resume"])
        answers = req.get("answers") or []
        evidence = [a["answer"] for a in answers]
        # the source of truth for every fact check: the profile the user confirmed + the answers they gave
        source = resume_as_text(resume) + "\n" + "\n".join(f"{a['question']} {a['answer']}" for a in answers)
        years = scoring.years_in(resume, None, today)
        full = {**req, "jd": jd, "title": req.get("title") or req.get("role") or "", "jobSource": job_source, "answers": answers}

        progress("judge")
        profile_json = json.dumps(profile_for_ai(resume, keep_name=True), ensure_ascii=False)
        answers_text = "\n".join(f"- {a['question']} -> {a['answer']}" for a in answers)
        key = _cache_key([profile_json, answers_text, jd, full["title"], req.get("company", "")], settings.model)
        with _cache_lock:
            hit = _cache.get(key)
            if hit and time.time() - hit[0] < 86400:
                ai = copy.deepcopy(hit[1])
                _cache.move_to_end(key)
            else:
                ai = None
        cached = ai is not None
        if ai is None:
            if settings.fake_ai:
                ai = _fake("analysis")
            else:
                body = prompts.user_prompt(profile_json, answers_text, jd, full["title"], req.get("company", ""), lines, years,
                                           job_from_search=bool(job_source))
                ai = _ai_json(gem, usage, deadline, "analyse", [{"text": body}], prompts.analysis_schema, prompts.SYSTEM)
            with _cache_lock:
                _cache[key] = (time.time(), copy.deepcopy(ai))
                while len(_cache) > 200:
                    _cache.popitem(last=False)

        progress("check")
        data = assemble(ai, source, full, lines, today, resume, evidence)

        progress("score")
        data["cost"] = usage.cost(settings.usd_inr)
        data["cached"] = cached
        status = "ok"
        return data
    except AIError as e:
        raise ApiError(502, "The AI service is busy right now. Please try again in a minute.", "ai") from e
    finally:
        usage.write(settings.log_dir, status, settings.usd_inr)


def assemble(ai: dict, source_text: str, req: dict, lines: list, today=None, resume=None, evidence=None) -> dict:
    """AI judgments + the confirmed profile -> checked, scored report. Deterministic for the same AI answer."""
    resume = tidy_resume(resume if resume is not None else ai.get("resume"))
    evidence = [str(e) for e in (evidence or []) if str(e).strip()]
    if not (resume["experience"] or resume["projects"] or resume["summary"]):
        raise ApiError(422, "We could not read the structure of this resume. Please try another file or paste the text.")
    src = norm(source_text) or norm(resume_as_text(resume))
    reqs = build_requirements(ai.get("requirements") or [], lines, resume, src)
    kws = build_keywords(req["jd"], ai.get("extraKeywords"))
    target_role = one_line(req.get("title") or ai.get("targetRole"), 120)
    field = str(req.get("field") or "").strip().lower()
    if field not in prompts.FIELDS or field == "other":
        field = scoring.infer_field(resume, target_role, req["jd"])
    layout_flags = dict(req.get("layoutFlags") or {})
    if req.get("rawSectionOrder") and not layout_flags.get("rawSectionOrder"):
        layout_flags["rawSectionOrder"] = list(req["rawSectionOrder"])
    ats_raw = _dl(ai.get("atsChecks"), 12)
    hazard_labels = [
        label for flag, label in (
            ("tables", "tables"),
            ("columns", "multi-column layout"),
            ("textBoxes", "text boxes"),
            ("headersFooters", "Word headers/footers"),
            ("imagesGraphics", "embedded images/graphics"),
            ("formsOrAnnotations", "PDF form fields"),
        )
        if layout_flags.get(flag)
    ]
    if hazard_labels:
        ats_raw = list(ats_raw) + [{"check": "Single-column clean template", "status": "warn",
                                    "detail": f"Detected {', '.join(hazard_labels)} in uploaded template; older ATS parsers may skip or scramble fields."}]
    core = {"requirements": reqs, "keywords": kws, "atsChecks": ats_raw, "issues": _dl(ai.get("issues"), 12),
            "targetRole": target_role, "field": field, "jdText": req["jd"][:20000], "layoutFlags": layout_flags}
    resume_for_score = {**resume, "_layoutFlags": layout_flags} if layout_flags else resume
    now = scoring.compute(core, resume_for_score, None, today, evidence)
    data = {
        "version": 2, "createdAt": int(time.time()), "profileId": req.get("profileId", ""),
        "targetRole": target_role, "field": field, "company": req.get("company", ""),
        "jobExcerpt": req["jd"][:20000], "jobSource": req.get("jobSource"),
        "candidateName": one_line(resume["name"] or ai.get("candidateName"), 120), "seniority": one_line(ai.get("seniority"), 60),
        "verdict": _s(ai.get("verdict"), 800), "strengths": _sl(ai.get("strengths"), 6, 200),
        "topActions": [{"action": _s(a.get("action"), 200), "why": _s(a.get("why"), 400), "effort": _s(a.get("effort"), 10)}
                       for a in _dl(ai.get("topActions"), 3)],
        "resume": resume,
        "requirements": now["requirements"],
        "keywords": now["keywords"],
        "skillRadar": scoring.radar_from_labels(now["keywords"]),   # calculated from the three labels, not from the AI
        "evidence": evidence, "confirmed": [{"question": a["question"], "answer": a["answer"]} for a in (req.get("answers") or [])],
        "deadline": dict(req.get("deadline") or {"days": ASSUMED_DAYS, "assumed": True, "date": ""}),
        "bulletNotes": {norm(b.get("text")): _s(b.get("note"), 300) for b in _dl(ai.get("bulletNotes"), 80) if b.get("text")},
        "atsChecks": [{"check": _s(c.get("check"), 80), "status": _s(c.get("status"), 6), "detail": _s(c.get("detail"), 300)} for c in core["atsChecks"]],
        "issues": [{k: _s(i.get(k), 400) for k in ("severity", "area", "original", "problem", "fix")} for i in core["issues"]],
        "suggestions": ai.get("suggestions") or [],
        "coverLetter": _s(ai.get("coverLetter"), 4000),
        "interview": [{"question": _s(q.get("question"), 300), "why": _s(q.get("why"), 300), "tip": _s(q.get("tip"), 600)}
                      for q in _dl(ai.get("interview"), 8)],
        "market": None,
    }
    data = truth.check_edits(source_text or resume_as_text(resume), data)
    projected_res = apply_edits(resume, data["suggestions"])
    if layout_flags:
        projected_res = {**projected_res, "_layoutFlags": layout_flags}
    projected = scoring.compute(core, projected_res, None, today, evidence)["overall"]
    data["skillGaps"] = catalog.build_skill_gaps(core, resume_for_score, now, today)
    plan = build_learning_plan(_dl(ai.get("learningPlan"), 12), now["keywords"], resume)
    data["learningPlan"] = scoring.learning_gains(plan, core, resume, now["overall"], today, None, evidence)
    quick = scoring.plan_skill_count(data["deadline"]["days"])
    for i, p in enumerate(data["learningPlan"]):   # one skill per day left; the rest is the longer roadmap
        p["inQuickPlan"] = p["quickWin"] = i < quick
        p["day"] = i + 1 if i < quick else 0
    data["interviewLinks"] = scoring.interview_links(data["targetRole"], [p["skill"] for p in data["learningPlan"]][:3])
    data["coverLetter"] = scoring.finish_prose(data["coverLetter"], now["years"], resume["name"])
    for q in data["interview"]:
        q["tip"] = scoring.finish_prose(q["tip"], now["years"], resume["name"])  # empty if it was only a blank; UI hides it
    kw_names = [k["keyword"] for k in kws]
    data["bullets"] = []
    for key, label in (("experience", "role"), ("projects", "name")):
        for i, item in enumerate(resume[key]):
            for j, b in enumerate(item["bullets"]):
                f = scoring.bullet_facts(b, kw_names)
                data["bullets"].append({"slot": f"{'exp' if key == 'experience' else 'proj'}:{i}:b:{j}", "where": item[label],
                                        "text": b, "impact": scoring.bullet_impact(b, kw_names),
                                        "facts": {k: f[k] for k in ("metric", "strongVerb", "weakStart", "skill", "scope")},
                                        "note": data["bulletNotes"].get(norm(b), "")})
    data.pop("bulletNotes", None)
    data["score"] = {
        "overall": now["overall"], "projected": max(now["overall"], projected), "parts": now["parts"],
        "band": now.get("band"), "matchLabel": now.get("matchLabel"),
        "jobMatch": now.get("jobMatch"), "resumeQuality": now.get("resumeQuality"), "atsReadability": now.get("atsReadability"),
        "literalMismatches": now.get("literalMismatches") or [], "knockoutNote": now.get("knockoutNote") or "",
        "componentLog": now.get("componentLog") or [],
        "grade": now["grade"], "knockouts": now["knockouts"], "years": now["years"],
    }
    data["core"] = {
        "requirements": [
            {k: r.get(k) for k in ("text", "importance", "status", "evidence", "proofFound", "yearsRequired", "knockout")}
            for r in now["requirements"]
        ],
        "keywords": [{"keyword": k["keyword"], "importance": k["importance"]} for k in kws],
        "atsChecks": [{"check": c["check"], "status": c["status"]} for c in data["atsChecks"]],
        "issues": [{"area": i["area"], "problem": i["problem"], "original": i["original"]} for i in data["issues"]],
        "targetRole": target_role,
        "field": field,
        "jdText": req["jd"][:20000],
        "layoutFlags": layout_flags,
    }
    return data


def build_learning_plan(ai_plan: list, keywords: list, resume: dict | None = None) -> list:
    """One step per job skill that is Mentioned only or Not found. The skills come from the job (code), never from the AI.
    The AI only supplies a personal 'why', a first step, a practice project and ONE skill the candidate already has
    ('buildOn', kept only if it really is on the resume). There are no hours: nobody can know them for one person.
    Links are built in code."""
    have = norm(resume_as_text(resume)) if resume else ""
    out = []
    for k in scoring.gap_skills(keywords):
        name = k["keyword"]
        mine = scoring.aliases(name)
        ai = next((p for p in ai_plan if mine & scoring.aliases(_s(p.get("skill"), 60))), {})
        build_on = _s(ai.get("buildOn"), 60)
        if not build_on or not have or scoring.aliases(build_on) & mine or not scoring.has_term(build_on, have):
            build_on = ""   # an invented or unrelated "you already know" is never shown
        shown = "Your resume lists it but shows no work that uses it." if k["label"] == scoring.MENTIONED else "Your resume does not show it yet."
        out.append({"skill": name, "label": k["label"], "priority": scoring.priority_of(k.get("importance")),
                    "why": _s(ai.get("why"), 400) or f"The job asks for {name}. {shown}",
                    "buildOn": build_on, "firstStep": _s(ai.get("firstStep"), 240), "project": _s(ai.get("project"), 400),
                    "links": scoring.course_links(name)})
    return out


# ---------------------------------------------------------------- step 8: market research with a source and date for each item
def market(settings, data: dict) -> dict:
    """On demand. Demand, salary and hiring companies, each with the page it came from and the date of the data.
    No sources from the web search = 'not available'. A salary is an estimate unless its source is a page the search returned."""
    usage, deadline, status = Usage(), time.time() + 90, "failed"
    try:
        if settings.fake_ai:
            text = _fake("market")
            sources = [{"title": "Sample job board (test data)", "url": "https://example.com/jobs"}]
        else:
            prompt = prompts.market_prompt(data.get("targetRole", ""), data.get("company", ""), data.get("jobExcerpt", ""))
            _, text, raw = Gemini(settings).generate("market", [{"text": prompt}], {"temperature": 0}, usage, deadline,
                                                     tools=[{"google_search": {}}], timeout_cap=60)
            sources = _grounding_sources(raw)
        status = "ok"
    except AIError as e:
        raise ApiError(502, "Market notes are not available right now. Please try again later.", "ai") from e
    finally:
        usage.write(settings.log_dir, "market" if status == "ok" else "failed", settings.usd_inr)

    def item(p, extra=None):
        src = one_line(p[2] if len(p) > 2 else "", 120)
        return {**(extra or {}), "source": src, "asOf": one_line(p[3] if len(p) > 3 else "", 60) or "not stated",
                "named": _named_in(src, sources)}
    demand = [{**item(p), "text": one_line(p[1], 240)} for p in _lines(text, "DEMAND") if len(p) > 1 and len(one_line(p[1], 240)) > 5][:3]
    salary = [{**item(p), "range": one_line(p[1], 80)} for p in _lines(text, "SALARY") if len(p) > 1 and re.search(r"\d", p[1])][:3]
    for s in salary:
        s["estimate"] = not s["named"]       # an estimate unless a named, returned source states it
    companies = [{**item(p), "name": one_line(p[1], 80)} for p in _lines(text, "COMPANY") if len(p) > 1 and len(one_line(p[1], 80)) > 1][:6]
    available = bool(sources) and bool(demand or salary or companies)
    if not available:
        demand, salary, companies = [], [], []   # nothing without a source is shown as market data
    return {"available": available, "at": int(time.time()), "demand": demand, "salary": salary, "companies": companies,
            "sources": sources[:8], "text": ""}


# ---------------------------------------------------------------- interview practice: feedback on one typed answer
def mock_feedback(settings, data: dict, question: str, answer: str) -> dict:
    """Coaching on ONE answer to ONE of the report's interview questions. Nothing is stored. The 'stronger answer' goes
    through the same fact check as every rewrite: a number, leadership word or skill that is not in the confirmed profile,
    the confirmed answers or the user's own words is removed, and any sentence left with a blank is dropped."""
    questions = {norm(q.get("question")): q for q in data.get("interview") or [] if q.get("question")}
    if norm(question) not in questions:
        raise ApiError(400, "Please choose one of the practice questions.")
    answer = clean(answer).strip()[:1500]
    if len(answer) < 15:
        raise ApiError(400, "Write a few lines first, then ask for feedback.")
    resume = tidy_resume(data.get("resume"))
    confirmed = data.get("confirmed") or []
    answers_text = "\n".join(f"- {a['question']} -> {a['answer']}" for a in confirmed)
    usage, deadline, status = Usage(), time.time() + 60, "failed"
    try:
        if settings.fake_ai:
            ai = _fake("mock")
        else:
            body = prompts.mock_prompt(json.dumps(profile_for_ai(resume, keep_name=True), ensure_ascii=False), answers_text,
                                       data.get("targetRole", ""), question, answer)
            ai = _ai_json(Gemini(settings), usage, deadline, "mock", [{"text": body}], prompts.mock_schema, prompts.MOCK_SYSTEM, timeout_cap=60)
        status = "ok"
    except AIError as e:
        raise ApiError(502, "The coach is busy right now. Please try again in a minute.", "ai") from e
    finally:
        usage.write(settings.log_dir, status, settings.usd_inr)
    source = resume_as_text(resume) + "\n" + answers_text + "\n" + answer     # the user's own words are facts they gave
    checker = truth.Check(source)
    better = scoring.finish_prose(checker.prose(_s(ai.get("betterAnswer"), 1500)), None, resume["name"])
    return {"strengths": _sl(ai.get("strengths"), 3, 240), "improve": _sl(ai.get("improve"), 3, 240), "betterAnswer": better,
            "removed": checker.fixes["numbers"] + checker.fixes["leadership"]}


# ---------------------------------------------------------------- skill test: 10 questions, marked by code
QUIZ_PASS = 0.7   # 7 of 10 correct


def make_quiz(settings, data: dict, skill: str) -> dict:
    """10 multiple-choice questions about one skill from this job's learning path. The AI writes them; code checks the
    shape, shuffles the options (so the right answer is not always in the same place) and keeps the answer key on the
    server. Returns {"questions": [{question, options}], "key": [index], "explain": [text], "pass": n}."""
    plan = {p.get("skill") for p in data.get("learningPlan") or []}
    if skill not in plan:
        raise ApiError(400, "You can take a test for the skills in this report's learning path.")
    usage, deadline, status = Usage(), time.time() + 75, "failed"
    try:
        if settings.fake_ai:
            ai = _fake("quiz")
        else:
            body = prompts.quiz_prompt(skill, data.get("targetRole", ""), data.get("jobExcerpt", ""))
            ai = _ai_json(Gemini(settings), usage, deadline, "quiz", [{"text": body}], prompts.quiz_schema, prompts.QUIZ_SYSTEM, timeout_cap=75)
        status = "ok"
    except AIError as e:
        raise ApiError(502, "We could not prepare the test right now. Please try again in a minute.", "ai") from e
    finally:
        usage.write(settings.log_dir, status, settings.usd_inr)
    import random
    rng = random.Random(secrets_token())
    questions, key, explain, seen = [], [], [], set()
    for q in ai.get("questions") if isinstance(ai.get("questions"), list) else []:
        if not isinstance(q, dict):
            continue
        text = one_line(q.get("question"), 300)
        opts = [one_line(o, 140) for o in (q.get("options") if isinstance(q.get("options"), list) else [])]
        try:
            ans = int(q.get("answer"))
        except (TypeError, ValueError):
            continue
        if len(text) < 8 or norm(text) in seen or len(opts) != 4 or not all(opts) or len({norm(o) for o in opts}) != 4 or not 0 <= ans <= 3:
            continue   # a broken question is dropped, never guessed at
        seen.add(norm(text))
        order = list(range(4))
        rng.shuffle(order)
        questions.append({"question": text, "options": [opts[i] for i in order]})
        key.append(order.index(ans))
        explain.append(one_line(q.get("explain"), 300))
        if len(questions) == prompts.QUIZ_SIZE:
            break
    if len(questions) < 8:
        raise ApiError(502, "We could not prepare a fair test right now. Please try again in a minute.", "ai")
    return {"questions": questions, "key": key, "explain": explain, "pass": -(-int(len(questions) * QUIZ_PASS * 10) // 10)}


def grade_quiz(quiz: dict, answers) -> dict:
    """Marks the answers with the key kept on the server. An unanswered question counts as wrong."""
    answers = answers if isinstance(answers, list) else []
    review, right = [], 0
    for i, q in enumerate(quiz["questions"]):
        try:
            picked = int(answers[i]) if i < len(answers) and answers[i] is not None else None
        except (TypeError, ValueError):
            picked = None
        ok = picked == quiz["key"][i]
        right += ok
        review.append({"question": q["question"], "options": q["options"], "picked": picked, "correct": quiz["key"][i],
                       "ok": ok, "explain": quiz["explain"][i]})
    return {"right": right, "total": len(quiz["questions"]), "pass": quiz["pass"], "passed": right >= quiz["pass"], "review": review}


def secrets_token() -> str:
    import secrets
    return secrets.token_hex(8)


def _fake(name: str):
    """Tests only (FAKE_AI=1): fixed answers from tests/fixtures, no network, no cost."""
    from config import ROOT
    files = {"analysis": "fake_analysis.json", "questions": "fake_questions.json", "roles": "fake_roles.txt",
             "role_skills": "fake_role_skills.txt", "market": "fake_market.txt", "mock": "fake_mock.json", "quiz": "fake_quiz.json",
             "dream": "fake_dream.json", "grammar": "fake_grammar.json",
             "research": "fake_research.txt", "guide": "fake_guide.json"}
    raw = (ROOT / "tests" / "fixtures" / files[name]).read_text(encoding="utf-8")
    return json.loads(raw) if files[name].endswith(".json") else raw
