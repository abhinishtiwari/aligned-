"""Fact check for AI-written text. Nothing may be added that the resume does not already show.

- numbers not in the resume become a blank [X] (in edits) - cover letters drop such sentences later (scoring.finish_prose)
- leadership words (led, managed, mentored...) are softened unless the same job already shows them
- skills the resume does not show are removed from skill lists and flagged in other edits
- 'expert', and seniority words in the title, need proof in the resume
- edits that change nothing, repeat the same line, or point at a line that does not exist are dropped
- at most one in three edits may contain a blank
"""
from __future__ import annotations

import difflib
import re

import scoring
from textutil import clean, norm

NUM_RE = re.compile(r"(?<![A-Za-z0-9.,])(\d+(?:[.,]\d+)*)(?:(\s?(?:k|m|mn|b|bn|x|thousand|million|billion|lakhs?|crores?|cr))\b|(?![A-Za-z]))", re.I)
MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9,
        "lakh": 1e5, "lakhs": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7, "x": 1}
WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
            "twelve": 12, "dozen": 12, "hundred": 100}
LEAD_RE = re.compile(r"\b(led|leading|spearheaded|managed|managing|headed|directed|owned|oversaw|supervised|mentored|mentoring)\b", re.I)
LEAD_ROOT = {"led": "lead", "leading": "lead", "spearheaded": "lead", "managed": "manage", "managing": "manage",
             "headed": "lead", "directed": "lead", "owned": "own", "oversaw": "manage", "supervised": "manage",
             "mentored": "mentor", "mentoring": "mentor"}
LEAD_PROOF_RE = re.compile(r"\b(team lead|tech lead|technical lead|lead (engineer|developer)|manager|mentor(ed|ing)?|led|managed|owned)\b", re.I)
HELPER_RE = re.compile(r"\b(help(ed|ing)?|assist(ed|ing)?|support(ed|ing)?|contribut(ed|ing)|as part of|involved in|worked with the)\b", re.I)
SENIOR_RE = re.compile(r"\b(senior|sr|lead|principal|staff|head|manager|director|chief|vp|architect)\b", re.I)
SECTIONS = ("summary", "title", "skills", "experience", "projects", "certifications", "achievements")


def _value(raw: str, suffix: str):
    s = raw
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", s) or re.fullmatch(r"\d{1,2}(,\d{2})+,\d{3}", s):
        s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    try:
        return round(float(s) * MULT.get(suffix.strip().lower(), 1), 6)
    except ValueError:
        return None


def _numbers(text: str) -> set:
    out = set()
    for m in NUM_RE.finditer(text or ""):
        v = _value(m.group(1), m.group(2) or "")
        if v is not None:
            out.add(v)
            out.add(_value(m.group(1), ""))
    out |= {float(WORD_NUM[w]) for w in re.findall(r"[a-z]+", (text or "").lower()) if w in WORD_NUM}
    return out


def _lead_roots(text: str) -> set:
    roots = {LEAD_ROOT[m.group(1).lower()] for m in LEAD_RE.finditer(text or "")}
    if LEAD_PROOF_RE.search(text or ""):
        roots |= {"lead", "mentor"} if re.search(r"lead|led", text or "", re.I) else {"mentor"}
        if re.search(r"manag", text or "", re.I):
            roots.add("manage")
    return roots


