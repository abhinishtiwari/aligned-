"""Aligned deterministic scoring engine (Version 2 — Phase 4 & Phase 9).

Pure Python, deterministic: identical resume + job always produce identical numbers.
The LLM never generates a 0-100 score. Every point traces to structured resume evidence.

Three independent scores (Phase 4.2 & 4.3):
1. Job Match Score (0-100, headline `overall`):
   - Required skills & qualifications: 30%
   - Experience & responsibility relevance: 25% (projects, internships & coursework count for entry-level JDs)
   - Preferred skills: 10% (omitted & re-normalized if JD has none)
   - Job title & seniority alignment: 10% (O*NET role-family equivalences; omitted if no target title)
   - Education & certifications: 5% (ONLY counted if JD asks for degree/certification; omitted otherwise)
   - Achievements & evidence quality: 10%
   - Domain & tool terminology: 10% (strictly gated at Contextual >= 70% or higher; listed-only earns 0%)
   Neither Resume Quality nor ATS Readability feeds into Job Match Score.

2. Resume Quality Score (0-100, job-independent):
   - Content completeness (20%), Achievement & impact quality (25%), Clarity & specificity (20%),
     Structure & organization (15%), Language & consistency (10%), Length & repetition (10%).

3. ATS Readability Score (0-100, parser/document compatibility):
   - Text extraction & reading order (30%), Section recognition (20%), Contact information extraction (15%),
     Experience/education/date extraction (20%), Formatting & document compatibility (15%, flags tables/columns/text boxes).
"""
from __future__ import annotations

import datetime
import difflib
import functools
import json
import re
from pathlib import Path

from textutil import norm as _tu_norm

# Legacy summary keys retained for backward-compatible API consumers (`ats` & `writing` carry weight 0 when a job is scored)
WEIGHTS = {"keywords": 0.30, "requirements": 0.30, "experience": 0.15, "impact": 0.10, "ats": 0.10, "writing": 0.05}
LABELS = {"requirements": "Requirements met", "keywords": "Job keywords", "experience": "Experience & role alignment",
          "impact": "Achievements & evidence", "ats": "ATS readability", "writing": "Writing"}

JOB_MATCH_WEIGHTS = {
    "jd_skills": 0.32,
    "experience_fit": 0.24,
    "structure_template": 0.14,
    "language_quality": 0.12,
    "timeline_credentials": 0.10,
    "contact_profile": 0.08,
}
JOB_MATCH_LABELS = {
    "jd_skills": "Job role & JD skills match",
    "experience_fit": "Experience, role fit & projects",
    "structure_template": "Structure, sequence & template",
    "language_quality": "Language, grammar & impact",
    "timeline_credentials": "Timeline validation & credentials",
    "contact_profile": "Contact & online profile",
}
RESUME_QUALITY_WEIGHTS = {
    "completeness": 0.20,
    "achievement_impact": 0.25,
    "clarity_specificity": 0.20,
    "structure_organization": 0.15,
    "language_consistency": 0.10,
    "length_repetition": 0.10,
}
ATS_READABILITY_WEIGHTS = {
    "text_extraction_order": 0.30,
    "section_recognition": 0.20,
    "contact_extraction": 0.15,
    "experience_edu_dates": 0.20,
    "formatting_compatibility": 0.15,
}

MEANS = {
    "requirements": ("How closely your work, projects and responsibilities prove the job's requirement lines.",
                     "Add concrete bullets showing where you performed these responsibilities and what changed."),
    "keywords": ("Required, preferred and domain skills from the job. Demonstrated in a bullet with outcome/scope = 100%, "
                 "Contextual bullet or verified certification = 70%, Listed only in skills/summary = 35%.",
                 "Add a truthful job or project bullet showing how you used the skill and its outcome."),
    "experience": ("Role-family alignment (O*NET equivalences), seniority fit, dated experience (or projects/internships for entry-level roles), and required degrees.",
                   "Include clear dates on roles/internships and align your headline title truthfully."),
    "impact": ("Specificity, ownership, strong action verbs, scope and measurable outcomes in your bullets.",
               "Start bullets with strong action verbs and include scope or verified numbers."),
    "ats": ("Separate parser readability check (reported independently; never lowers your Job Match Score).",
            "Use single-column layout without tables/text boxes, standard headings, contact info and clear dates."),
    "writing": ("Separate language & cliché check (reported inside Resume Quality; never lowers your Job Match Score).",
                "Fix flagged spelling/grammar issues and replace overused clichés."),
}

IMPORTANCE_WEIGHT = {"must": 3.0, "nice": 1.0}
STATUS_CREDIT = {"met": 1.0, "partial": 0.5, "missing": 0.0, "unverified": 0.0}

# Phase 4.4 & 10.4 Evidence Credits:
# Demonstrated ("work") = 100%; Contextual ("context" bullet without outcome, or "cert" verified certificate) = 70%;
# Profile intake confirmed answer ("user") = 90%; Listed only ("summary", "skills", "learning") = 35%; Absent ("") = 0%.
WHERE_CREDIT = {
    "work": 1.0,
    "user": 0.9,
    "context": 0.7,
    "cert": 0.7,
    "summary": 0.35,
    "skills": 0.35,
    "learning": 0.35,
    "": 0.0,
}
EVIDENCE_LEVEL_OF_WHERE = {
    "work": "Demonstrated",
    "user": "Demonstrated",
    "context": "Contextual",
    "cert": "Contextual",
    "summary": "Listed only",
    "skills": "Listed only",
    "learning": "Listed only",
    "": "Absent",
}
LISTED_CREDIT = 0.35
STUFFED_CREDIT = 0.15
STUFF_MIN = 4

DEMONSTRATED, MENTIONED, NOT_FOUND = "Demonstrated", "Mentioned only", "Not found"
LABEL_OF_STATUS = {"met": DEMONSTRATED, "partial": MENTIONED, "missing": NOT_FOUND, "unverified": NOT_FOUND}
LABEL_OF_WHERE = {
    "work": DEMONSTRATED,
    "context": DEMONSTRATED,
    "user": DEMONSTRATED,
    "cert": MENTIONED,
    "summary": MENTIONED,
    "skills": MENTIONED,
    "learning": MENTIONED,
    "": NOT_FOUND,
}
LABEL_CREDIT = {DEMONSTRATED: 100, MENTIONED: 50, NOT_FOUND: 0}
MAX_PLAN_SKILLS = 6

KNOCKOUT_NOTE = ("Employer ATS platforms such as Workday and Taleo can auto-reject on application screening questions "
                 "(work authorization, location, notice period, required years or licences), which no resume analyzer can score. "
                 "Answer every screening question accurately.")

# ---------------------------------------------------------------- taxonomy & vocabulary (ESCO + O*NET seeded)
_TAX_PATH = Path(__file__).resolve().parent / "data" / "taxonomy.json"
try:
    _TAXONOMY = json.loads(_TAX_PATH.read_text(encoding="utf-8"))
except (OSError, ValueError):
    _TAXONOMY = {}

_BASE_ALIASES = [
    {"javascript", "js", "ecmascript"}, {"typescript", "ts"}, {"node.js", "nodejs", "node js"}, {"postgresql", "postgres"},
    {"kubernetes", "k8s"}, {"amazon web services", "aws"}, {"google cloud", "gcp", "google cloud platform"},
    {"microsoft azure", "azure"}, {"react", "react.js", "reactjs"}, {"next.js", "nextjs"}, {"vue", "vue.js", "vuejs"},
    {"tailwind", "tailwind css", "tailwindcss"}, {"mongodb", "mongo"}, {"c#", "csharp"}, {"c++", "cpp"},
    {".net", "dotnet", "asp.net", "asp.net core", ".net core"}, {"golang", "go lang"},
    {"ci/cd", "cicd", "ci cd"}, {"machine learning", "ml"}, {"rest apis", "rest api", "restful apis", "restful api", "restful"},
    {"html", "html5"}, {"css", "css3"}, {"scikit-learn", "sklearn"}, {"large language models", "llm", "llms"},
    {"natural language processing", "nlp"}, {"power bi", "powerbi"}, {"spring boot", "springboot"},
    {"express", "express.js", "expressjs"}, {"object oriented programming", "oop"}, {"data structures and algorithms", "dsa"},
    {"github actions", "gh actions"}, {"react testing library", "rtl"}, {"microsoft excel", "excel", "ms excel"},
    {"ms office", "microsoft office"}, {"microsoft word", "ms word"}, {"powerpoint", "microsoft powerpoint", "ppt"},
    {"google sheets", "google spreadsheets"}, {"tally", "tally erp", "tally prime"},
]


def _merge_aliases() -> list[set[str]]:
    groups = [set(g) for g in _BASE_ALIASES]
    for raw_grp in _TAXONOMY.get("skill_aliases") or []:
        s = {str(x).strip().lower() for x in raw_grp if str(x).strip()}
        if not s:
            continue
        merged = False
        for g in groups:
            if g & s:
                g |= s
                merged = True
                break
        if not merged:
            groups.append(s)
    return groups


ALIASES = _merge_aliases()

SKILLS = """python java javascript typescript c++ c# .net asp.net golang rust kotlin swift php ruby scala r sql bash powershell
react next.js vue angular svelte redux html css tailwind sass webpack vite jquery bootstrap
node.js express.js django flask fastapi spring boot laravel ruby on rails graphql rest apis grpc websockets microservices
postgresql mysql mongodb redis sqlite dynamodb elasticsearch cassandra oracle db snowflake bigquery
amazon web services google cloud microsoft azure docker kubernetes terraform ansible jenkins github actions gitlab ci ci/cd linux git
jest playwright cypress selenium pytest junit react testing library unit testing core web vitals web performance accessibility seo
pandas numpy scikit-learn pytorch tensorflow keras apache spark pyspark hadoop airflow kafka rabbitmq tableau power bi microsoft excel looker
machine learning deep learning natural language processing computer vision large language models langchain opencv statistics
data analysis data visualization etl data warehousing a/b testing figma ui design ux research product management agile scrum jira
oauth jwt serverless aws lambda flutter react native android ios salesforce sap object oriented programming data structures and algorithms
crm hubspot zendesk quickbooks gst payroll bookkeeping negotiation copywriting recruitment onboarding canva photoshop typing outlook
data entry ms office microsoft office microsoft word powerpoint google sheets lead generation cold calling customer service
customer support inventory management financial reporting accounts payable accounts receivable social media content writing
email marketing market research talent acquisition employee engagement
""".split("\n")

_AMBIGUOUS_LOWER = {"go", "r", "ts", "express", "oracle", "spark", "swift", "rust", "node js", "ap", "ar", "dl", "qa", "sop"}
CONTEXTUAL_CASED = _TAXONOMY.get("contextual_cased_skills") or {
    "Spark": "apache spark", "Rust": "rust", "Swift": "swift", "Express": "express.js",
    "Oracle": "oracle db", "TS": "typescript", "R": "r programming",
}
ROLE_FAMILIES = _TAXONOMY.get("role_families") or []
CERT_SKILLS = {str(k).strip().lower(): [str(x).strip().lower() for x in (v or []) if str(x).strip()]
               for k, v in (_TAXONOMY.get("certificate_skills") or {}).items() if str(k).strip()}


def norm(t) -> str:
    return _tu_norm(t)


def _build_vocab() -> list:
    multi = [
        "spring boot", "ruby on rails", "rest apis", "amazon web services", "google cloud", "microsoft azure",
        "github actions", "gitlab ci", "react testing library", "unit testing", "core web vitals", "web performance",
        "scikit-learn", "power bi", "microsoft excel", "machine learning", "deep learning", "natural language processing",
        "computer vision", "large language models", "data analysis", "data visualization", "data warehousing",
        "a/b testing", "ui design", "ux research", "product management", "aws lambda", "react native",
        "object oriented programming", "data structures and algorithms", "apache spark", "oracle db", "asp.net core",
        "data entry", "ms office", "microsoft office", "microsoft word", "google sheets", "lead generation", "cold calling",
        "customer service", "customer support", "inventory management", "financial reporting", "accounts payable",
        "accounts receivable", "social media", "content writing", "email marketing", "market research",
        "talent acquisition", "employee engagement",
    ]
    for extra in _TAXONOMY.get("extra_skills") or []:
        e = str(extra).strip().lower()
        if " " in e and e not in multi:
            multi.append(e)
    words = " ".join(SKILLS)
    for m in multi:
        words = words.replace(m, " ")
    single = [w for w in words.split() if w]
    for extra in _TAXONOMY.get("extra_skills") or []:
        e = str(extra).strip().lower()
        if " " not in e and e:
            single.append(e)
    vocab = set(multi) | set(single)
    for group in ALIASES:
        vocab |= {a for a in group if (len(a) > 2 or a in ("js", "ml", "c#", ".net")) and a not in _AMBIGUOUS_LOWER}
    vocab -= _AMBIGUOUS_LOWER
    vocab |= {"golang", ".net", "asp.net", "c++", "c#", "node.js", "ci/cd"}
    return sorted(vocab, key=lambda v: (-len(norm(v)), v))


_ALIASES_BY_NORM: dict[str, frozenset[str]] = {}
for _grp in ALIASES:
    _ngrp = frozenset(norm(x) for x in _grp if x and norm(x))
    for _item in list(_grp) + list(_ngrp):
        _ALIASES_BY_NORM[_item] = frozenset(_ALIASES_BY_NORM.get(_item, frozenset()) | _ngrp)


@functools.lru_cache(maxsize=4096)
def aliases(term: str) -> frozenset:
    t = str(term or "").strip().lower()
    if not t:
        return frozenset()
    seeds = {t, re.sub(r"\(.*?\)", "", t).strip()} | {x.strip() for x in re.findall(r"\((.*?)\)", t)}
    out = set()
    for s in seeds:
        if not s:
            continue
        ns = norm(s)
        if ns:
            out.add(ns)
        if s in _ALIASES_BY_NORM:
            out |= _ALIASES_BY_NORM[s]
        if ns in _ALIASES_BY_NORM:
            out |= _ALIASES_BY_NORM[ns]
    return frozenset(out)


VOCAB = _build_vocab()


def _canon(term: str) -> frozenset:
    return frozenset(aliases(term))


_BASE_PARENTS = {
    "postgresql": {"sql"}, "mysql": {"sql"}, "sqlite": {"sql"}, "oracle db": {"sql"}, "snowflake": {"sql"}, "bigquery": {"sql"},
    "next.js": {"react"}, "react native": {"react"}, "jest": {"unit testing"}, "pytest": {"unit testing"}, "junit": {"unit testing"},
    "github actions": {"ci/cd"}, "jenkins": {"ci/cd"}, "gitlab ci": {"ci/cd"}, "aws lambda": {"serverless", "amazon web services"},
    "pytorch": {"deep learning", "machine learning"}, "tensorflow": {"deep learning", "machine learning"},
    "keras": {"deep learning", "machine learning"}, "scikit-learn": {"machine learning"}, "typescript": {"javascript"},
    "tableau": {"data visualization"}, "power bi": {"data visualization"}, "pandas": {"data analysis"},
    "pyspark": {"apache spark", "python"}, "asp.net": {".net", "c#"}, "asp.net core": {".net", "c#"},
}
for _child, _plist in (_TAXONOMY.get("skill_parents") or {}).items():
    _BASE_PARENTS.setdefault(_child, set()).update(_plist)
PARENTS = _BASE_PARENTS
_PARENTS_NORM = [(child, frozenset(norm(p) for p in parents if norm(p))) for child, parents in PARENTS.items()]


def has_term(term: str, text_norm: str) -> bool:
    """Term (or an alias) appears as whole words. A long single word may have one small typo."""
    padded = f" {text_norm} "
    words = None
    for a in aliases(term):
        if f" {a} " in padded:
            return True
        if " " not in a and len(a) >= 7 and not any(ch in a for ch in "+#./&"):
            words = words if words is not None else set(text_norm.split())
            if difflib.get_close_matches(a, words, n=1, cutoff=0.9):
                return True
    return False