class Check:
    def __init__(self, source: str):
        self.src = source or ""
        self.src_norm = norm(self.src)
        self.nums = _numbers(self.src)
        self.roots = _lead_roots(self.src)
        self.senior = {w.lower() for w in SENIOR_RE.findall(self.src)}
        self.expert_ok = bool(re.search(r"\bexpert", self.src, re.I))
        self.fixes = {"numbers": 0, "leadership": 0, "skillsKeptOut": [], "dropped": 0, "wordsReplaced": 0}

    def numbers(self, s: str) -> str:
        parts = re.split(r"(\[[^\]]*\])", s)

        def repl(m):
            v = _value(m.group(1), m.group(2) or "")
            if v is None or v in self.nums:
                return m.group(0)
            self.fixes["numbers"] += 1
            return "[X]" + ("x" if (m.group(2) or "").strip().lower() == "x" else "")

        for i in range(0, len(parts), 2):
            parts[i] = NUM_RE.sub(repl, parts[i])
        return "".join(parts)

    def leadership(self, s: str, allowed: set) -> str:
        def repl(m):
            w = m.group(1)
            if LEAD_ROOT[w.lower()] in allowed:
                return w
            self.fixes["leadership"] += 1
            new = ("supporting" if w.lower().endswith("ing") else "supported") if LEAD_ROOT[w.lower()] == "mentor" else \
                  ("contributing to" if w.lower().endswith("ing") else "contributed to")
            return new[:1].upper() + new[1:] if w[:1].isupper() else new
        return LEAD_RE.sub(repl, s)

    def expert(self, s: str) -> str:
        if self.expert_ok:
            return s
        def repl(m):
            self.fixes["leadership"] += 1
            w = "skilled" if m.group(1) else "experienced"
            return (w[:1].upper() + w[1:] if m.group(0)[:1].isupper() else w) + (m.group(1) or "")
        return re.sub(r"\bexpert(?:-level)?(\s+(?:in|at|with))?\b", repl, s, flags=re.I)

    def prose(self, s) -> str:
        """Cover letter and answer tips: same number/leadership/expert rules against the whole resume."""
        out = self.expert(self.leadership(self.numbers(clean(s)), self.roots))
        out, n = scoring.swap_cliches(out)
        self.fixes["wordsReplaced"] += n
        return out

    def skill_list(self, text: str) -> list:
        kept = []
        for raw in re.split(r"[,;|\n]", text or ""):
            item = (raw.split(":", 1)[1] if ":" in raw else raw).strip(" .-•\t")
            if not item:
                continue
            if scoring.proves(item, self.src_norm) or norm(item) in self.src_norm.replace(" ", "") or \
                    norm(item).replace(" ", "") in self.src_norm.replace(" ", ""):
                if item.lower() not in (k.lower() for k in kept):
                    kept.append(item)
            else:
                self.fixes["skillsKeptOut"].append(item)
        return kept

    def new_skills(self, text: str, missing: list) -> list:
        t = norm(text)
        return [k for k in missing if scoring.has_term(k, t) and not scoring.has_term(k, self.src_norm)]


def similarity_ratio(a: str, b: str) -> float:
    x, y = norm(a).split(), norm(b).split()
    if not x and not y:
        return 1.0
    if not x or not y:
        return 0.0
    if x == y or sorted(x) == sorted(y):
        return 1.0
    return difflib.SequenceMatcher(None, x, y).ratio()


def _same(a: str, b: str, threshold: float = 0.85) -> bool:
    # A suggestion keeping > 85% of the original words in order (or identical bag of words) is an echo, not an upgrade
    return similarity_ratio(a, b) > threshold


_SAFE_ACRONYMS = {
    "csv", "json", "xml", "yaml", "toml", "rest", "restful", "http", "https", "api", "apis", "ui", "ux", "url", "urls",
    "cli", "sdk", "dom", "pdf", "kpi", "kpis", "sla", "sop", "sops", "roi", "crud", "jwt", "sso", "mvc", "mvvm", "orm",
    "ai", "ml", "dl", "nlp", "llm", "llms", "genai", "rag", "etl", "elt", "sql", "nosql", "crm", "erp", "saas", "b2b", "b2c",
    "mis", "bi", "ci", "cd", "qa", "uat", "seo", "sem", "ga4", "gst", "rpa", "mdm", "html", "html5", "css", "css3",
    "js", "ts", "ssr", "csr", "spa", "pwa", "wcag", "cwv", "lcp", "cls", "inp", "oop", "oops", "rbac", "oauth", "cors",
    "websocket", "websockets", "tdd", "bdd", "vba", "e.g", "i.e", "vs",
    "gaap", "ifrs", "hipaa", "gdpr", "ehr", "emr", "icd", "cpt", "soap", "lms", "stem", "iep", "ctr", "cpc", "roas",
    "cac", "ltv", "arr", "mrr", "ebitda", "dcf", "p&l", "fp&a", "sap", "scm", "fmcg", "tat", "otif", "fifo", "hris",
    "ats", "okr", "okrs", "figma", "b.ed", "ctet", "rn", "bls", "acls", "sfdc", "ppc", "smm", "dax", "ms", "p&l",
}
_COMMON_CAP_WORDS = {
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
    "monday", "tuesday", "wednesday", "thursday", "friday", "indian", "india", "english",
}


def verify_rewrite_quality(before: str, after: str, source_text: str, *, allow_grammar_close: bool = False) -> tuple[bool, str]:
    """Enforces Phase 5.4 hard code gates on every suggested bullet rewrite:
    1. Similarity gate: rejects light rewords / echoes (> 0.85 similarity) unless grammar fix.
    2. Unsupported skill gate: rejects any known skill/tool in `after` that is absent from `source_text`.
    3. Proper-noun / company gate: rejects any capitalized proper noun / company in `after` absent from `source_text`.
    4. Evidence preservation gate: rejects rewrites that drop a verified skill or real metric present in `before`.
    """
    if not after or not after.strip():
        return False, "empty"
    if norm(before) == norm(after):
        return False, "identical"
    if not allow_grammar_close and _same(before, after, 0.85):
        return False, "too_similar"

    src_norm = scoring.norm(source_text)
    after_norm = scoring.norm(after)
    before_norm = scoring.norm(before)

    # Gate 2: No unsupported skills/tools introduced into the bullet
    for sk in scoring.terms_in(after):
        if not scoring.proves(sk, src_norm):
            return False, f"unsupported_skill:{sk}"

    # Gate 3: Every proper noun / capitalized entity outside [placeholders] and sentence start must exist in source
    stripped = re.sub(r"\[[^\]]*\]", " ", after)
    proven_alias_words = set(src_norm.split())
    for sk in scoring.terms_in(source_text):
        for al in scoring.aliases(sk):
            proven_alias_words.update(al.split())
    src_low = source_text.lower()
    for cert_k, cert_skills in scoring.CERT_SKILLS.items():
        if cert_k in src_low:
            for cs_k in cert_skills:
                for al in scoring.aliases(cs_k):
                    proven_alias_words.update(al.split())
    squashed_src = re.sub(r"[^a-z0-9]", "", src_low)
    # Split into sentences and inspect non-initial capitalized tokens
    for sent in re.split(r"(?<=[.!?])\s+", stripped.strip()):
        tokens = re.findall(r"[A-Za-z][A-Za-z0-9.+#/-]*", sent)
        for idx, tok in enumerate(tokens):
            sub_toks = [tok] + ([p for p in re.split(r"[/-]", tok) if p] if ("/" in tok or "-" in tok) else [])
            for st_idx, candidate_tok in enumerate(sub_toks):
                clean_tok = candidate_tok.strip(".,;:()")
                if not clean_tok or len(clean_tok) < 2:
                    continue
                low = clean_tok.lower()
                if idx == 0 and st_idx == 0 and (low in scoring.STRONG_VERBS or low in scoring._GENERIC or not clean_tok.isupper()):
                    continue
                if not any(ch.isupper() for ch in clean_tok):
                    continue
                if low in _SAFE_ACRONYMS or low in _COMMON_CAP_WORDS or low in scoring.STRONG_VERBS:
                    continue
                tok_norm_words = set(scoring.norm(clean_tok).split())
                if tok_norm_words and tok_norm_words <= proven_alias_words:
                    continue
                sq = re.sub(r"[^a-z0-9]", "", low)
                if len(sq) >= 4 and sq in squashed_src:
                    continue
                if re.search(rf"(?<![a-z0-9]){re.escape(low)}(?![a-z0-9])", source_text.lower()):
                    continue
                if st_idx == 0 and ("/" in tok or "-" in tok) and len(sub_toks) > 2:
                    continue  # all sub-parts will be verified individually in remaining iterations
                return False, f"invented_proper_noun:{clean_tok}"

    # Gate 4: Never lower the evidence level of any skill or drop a real metric from `before`
    for sk in scoring.terms_in(before):
        if scoring.proves(sk, before_norm) and not scoring.proves(sk, after_norm):
            return False, f"dropped_skill:{sk}"
    if scoring.bullet_facts(before, [])["metric"] and not scoring.bullet_facts(after, [])["metric"]:
        return False, "dropped_metric"

    return True, "ok"


def line_at(resume: dict, sec: str, ii: int, bi: int):
    try:
        if sec in ("summary", "title"):
            return str(resume.get(sec) or "")
        if sec == "skills":
            return ", ".join(resume["skills"][ii]["items"])
        if sec in ("experience", "projects"):
            return str(resume[sec][ii]["bullets"][bi])
        if sec in ("certifications", "achievements"):
            return str(resume[sec][ii])
    except (KeyError, IndexError, TypeError):
        return None
    return None


def _find(resume: dict, sec: str, before: str):
    """(itemIndex, bulletIndex) of the line whose text equals `before`."""
    nb = norm(before)
    if sec in ("experience", "projects"):
        for i, it in enumerate(resume.get(sec) or []):
            for j, b in enumerate((it or {}).get("bullets") or []):
                if norm(b) == nb:
                    return i, j
    elif sec == "skills":
        for i, g in enumerate(resume.get("skills") or []):
            if norm(", ".join((g or {}).get("items") or [])) == nb:
                return i, -1
    elif sec in ("certifications", "achievements"):
        for i, x in enumerate(resume.get(sec) or []):
            if norm(x) == nb:
                return i, -1
    return None