def proves(term: str, text_norm: str) -> bool:
    if has_term(term, text_norm):
        return True
    target = aliases(term)
    if any((target & pnorm) and has_term(child, text_norm) for child, pnorm in _PARENTS_NORM):
        return True
    # Compound verified JD phrase check: e.g. 'Python for Data Analysis' when both 'Python' and 'Data Analysis' are proved
    tn = norm(term)
    if " " in tn and tn not in VOCAB:
        sub_terms = terms_in(term)
        if len(sub_terms) >= 2 and all(
            has_term(st, text_norm)
            or any((aliases(st) & pnorm) and has_term(ch, text_norm) for ch, pnorm in _PARENTS_NORM)
            for st in sub_terms
        ):
            return True
    return False
    

def terms_in(text: str) -> list:
    """Known skills named in text: longest first, one name per alias group, disambiguating cased skills like Spark/Rust/.NET."""
    raw = str(text or "")
    padded = f" {norm(raw)} "
    found, seen = [], set()
    for name in VOCAB:
        n = norm(name)
        if n and f" {n} " in padded:
            padded = padded.replace(f" {n} ", " | ")
            c = _canon(name)
            if not c & seen:
                found.append(name)
                seen |= c
    # Cased technical disambiguation for Spark, Rust, Swift, Express, Oracle, TS, R (never matches lowercase plain English prose)
    for token, canonical in CONTEXTUAL_CASED.items():
        c = _canon(canonical)
        if c & seen:
            continue
        if token in ("R", "Go"):
            if not re.search(rf"(?:,\s*|\busing\s+|\bin\s+|/\s*)\b{re.escape(token)}\b(?:\s*,|\s*/|\s+and\b)", raw):
                continue
        else:
            if not re.search(rf"(?<![A-Za-z0-9]){re.escape(token)}(?![A-Za-z0-9])", raw):
                continue
            # Require technical punctuation/context or another detected skill on the text so capitalized sentence starters don't misfire
            if not (found or re.search(rf"[,/|•:]\s*{re.escape(token)}\b|\b{re.escape(token)}\s*[,/|]|\b(?:with|in|using|and)\s+{re.escape(token)}\b", raw)):
                continue
        found.append(canonical)
        seen |= c
    return found


# ---------------------------------------------------------------- dates and years of experience
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
DATE_RE = re.compile(r"(?:\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?\s*|\b(\d{1,2})\s*[/.\-]\s*)?"
                     r"\b((?:19|20)\d{2})\b", re.I)
ONGOING_RE = re.compile(r"\b(present|current|currently|now|till date|to date|ongoing|today)\b", re.I)
JUNIOR_RE = re.compile(r"\b(intern|internship|trainee|apprentice|fresher|entry[- ]level|junior|graduate)\b", re.I)


def _month(m, end: bool) -> int:
    mon, num, year = m.group(1), m.group(2), int(m.group(3))
    mo = MONTHS[mon[:3].lower()] if mon else int(num) if num and 1 <= int(num) <= 12 else (12 if end else 1)
    return year * 12 + mo - 1


def parse_range(text: str, today: datetime.date | None = None):
    today = today or datetime.date.today()
    found = list(DATE_RE.finditer(str(text or "")))
    if not found:
        return None
    now = today.year * 12 + today.month - 1
    start = _month(found[0], False)
    if len(found) >= 2:
        end = _month(found[1], True)
    elif ONGOING_RE.search(str(text or "")):
        end = now
    else:
        end = start + (0 if (found[0].group(1) or found[0].group(2)) else 11)
    end = min(end, now)
    if end < start or start > now:
        return None
    return start, end + 1


def merged_months(ranges) -> float:
    total, cur = 0.0, None
    for a, b, w in sorted(ranges):
        if cur and a < cur[1]:
            if b > cur[1]:
                total += (b - cur[1]) * w
                cur = (cur[0], b, max(cur[2], w))
            continue
        total += (b - a) * w
        cur = (a, b, w)
    return total


def years_in(resume: dict, skill_terms=None, today=None) -> float:
    today = today or datetime.date.today()
    ranges = []
    for job in (resume or {}).get("experience") or []:
        if not isinstance(job, dict):
            continue
        rg = parse_range(job.get("dates"), today)
        if not rg:
            continue
        if skill_terms:
            text = norm(" ".join([str(job.get("role") or "")] + [str(b) for b in job.get("bullets") or []]))
            if not any(proves(t, text) for t in skill_terms):
                continue
        weight = 0.5 if re.search(r"\b(intern|internship|trainee|apprentice)\b", str(job.get("role") or ""), re.I) else 1.0
        ranges.append((rg[0], rg[1], weight))
    return round(merged_months(ranges) / 12.0, 1)


EXP_HEAD = re.compile(r"^\W*((professional|work|relevant)\s+)?(experience|work history|employment( history)?|career history)\W*$", re.I)
OTHER_HEAD = re.compile(r"^\W*(education|projects?|(technical |key |core )?skills|certifications?|achievements?|summary|"
                        r"professional summary|profile|objective|awards|languages|interests|publications|references)\W*$", re.I)


def years_from_text(text: str, today=None):
    today = today or datetime.date.today()
    in_exp = seen_head = False
    ranges, prev = [], ""
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if len(line) <= 40 and EXP_HEAD.match(line):
            in_exp = seen_head = True
        elif len(line) <= 40 and OTHER_HEAD.match(line):
            in_exp = False
        else:
            dates = list(DATE_RE.finditer(line))
            if in_exp and len(line) <= 160 and (len(dates) >= 2 or (dates and ONGOING_RE.search(line))):
                rg = parse_range(line, today)
                if rg:
                    jr = re.compile(r"\b(intern|internship|trainee|apprentice)\b", re.I)
                    w = 0.5 if jr.search(line) or jr.search(prev) else 1.0
                    ranges.append((rg[0], rg[1], w))
        prev = line
    if not (seen_head and ranges):
        return None
    return round(merged_months(ranges) / 12.0, 1)


# ---------------------------------------------------------------- the job's own requirement list
BULLET_RE = re.compile(r"^\s*(?:[-•*▪●◦‣–]|\d{1,2}[.)])\s+(\S.*)$")
NICE_RE = re.compile(r"\b(nice to have|nice-to-have|good to have|preferred|will be preferred|added advantage|an advantage|exposure to|bonus|a plus|is a plus|desirable|optional)\b", re.I)
MUST_HEAD_RE = re.compile(r"\b(requirements?|qualifications?|must[- ]have|what you need|you have|skills|eligibility|"
                          r"who you are|what we look for|what we're looking for)\b", re.I)
DUTY_HEAD_RE = re.compile(r"\b(responsibilit\w*|what you('| wi)ll do|your role|the role|about (us|the)|benefits|perks|"
                          r"what we offer|why join|day to day|duties)\b", re.I)
BOILERPLATE_HEAD_RE = re.compile(r"\b(benefits|perks|what we offer|equal opportunity|eeo|about us|our perks|compensation)\b", re.I)
YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years?|yrs?)\b", re.I)
DEGREE_JD_RE = re.compile(r"\b(bachelor'?s?|master'?s?|b\.?\s*tech|m\.?\s*tech|b\.?\s*e\b|b\.?\s*sc|m\.?\s*sc|b\.?\s*com|mba|bca|mca|ph\.?d|degree|diploma|certified|certification|licence|license)\b", re.I)
SOFT_HYGIENE_RE = re.compile(
    r"\b(clean[, ]+modular|well[- ]documented|maintainable\s+code|problem[- ]solving|analytical[, ]+numerical|logical\s+reasoning|analytical\s+thinking|"
    r"communication|coordination|stakeholder\s+management|interpersonal|team\s*work|collaborat\w+|attention\s+to\s+detail|high\s+ownership|multiple\s+priorities|ideation|creativity|self[- ]motivated|fast[- ]paced)\b",
    re.I,
)
NON_SKILL_DUTY_RE = re.compile(
    r"\b(travel\s+arrangements?|official\s+correspondence|meeting\s+agendas?|minutes\s+of\s+meetings?|moms?\b|action[- ]point\s+trackers?|"
    r"executive\s+schedules?|competitor\s+activities|information\s+sharing|special\s+projects?|multiple\s+priorities|routine\s+executive|"
    r"actionable\s+insights?|emerging\s+business|potential\s+clients?|growth\s+opportunities|business\s+trends?|repetitive\s+tasks?|"
    r"digital\s+solutions?|category\s+heads?|other\s+stakeholders?|timely\s+information|daily\s+tasks?|office\s+correspondence|"
    r"calendar\s+management|booking\s+flights?|hotel\s+bookings?|general\s+administration)\b",
    re.I,
)
_GENERIC_DUTY_TAIL_RE = re.compile(
    r"\b(arrangements?|correspondence|agendas?|meetings?|schedules?|activities|priorities|stakeholders?|opportunities|"
    r"insights?|trends?|tasks?|solutions?|deliverables?|updates?|discussions?|execution|preparation)\s*$",
    re.I,
)


def is_valid_skill_keyword(word: str) -> bool:
    """True for real tools, technical/domain skills, and professional methods; False for administrative task filler phrases."""
    w = str(word or "").strip()
    n = norm(w)
    if not n or len(n) < 2:
        return False
    if NON_SKILL_DUTY_RE.search(w):
        return False
    if (n in VOCAB) or bool(terms_in(w)):
        return True
    toks = n.split()
    if len(toks) > 4:
        return False
    if len(toks) >= 2 and _GENERIC_DUTY_TAIL_RE.search(n):
        return False
    return True