def check_edits(source: str, data: dict) -> dict:
    """Pins every suggestion to a real resume line, applies the rules, and keeps at most one per line."""
    chk = Check(source)
    resume = data.get("resume") if isinstance(data.get("resume"), dict) else {}
    missing = [k.get("keyword") for k in data.get("keywords") or [] if isinstance(k, dict) and not k.get("where")]
    raw = [s for s in data.get("suggestions") or [] if isinstance(s, dict)]
    kept, slots = [], set()
    for s in raw:
        sec = str(s.get("section") or "").lower().strip()
        if sec not in SECTIONS:
            continue
        before, after = clean(s.get("before")).strip(), clean(s.get("after")).strip()
        ii, bi = _int(s.get("itemIndex")), _int(s.get("bulletIndex"))
        if sec in ("summary", "title"):
            ii = bi = -1
        actual = line_at(resume, sec, ii, bi)
        if actual is None or (sec not in ("summary", "title") and norm(actual) != norm(before)):
            found = _find(resume, sec, before)
            if not found:
                continue
            ii, bi = found
            actual = line_at(resume, sec, ii, bi)
        before = actual or ""
        if sec == "title" and {w.lower() for w in SENIOR_RE.findall(after)} - chk.senior:
            continue  # would add "Senior", "Lead"... that the resume does not show
        if sec == "skills":
            items = chk.skill_list(after)
            if len(items) < 0.6 * len([x for x in before.split(",") if x.strip()]):
                continue
            after = ", ".join(items)
        else:
            after = chk.numbers(after)
            if sec in ("experience", "projects"):
                job = resume[sec][ii]
                context = " ".join([str(job.get("role") or ""), str(job.get("name") or "")] + [str(b) for b in job.get("bullets") or []])
                allowed = _lead_roots(before) | _lead_roots(context)
            else:
                allowed = chk.roots if sec == "summary" else _lead_roots(before)
            after = chk.expert(chk.leadership(after, allowed))
            after, n = scoring.swap_cliches(after)
            chk.fixes["wordsReplaced"] += n
        slot = f"{sec}:{ii}:{bi}"
        is_gram = str(s.get("type")).lower() == "grammar"
        if not after or slot in slots:
            continue
        if sec in ("experience", "projects"):
            ok_q, _ = verify_rewrite_quality(before, after, source, allow_grammar_close=is_gram)
            if not ok_q:
                continue
        elif (_same(before, after) and not is_gram) or norm(after) == norm(before):
            continue
        item = {"id": f"s{len(kept) + 1}", "slot": slot, "section": sec, "itemIndex": ii, "bulletIndex": bi,
                "type": clean(s.get("type")).strip()[:20] or "Clarity", "before": before, "after": after,
                "reason": clean(s.get("reason")).strip()[:300]}
        if sec != "skills":
            warn = []
            extra = chk.new_skills(after, missing)
            if extra:
                warn.append(f"Mentions {', '.join(extra[:3])}, which your resume does not show yet. Apply only if it is true.")
            if HELPER_RE.search(before) and not HELPER_RE.search(after):
                warn.append("Your line says you helped. Apply only if you did this work yourself; otherwise keep 'Helped'.")
            if warn:
                item["warning"] = " ".join(warn)
        slots.add(slot)
        kept.append(item)
    # at most one in three edits may ask the user to fill in a blank
    budget, used, final = max(1, -(-len(kept) // 3)), 0, []
    for s in kept:
        if "[" in s["after"] and "[" not in s["before"]:
            used += 1
            if used > budget:
                continue
        final.append(s)
    for i, s in enumerate(final, 1):
        s["id"] = f"s{i}"
    chk.fixes["dropped"] = len(raw) - len(final)
    chk.fixes["skillsKeptOut"] = list(dict.fromkeys(chk.fixes["skillsKeptOut"]))[:20]
    data["suggestions"] = final
    data["coverLetter"] = chk.prose(data.get("coverLetter"))
    for q in data.get("interview") or []:
        if isinstance(q, dict):
            q["tip"] = chk.prose(q.get("tip"))
    data["factCheck"] = chk.fixes
    return data


def _int(v, default=-1) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default