def job_requirement_lines(jd: str) -> list:
    """Bullets under requirement headings, each marked must/nice. Falls back to duty bullets only if no requirement block exists."""
    out, duties, nice, skip, boiler = [], [], False, False, False
    for raw in str(jd or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = BULLET_RE.match(line)
        if not m:
            if len(line) <= 60:
                if BOILERPLATE_HEAD_RE.search(line):
                    skip, boiler = True, True
                elif NICE_RE.search(line):
                    nice, skip, boiler = True, False, False
                elif MUST_HEAD_RE.search(line):
                    nice, skip, boiler = False, False, False
                elif DUTY_HEAD_RE.search(line):
                    skip, boiler = True, False
            continue
        text = m.group(1).strip()[:300]
        if boiler:
            continue
        if skip:
            duties.append({"text": text, "importance": "must"})
            continue
        out.append({"text": text, "importance": "nice" if nice or NICE_RE.search(text) else "must"})
    if len(out) >= 3:
        return out[:40]
    combined = (out + duties)[:40]
    return combined if len(combined) >= 3 else []


def _jd_lines(jd: str):
    nice, boiler = False, False
    for raw in str(jd or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if len(line) <= 60 and not BULLET_RE.match(line):
            if BOILERPLATE_HEAD_RE.search(line):
                boiler = True
            elif NICE_RE.search(line):
                nice, boiler = True, False
            elif MUST_HEAD_RE.search(line) or DUTY_HEAD_RE.search(line):
                nice = False if MUST_HEAD_RE.search(line) else nice
                boiler = False
        if not boiler:
            yield line, nice or bool(NICE_RE.search(line))


def importance_of(term: str, jd: str):
    count, must = 0, False
    for line, line_nice in _jd_lines(jd):
        if has_term(term, norm(line)):
            count += 1
            must = must or not line_nice
    if not count:
        return None
    return (5 if count >= 2 else 4) if must else 2


_COMPOUND_SKILL_RE = re.compile(
    r"\b([A-Za-z0-9.+#-]{2,20})\s+for\s+([A-Za-z][A-Za-z0-9\s/-]{3,28}?)(?=[,.;:\n]|\s+(?:and|or|to|with|across|in|using|teams?|workflows?|pipelines?|reports?|dashboards?)\b|$)",
    re.I,
)


def job_keywords(jd: str) -> list:
    stats = {}
    vocab_norms = {norm(v) for v in VOCAB}
    for line, line_nice in _jd_lines(jd):
        for name in terms_in(line):
            c = _canon(name)
            key = next((k for k in stats if k & c), c)
            st = stats.setdefault(key, {"name": name, "count": 0, "must": False})
            st["count"] += 1
            st["must"] = st["must"] or not line_nice
        for cm in _COMPOUND_SKILL_RE.finditer(line):
            t1, t2 = norm(cm.group(1)), norm(cm.group(2))
            if t1 and t2 and " " not in t1 and len(t2.split()) <= 3 and t1 in vocab_norms and t2 in vocab_norms:
                phrase = cm.group(0).strip()
                c_key = frozenset({norm(phrase)})
                st = stats.setdefault(c_key, {"name": phrase, "count": 0, "must": False})
                st["count"] += 1
                st["must"] = st["must"] or not line_nice
    out = [{"keyword": _label(st["name"], jd) if len(st["name"].split()) <= 3 or st["name"].lower() in vocab_norms else st["name"],
            "importance": (5 if st["count"] >= 2 else 4) if st["must"] else 2}
           for st in stats.values()]
    out.sort(key=lambda k: (-k["importance"], k["keyword"].lower()))
    return out[:30]


def _label(name: str, text: str) -> str:
    if name == ".net":
        m = re.search(r"(?<![A-Za-z0-9])(?:ASP\.NET(?:\s+Core)?|\.NET(?:\s+Core)?|dotnet)(?![A-Za-z0-9])", text, re.I)
        if m:
            return m.group(0)
    for a in sorted(aliases(name), key=len, reverse=True):
        pat = r"[\s/.\-]?".join(re.escape(w) for w in a.split())
        if a.startswith("."):
            m = re.search(r"(?<![A-Za-z0-9])" + pat + r"(?![A-Za-z0-9])", text, re.I)
        else:
            m = re.search(r"(?<![A-Za-z0-9.])" + pat + r"(?![A-Za-z0-9+#])", text, re.I)
        if m:
            return m.group(0)
    return name


# ---------------------------------------------------------------- evidence check
def quote_found(quote: str, source_norm: str) -> bool:
    pieces = [p for p in re.split(r"\.{2,}|…|;|\s\|\s", str(quote or "")) if len(norm(p).split()) >= 2]
    if len(pieces) > 1:
        return all(_one_quote(p, source_norm) for p in pieces)
    return _one_quote(quote, source_norm)


def _one_quote(quote: str, src: str) -> bool:
    q = norm(quote)
    if len(q) < 6:
        return False
    if q in src:
        return True
    words, qw = src.split(), q.split()
    n = len(qw)
    sm = difflib.SequenceMatcher(autojunk=False)
    sm.set_seq2(q)
    for i in range(0, max(1, len(words) - n + 1)):
        sm.set_seq1(" ".join(words[i:i + n]))
        if sm.real_quick_ratio() >= 0.82 and sm.quick_ratio() >= 0.82 and sm.ratio() >= 0.82:
            return True
    return False


# ---------------------------------------------------------------- bullets, writing, ATS
STRONG_VERBS = set("""built shipped launched designed developed created implemented automated migrated rewrote refactored reduced
cut improved increased raised grew optimized optimised scaled deployed integrated delivered wrote tested debugged fixed resolved
analysed analyzed measured modelled modeled trained configured added replaced upgraded secured architected engineered
prototyped published documented reviewed mentored led managed owned drove coordinated negotiated presented taught founded
introduced streamlined standardised standardized consolidated audited benchmarked monitored maintained researched evaluated
identified planned organised organized ran conducted produced sold closed won saved generated handled processed reconciled
administered triaged executed forecasted prospected pitched closed structured facilitated instructed assessed tutored
screened interviewed onboarded wired prototyped redesigned charted diagnosed coded audited budgeted compiled""".split())
WEAK_STARTS = {"responsible", "worked", "helped", "assisted", "involved", "did", "made", "participated", "tasked",
               "doing", "working", "helping", "assisting", "duties", "various", "handling", "was"}
CLICHES = {"spearheaded": "led", "leveraged": "used", "leverage": "use", "leveraging": "using", "utilized": "used",
           "utilize": "use", "utilizing": "using", "seamless": "smooth", "seamlessly": "smoothly", "robust": "reliable",
           "cutting-edge": "modern", "state-of-the-art": "modern", "best-in-class": "strong", "world-class": "strong",
           "harnessed": "used", "showcased": "showed", "myriad": "many", "plethora": "many", "synergy": "teamwork",
           "revolutionized": "changed", "transformative": "major", "game-changing": "major", "results-driven": "",
           "results-oriented": "", "detail-oriented": "", "delve": "look"}
FLAG_ONLY = ("passionate", "dynamic", "innovative", "synergistic", "go-getter", "hardworking", "self-starter")
_ALL_CLICHES = sorted(list(CLICHES) + list(FLAG_ONLY), key=len, reverse=True)
CLICHE_RE = re.compile(r"(?<![A-Za-z\-])(" + "|".join(map(re.escape, _ALL_CLICHES)) + r")(?![A-Za-z\-])", re.I)
_SWAP_RE = re.compile(r"(,\s*)?(?<![A-Za-z\-])(" + "|".join(sorted(map(re.escape, CLICHES), key=len, reverse=True)) + r")(?![A-Za-z\-])", re.I)
# Strip version numbers, standards, and tool identifiers before checking for real impact metrics
_NON_METRIC_TOKEN_RE = re.compile(
    r"\b(?:python\s*\d+(?:\.\d+)?|html\s*5|css\s*3|es\s*6|ga\s*4|ec\s*2|s\s*3|web\s*3|"
    r"icd[- ]?\d+|iso\s*\d+|pl[- ]?\d+|az[- ]?\d+|clf[- ]?c\d+|b2[bc]|v\d+(?:\.\d+)?|"
    r"tier\s*\d+|phase\s*\d+|level\s*\d+|grade\s*\d+|windows\s*\d+|office\s*\d+|365|angular\s*\d+)\b",
    re.I,
)
METRIC_RE = re.compile(
    r"(?:[\$₹€£]\s*\d|\b(?:rs\.?|inr|usd)\s*\d[\d,.]*|"
    r"(?<![\[\w])(?!(?:19|20)\d{2}\b)\d[\d,.]*\s*(?:%|\+|x\b|k\b|m\b|bn?\b|ms\b|sec\b|min\b|hrs?\b|hours?\b|days?\b|weeks?\b|months?\b|yrs?\b|years?\b|gb\b|tb\b|mb\b)|"
    r"\bteam\s+of\s+\d+\b|"
    r"(?<![\[\w])(?!(?:19|20)\d{2}\b)\d[\d,.]*\s*(?:[A-Za-z][A-Za-z0-9.+#/-]*\s+){0,2}"
    r"(?:users?|customers?|clients?|managers?|teams?|members?|patients?|students?|leads?|accounts?|records?|rows?|orders?|tickets?|"
    r"branches?|zones?|stores?|campaigns?|dashboards?|reports?|screens?|modules?|apis?|services?|projects?|models?|advertisers?|"
    r"categories?|countries?|cities?|employees?|hires?|candidates?|classes?|courses?|sessions?|batches?|vendors?|suppliers?|skus?|"
    r"deliveries?|beds?|charts?|claims?|invoices?|files?|slides?|decks?|websites?|pages?|apps?|pipelines?|systems?|queries|"
    r"releases?|sprints?|defects?|tests?|datasets?|regions?|products?|deals?|contracts?|partners?|clinics?|wards?|lessons?|exams?|"
    r"assessments?|wireframes?|components?|features?|workflows?|processes?|lakhs?|crores?|cr\b|millions?|billions?|thousands?)\b)",
    re.I,
)
SCOPE_RE = re.compile(r"\b(for|across|serving|used by|team of|clients?|customers?|users?|students?|stakeholders|countries|"
                      r"cities|daily|weekly|monthly|quarterly|annual|per (day|week|month)|end-to-end|production|enterprise|"
                      r"patients?|accounts?|campaigns?|pipelines?|services?|dashboards?|reports?|datasets?|revenue|sales|"
                      r"metrics?|kpis?|workflows?|systems?|apis?|modules?|applications?|models?|queries|presentations?|insights?|operations?|processes?)\b", re.I)


def swap_cliches(text: str) -> tuple:
    count = 0

    def repl(m):
        nonlocal count
        comma, word = m.group(1) or "", m.group(2)
        new = CLICHES[word.lower()]
        count += 1
        if not new:
            return "" if comma else ""
        return comma + ((new[:1].upper() + new[1:]) if word[:1].isupper() else new)

    out = _SWAP_RE.sub(repl, str(text or ""))
    out = re.sub(r"[ \t]{2,}", " ", re.sub(r"[ \t]+([,.;])", r"\1", out)).strip()
    out = re.sub(r"^([a-z])", lambda m: m.group(1).upper(), out) if str(text or "")[:1].isupper() else out
    return out, count


def bullet_facts(text: str, keywords) -> dict:
    t = str(text or "").strip().lstrip("-•*▪●◦‣– ").strip()
    plain = _NON_METRIC_TOKEN_RE.sub(" ", re.sub(r"\[[^\]]*\]", " ", t))
    first = (re.findall(r"[A-Za-z]+", t)[:1] or [""])[0].lower()
    tn = norm(t)
    has_metric = bool(METRIC_RE.search(plain))
    return {
        "metric": has_metric,
        "strongVerb": first in STRONG_VERBS,
        "weakStart": first in WEAK_STARTS,
        "skill": any(proves(k, tn) for k in keywords if k),
        "scope": bool(SCOPE_RE.search(t)) or has_metric,
        "long": len(t.split()) > 32,
        "cliches": len(CLICHE_RE.findall(t)),
    }


def bullet_impact(text: str, keywords) -> int:
    f = bullet_facts(text, keywords)
    v = 36 + 22 * f["strongVerb"] + 20 * f["skill"] + 16 * f["scope"] + 10 * f["metric"] \
        - 24 * f["weakStart"] - 10 * f["long"] - 6 * min(2, f["cliches"])
    return int(max(0, min(100, round(v))))


ATS_PENALTY = [(r"contact|email|phone", 20, 8), (r"date", 10, 4), (r"title", 10, 4), (r"heading|section|summary", 10, 3),
               (r"image|graphic|header|footer|text box|form|pars", 15, 6), (r"length|page", 5, 2), (r"table|column|layout|template", 12, 6),
               (r"placeholder|hygiene|boilerplate|clutter", 8, 3), (r"file|format", 8, 3)]

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PHONE_RE = re.compile(r"(?<!\d)(\+?\d[\d\s().-]{8,}\d)(?!\d)")
IN_PROGRESS_RE = re.compile(r"\b(in progress|currently learning|learning|pursuing|studying|upcoming|planned)\b", re.I)

PLACEHOLDER_TOKEN_RE = re.compile(r"^\s*(?:n/?a|nil|none|null|not\s+applicable|-+)\s*$", re.I)
BOILERPLATE_RESUME_RE = re.compile(
    r"(?:\b(?:i\s+hereby\s+declare(?:\s+that)?|references?\s+(?:are\s+)?available\s+(?:up)?on\s+request|curriculum\s+vitae)\b|"
    r"\b(?:father'?s?\s+name|mother'?s?\s+name|marital\s+status|date\s+of\s+birth|d\.?o\.?b\.?|religion|passport\s*(?:no|number))\s*:)",
    re.I,
)
OBJECTIVE_FLUFF_RE = re.compile(
    r"\b(looking\s+for\s+a\s+challenging\s+(?:role|position|opportunity)|seeking\s+a\s+challenging\s+(?:role|position|career)|"
    r"to\s+work\s+in\s+an?\s+(?:esteemed|reputed|dynamic)\s+organi[sz]ation)\b",
    re.I,
)
SOFT_SKILL_FLUFF_RE = re.compile(
    r"^\s*(?:team\s+player|hard\s*-?\s*working|quick\s+learner|fast\s+learner|self\s*-?\s*motivated|"
    r"punctual|punctuality|positive\s+attitude|good\s+communication(?:\s+skills)?|strong\s+work\s+ethic|"
    r"adaptability|adaptive|honest|sincere|dedicated|ms\s+paint|internet\s+(?:browsing|surfing)|web\s+browsing)\s*$",
    re.I,
)
COMMON_TYPO_MAP = {
    "experiance": "experience", "exprience": "experience", "micosoft": "Microsoft", "micorsoft": "Microsoft",
    "recieve": "receive", "recieved": "received", "managment": "management", "mangement": "management",
    "developement": "development", "devlopment": "development", "enviroment": "environment", "environemnt": "environment",
    "responsibilites": "responsibilities", "responsbilities": "responsibilities", "acheived": "achieved",
    "acheivement": "achievement", "collabrated": "collaborated", "colaborated": "collaborated",
    "implementaion": "implementation", "implimentation": "implementation", "optmized": "optimized",
    "profeciency": "proficiency", "speacialized": "specialized", "sucessfully": "successfully",
    "sucessful": "successful", "efficency": "efficiency", "architechture": "architecture",
    "databse": "database", "maintanance": "maintenance", "maintenace": "maintenance",
    "anaylsis": "analysis", "anlaysis": "analysis", "analitics": "analytics", "algorithims": "algorithms",
    "pyton": "Python", "javscript": "JavaScript", "typesript": "TypeScript", "exel": "Excel",
    "powepoint": "PowerPoint", "dashbaord": "dashboard", "dashbaords": "dashboards",
    "comunication": "communication", "communcation": "communication", "coordiation": "coordination",
    "coordinaton": "coordination", "strategey": "strategy", "stategic": "strategic",
    "curriculm": "curriculum", "curiculum": "curriculum", "assessmnet": "assessment",
    "campagin": "campaign", "campagins": "campaigns", "reconcilation": "reconciliation",
    "accouting": "accounting", "finacial": "financial", "budegting": "budgeting",
    "forecating": "forecasting", "procument": "procurement",
    "logisitics": "logistics", "inventroy": "inventory", "recruitement": "recruitment",
    "onbaording": "onboarding", "documenation": "documentation", "documentaion": "documentation",
    "diagonsis": "diagnosis", "treatement": "treatment", "patientcare": "patient care",
    "prototying": "prototyping", "wireframs": "wireframes", "usablity": "usability",
    "perfromance": "performance", "optmization": "optimization", "automatd": "automated",
    "migarted": "migrated", "delievered": "delivered", "presentaion": "presentation",
    "stakehoders": "stakeholders", "customres": "customers", "seperate": "separate",
    "occured": "occurred", "untill": "until", "refered": "referred", "buisness": "business",
}
COMMON_TYPO_RE = re.compile(r"\b(" + "|".join(map(re.escape, COMMON_TYPO_MAP)) + r")\b", re.I)

_CLUTTER_HEAD_RE = re.compile(r"\b(hobbies|interests|personal\s+(?:details?|info\w*|profile)|declaration|references?|strengths|marital|bio-?data)\b", re.I)
_PRESENT_TENSE_OPENERS = {
    "manage", "develop", "build", "create", "analyze", "analyse", "lead", "design", "prepare",
    "maintain", "conduct", "handle", "process", "coordinate", "teach", "sell", "monitor", "review",
    "support", "assist", "work", "implement", "optimize", "optimise", "automate", "deliver",
    "write", "test", "track", "report", "reconcile", "audit", "recruit", "screen", "chart",
    "diagnose", "plan", "execute", "run",
}


def resume_ats_checks(resume: dict, today=None, layout_flags: dict | None = None) -> list:
    today = today or datetime.date.today()
    r = resume if isinstance(resume, dict) else {}
    contact_items = [str(x) for x in r.get("contact") or []]
    contact = " ".join(contact_items)
    has_mail, has_phone = bool(EMAIL_RE.search(contact)), bool(PHONE_RE.search(contact))
    out = [{"check": "Contact details (email, phone)", "status": "pass" if has_mail and has_phone else "warn" if has_mail or has_phone else "fail",
            "detail": "Email and phone found." if has_mail and has_phone else "Add both an email and a phone number to the contact line."}]
    exp, proj = [e for e in r.get("experience") or [] if isinstance(e, dict)], [p for p in r.get("projects") or [] if isinstance(p, dict)]
    skills = [str(x) for g in r.get("skills") or [] if isinstance(g, dict) for x in g.get("items") or []]
    sections = [("experience or projects", bool(exp or proj)), ("education", bool(r.get("education"))), ("skills", bool(skills))]
    lacking = [n for n, ok in sections if not ok]
    out.append({"check": "Standard section headings", "status": "pass" if not lacking else "warn" if len(lacking) == 1 else "fail",
                "detail": "Experience or projects, education and skills sections found." if not lacking else "Missing: " + ", ".join(lacking) + "."})
    summary_txt = str(r.get("summary") or "").strip()
    if not summary_txt:
        out.append({"check": "Professional summary", "status": "warn",
                    "detail": "No professional summary found; a concise 2-line JD-aligned summary improves ATS & recruiter scan."})
    elif OBJECTIVE_FLUFF_RE.search(summary_txt):
        out.append({"check": "Professional summary", "status": "warn",
                    "detail": "Replace generic career objective wording with a concise JD-aligned professional summary."})
    else:
        out.append({"check": "Professional summary", "status": "pass",
                    "detail": "Concise professional summary present."})
    if exp:
        dated = sum(1 for e in exp if parse_range(e.get("dates"), today))
        malformed_dt = any(re.search(r"[A-Za-z]{3,9}\.\s*\d{4}|,\s*\d{4}", str(e.get("dates") or "")) for e in exp)
        dt_status = "pass" if (dated == len(exp) and not malformed_dt) else ("warn" if dated else "fail")
        dt_detail = (
            " inconsistent date punctuation detected; prefer standard 'Month YYYY – Month YYYY'."
            if (dated == len(exp) and malformed_dt)
            else ""
        )
        out.append({"check": "Dates on every job", "status": dt_status,
                    "detail": f"{dated} of {len(exp)} jobs have dates the software can read (for example Jan 2022 - Present)." + dt_detail})
    raw_title = str(r.get("title") or "").strip()
    titles = bool((raw_title and not PLACEHOLDER_TOKEN_RE.match(raw_title)) or any(str(e.get("role") or "").strip() for e in exp))
    out.append({"check": "Job title", "status": "pass" if (raw_title and not PLACEHOLDER_TOKEN_RE.match(raw_title)) else ("warn" if titles else "fail"),
                "detail": "Headline role title present." if (raw_title and not PLACEHOLDER_TOKEN_RE.match(raw_title)) else "Add a clear target-aligned headline role under your name."})
    words = sum(len(str(b).split()) for e in exp + proj for b in e.get("bullets") or []) + len(summary_txt.split())
    out.append({"check": "Length", "status": "warn" if words > 900 else "pass",
                "detail": "Long for one or two pages; trim the oldest or weakest lines." if words > 900 else "Length is fine."})
    flags = layout_flags or r.get("_layoutFlags") or {}
    found_bad = [
        label for k, label in (
            ("tables", "tables"),
            ("columns", "multi-column layout"),
            ("textBoxes", "text boxes"),
            ("headersFooters", "Word headers/footers"),
            ("imagesGraphics", "embedded images/graphics"),
            ("formsOrAnnotations", "PDF form fields"),
        )
        if flags.get(k)
    ]
    if found_bad:
        out.append({"check": "Table, column & template layout", "status": "warn",
                    "detail": f"Uploaded template uses {', '.join(found_bad)} — older ATS parsers can skip or scramble fields. Dream CV exports in a clean single-column ATS structure."})
    has_clutter_custom = any(_CLUTTER_HEAD_RE.search(str(cs.get("title") or "")) for cs in (r.get("customSections") or []) if isinstance(cs, dict))
    all_fields = (
        [raw_title, summary_txt]
        + contact_items
        + skills
        + [str(e.get(k) or "") for e in exp for k in ("role", "company", "location", "dates")]
        + [str(b) for it in (exp + proj) for b in (it.get("bullets") or [])]
        + [str(c) for c in (r.get("certifications") or [])]
        + [str(a) for a in (r.get("achievements") or [])]
    )
    has_placeholder = any(PLACEHOLDER_TOKEN_RE.match(x.strip()) for x in all_fields if x and x.strip())
    has_boiler = any(BOILERPLATE_RESUME_RE.search(x) for x in all_fields if x)
    has_fluff_sk = any(SOFT_SKILL_FLUFF_RE.match(x) for x in skills if x)
    if has_placeholder or has_boiler or has_fluff_sk or has_clutter_custom:
        hyg_bits = []
        if has_placeholder:
            hyg_bits.append("placeholder tokens ('N/A'/'Nil')")
        if has_boiler or has_clutter_custom:
            hyg_bits.append("personal PII, hobbies, or declaration boilerplate")
        if has_fluff_sk:
            hyg_bits.append("non-technical filler in Skills")
        out.append({"check": "Content hygiene & clutter", "status": "warn",
                    "detail": f"Remove {', '.join(hyg_bits)} for cleaner ATS entity extraction."})
    return out


def audit_resume_content(resume: dict, keywords: list | None = None, target_role: str = "", layout_flags: dict | None = None) -> dict:
    """Comprehensive deterministic section-wise audit of the original resume (template, errors, clutter, missing info)."""
    r = resume if isinstance(resume, dict) else {}
    kws = [str(k.get("keyword") if isinstance(k, dict) else k) for k in (keywords or []) if k]
    flags = layout_flags or r.get("_layoutFlags") or {}
    hazards = [
        label for k, label in (
            ("tables", "tables"),
            ("columns", "multi-column layout"),
            ("textBoxes", "text boxes"),
            ("headersFooters", "header/footer text"),
            ("imagesGraphics", "embedded images/graphics"),
            ("formsOrAnnotations", "PDF form fields"),
        )
        if flags.get(k)
    ]
    placeholders, boilerplate, fluff_skills, duplicate_skills = [], [], [], []
    seen_skill_norms = set()
    for gi, g in enumerate(r.get("skills") or []):
        if not isinstance(g, dict):
            continue
        for item in g.get("items") or []:
            s = str(item or "").strip()
            if not s:
                continue
            if PLACEHOLDER_TOKEN_RE.match(s):
                placeholders.append((f"skill:{gi}", s))
                continue
            if SOFT_SKILL_FLUFF_RE.match(s):
                fluff_skills.append((f"skill:{gi}", s))
                continue
            al = aliases(s) or {norm(s)}
            if al & seen_skill_norms:
                duplicate_skills.append((f"skill:{gi}", s))
            seen_skill_norms.update(al)

    for idx, c in enumerate(r.get("contact") or []):
        cs = str(c or "").strip()
        if cs and PLACEHOLDER_TOKEN_RE.match(cs):
            placeholders.append(("contact", cs))
        elif cs and BOILERPLATE_RESUME_RE.search(cs):
            boilerplate.append(("contact", cs))
    for sec_k, pfx in (("experience", "exp"), ("projects", "proj")):
        for i, it in enumerate(r.get(sec_k) or []):
            if not isinstance(it, dict):
                continue
            for fld in ("role", "company", "location", "dates", "name", "tech"):
                fv = str(it.get(fld) or "").strip()
                if fv and PLACEHOLDER_TOKEN_RE.match(fv):
                    placeholders.append((f"{pfx}:{i}:{fld}", fv))

    repetitive_bullets, weak_or_long_bullets = [], []
    for sec_k, pfx in (("experience", "exp"), ("projects", "proj")):
        for i, it in enumerate(r.get(sec_k) or []):
            if not isinstance(it, dict):
                continue
            bullets = [str(b or "").strip() for b in (it.get("bullets") or []) if str(b or "").strip()]
            verb_counts: dict[str, int] = {}
            norm_seen: list[tuple[int, str]] = []
            for j, bs in enumerate(bullets):
                slot = f"{pfx}:{i}:b:{j}"
                if BOILERPLATE_RESUME_RE.search(bs):
                    boilerplate.append((slot, bs))
                    continue
                first = (re.findall(r"[A-Za-z]+", bs)[:1] or [""])[0].lower()
                if first:
                    verb_counts[first] = verb_counts.get(first, 0) + 1
                    if verb_counts[first] >= 3:
                        repetitive_bullets.append((slot, bs, f"Repeats opening verb '{first}' ({verb_counts[first]}x in same role)"))
                for prev_j, prev_b in norm_seen:
                    if difflib.SequenceMatcher(None, norm(prev_b).split(), norm(bs).split()).ratio() >= 0.82:
                        repetitive_bullets.append((slot, bs, f"Near-duplicate of line {prev_j + 1}"))
                        break
                norm_seen.append((j, bs))
                bf = bullet_facts(bs, kws)
                if bf["weakStart"] or bf["long"] or len(bs.split()) < 6:
                    weak_or_long_bullets.append((slot, bs, bf))

    for idx, a in enumerate(r.get("achievements") or []):
        av = str(a or "").strip()
        if av and PLACEHOLDER_TOKEN_RE.match(av):
            placeholders.append((f"ach:{idx}", av))
        elif av and BOILERPLATE_RESUME_RE.search(av):
            boilerplate.append((f"ach:{idx}", av))

    parts = resume_parts(r)
    non_skill_corpus = f"{parts['work']} {parts['cert']} {parts['edu']} {parts['summary']}".strip()
    hidden_verified_skills = [
        kw for kw in kws
        if proves(kw, non_skill_corpus) and not proves(kw, parts["skills"])
    ]
    missing_sections = []
    if not str(r.get("title") or "").strip():
        missing_sections.append("headline_title")
    if not str(r.get("summary") or "").strip():
        missing_sections.append("summary")
    if not seen_skill_norms:
        missing_sections.append("skills")
    if not (r.get("experience") or r.get("projects")):
        missing_sections.append("experience_or_projects")
    if not (r.get("education") or []):
        missing_sections.append("education")
    contact_joined = " ".join(str(x) for x in r.get("contact") or [])
    if not EMAIL_RE.search(contact_joined):
        missing_sections.append("email")
    if not PHONE_RE.search(contact_joined):
        missing_sections.append("phone")
    return {
        "templateHazards": hazards,
        "placeholders": placeholders,
        "boilerplate": boilerplate,
        "fluffSkills": fluff_skills,
        "duplicateSkills": duplicate_skills,
        "repetitiveBullets": repetitive_bullets,
        "weakOrLongBullets": weak_or_long_bullets,
        "hiddenVerifiedSkills": hidden_verified_skills,
        "missingSections": missing_sections,
    }


def ats_score(checks) -> tuple:
    total, reasons = 0, []
    for c in checks or []:
        if not isinstance(c, dict):
            continue
        st = str(c.get("status") or "").lower()
        if st not in ("fail", "warn"):
            continue
        name = str(c.get("check") or "")
        fail_p, warn_p = next(((f, w) for p, f, w in ATS_PENALTY if re.search(p, name, re.I)), (8, 3))
        total += fail_p if st == "fail" else warn_p
        reasons.append(f"{'Fix' if st == 'fail' else 'Check'}: {name}")
    return int(max(0, 100 - total)), reasons[:3] or ["No reading problems found"]


def writing_score(issues, resume_text: str, whole_norm: str = "", resume: dict | None = None, today=None) -> tuple:
    here = f" {whole_norm or norm(resume_text)} "
    issues = [i for i in issues or [] if isinstance(i, dict) and (len(norm(i.get("original"))) < 4 or f" {norm(i.get('original'))} " in here)]
    flagged_norms = {norm(i.get("original")) for i in issues if i.get("original")}
    grammar = sum(1 for i in issues
                  if re.search(r"grammar|spelling|typo|punctuation|tense|capitali", f"{i.get('area', '')} {i.get('problem', '')}", re.I))
    det_typos = {m.group(1).lower() for m in COMMON_TYPO_RE.finditer(resume_text or "") if not any(m.group(1).lower() in fn for fn in flagged_norms)}
    det_dups = {m.group(1).lower() for m in re.finditer(r"\b([A-Za-z]{2,})\s+\1\b", resume_text or "", re.I)}
    grammar += len(det_typos) + len(det_dups)

    comma_space_errs = len(re.findall(r"[A-Za-z],[A-Za-z]{2,}", resume_text or ""))
    double_space_errs = 1 if re.search(r"  {2,}", resume_text or "") else 0
    lone_i_errs = len(re.findall(r"(?:^|\s)i(?:\s|')", resume_text or ""))
    all_caps_lines = 0
    lowercase_starts = 0
    weak_openers = 0
    tense_errs = 0
    brand_case_errs = len(re.findall(r"\b(?:Github|Linkedin|Powerbi|Postgresql|Javascript|Typescript|Openai|Mongodb|Mysql|Nodejs|Reactjs|Nextjs)\b", resume_text or ""))

    if isinstance(resume, dict):
        today = today or datetime.date.today()
        sum_s = str(resume.get("summary") or "").strip()
        if sum_s and sum_s[:1].islower():
            lowercase_starts += 1
        for exp_it in resume.get("experience") or []:
            if not isinstance(exp_it, dict):
                continue
            dt_str = str(exp_it.get("dates") or "")
            is_ended_job = bool(dt_str.strip()) and not ONGOING_RE.search(dt_str) and parse_range(dt_str, today) is not None
            for b in exp_it.get("bullets") or []:
                bs = str(b or "").strip()
                if not bs:
                    continue
                words_alpha = re.findall(r"[A-Za-z]+", bs)
                if len(words_alpha) >= 5 and sum(w.isupper() for w in words_alpha) >= len(words_alpha) * 0.75:
                    all_caps_lines += 1
                if bs[:1].islower():
                    lowercase_starts += 1
                if words_alpha:
                    first_w = words_alpha[0].lower()
                    if first_w in WEAK_STARTS:
                        weak_openers += 1
                    elif is_ended_job and first_w in _PRESENT_TENSE_OPENERS:
                        tense_errs += 1
        for proj_it in resume.get("projects") or []:
            if not isinstance(proj_it, dict):
                continue
            for b in proj_it.get("bullets") or []:
                bs = str(b or "").strip()
                if not bs:
                    continue
                words_alpha = re.findall(r"[A-Za-z]+", bs)
                if len(words_alpha) >= 5 and sum(w.isupper() for w in words_alpha) >= len(words_alpha) * 0.75:
                    all_caps_lines += 1
                if bs[:1].islower():
                    lowercase_starts += 1
                if words_alpha and words_alpha[0].lower() in WEAK_STARTS:
                    weak_openers += 1

    cl = sorted({m.lower() for m in CLICHE_RE.findall(resume_text or "")})
    penalty = (
        6 * grammar
        + 5 * len(cl)
        + 4 * min(4, weak_openers)
        + 5 * min(4, tense_errs)
        + 4 * min(4, lowercase_starts)
        + 5 * min(3, all_caps_lines)
        + 3 * min(4, comma_space_errs + double_space_errs + lone_i_errs)
        + 3 * min(3, brand_case_errs)
    )
    score = int(max(0, 100 - penalty))
    reasons = []
    if grammar:
        reasons.append(f"{grammar} spelling or repeated-word issue{'s' if grammar > 1 else ''}")
    if tense_errs:
        reasons.append(f"{tense_errs} past-job tense issue{'s' if tense_errs > 1 else ''}")
    if weak_openers:
        reasons.append(f"{weak_openers} passive/weak bullet opener{'s' if weak_openers > 1 else ''}")
    if all_caps_lines or comma_space_errs or double_space_errs or lowercase_starts or brand_case_errs:
        reasons.append("Formatting/casing/punctuation friction")
    if cl:
        reasons.append("Overused words: " + ", ".join(cl[:4]))
    return score, reasons or ["No writing problems found"]


_FIELD_SIGNALS = (
    ("healthcare", re.compile(r"\b(clinical|patient|medical\s+cod|icd-?10|cpt\b|hipaa|ehr\b|emr\b|hospital|nursing|triage|pharma)\b", re.I)),
    ("teaching", re.compile(r"\b(teacher|instructor|curriculum|classroom|lms\b|faculty|lecturer|syllabus|pedagog|academic\s+coordinator|tutor|student\s+assessment)\b", re.I)),
    ("design", re.compile(r"\b(ui/ux|ux\s+design|ui\s+design|product\s+design|figma|wirefram|prototyp|usability|graphic\s+design|design\s+system)\b", re.I)),
    ("finance", re.compile(r"\b(financial\s+model|fp&a|accounting|accountant|audit|tax|gaap|ifrs|valuation|reconciliation|tally|gst\b|bookkeeping|payroll|cfa\b)\b", re.I)),
    ("marketing", re.compile(r"\b(digital\s+marketing|seo\b|sem\b|google\s+ads|meta\s+ads|campaign|brand|social\s+media|content\s+marketing|ga4|conversion\s+rate)\b", re.I)),
    ("sales", re.compile(r"\b(b2b\s+sales|account\s+executive|cold\s+call|quota|salesforce|lead\s+generation|business\s+development|sales\s+pipeline|deal\s+closing|inside\s+sales)\b", re.I)),
    ("operations", re.compile(r"\b(supply\s+chain|logistics|procurement|inventory|vendor\s+management|lean\s+six\s+sigma|sop\b|operations\s+(?:executive|coordinator|manager)|warehous)\b", re.I)),
    ("hr", re.compile(r"\b(human\s+resources|talent\s+acquisition|recruiter|recruitment|onboarding|hris|shrm|employee\s+engagement|employee\s+relations)\b", re.I)),
    ("data", re.compile(r"\b(data\s+analyst|business\s+analyst|data\s+scientist|data\s+engineer|mis\s+executive|power\s+bi|tableau|xlookup|analytics|etl\b|sql\b)\b", re.I)),
    ("software", re.compile(r"\b(software\s+engineer|frontend|backend|full\s*stack|react|typescript|javascript|node\.?js|kubernetes|ci/cd|python\s+developer|sde)\b", re.I)),
)


def infer_field(resume: dict, target_role: str = "", jd_text: str = "") -> str:
    title_blob = f"{target_role} {(resume or {}).get('title') or ''} {jd_text[:1500]}"
    for fld, pat in _FIELD_SIGNALS:
        if pat.search(target_role or ""):
            return fld
    best_fld, best_hits = "other", 0
    for fld, pat in _FIELD_SIGNALS:
        hits = len(pat.findall(title_blob))
        if hits > best_hits:
            best_fld, best_hits = fld, hits
    return best_fld if best_hits > 0 else "other"


def expected_section_order(field: str, years: float) -> list[str]:
    """Harvard/SHRM/Workday single-column gold-standard ATS section order per field & career stage."""
    fld = str(field or "other").lower()
    entry = years < 1.5
    if entry:
        if fld in ("software", "data", "design"):
            return ["summary", "skills", "education", "projects", "experience", "certifications", "achievements"]
        if fld in ("healthcare", "teaching", "finance"):
            return ["summary", "education", "certifications", "experience", "skills", "projects", "achievements"]
        return ["summary", "education", "experience", "skills", "projects", "certifications", "achievements"]
    if fld in ("software", "data"):
        return ["summary", "skills", "experience", "projects", "education", "certifications", "achievements"]
    if fld in ("healthcare", "teaching"):
        return ["summary", "experience", "education", "certifications", "skills", "projects", "achievements"]
    return ["summary", "experience", "skills", "projects", "education", "certifications", "achievements"]


def section_order_score(raw_order: list | None, non_std: list | None, field: str, years: float) -> tuple[int, list[str]]:
    order = [str(x).lower() for x in (raw_order or []) if str(x).strip()]
    non_std_list = [str(x) for x in (non_std or []) if str(x).strip()]
    if not order and not non_std_list:
        return 100, []
    score = 100
    notes = []
    if "clutter" in order:
        cl_idx = order.index("clutter")
        score -= 22 if cl_idx < max(1, len(order) - 1) else 14
        notes.append("Contains non-ATS clutter section (Hobbies/Declaration/Personal Details)")
    core_order = [s for s in order if s in ("summary", "skills", "experience", "projects", "education", "certifications")]
    if "summary" in core_order and core_order[0] != "summary":
        score -= 15
        notes.append("Summary is buried below other sections instead of leading the resume")
    elif "summary" not in core_order and core_order:
        score -= 10
        notes.append("Missing top Summary section before body sections")
    if years >= 2.0 and field not in ("teaching", "healthcare") and "education" in core_order and "experience" in core_order:
        if core_order.index("education") < core_order.index("experience"):
            score -= 18
            notes.append("Education appears ahead of Work Experience for an experienced profile")
    if "experience" in core_order and "certifications" in core_order:
        if core_order.index("certifications") < core_order.index("experience") and years >= 1.5:
            score -= 12
            notes.append("Certifications placed ahead of Work Experience")
    if non_std_list:
        pen = min(20, 10 * len(non_std_list))
        score -= pen
        notes.append("Creative/non-standard headings weaken ATS section extraction: " + ", ".join(non_std_list[:3]))
    return int(max(0, min(100, score))), notes


def validate_timeline(resume: dict, today=None) -> dict:
    """Checks reverse-chronological ordering, missing dates, reversed spans, future dates, and malformed punctuation."""
    today = today or datetime.date.today()
    now = today.year * 12 + today.month - 1
    r = resume if isinstance(resume, dict) else {}
    exp = [e for e in (r.get("experience") or []) if isinstance(e, dict)]
    edu = [e for e in (r.get("education") or []) if isinstance(e, dict)]

    score = 100
    issues = []
    out_of_order = reversed_flag = future_flag = malformed_flag = False
    job_ranges = []

    for e in exp:
        raw_dt = str(e.get("dates") or "").strip()
        if not raw_dt:
            score -= 22
            issues.append(f"Missing dates on experience '{e.get('role') or e.get('company') or 'role'}'")
            continue
        if re.search(r"[A-Za-z]{3,9}\.\s*\d{4}|,\s*\d{4}|'\d{2}\s*[-–—]", raw_dt):
            malformed_flag = True
        found = list(DATE_RE.finditer(raw_dt))
        if not found:
            score -= 22
            issues.append(f"Unreadable date format '{raw_dt}'")
            continue
        start = _month(found[0], False)
        if len(found) >= 2:
            end = _month(found[1], True)
        elif ONGOING_RE.search(raw_dt):
            end = now
        else:
            end = start + (0 if (found[0].group(1) or found[0].group(2)) else 11)
        if start > now + 2:
            future_flag = True
            score -= 25
            issues.append(f"Future start date '{raw_dt}'")
        elif len(found) >= 2 and end < start:
            reversed_flag = True
            score -= 28
            issues.append(f"Reversed date range '{raw_dt}'")
        else:
            job_ranges.append((start, min(end, now)))

    if malformed_flag:
        score -= 10
        issues.append("Inconsistent date punctuation (prefer 'MMM YYYY - MMM YYYY')")

    if len(job_ranges) >= 2:
        for i in range(len(job_ranges) - 1):
            s1, e1 = job_ranges[i]
            s2, e2 = job_ranges[i + 1]
            if e1 + 2 < e2 or (abs(e1 - e2) <= 2 and s1 + 2 < s2):
                out_of_order = True
                break
        if out_of_order:
            score -= 30
            issues.append("Work experience entries are not in reverse-chronological order")

    if not exp and edu:
        edu_dated = sum(1 for ed in edu if parse_range(ed.get("dates"), today))
        if edu_dated == 0:
            score -= 25
            issues.append("Missing graduation/study dates in Education")

    return {
        "score": int(max(0, min(100, score))),
        "issues": issues,
        "outOfOrder": out_of_order,
        "reversed": reversed_flag,
        "future": future_flag,
        "malformed": malformed_flag,
    }


_LOCATION_HINT_RE = re.compile(
    r"\b(?:india|usa|uk|uae|canada|remote|bengaluru|bangalore|mumbai|delhi|ncr|noida|gurgaon|gurugram|"
    r"hyderabad|pune|chennai|kolkata|indore|jaipur|ahmedabad|chandigarh|kochi|bhopal|lucknow|surat|"
    r"[a-z]{3,},\s*(?:[A-Z]{2}|[A-Za-z]{3,}))\b",
    re.I,
)
_PROFILE_DEV_RE = re.compile(r"(?:github\.com/[a-z0-9_-]+|gitlab\.com/[a-z0-9_-]+|kaggle\.com/[a-z0-9_-]+|huggingface\.co/[a-z0-9_-]+|leetcode\.com/[a-z0-9_-]+|linkedin\.com/in/[a-z0-9_-]+|https?://[^\s/$.?#].[^\s]*)", re.I)
_PROFILE_DESIGN_RE = re.compile(r"(?:behance\.net/[a-z0-9_-]+|dribbble\.com/[a-z0-9_-]+|figma\.com/@?[a-z0-9_-]+|linkedin\.com/in/[a-z0-9_-]+|https?://[^\s/$.?#].[^\s]*)", re.I)
_PROFILE_ACAD_RE = re.compile(r"(?:scholar\.google|orcid\.org/\d|researchgate\.net/profile|linkedin\.com/in/[a-z0-9_-]+|licen[cs]e\s*#?\s*\w+|reg\.?\s*no\.?\s*\w+|https?://[^\s/$.?#].[^\s]*)", re.I)
_PROFILE_GEN_RE = re.compile(r"(?:linkedin\.com/in/[a-z0-9_-]+|https?://[^\s/$.?#].[^\s]*)", re.I)


def contact_profile_score(resume: dict, field: str = "other") -> tuple[int, list[str]]:
    r = resume if isinstance(resume, dict) else {}
    contact_items = [str(c or "").strip() for c in (r.get("contact") or []) if str(c or "").strip()]
    c_blob = " | ".join(contact_items)
    exp_locs = " ".join(str(e.get("location") or "") for e in (r.get("experience") or []) if isinstance(e, dict) and not PLACEHOLDER_TOKEN_RE.match(str(e.get("location") or "").strip()))
    all_proj_links = " ".join(str(p.get("link") or "") for p in (r.get("projects") or []) if isinstance(p, dict))
    prof_blob = f"{c_blob} {all_proj_links}".strip()

    has_email = bool(EMAIL_RE.search(c_blob))
    has_phone = bool(PHONE_RE.search(c_blob))
    has_location = bool(_LOCATION_HINT_RE.search(f"{c_blob} {exp_locs}"))
    fld = str(field or "other").lower()
    if fld in ("software", "data"):
        has_profile = bool(_PROFILE_DEV_RE.search(prof_blob))
        prof_name = "GitHub/LinkedIn/Portfolio"
    elif fld in ("design", "marketing"):
        has_profile = bool(_PROFILE_DESIGN_RE.search(prof_blob))
        prof_name = "Portfolio/LinkedIn"
    elif fld in ("healthcare", "teaching"):
        has_profile = bool(_PROFILE_ACAD_RE.search(prof_blob))
        prof_name = "LinkedIn/ORCID/License"
    else:
        has_profile = bool(_PROFILE_GEN_RE.search(prof_blob))
        prof_name = "LinkedIn/Profile link"

    sc = (35 if has_email else 0) + (35 if has_phone else 0) + (15 if has_location else 0) + (15 if has_profile else 0)
    gaps = []
    if not has_email:
        gaps.append("Missing email address")
    if not has_phone:
        gaps.append("Missing phone number")
    if not has_location:
        gaps.append("Missing city/location")
    if not has_profile:
        gaps.append(f"Add {prof_name} URL if available")
    return int(max(0, min(100, sc))), gaps


def resume_parts(resume: dict) -> dict:
    """Separates resume text strictly by evidence tier:
    - work: experience & project bullets/headers (refined into 'work' 100% vs 'context' 70% by refine_where)
    - cert: completed certifications, domain credentials & certification-backed blueprint skills (70% Contextual)
    - learning: in-progress certifications or 'Currently learning' entries (capped at Listed-only 35%)
    - clutter: hobbies, personal details, declarations (excluded from work/skills scoring!)
    - summary / skills: claimed lists (capped at Listed-only 35%)
    """
    r = resume if isinstance(resume, dict) else {}
    work, bullets, certs, learning, clutter = [], [], [], [], []
    for key in ("experience", "projects"):
        for item in r.get(key) or []:
            if isinstance(item, dict):
                for b in item.get("bullets") or []:
                    bs = str(b)
                    if BOILERPLATE_RESUME_RE.search(bs):
                        clutter.append(bs)
                        continue
                    bullets.append(bs)
                    work.append(bs)
                work += [str(item.get("role") or ""), str(item.get("tech") or ""), str(item.get("name") or "")]
    for cs in r.get("customSections") or []:
        if not isinstance(cs, dict):
            continue
        title_str = str(cs.get("title") or "")
        is_clutter_sec = bool(_CLUTTER_HEAD_RE.search(title_str))
        for it in cs.get("items") or []:
            its = str(it)
            if is_clutter_sec or BOILERPLATE_RESUME_RE.search(its):
                clutter.append(its)
            elif IN_PROGRESS_RE.search(title_str) or IN_PROGRESS_RE.search(its):
                learning.append(its)
            else:
                certs.append(its)
    for c in r.get("certifications") or []:
        cs = str(c)
        if IN_PROGRESS_RE.search(cs):
            learning.append(cs)
        else:
            certs.append(cs)
            cs_low = cs.lower()
            for pat_k, implied in CERT_SKILLS.items():
                if pat_k in cs_low:
                    certs.extend(implied)
    for a in r.get("achievements") or []:
        as_ = str(a)
        if not PLACEHOLDER_TOKEN_RE.match(as_.strip()) and not BOILERPLATE_RESUME_RE.search(as_):
            certs.append(as_)
    edu_texts = []
    for e in r.get("education") or []:
        if isinstance(e, dict):
            edu_texts.append(" ".join(str(e.get(k) or "") for k in ("degree", "school", "details")))
    skills_raw, skills_clean = [], []
    for g in r.get("skills") or []:
        if isinstance(g, dict):
            cat = str(g.get("category") or "")
            for x in g.get("items") or []:
                xs = str(x)
                skills_raw.append(xs)
                if IN_PROGRESS_RE.search(cat) or IN_PROGRESS_RE.search(xs):
                    learning.append(xs)
                elif not PLACEHOLDER_TOKEN_RE.match(xs.strip()) and not SOFT_SKILL_FLUFF_RE.match(xs):
                    skills_clean.append(xs)
    v = {
        "work": norm(" ".join(work)),
        "cert": norm(" ".join(certs)),
        "edu": norm(" ".join(edu_texts)),
        "learning": norm(" ".join(learning)),
        "clutter": norm(" ".join(clutter)),
        "summary": norm(f"{r.get('summary') or ''} {r.get('title') or ''}"),
        "skills": norm(" ".join(skills_clean)),
        "raw_all": " ".join(work + certs + edu_texts + learning + skills_raw + [str(r.get("summary") or ""), str(r.get("title") or "")]),
        "bullets": bullets,
    }
    v["all"] = " ".join([v["work"], v["cert"], v["edu"], v["summary"], v["skills"], v["learning"]]).strip()
    return v


def refine_where(term: str, where: str, parts: dict) -> str:
    """Demonstrated ('work' = 100%) when shown in an active, concrete bullet; passive bullets or bare project headers get Contextual ('context' = 70%)."""
    if where != "work":
        return where
    for b in parts.get("bullets") or ():
        bn = norm(b)
        if not proves(term, bn):
            continue
        bf = bullet_facts(b, [])
        if not bf["weakStart"] and (bf["strongVerb"] or bf["metric"] or (bf["scope"] and len(bn.split()) >= 7)):
            return "work"
    return "context"


def where_shown(term: str, parts: dict) -> str:
    for place in ("work", "user", "cert", "summary", "skills", "learning"):
        if proves(term, parts.get(place, "")):
            return place
    return ""


# ---------------------------------------------------------------- stemming & role-family alignment
def _stem(word: str) -> str:
    w = word.lower()
    if len(w) <= 4:
        return w
    for suf in ("isation", "ization", "amenti", "ating", "ition", "ation", "ments", "ment", "ities", "ness", "ings", "ing", "ised", "ized", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[:-len(suf)]
    return w


def _seniority_tier(title: str, years: float | None = None) -> int:
    """0 = entry/intern/fresher, 1 = mid/individual contributor, 2 = senior/lead/staff, 3 = manager/director/vp."""
    t = str(title or "").lower()
    if re.search(r"\b(director|vp|vice president|head of|chief|cto|cfo)\b", t):
        return 3
    if re.search(r"\b(senior|sr\.?|lead|principal|staff|architect|manager|iii)\b", t):
        return 2
    if JUNIOR_RE.search(t):
        return 0
    if years is not None:
        return 0 if years < 1.5 else 2 if years >= 5.0 else 1
    return 1


def _family_of(title: str) -> set[str]:
    tn = norm(title)
    if not tn:
        return set()
    fams = set()
    for rf in ROLE_FAMILIES:
        for cand in rf.get("titles") or []:
            cn = norm(cand)
            if cn and (cn in tn or tn in cn):
                fams.add(rf["family"])
                break
    return fams


def title_alignment(resume: dict, target_role: str, jd: str = "", today=None) -> dict:
    """Judges title & seniority alignment using O*NET role families and career level (0..1 score + explanation)."""
    target = str(target_role or "").strip()
    if not target and jd:
        first_line = next((ln.strip() for ln in str(jd).splitlines() if ln.strip()), "")
        if 3 <= len(first_line) <= 90 and not BULLET_RE.match(first_line):
            target = first_line.split(" - ")[0].split(" | ")[0].strip()
    if not target:
        return {"counted": False, "value": 0.0, "why": "No target job title specified"}

    r = resume if isinstance(resume, dict) else {}
    cand_titles = [str(r.get("title") or "").strip()] + [str(e.get("role") or "").strip() for e in (r.get("experience") or []) if isinstance(e, dict)]
    cand_titles = [t for t in cand_titles if t]
    if not cand_titles:
        return {"counted": True, "value": 0.25 if (r.get("projects") or r.get("education")) else 0.0,
                "why": f"Add a clear headline matching '{target}' if truthful"}

    yrs = years_in(r, None, today)
    t_fams = _family_of(target)
    t_tier = _seniority_tier(target)
    stop = {"senior", "sr", "junior", "jr", "lead", "principal", "staff", "intern", "trainee", "associate", "executive", "specialist", "engineer", "developer", "analyst", "manager", "ii", "iii", "i"}
    t_core = {_stem(w) for w in norm(target).split() if w not in stop and len(w) > 1}

    best_val, best_why = 0.15, f"Resume roles ({cand_titles[0]}) differ from target '{target}'"
    for ct in cand_titles:
        c_tier = _seniority_tier(ct, yrs)
        tier_gap = abs(t_tier - c_tier)
        seniority_factor = 1.0 if tier_gap == 0 else 0.85 if tier_gap == 1 else 0.65
        if norm(ct) == norm(target):
            val = 1.0 * seniority_factor
            if val > best_val:
                best_val, best_why = val, f"Exact role match ('{ct}')"
            continue
        c_fams = _family_of(ct)
        if t_fams and (t_fams & c_fams):
            val = round(0.95 * seniority_factor, 3)
            if val > best_val:
                best_val, best_why = val, f"Equivalent O*NET role family ('{ct}' aligns with '{target}')"
            continue
        c_core = {_stem(w) for w in norm(ct).split() if w not in stop and len(w) > 1}
        if t_core and c_core and (t_core & c_core):
            overlap = len(t_core & c_core) / max(1, len(t_core))
            val = round((0.60 + 0.35 * overlap) * seniority_factor, 3)
            if val > best_val:
                best_val, best_why = val, f"Related domain role ('{ct}' vs '{target}')"
    return {"counted": True, "value": min(1.0, max(0.0, best_val)), "why": best_why}


# ---------------------------------------------------------------- requirements and grade
def _imp(r) -> str:
    return "nice" if str(r.get("importance") or "").lower() in ("nice", "preferred", "nice-to-have") else "must"


def _st(r) -> str:
    s = str(r.get("status") or "").lower()
    return {"matched": "met", "met": "met", "partial": "partial", "unverified": "unverified"}.get(s, "missing")


def _years_needed(r) -> int:
    try:
        y = int(r.get("yearsRequired") or 0)
    except (TypeError, ValueError):
        y = 0
    if not y:
        m = YEARS_RE.search(str(r.get("text") or ""))
        y = int(m.group(1)) if m else 0
    return y if 0 < y < 40 else 0


def grade(reqs: list, knockouts: list) -> dict:
    if not reqs:
        return {"letter": "C", "label": "Not enough job detail", "mustMet": 0, "mustTotal": 0, "niceMet": 0, "niceTotal": 0,
                "capped": False, "why": "The job text has no clear requirements or skills to grade against."}
    must = [r for r in reqs if _imp(r) == "must"] or list(reqs)
    nice = [r for r in reqs if _imp(r) == "nice" and r not in must]
    must_met = sum(_st(r) == "met" for r in must)
    nice_met = sum(_st(r) == "met" for r in nice)
    eff_covered = (
        sum(
            1.0 if _st(r) == "met" else (0.35 if r.get("listedOnly") else 0.75) if _st(r) == "partial" else 0.0
            for r in must
        )
        / len(must)
        if must
        else 1.0
    )
    if must_met == len(must):
        letter = "A" if (nice_met / len(nice) if nice else 1.0) >= 0.7 else "B"
    else:
        letter = "C" if eff_covered >= 0.50 else "D"
    capped = any(k["status"] == "fail" for k in knockouts) and letter in "AB"
    if capped:
        letter = "C"
    label = {"A": "Strong fit", "B": "Good fit", "C": "Partial fit", "D": "Weak fit"}[letter]
    why = f"Meets {must_met} of {len(must)} must-haves" + (f" and {nice_met} of {len(nice)} nice-to-haves" if nice else "")
    if capped:
        why += ". Held at C by a screening rule"
    return {"letter": letter, "label": label, "mustMet": must_met, "mustTotal": len(must), "niceMet": nice_met,
            "niceTotal": len(nice), "capped": capped, "why": why + "."}


_GENERIC = set("""a an and or the of in on with for to as at by is are be using use used strong solid good deep proven hands
on experience experienced years year professional working work knowledge understanding familiarity proficiency proficient
skills skill ability able including include such e g etc plus minimum least modern building build developing development
integrating integration excellent expertise practical apis api based track record across fast tools team teams""".split())


def _best_bullet_quote(terms: list, req_stems: set, bullets: list) -> str:
    best_b, best_sc = "", 0.0
    for b in bullets:
        bn = norm(b)
        t_hits = sum(1 for t in terms if proves(t, bn))
        b_stems = {_stem(w) for w in bn.split() if len(w) > 2}
        s_hits = len(req_stems & b_stems)
        sc = t_hits * 3.0 + s_hits * 1.0 + (0.5 if bullet_facts(b, terms)["metric"] else 0.0)
        if sc > best_sc and (t_hits > 0 or s_hits >= 2):
            best_sc, best_b = sc, b
    return best_b[:240] if best_b else ""


def _effective_years(resume: dict, terms, need: int, today) -> float:
    """Entry-level JDs (<= 1 year asked) count internships at full weight and credit substantial projects/coursework."""
    dated = years_in(resume, terms, today)
    total = years_in(resume, None, today)
    proj_n = len([p for p in (resume or {}).get("projects") or [] if isinstance(p, dict) and (p.get("bullets") or p.get("tech"))])
    exp_n = len([e for e in (resume or {}).get("experience") or [] if isinstance(e, dict) and (e.get("bullets") or e.get("role"))])
    if need <= 1:
        fresher_equiv = min(1.0, proj_n * 0.5 + exp_n * 0.5)
        return max(dated, total, fresher_equiv)
    best_dated = dated if dated > 0 else total
    portfolio_floor = min(1.5, proj_n * 0.45 + exp_n * 0.45)
    return max(best_dated, round(portfolio_floor, 1))


def check_requirements(reqs: list, resume: dict, today=None, user_text: str = "") -> list:
    """Evaluates every JD requirement against the CURRENT resume evidence without freezing on long requirement sentences."""
    parts = resume_parts(resume)
    if user_text:
        parts["user"] = user_text.strip()
        parts["all"] = f"{parts['all']} {user_text}".strip()
    bullets = parts.get("bullets") or []
    work_plus_user = f"{parts['work']} {user_text}".strip()
    work_stems = {_stem(w) for w in work_plus_user.split() if len(w) > 2}
    edu_cert_text = f"{parts['edu']} {parts['cert']}".strip()

    out = []
    for r in reqs:
        r = dict(r)
        r.pop("listedOnly", None)
        r.pop("certOnly", None)
        req_text = str(r.get("text") or "")
        req_norm = norm(req_text)
        terms = terms_in(req_text)
        req_stems = {_stem(w) for w in req_norm.split() if len(w) > 3 and w not in _GENERIC and not w.isdigit()}
        need = _years_needed(r)
        have_yrs = _effective_years(resume, terms or None, need, today) if need else 0.0
        years_ok = (not need) or (have_yrs >= need)
        old = _st(r)
        SOFT_TERMS = {"stakeholder management", "agile", "scrum", "project management", "operations management"}
        is_pure_soft = bool(SOFT_HYGIENE_RE.search(req_text)) and all(t in SOFT_TERMS for t in terms)

        if is_pure_soft and len(bullets) >= 2:
            has_explicit = any(proves(t, parts["all"]) for t in terms) or bool(req_stems & work_stems)
            r["status"] = "met"
            r["checkedBy"] = "rules"
            r["credit"] = 1.0 if has_explicit else 0.90
            r["evidenceLevel"] = "Demonstrated" if has_explicit else "Contextual"
            r["note"] = "Supported by your documented work and project deliveries."
            out.append(r)
            continue

        if terms:
            any_of = bool(re.search(r"\bor\b|/|any of|one of|such as|e\.g\.|similar|including", req_text, re.I)) or (
                req_text.count(",") >= 2 and bool(re.search(r"\b(experience in|knowledge of|exposure to|proficiency in|background in|familiarity with)\b", req_text, re.I))
            )
            term_wheres = []
            for t in terms:
                if proves(t, parts["work"]):
                    w_loc = refine_where(t, "work", parts)
                elif user_text and proves(t, user_text):
                    w_loc = "user"
                elif proves(t, parts["cert"]) or proves(t, parts["edu"]):
                    w_loc = "cert"
                elif proves(t, parts["summary"]) or proves(t, parts["skills"]) or proves(t, parts["learning"]):
                    w_loc = "skills"
                else:
                    w_loc = ""
                term_wheres.append(w_loc)

            in_work_or_user = [w in ("work", "context", "user") for w in term_wheres]
            in_full_demo = [w in ("work", "user") for w in term_wheres]
            in_cert = [w == "cert" for w in term_wheres]
            anywhere = [bool(w) for w in term_wheres]

            # Check non-skill responsibility words only when requirement has substantial non-skill phrasing
            covered = {w for t in terms for a in aliases(t) for w in a.split()}
            leftover_stems = {_stem(w) for w in req_norm.split() if w not in covered and w not in _GENERIC and not w.isdigit() and len(w) > 3}
            resp_ratio = (len(leftover_stems & work_stems) / len(leftover_stems)) if leftover_stems else 1.0

            skills_met = any(in_work_or_user) if any_of else all(in_work_or_user)
            skills_demo = any(in_full_demo) if any_of else all(in_full_demo)

            if skills_met and (len(leftover_stems) <= 3 or resp_ratio >= 0.30 or skills_demo):
                new = "met" if years_ok else "partial"
                yr_adj = 1.0 if years_ok else max(0.75, min(0.90, 0.65 + 0.25 * (have_yrs / max(1, need))))
                r["credit"] = round((1.0 if skills_demo else 0.90) * yr_adj, 3)
                r["evidenceLevel"] = "Demonstrated" if skills_demo else "Contextual"
                quote = _best_bullet_quote(terms, req_stems, bullets)
                if quote:
                    r["matchedBullet"] = quote
                    if r.get("proofFound") is not False and not r.get("evidence"):
                        r["evidence"] = quote
            elif not any(anywhere):
                new = "missing"
                r["credit"] = 0.0
                r["evidenceLevel"] = "Absent"
            elif not any(in_work_or_user):
                if any(in_cert):
                    new = "partial"
                    r["certOnly"] = True
                    r["credit"] = 0.70
                    r["evidenceLevel"] = "Contextual"
                else:
                    new = "partial"
                    r["listedOnly"] = True
                    r["credit"] = LISTED_CREDIT
                    r["evidenceLevel"] = "Listed only"
            else:
                # Partial subset of required tools or missing years threshold
                new = "partial"
                matched_credits = [WHERE_CREDIT[w] for w in term_wheres]
                base_c = max(matched_credits) if any_of else (sum(matched_credits) / len(matched_credits))
                if not years_ok and need:
                    base_c *= min(0.85, max(0.35, have_yrs / need))
                r["credit"] = round(max(0.45, min(0.80, base_c)), 3)
                r["evidenceLevel"] = "Contextual"
                quote = _best_bullet_quote(terms, req_stems, bullets)
                if quote:
                    r["matchedBullet"] = quote
                    if r.get("proofFound") is not False and not r.get("evidence"):
                        r["evidence"] = quote

            r["status"] = new
            if new != old or r.get("listedOnly") or r.get("certOnly") or not r.get("note"):
                r["checkedBy"] = "rules"
                shown = [_label(t, req_text) for t, ok in zip(terms, in_work_or_user) if ok]
                names = ", ".join(_label(t, req_text) for t in terms[:4])
                if new == "met":
                    r["note"] = f"Your work shows {', '.join(shown[:4])}."
                elif r.get("certOnly"):
                    r["note"] = f"{names} is backed by a certification (70% Contextual credit). Show it in a project or job bullet for 100%."
                elif r.get("listedOnly"):
                    r["note"] = f"{names} appears only in a skills list or summary. Add a bullet that shows where you used it."
                elif not years_ok and need:
                    r["note"] = f"Shows {', '.join(shown[:3]) or names}, with {have_yrs:g} of {need}+ requested years."
                else:
                    r["note"] = f"{names} partially covered; add a bullet demonstrating the missing part."
        else:
            # Non-tool requirement (e.g. degree qualification, leadership/mentoring, stakeholder responsibility)
            if DEGREE_JD_RE.search(req_text) and edu_cert_text:
                edu_stems = {_stem(w) for w in edu_cert_text.split() if len(w) > 2}
                if (req_stems & edu_stems) or re.search(r"\b(b\.?\s*tech|b\.?\s*e\b|bachelor|master|m\.?\s*tech|b\.?\s*sc|b\.?\s*com|mba|bca|mca|degree)\b", edu_cert_text, re.I):
                    r["status"], r["checkedBy"], r["credit"], r["evidenceLevel"] = "met", "rules", 1.0, "Demonstrated"
                    r["note"] = "Verified in your education / credentials section."
                    out.append(r)
                    continue
            best_b = _best_bullet_quote([], req_stems, bullets)
            overlap = (len(req_stems & work_stems) / len(req_stems)) if req_stems else 0.0
            if len(req_stems) >= 2 and overlap >= 0.60 and years_ok:
                r["status"], r["checkedBy"], r["credit"], r["evidenceLevel"] = "met", "rules", 1.0, "Demonstrated"
                if best_b:
                    r["matchedBullet"] = best_b
                    if r.get("proofFound") is not False and not r.get("evidence"):
                        r["evidence"] = best_b
                r["note"] = "Demonstrated in your experience or project bullets."
            elif len(req_stems) >= 2 and overlap >= 0.25:
                yr_factor = min(1.0, max(0.55, have_yrs / need)) if (not years_ok and need) else 1.0
                r["status"], r["checkedBy"], r["credit"], r["evidenceLevel"] = "partial", "rules", round(0.65 * yr_factor, 3), "Contextual"
                if best_b:
                    r["matchedBullet"] = best_b
                    if r.get("proofFound") is not False and not r.get("evidence"):
                        r["evidence"] = best_b
                r["note"] = "Partially covered in your experience or projects."
            elif SOFT_HYGIENE_RE.search(req_text) and len(bullets) >= 2 and years_ok:
                r["status"], r["checkedBy"], r["credit"], r["evidenceLevel"] = "met", "rules", 0.85, "Contextual"
                r["note"] = "Supported by your documented work and project deliveries."
            else:
                # Respect AI verdict only if it had a verified resume quote that still exists in the current resume
                ev = str(r.get("evidence") or "")
                still_proven = bool(ev and quote_found(ev, parts["all"]))
                if old in ("met", "partial") and still_proven:
                    r["status"] = old if years_ok else "partial"
                    r["credit"] = STATUS_CREDIT[r["status"]]
                    r["evidenceLevel"] = "Demonstrated" if r["status"] == "met" else "Contextual"
                else:
                    r["status"] = "missing"
                    r["credit"] = 0.0
                    r["evidenceLevel"] = "Absent"
                    if old in ("met", "partial") and not still_proven:
                        r["unverified"] = True
                        r["evidence"] = ""
        out.append(r)
    return out


# ---------------------------------------------------------------- strict literal phrasing check (Phase 9)
def literal_mismatches(kws: list, resume_raw_text: str) -> list:
    """Finds skills matched by synonym/parent where the exact JD surface phrase is missing from the resume."""
    raw_low = str(resume_raw_text or "").lower()
    out = []
    for k in kws:
        if not k.get("where"):
            continue
        kw = str(k.get("keyword") or "").strip()
        if not kw:
            continue
        pat = r"(?<![a-z0-9])" + re.escape(kw.lower()) + r"(?![a-z0-9])"
        if not re.search(pat, raw_low):
            # Find which alias actually matched
            matched_alias = next((a for a in aliases(kw) if a != norm(kw) and has_term(a, norm(raw_low))), "a synonym/related tool")
            out.append({
                "jdPhrase": kw,
                "resumeVariant": matched_alias,
                "tip": f"Literal-match ATS parsers (e.g. Taleo) search for '{kw}'. Mirror '{kw}' alongside '{matched_alias}' if truthful.",
            })
    return out[:10]


# ---------------------------------------------------------------- independent Resume Quality & ATS Readability scores (Phase 4.2)
def compute_resume_quality(resume: dict, issues, parts: dict, keywords: list, today=None) -> dict:
    r = resume if isinstance(resume, dict) else {}
    bullets = parts.get("bullets") or []
    exp, proj, edu = r.get("experience") or [], r.get("projects") or [], r.get("education") or []
    skills = [x for g in r.get("skills") or [] if isinstance(g, dict) for x in g.get("items") or []]
    contact = " ".join(str(x) for x in r.get("contact") or [])

    # 1. Content completeness (20%)
    comp_items = [
        bool(str(r.get("name") or "").strip()),
        bool(EMAIL_RE.search(contact) and PHONE_RE.search(contact)),
        bool(str(r.get("summary") or "").strip()),
        bool(exp or proj),
        bool(edu),
        len(skills) >= 3,
    ]
    c_completeness = round(100 * sum(comp_items) / len(comp_items))

    # 2. Achievement & impact quality (25%) — never let secondary projects dilute stronger paid work experience
    exp_bullets = [str(b) for item in exp if isinstance(item, dict) for b in (item.get("bullets") or [])]
    exp_impacts = [bullet_impact(b, keywords) for b in exp_bullets]
    impacts = [bullet_impact(b, keywords) for b in bullets]
    if exp_impacts:
        exp_avg = sum(exp_impacts) / len(exp_impacts)
        all_avg = sum(impacts) / len(impacts)
        c_impact = round(max(exp_avg, all_avg))
    else:
        c_impact = round(sum(impacts) / len(impacts)) if impacts else 25

    # 3. Clarity & specificity (20%)
    if bullets:
        facts = [bullet_facts(b, keywords) for b in bullets]
        spec_vals = [(0.45 * f["strongVerb"] + 0.35 * f["scope"] + 0.20 * (not f["weakStart"] and not f["long"])) for f in facts]
        c_clarity = round(100 * sum(spec_vals) / len(spec_vals))
    else:
        c_clarity = 30

    # 4. Structure & organization (15%)
    has_groups = len([g for g in (r.get("skills") or []) if isinstance(g, dict) and g.get("items")]) >= 1
    well_bulleted = all(1 <= len((it.get("bullets") or [])) <= 8 for it in (exp + proj) if isinstance(it, dict)) if (exp or proj) else False
    c_structure = round(100 * (0.4 * bool(exp or proj) + 0.3 * has_groups + 0.3 * well_bulleted))

    # 5. Language & consistency (10%)
    w_score, w_why = writing_score(issues, " ".join(bullets + [str(r.get("summary") or "")]), parts["all"], resume=resume, today=today)
    c_language = w_score

    # 6. Length & repetition (10%)
    words = sum(len(str(b).split()) for b in bullets) + len(str(r.get("summary") or "").split())
    first_words = [(re.findall(r"[A-Za-z]+", b)[:1] or [""])[0].lower() for b in bullets if b.strip()]
    unique_verb_ratio = (len(set(first_words)) / len(first_words)) if first_words else 1.0
    len_ok = 1.0 if 120 <= words <= 850 else (0.75 if 60 <= words <= 1000 else 0.45)
    c_length = round(100 * (0.6 * len_ok + 0.4 * min(1.0, unique_verb_ratio + 0.25)))

    comp_scores = {
        "completeness": c_completeness,
        "achievement_impact": c_impact,
        "clarity_specificity": c_clarity,
        "structure_organization": c_structure,
        "language_consistency": c_language,
        "length_repetition": c_length,
    }
    total = round(sum(RESUME_QUALITY_WEIGHTS[k] * comp_scores[k] for k in RESUME_QUALITY_WEIGHTS))
    return {
        "score": int(max(0, min(100, total))),
        "writingReasons": w_why,
        "bulletImpacts": impacts,
        "impactScore": c_impact,
        "parts": [
            {"key": k, "label": k.replace("_", " ").title(), "score": comp_scores[k], "weight": int(round(100 * RESUME_QUALITY_WEIGHTS[k]))}
            for k in RESUME_QUALITY_WEIGHTS
        ],
    }


def compute_ats_readability(resume: dict, ats_checks: list, today=None, field: str = "other") -> dict:
    r = resume if isinstance(resume, dict) else {}
    today = today or datetime.date.today()
    contact = " ".join(str(x) for x in r.get("contact") or [])
    exp = [e for e in (r.get("experience") or []) if isinstance(e, dict)]
    proj = [p for p in (r.get("projects") or []) if isinstance(p, dict)]
    edu = [e for e in (r.get("education") or []) if isinstance(e, dict)]
    skills = [x for g in (r.get("skills") or []) if isinstance(g, dict) for x in (g.get("items") or [])]

    flags = r.get("_layoutFlags") or {}
    has_heavy_layout = bool(flags.get("tables") or flags.get("columns") or flags.get("textBoxes"))
    has_layout_hazard = bool(
        has_heavy_layout
        or flags.get("headersFooters")
        or flags.get("imagesGraphics")
        or flags.get("formsOrAnnotations")
        or any(c.get("status") in ("fail", "warn") and re.search(r"table|column|text box|header|footer|image|graphic|form", str(c.get("check") or ""), re.I) for c in ats_checks)
    )
    years_est = years_in(r, None, today)
    ord_sc, ord_notes = section_order_score(flags.get("rawSectionOrder"), flags.get("nonStandardHeadings"), field, years_est)
    tl_info = validate_timeline(r, today)
    has_hygiene_warn = any(c.get("status") in ("fail", "warn") and re.search(r"hygiene|clutter|placeholder", str(c.get("check") or ""), re.I) for c in ats_checks)

    c_order = min(ord_sc, 45 if has_heavy_layout else (68 if has_layout_hazard else (100 if (exp or proj or skills) else 50)))
    sec_present = sum([bool(exp or proj), bool(edu), bool(skills)])
    c_sections = round(min(100 * sec_present / 3, 85 if (flags.get("nonStandardHeadings")) else 100) * (0.65 if has_heavy_layout else 1.0))
    c_contact = 100 if (EMAIL_RE.search(contact) and PHONE_RE.search(contact)) else (55 if (EMAIL_RE.search(contact) or PHONE_RE.search(contact)) else 0)
    c_dates = tl_info["score"]
    c_compat = 30 if (has_heavy_layout and has_hygiene_warn) else 40 if has_heavy_layout else 68 if (has_layout_hazard or has_hygiene_warn) else 100

    comp_scores = {
        "text_extraction_order": c_order,
        "section_recognition": c_sections,
        "contact_extraction": c_contact,
        "experience_edu_dates": c_dates,
        "formatting_compatibility": c_compat,
    }
    weighted_score = round(sum(ATS_READABILITY_WEIGHTS[k] * comp_scores[k] for k in ATS_READABILITY_WEIGHTS))
    legacy_a, a_why = ats_score(ats_checks)
    if ord_notes:
        a_why = ord_notes[:2] + a_why
    final_a = legacy_a if not (has_layout_hazard or ord_sc < 95 or has_hygiene_warn or tl_info["score"] < 95) else min(legacy_a, weighted_score)
    return {
        "score": int(max(0, min(100, final_a))),
        "weightedScore": int(max(0, min(100, weighted_score))),
        "timeline": tl_info,
        "sectionOrderScore": ord_sc,
        "sectionOrderNotes": ord_notes,
        "reasons": a_why[:3],
        "parts": [
            {"key": k, "label": k.replace("_", " ").title(), "score": comp_scores[k], "weight": int(round(100 * ATS_READABILITY_WEIGHTS[k]))}
            for k in ATS_READABILITY_WEIGHTS
        ],
    }


def _band_of(score: int) -> str:
    return "Strong" if score >= 80 else "Good" if score >= 65 else "Partial" if score >= 45 else "Limited"


# ---------------------------------------------------------------- main deterministic compute()
def compute(core: dict, resume: dict, extra_skills=None, today=None, evidence=None) -> dict:
    """Computes the 6-bucket ATS Job Match Score, Resume Quality, and ATS Readability with full evidence provenance."""
    extra = [str(s) for s in (extra_skills or []) if str(s).strip()][:30]
    reqs = [dict(r) for r in core.get("requirements") or [] if isinstance(r, dict)]
    raw_kws = [dict(k) for k in core.get("keywords") or [] if isinstance(k, dict) and str(k.get("keyword") or "").strip()]
    kws = [k for k in raw_kws if is_valid_skill_keyword(k["keyword"])]
    if not kws and raw_kws:
        kws = raw_kws
    jd_src = str(core.get("jdText") or "")
    if jd_src:
        for k in kws:
            re_imp = importance_of(k["keyword"], jd_src)
            if re_imp is not None:
                k["importance"] = re_imp
    keywords = [k["keyword"] for k in kws]
    parts = resume_parts(resume)

    # Confirmed intake answers (`evidence`) count as user-confirmed facts; passed-quiz `extra_skills` lift to Contextual (cert-equivalent) if not in work
    intake_text = norm(" ".join(str(e) for e in (evidence or []) if str(e).strip()))
    extra_text = norm(" ".join(extra))
    if extra_text:
        parts["cert"] = f"{parts['cert']} {extra_text}".strip()
    parts["user"] = intake_text
    parts["all"] = " ".join([parts["work"], parts["cert"], parts["edu"], parts["summary"], parts["skills"], parts["learning"], intake_text, extra_text]).strip()

    reqs = check_requirements(reqs, resume, today, intake_text)
    for r in reqs:
        if _st(r) == "missing" and any(has_term(x, norm(r.get("text"))) for x in extra):
            r["status"], r["selfReported"], r["credit"], r["evidenceLevel"] = "partial", True, 0.70, "Contextual"
        r["label"] = LABEL_OF_STATUS[_st(r)]

    # Keyword evidence evaluation & anti-stuffing detection (Phase 4.4)
    missing, listed_only = [], []
    for k in kws:
        raw_w = where_shown(k["keyword"], parts)
        k["where"] = refine_where(k["keyword"], raw_w, parts)
        k["label"] = LABEL_OF_WHERE[k["where"]]
        k["evidenceLevel"] = EVIDENCE_LEVEL_OF_WHERE[k["where"]]

    listed = [k for k in kws if k["where"] in ("skills", "summary", "learning")]
    found_n = sum(1 for k in kws if k["where"])
    repeated_dump = any(
        k["where"] in ("skills", "summary") and len(re.findall(rf"(?<![a-z0-9]){re.escape(norm(k['keyword']))}(?![a-z0-9])", f"{parts['skills']} {parts['summary']}")) >= 6
        for k in kws
    )
    stuffed = (len(listed) >= STUFF_MIN and len(listed) * 2 >= max(1, found_n)) or repeated_dump

    _alt_re = re.compile(r"\b(or|either|any of|one of)\b|\s+/\s+", re.I)
    jd_clauses = [str(r.get("text") or "") for r in reqs] + str(core.get("jdText") or "").splitlines()
    secondary_alts = set()
    satisfied_alts = set()
    for clause in jd_clauses:
        if not clause or not _alt_re.search(clause):
            continue
        cn = norm(clause)
        clause_kws = [k for k in kws if has_term(k["keyword"], cn)]
        if len(clause_kws) >= 2:
            ranked = sorted(clause_kws, key=lambda ck: (WHERE_CREDIT[ck["where"]], int(ck.get("importance") or 3)), reverse=True)
            primary = ranked[0]
            for ck in ranked[1:]:
                secondary_alts.add(norm(ck["keyword"]))
                if primary["where"] in ("work", "context", "cert", "user") and not ck["where"]:
                    satisfied_alts.add(norm(ck["keyword"]))

    req_kw_num = req_kw_den = 0.0
    pref_kw_num = pref_kw_den = 0.0
    term_contextual_hits = 0.0
    term_den = 0.0
    for k in kws:
        imp = max(1, min(5, int(k.get("importance") or 3)))
        kw_norm = norm(k["keyword"])
        if kw_norm in satisfied_alts:
            k["satisfiedAlternative"] = True
        is_vocab_skill = (kw_norm in VOCAB) or bool(terms_in(k["keyword"]))
        is_sec_alt = kw_norm in secondary_alts
        credit = WHERE_CREDIT[k["where"]]
        if stuffed and k["where"] in ("skills", "summary", "learning"):
            credit = STUFFED_CREDIT
        k["credit"] = credit
        if kw_norm in satisfied_alts:
            den_w = num_w = term_den_w = term_hit_w = 0.0
        elif is_sec_alt:
            den_w = 0.15 * imp
            num_w = den_w * credit
            term_den_w = 0.15
            term_hit_w = term_den_w if k["where"] in ("work", "context", "cert", "user") else 0.0
        elif not is_vocab_skill:
            den_w = 0.35 * imp
            num_w = den_w * credit
            term_den_w = 0.25
            term_hit_w = term_den_w if k["where"] in ("work", "context", "cert", "user") else 0.0
        else:
            den_w = float(imp)
            num_w = float(imp) * credit
            term_den_w = 1.0
            term_hit_w = 1.0 if k["where"] in ("work", "context", "cert", "user") else 0.0
        if imp >= 4:
            req_kw_num += num_w
            req_kw_den += den_w
        else:
            pref_kw_num += num_w
            pref_kw_den += den_w
        term_den += term_den_w
        term_contextual_hits += term_hit_w
        if not k["where"] and kw_norm not in satisfied_alts:
            missing.append((imp, k["keyword"]))
        elif k["where"] in ("skills", "summary", "learning"):
            listed_only.append(k["keyword"])

    stuffing = None
    if stuffed:
        stuffing = (f"{len(listed)} job keywords appear only in a list or summary, with no job or project line showing them. "
                    "These skills appear only in a list. Add a bullet showing where you used them to earn full credit.")

    must_reqs = [r for r in reqs if _imp(r) == "must"]
    nice_reqs = [r for r in reqs if _imp(r) == "nice"]

    def _req_credit(r_item) -> float:
        if r_item.get("listedOnly"):
            return STUFFED_CREDIT if stuffed else LISTED_CREDIT
        if "credit" in r_item:
            return float(r_item["credit"])
        return STATUS_CREDIT[_st(r_item)]

    must_req_val = (sum(_req_credit(r) for r in must_reqs) / len(must_reqs)) if must_reqs else None
    nice_req_val = (sum(_req_credit(r) for r in nice_reqs) / len(nice_reqs)) if nice_reqs else None

    total_years = years_in(resume, None, today)
    knockouts, e_vals, e_why = [], [], []
    for r in reqs:
        need = _years_needed(r)
        if not need:
            continue
        terms = terms_in(r.get("text")) or [k for k in keywords if has_term(k, norm(r.get("text")))]
        have = _effective_years(resume, terms or None, need, today)
        if terms and years_in(resume, terms, today) == 0 and need > 1:
            have = round(total_years * 0.5, 1)
        e_vals.append((IMPORTANCE_WEIGHT[_imp(r)], min(1.0, have / need)))
        with_what = f" with {' and '.join(_label(t, str(r.get('text') or '')) for t in terms[:2])}" if terms else ""
        e_why.append(f"About {have:g} years{with_what}; {need}+ asked")
        if _imp(r) == "must":
            st = "pass" if have >= need else "near" if have >= 0.75 * need else "fail"
            knockouts.append({"text": r.get("text", ""), "status": st,
                              "detail": f"About {have:g} years{with_what} in your dated work/projects; the job asks for {need}+."})
    for r in reqs:
        if r.get("knockout") and not _years_needed(r):
            knockouts.append({"text": r.get("text", ""), "status": {"met": "pass", "partial": "near"}.get(_st(r), "fail"), "detail": ""})

    target_role = str(core.get("targetRole") or "").strip()
    jd_text = str(core.get("jdText") or " ".join(r.get("text", "") for r in reqs))
    field = str(core.get("field") or "").strip().lower()
    if not field or field == "other":
        field = infer_field(resume, target_role, jd_text)

    # Independent Score #2 (Resume Quality) and Independent Score #3 (ATS Readability)
    ats_checks = resume_ats_checks(resume, today)
    ats_res = compute_ats_readability(resume, ats_checks, today, field=field)
    rq_res = compute_resume_quality(resume, core.get("issues"), parts, keywords, today=today)
    A, a_why = ats_res["score"], ats_res["reasons"]
    W, w_why = next(p["score"] for p in rq_res["parts"] if p["key"] == "language_consistency"), rq_res["writingReasons"]
    impacts = rq_res["bulletImpacts"]

    # ---------------------------------------------------------------- Generalized 6-Bucket ATS Scoring Model (sum = 1.00)
    lit_mm = literal_mismatches(kws, parts["raw_all"])
    lit_mm_norms = {norm(m["jdPhrase"]) for m in lit_mm}

    # Bucket 1: Job Role & JD Skills Match (32%)
    kw_den = req_kw_den + pref_kw_den
    c7_counted = bool(kws) and term_den > 0
    c7_val = min(1.0, term_contextual_hits / term_den) if c7_counted else 0.0
    active_matched = [k for k in kws if k["where"] in ("work", "context", "cert", "user")]
    if not active_matched and not stuffed:
        active_matched = [k for k in kws if k["where"]]
    lit_ratio = (sum(1 for k in active_matched if norm(k["keyword"]) not in lit_mm_norms) / len(active_matched)) if active_matched else 0.0

    b1_sub = []
    if req_kw_den > 0:
        b1_sub.append((0.55, min(1.0, req_kw_num / req_kw_den)))
    if pref_kw_den > 0:
        b1_sub.append((0.15, min(1.0, pref_kw_num / pref_kw_den)))
    if c7_counted:
        b1_sub.append((0.20, c7_val))
        b1_sub.append((0.10, lit_ratio))
    b1_counted = bool(b1_sub) and kw_den > 0
    b1_val = (sum(w * v for w, v in b1_sub) / sum(w for w, _ in b1_sub)) if b1_counted else 0.0

    # Bucket 2: Experience, Role Fit & Projects (24%)
    ta = title_alignment(resume, target_role, jd_text if target_role else "", today)
    b2_sub = []
    if must_req_val is not None:
        b2_sub.append((0.45, must_req_val))
    if nice_req_val is not None:
        b2_sub.append((0.10, nice_req_val))
    if e_vals:
        b2_sub.append((0.25, sum(w * v for w, v in e_vals) / sum(w for w, _ in e_vals)))
    if ta["counted"]:
        b2_sub.append((0.20, ta["value"]))
    b2_counted = bool(b2_sub)
    b2_val = (sum(w * v for w, v in b2_sub) / sum(w for w, _ in b2_sub)) if b2_counted else 0.0

    # Bucket 3: Structure, Sequence & Template (14%)
    has_job = bool(reqs or kws or e_vals)
    sum_txt = str((resume or {}).get("summary") or "").strip()
    sum_hyg = 0.0 if not sum_txt else (0.45 if OBJECTIVE_FLUFF_RE.search(sum_txt) else 1.0)
    b3_counted = has_job
    b3_val = (0.85 * (ats_res["weightedScore"] / 100.0) + 0.15 * sum_hyg) if b3_counted else 0.0

    # Bucket 4: Language, Grammar & Impact (12%)
    c_len = next(p["score"] for p in rq_res["parts"] if p["key"] == "length_repetition") / 100.0
    c_imp = (rq_res.get("impactScore", 25) / 100.0) if impacts else 0.25
    b4_counted = has_job
    b4_val = (0.60 * (W / 100.0) + 0.25 * c_imp + 0.15 * c_len) if b4_counted else 0.0

    # Bucket 5: Timeline Validation & Credentials (10%)
    tl_info = ats_res["timeline"]
    jd_asks_edu = bool(DEGREE_JD_RE.search(jd_text))
    has_edu = bool((resume or {}).get("education"))
    has_cert = bool((resume or {}).get("certifications"))
    edu_reqs = [r for r in reqs if DEGREE_JD_RE.search(str(r.get("text") or ""))]
    if edu_reqs:
        cred_val = sum(_req_credit(r) for r in edu_reqs) / len(edu_reqs)
    elif jd_asks_edu:
        cred_val = 1.0 if (has_edu or has_cert) else 0.0
    else:
        cred_val = 1.0 if has_edu else (0.75 if has_cert else 0.40)
    b5_counted = has_job
    b5_val = (0.70 * (tl_info["score"] / 100.0) + 0.30 * cred_val) if b5_counted else 0.0

    # Bucket 6: Contact & Role-Specific Online Profile (8%)
    cp_sc, cp_gaps = contact_profile_score(resume, field)
    b6_counted = has_job
    b6_val = (cp_sc / 100.0) if b6_counted else 0.0

    # Relevance Guard: keep unrelated / keyword-stuffed resumes honestly low
    if has_job and (b1_counted or b2_counted):
        eff_b1 = 0.0 if (stuffed and c7_val == 0.0) else b1_val
        eff_b2 = 0.0 if (stuffed and c7_val == 0.0) else b2_val
        core_items = ([(0.32, eff_b1)] if b1_counted else []) + ([(0.24, eff_b2)] if b2_counted else [])
        core_fit = sum(w * v for w, v in core_items) / sum(w for w, _ in core_items)
        if core_fit < 0.35:
            rel_scale = 0.25 + 0.75 * (core_fit / 0.35)
            b3_val *= rel_scale
            b4_val *= rel_scale
            b5_val *= rel_scale
            b6_val *= rel_scale

    jm_raw = {
        "jd_skills": (b1_counted, b1_val),
        "experience_fit": (b2_counted, b2_val),
        "structure_template": (b3_counted, b3_val),
        "language_quality": (b4_counted, b4_val),
        "timeline_credentials": (b5_counted, b5_val),
        "contact_profile": (b6_counted, b6_val),
    }

    # Legacy summary bucket values (`parts`) retained for API compatibility
    req_den = sum(IMPORTANCE_WEIGHT[_imp(r)] for r in reqs)
    R = round(100 * sum(IMPORTANCE_WEIGHT[_imp(r)] * _req_credit(r) for r in reqs) / req_den) if req_den else 0
    K = min(100, round(100 * b1_val)) if b1_counted else 0
    exp_sub = []
    if e_vals:
        exp_sub.append((0.60, sum(w * v for w, v in e_vals) / sum(w for w, _ in e_vals)))
    if ta["counted"]:
        exp_sub.append((0.25, ta["value"]))
    if jd_asks_edu and bool(reqs or kws):
        exp_sub.append((0.15, cred_val))
    E = round(100 * sum(w * v for w, v in exp_sub) / sum(w for w, _ in exp_sub)) if exp_sub else 0
    I = rq_res.get("impactScore", 40) if impacts else 40

    jm_total_w = sum(JOB_MATCH_WEIGHTS[k] for k, (cnt, _) in jm_raw.items() if cnt)
    jm_exact = {k: 100.0 * JOB_MATCH_WEIGHTS[k] / jm_total_w for k, (cnt, _) in jm_raw.items() if cnt} if jm_total_w else {}
    jm_shown = {k: int(v) for k, v in jm_exact.items()}
    for k in sorted(jm_exact, key=lambda q: jm_exact[q] - jm_shown[q], reverse=True)[:max(0, 100 - sum(jm_shown.values()))]:
        jm_shown[k] += 1

    summary_base_w = {
        "keywords": JOB_MATCH_WEIGHTS["jd_skills"] if b1_counted else 0.0,
        "requirements": 0.14 if req_den else 0.0,
        "experience": (0.10 if exp_sub else 0.0) + (JOB_MATCH_WEIGHTS["timeline_credentials"] if has_job else 0.0),
        "impact": 0.05 if has_job else WEIGHTS["impact"],
        "ats": (JOB_MATCH_WEIGHTS["structure_template"] + JOB_MATCH_WEIGHTS["contact_profile"]) if has_job else WEIGHTS["ats"],
        "writing": 0.07 if has_job else WEIGHTS["writing"],
    }
    counted = {
        "requirements": bool(req_den),
        "keywords": bool(kw_den),
        "experience": bool(exp_sub),
        "impact": True,
        "ats": True,
        "writing": True,
    }
    values = {"requirements": R, "keywords": K, "experience": E, "impact": I, "ats": A, "writing": W}
    eff_w = {p: (summary_base_w[p] if summary_base_w[p] > 0 else WEIGHTS[p]) for p in WEIGHTS if counted[p]}
    total_w = sum(eff_w.values())
    exact = {p: 100.0 * eff_w[p] / total_w for p in eff_w}
    shown = {p: int(v) for p, v in exact.items()}
    for p in sorted(exact, key=lambda q: exact[q] - shown[q], reverse=True)[:100 - sum(shown.values())]:
        shown[p] += 1
    if jm_shown:
        overall = round(sum(round(100 * jm_raw[k][1]) * w for k, w in jm_shown.items()) / 100.0)
    else:
        overall = round(sum(values[p] * shown[p] for p in shown) / 100.0)

    # Explanations & audit log
    r_why = ([f"{sum(_st(r) == 'met' for r in must_reqs)} of {len(must_reqs)} must-haves demonstrated"] if must_reqs
             else ["No clear requirement lines in the job, so this part is not counted"])
    gaps = [r.get("text", "")[:70] for r in must_reqs if _st(r) == "missing"]
    if gaps:
        r_why.append("Missing: " + "; ".join(gaps[:2]))

    missing.sort(key=lambda x: (-x[0], x[1]))
    k_why = ([f"{len(kws) - len(missing)} of {len(kws)} job keywords found ({term_contextual_hits} with work/cert context)"] if kw_den
             else ["No skill keywords were found in this job, so this part is not counted"])
    if missing:
        k_why.append("Missing: " + ", ".join(m for _, m in missing[:4]))
    if listed_only:
        k_why.append("Only in your skills list or summary (35% cap): " + ", ".join(listed_only[:4]))
    if stuffing:
        k_why.append(stuffing)

    if not exp_sub:
        e_why.append("The job does not ask for years, title or degree, so this part is not counted")
    elif ta["counted"]:
        e_why.append(ta["why"])
    if tl_info["issues"]:
        e_why = tl_info["issues"][:2] + e_why

    with_num = sum(bullet_facts(b, [])["metric"] for b in parts["bullets"])
    weak = sum(bullet_facts(b, [])["weakStart"] for b in parts["bullets"])
    i_why = [f"{with_num} of {len(impacts)} bullets show a real number"] if impacts else ["No bullet points found"]
    if weak:
        i_why.append(f"{weak} start with a weak phrase like 'Responsible for'")
    if cp_gaps:
        a_why = list(a_why) + cp_gaps[:2]

    why = {"requirements": r_why, "keywords": k_why, "experience": e_why[:3], "impact": i_why, "ats": a_why[:3], "writing": w_why}
    component_log = [
        {
            "component": k,
            "key": k,
            "label": JOB_MATCH_LABELS[k],
            "counted": jm_raw[k][0],
            "unitValue": round(jm_raw[k][1], 4),
            "score": round(100 * jm_raw[k][1]),
            "weight": jm_shown.get(k, 0),
        }
        for k in JOB_MATCH_WEIGHTS
    ]
    band = _band_of(overall)

    return {
        "overall": overall,
        "band": band,
        "field": field,
        "matchLabel": f"Estimated match for this job description ({band})",
        "jobMatch": {
            "score": overall,
            "band": band,
            "label": "Estimated match for this job description",
            "parts": component_log,
        },
        "resumeQuality": {
            "score": rq_res["score"],
            "label": "Resume Quality Score (independent of job)",
            "parts": rq_res["parts"],
        },
        "atsReadability": {
            "score": ats_res["score"],
            "label": "ATS Readability Score (parser compatibility)",
            "parts": ats_res["parts"],
        },
        "parts": [{"key": p, "label": LABELS[p], "score": values[p], "counted": counted[p],
                   "weight": shown.get(p, 0), "why": why[p], "means": MEANS[p][0], "improve": MEANS[p][1]} for p in WEIGHTS],
        "grade": grade(reqs or [{"importance": "must" if int(k.get("importance") or 0) >= 4 else "nice",
                                 "status": {DEMONSTRATED: "met", MENTIONED: "partial"}.get(k.get("label"), "missing")} for k in kws], knockouts),
        "knockouts": knockouts,
        "knockoutNote": KNOCKOUT_NOTE,
        "literalMismatches": lit_mm,
        "requirements": reqs,
        "keywords": kws,
        "stuffing": stuffing,
        "atsChecks": ats_checks,
        "bulletImpact": impacts,
        "years": total_years,
        "componentLog": component_log,
    }


# ---------------------------------------------------------------- learning plan: points calculated by re-scoring
def learning_gains(plan, core: dict, resume: dict, base: int, today=None, extra=None, evidence=None) -> list:
    out = []
    reqs = core.get("requirements") or []
    for p in plan or []:
        if not isinstance(p, dict) or not str(p.get("skill") or "").strip():
            continue
        p = dict(p)
        skill = str(p["skill"])
        what_if = {**core, "requirements": [dict(r) for r in reqs]}
        for r in what_if["requirements"]:
            if has_term(skill, norm(r.get("text"))) or norm(skill) in norm(r.get("text")):
                r["status"] = "met"
        tweaked = dict(resume or {})
        tweaked["skills"] = list((resume or {}).get("skills") or []) + [{"category": "Learned", "items": [skill]}]
        exp = [dict(e) for e in (resume or {}).get("experience") or [] if isinstance(e, dict)]
        bullet = f"Implemented {skill} across production services for daily users"
        if exp:
            exp[0] = {**exp[0], "bullets": list(exp[0].get("bullets") or []) + [bullet]}
            tweaked["experience"] = exp
        else:
            projs = [dict(pr) for pr in (resume or {}).get("projects") or [] if isinstance(pr, dict)]
            if projs:
                projs[0] = {**projs[0], "bullets": list(projs[0].get("bullets") or []) + [bullet]}
                tweaked["projects"] = projs
        gain = max(0, compute(what_if, tweaked, extra, today, evidence)["overall"] - base)
        p.update({"gain": gain, "gainSource": "calculated"})
        out.append(p)
    rank = {"must": 0, "should": 1, "nice": 2}
    out.sort(key=lambda x: (rank.get(str(x.get("priority")), 1), -x["gain"], x["skill"].lower()))
    return out


def plan_skill_count(days: int) -> int:
    return max(1, min(int(days or 1), MAX_PLAN_SKILLS))


def priority_of(importance) -> str:
    try:
        imp = int(importance)
    except (TypeError, ValueError):
        imp = 3
    return "must" if imp >= 4 else "should" if imp == 3 else "nice"


def course_links(skill: str) -> list:
    """Legacy search links kept for backward-compatible learningPlan tests; Studio UI uses verified catalog.py instead."""
    import urllib.parse
    q = urllib.parse.quote_plus(str(skill or "").strip()[:80])
    return [
        {"label": "Udemy courses", "kind": "udemy", "url": f"https://www.udemy.com/courses/search/?q={q}"},
        {"label": "Free videos (YouTube)", "kind": "free", "url": f"https://www.youtube.com/results?search_query={q}+tutorial+for+beginners"},
        {"label": "Free courses (web search)", "kind": "free", "url": f"https://www.google.com/search?q=free+{q}+course"},
    ]


def interview_links(role: str, skills: list) -> list:
    import urllib.parse
    q = lambda s: urllib.parse.quote_plus(str(s).strip()[:80])  # noqa: E731
    role = (str(role or "").strip() or "job")[:80]
    out = [
        {"label": f"{role}: interview questions (videos)", "kind": "free", "url": f"https://www.youtube.com/results?search_query={q(role)}+interview+questions+and+answers"},
        {"label": f"{role}: mock interview (videos)", "kind": "free", "url": f"https://www.youtube.com/results?search_query={q(role)}+mock+interview"},
        {"label": "Interview skills courses on Udemy", "kind": "udemy", "url": f"https://www.udemy.com/courses/search/?q={q(role + ' interview preparation')}"},
        {"label": "HR and behavioural questions (videos)", "kind": "free", "url": "https://www.youtube.com/results?search_query=hr+interview+questions+for+freshers"},
    ]
    for s in skills or []:
        out.append({"label": f"{s}: interview questions (videos)", "kind": "free", "url": f"https://www.youtube.com/results?search_query={q(s)}+interview+questions"})
    return out


def gap_skills(keywords: list) -> list:
    gaps = [k for k in keywords or [] if k.get("label") != DEMONSTRATED and str(k.get("keyword") or "").strip()]
    gaps.sort(key=lambda k: (-int(k.get("importance") or 0), k.get("label") != NOT_FOUND, k["keyword"].lower()))
    return gaps


def radar_from_labels(keywords: list, top: int = 8) -> list:
    ranked = sorted((k for k in keywords or [] if k.get("label")), key=lambda k: (-int(k.get("importance") or 0), k["keyword"].lower()))
    return [{"area": k["keyword"], "you": LABEL_CREDIT[k["label"]], "job": 100, "label": k["label"]} for k in ranked[:top]]


_BLANK = re.compile(r"\[[^\]]{0,40}\]")


def finish_prose(text, years=None, name: str = "") -> str:
    s = str(text or "")
    if name:
        s = re.sub(r"\[(?:your |full |candidate(?:'s)? )?name\]", name, s, flags=re.I)
    if years and years >= 1:
        s = re.sub(r"\[\s*(?:x|n|#|number)\s*\]\+?\s*(years?|yrs?)", f"{int(years)} \\1", s, flags=re.I)
    paras = []
    for para in s.split("\n"):
        kept = [x for x in re.split(r"(?<=[.!?])\s+", para) if not _BLANK.search(x)]
        paras.append(" ".join(kept))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(paras)).strip()
