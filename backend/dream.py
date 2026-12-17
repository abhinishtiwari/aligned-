"""Dream CV: a NEW resume written for one job from the confirmed profile only, plus an analysis of the current resume
(spelling, grammar, structure, unclear lines, summary, missing skills) and ideas (certifications, projects, skills to learn).
The AI writes; this module checks every answer in code before anyone sees it:
- names, employers, dates, education and certificates are copied from the profile by code, never by the AI;
- every rewritten bullet must point at a real original bullet, and numbers, leadership words and "expert" that the
  facts do not support are removed (truth.Check), so nothing about the person is invented;
- skills are kept only when the facts show them; job titles never add seniority the profile does not show;
- an issue in the current resume must quote words that are really there."""
from __future__ import annotations

import copy
import dataclasses
import re
import secrets
import time
import urllib.parse

import pipeline
import prompts
import scoring
import truth
from ai import Gemini, Usage
from errors import AIError, ApiError
from textutil import clean, norm, one_line

PARTS = ("all", "title", "summary", "skills", "experience", "research", "guide")
SENIOR_RE = re.compile(r"\b(senior|sr\.?|lead|manager|head|principal|director|chief|vp|architect)\b", re.I)
KIND_LABEL = {"spelling": "Spelling", "grammar": "Grammar", "structure": "Sentence structure", "unclear": "Unclear description",
              "weak_summary": "Weak summary", "missing_summary": "Missing summary", "missing_skill": "Missing skill"}
BUSY = "The AI is busy right now. Please try again in a minute."


def _id() -> str:
    return secrets.token_hex(4)


def _ask(settings, purpose: str, body: str, system: str, schema_fn, temperature: float, timeout: float = 120, fake: str = "dream") -> dict:
    usage, deadline, status = Usage(), time.time() + timeout, "failed"
    try:
        if settings.fake_ai:
            ai = pipeline._fake(fake)
        else:
            gem = Gemini(settings)
            cfg = {"temperature": temperature, "responseMimeType": "application/json", "responseSchema": schema_fn(True)}
            try:
                ai = gem.generate(purpose, [{"text": body}], cfg, usage, deadline, system=system, want_json=True, timeout_cap=timeout)[1]
            except AIError as e:
                if e.http_status != 400:
                    raise
                cfg["responseSchema"] = schema_fn(False)    # some models reject enum schemas
                ai = gem.generate(purpose, [{"text": body}], cfg, usage, deadline, system=system, want_json=True, timeout_cap=timeout)[1]
        status = "ok"
        return ai if isinstance(ai, dict) else {}
    except AIError as e:
        raise ApiError(502, BUSY, "ai") from e
    finally:
        usage.write(settings.log_dir, status, settings.usd_inr)


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _int(v, default=-1) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- the facts
class Facts:
    """The confirmed profile (+ the user's own words in the Dream CV, + skills they proved) as the source of truth."""

    def __init__(self, data: dict, edits: dict | None = None, current: dict | None = None):
        self.data = data
        self.resume = pipeline.tidy_resume(data.get("resume"))
        self.answers = "\n".join(f"{a.get('question', '')} {a.get('answer', '')}" for a in data.get("confirmed") or [] if isinstance(a, dict))
        self.extra = [one_line(x, 60) for x in (edits or {}).get("extraSkills") or [] if isinstance(x, str)]
        self.original_text = pipeline.resume_as_text(self.resume)
        own = pipeline.resume_as_text(pipeline.tidy_resume(current)) if isinstance(current, dict) else ""
        self.source = "\n".join([self.original_text, self.answers, ", ".join(self.extra), own])
        self.check = truth.Check(self.source)
        self.years = float(scoring.years_in(self.resume) or 0.0)
        orig_sum = str(self.resume.get("summary") or "")
        m_yr = re.search(r"\b(?:over\s+|more\s+than\s+|nearly\s+)?(\d{1,2})\+?\s*(?:years?|yrs?)\s+of\s+experience\b", orig_sum, re.I)
        self.verified_years_int = int(self.years) if self.years >= 1.5 else (int(m_yr.group(1)) if m_yr else 0)
        if self.verified_years_int >= 1:
            self.check.nums.add(float(self.verified_years_int))
            self.check.nums.add(float(round(self.years)))
        core_d = data.get("core") or {}
        exc_jd = str(data.get("jobExcerpt") or "")
        core_jd = str(core_d.get("jdText") or "")
        self.full_jd = core_jd if len(core_jd) > len(exc_jd) else exc_jd
        raw_kws = data.get("keywords") or core_d.get("keywords") or (scoring.job_keywords(self.full_jd) if self.full_jd else [])
        self.keywords = sorted(
            [k for k in raw_kws if isinstance(k, dict) and k.get("keyword")],
            key=lambda x: -(int(x.get("importance") or 3)),
        )
        raw_reqs = data.get("requirements") or core_d.get("requirements") or (scoring.job_requirement_lines(self.full_jd) if self.full_jd else [])
        self.requirements = [r for r in raw_reqs if isinstance(r, dict) and r.get("text")]
        self.job_text = norm(" ".join([self.full_jd, " ".join(k["keyword"] for k in self.keywords),
                                       " ".join(str(p.get("skill") or "") for p in data.get("learningPlan") or [])]))

    def skills_text(self) -> str:
        lines = []
        cert_blob = " ".join(str(c or "") for c in (self.resume.get("certifications") or [])).lower()
        cert_implied = []
        for pat_k, implied in scoring.CERT_SKILLS.items():
            if pat_k in cert_blob:
                cert_implied.extend(implied)
        aug_norm = norm(self.source + " " + " ".join(cert_implied))
        for k in self.keywords[:30]:
            kw = k["keyword"]
            lbl = k.get("label") or ("Demonstrated" if scoring.proves(kw, aug_norm) else "Not found")
            lines.append(f"- {kw} (importance {k.get('importance', 3)}): {lbl}")
        mismatches = scoring.literal_mismatches(
            [{"keyword": k["keyword"], "where": "work" if scoring.proves(k["keyword"], self.check.src_norm) else ""} for k in self.keywords[:30]],
            self.source,
        )
        if mismatches:
            lines.append("\nDETERMINISTIC SYNONYM & COMPOUND PHRASE HINTS (candidate proves these — mirror exact JD phrasing cleanly):")
            for m in mismatches[:12]:
                lines.append(f"- Mirror exact JD phrase '{m['jdPhrase']}' alongside candidate's '{m['resumeVariant']}'")
        if cert_implied:
            lines.append(f"\nCERTIFICATE-BACKED SKILLS (from held certifications): {', '.join(list(dict.fromkeys(cert_implied))[:10])}")
        audit = self.bullet_audit_text()
        if audit:
            lines.append("\nBULLET-BY-BULLET UPGRADE TARGETS (upgrade every flagged line deeply without inventing facts):\n" + audit)
        return "\n".join(lines)

    def bullet_audit_text(self) -> str:
        kw_names = [k["keyword"] for k in self.keywords]
        out = []
        for sec, prefix in (("experience", "exp"), ("projects", "proj")):
            for i, it in enumerate(self.resume.get(sec) or []):
                for j, b in enumerate(it.get("bullets") or []):
                    bs = str(b or "").strip()
                    if not bs:
                        continue
                    bf = scoring.bullet_facts(bs, kw_names)
                    reasons = []
                    if bf["weakStart"]:
                        reasons.append("weak/passive opening verb -> replace with honest strong action verb")
                    if scoring.swap_cliches(bs)[1]:
                        reasons.append("cliche wording -> replace with concrete technical/business wording")
                    bn = norm(bs)
                    for m in scoring.literal_mismatches(
                        [{"keyword": k["keyword"], "where": "work" if scoring.proves(k["keyword"], bn) else ""} for k in self.keywords[:20]],
                        bs,
                    ):
                        reasons.append(f"mirror exact JD phrase '{m['jdPhrase']}' for '{m['resumeVariant']}'")
                    if len(bs.split()) < 8 or not bf["scope"]:
                        reasons.append("expand scope & concrete deliverable cleanly using profile facts")
                    matched_req = _match_supported_req(bs, self)
                    if matched_req and matched_req != "Clarity & measurable impact":
                        reasons.append(f"align toward JD requirement '{one_line(matched_req, 80)}'")
                    if reasons:
                        out.append(f"- {prefix}[{i}].bullets[{j}]: {'; '.join(reasons[:4])}")
        return "\n".join(out[:18])

    def reqs_text(self) -> str:
        return "\n".join(f"- [{r.get('importance', 'must').upper()}] ({r.get('status', 'missing')}): {r['text']}" for r in self.requirements[:25])

    def prompt(self, part: str, profile: dict, avoid: str = "") -> str:
        prof = pipeline.profile_for_ai(profile, keep_name=False)
        import json
        yrs = scoring.years_in(self.resume)
        return prompts.dream_prompt(part, json.dumps(prof, ensure_ascii=False), self.data.get("targetRole") or "", self.data.get("company") or "",
                                    self.full_jd, self.skills_text(), avoid, self.reqs_text(), years=yrs)

    def safe(self, text: str, limit: int = 600, own: str | None = None) -> str:
        """Rewritten text with every unsupported number, leadership word and 'expert' taken out.
        A number must come with the same word as in the facts ("12 client pages" does not allow "12 engineers").
        own: the original line this text rewrites; then only that line's numbers may be used."""
        c = self.check
        out = c.expert(c.leadership(c.numbers(clean(text)), c.roots))
        out = _pin_numbers(
            out,
            own if own is not None else self.source,
            one_line=own is not None,
            allowed_years=self.verified_years_int if own is None else 0,
        )
        out, _ = scoring.swap_cliches(out)
        return re.sub(r"\s+", " ", out).strip()[:limit]


_NUM_WORD = re.compile(r"(?<![\w\[])(\d[\d,.]*\+?(?:\s?%)?)(\s+[A-Za-z][\w-]*)?")


def _pin_numbers(text: str, source: str, one_line: bool = False, allowed_years: int = 0) -> str:
    src = norm(source)

    def repl(m):
        num, word = m.group(1).strip(), (m.group(2) or "").strip()
        n = norm(num.rstrip("+"))
        if not n:
            return m.group(0)
        if word and (norm(f"{num.rstrip('+')} {word}") in src or norm(f"{num} {word}") in src):
            return m.group(0)
        if allowed_years >= 1 and word and re.match(r"^(?:years?|yrs?)\b", word, re.I) and n.isdigit():
            if abs(int(n) - allowed_years) <= 1:
                return m.group(0)
        found = re.search(rf"(?<![\d]){re.escape(n)}(?![\d])", src)
        if found and (not word or one_line):
            return m.group(0)        # rewriting one line: its own numbers may be worded differently
        return "[X]" + (" " + word if word else "")

    return _NUM_WORD.sub(repl, text)


# ---------------------------------------------------------------- cleaning each kind of answer


_GENERIC_ROLE = {"developer", "engineer", "specialist", "professional", "junior", "associate", "executive", "ii", "i", "trainee", "intern"}


def _role_core(t: str) -> frozenset:
    words = re.findall(r"[a-z0-9+#]+", str(t or "").lower().replace("-", "").replace("front end", "frontend").replace("back end", "backend"))
    return frozenset(w for w in words if w not in _GENERIC_ROLE) or frozenset(words)


def clean_roles(ai: dict, f: Facts) -> list:
    """The top 3 roles from the CV, each with a reason; no synonyms twice (Frontend Developer = Frontend Engineer)."""
    seniority_ok = {w.lower().rstrip(".") for w in SENIOR_RE.findall(f.source)}
    raw = [x for x in _list(ai.get("roleOptions")) if isinstance(x, dict)] or [{"title": t, "reason": ""} for t in _list(ai.get("titleOptions"))]
    out, cores = [], []
    for x in raw:
        t = one_line(x.get("title"), 80).strip(" .")
        if len(t) < 3 or [w for w in SENIOR_RE.findall(t) if w.lower().rstrip(".") not in seniority_ok]:
            continue
        core = _role_core(t)
        if core in cores:
            continue
        cores.append(core)
        out.append({"title": t, "reason": one_line(x.get("reason"), 200)})
    return out[:3]


_PRAISE = re.compile(r"\b(passionate|dynamic|results[- ]driven|highly[- ]skilled|highly|proven|seasoned|dedicated|motivated|hard[- ]working|"
                     r"detail[- ]oriented|innovative|enthusiastic|self[- ]starter)\b\s*", re.I)


def _fallback_summary(f: Facts) -> str:
    """Deterministic, zero-fabrication 2-sentence ATS summary synthesized solely from confirmed profile facts & matched JD skills."""
    r = f.resume
    yrs = scoring.years_in(r)
    exp = [e for e in (r.get("experience") or []) if isinstance(e, dict) and str(e.get("role") or "").strip()]
    role_str = one_line(r.get("title"), 80)
    if not role_str or scoring.PLACEHOLDER_TOKEN_RE.match(role_str) or len(role_str.split()) == 1 and role_str.lower() in ("executive", "associate", "fresher", "intern"):
        role_str = one_line(exp[0].get("role"), 80) if exp else one_line(f.data.get("targetRole"), 80) or "Professional"
    # Use verified JD-matching terms proved in profile (work/projects/skills/certs), repairing deterministic typos first
    cert_blob = " ".join(str(c or "") for c in (r.get("certifications") or [])).lower()
    cert_implied = [sk for pat_k, lst in scoring.CERT_SKILLS.items() if pat_k in cert_blob for sk in lst]
    aug_norm = norm(_clean_text_mechanics(f.check.src) + " " + " ".join(cert_implied))
    proven_kws = []
    for k in f.keywords:
        kw = k["keyword"]
        if scoring.proves(kw, aug_norm) and kw.lower() not in (x.lower() for x in proven_kws):
            proven_kws.append(kw)
        if len(proven_kws) >= 5:
            break
    if not proven_kws:
        for g in r.get("skills") or []:
            for x in g.get("items") or []:
                xs = one_line(x, 40)
                if xs and not scoring.PLACEHOLDER_TOKEN_RE.match(xs) and not scoring.SOFT_SKILL_FLUFF_RE.match(xs):
                    proven_kws.append(xs)
                if len(proven_kws) >= 4:
                    break
            if len(proven_kws) >= 4:
                break
    yrs_phrase = f" with {yrs:g}+ years of experience" if yrs >= 1.5 else (" with hands-on internship and project experience" if (r.get("projects") or exp) else "")
    skills_phrase = (", ".join(proven_kws[:4]) + (f", and {proven_kws[4]}" if len(proven_kws) > 4 else "")) if proven_kws else "core operational and technical workflows"
    s1 = f"{role_str}{yrs_phrase} delivering verified results across {skills_phrase}."
    if exp and exp[0].get("company"):
        s2 = f"Proven experience at {one_line(exp[0]['company'], 60)} applying structured execution and JD-aligned practices."
        return f"{s1} {s2}"
    return s1


_DANGLING_WITH_GERUND = re.compile(
    r"(,\s*)?\bwith\s+(delivering|driving|leading|building|managing|scaling|executing|optimizing|"
    r"developing|creating|supporting|improving|designing|implementing|maintaining|analyzing|overseeing)\b",
    re.I,
)
_NUMERIC_BLANK_RE = re.compile(r"\[\s*(?:x|n|#|number|%|xx+|\d*)\s*\]\+?%?", re.I)


def _strip_blank_clauses(text: str) -> str:
    """Removes unverified [X] placeholder metric clauses so polished bullets never ship broken '[X]%' tokens."""
    s = str(text or "").strip()
    if not _NUMERIC_BLANK_RE.search(s):
        return s
    had_period = s.endswith(".")
    s = re.sub(
        r",?\s*\b(?:resulting\s+in|driving|achieving|leading\s+to|delivering|yielding|generating|"
        r"saving|cutting|reducing|increasing|improving|lifting|boosting)\b[^.;]*\[\s*(?:x|n|#|number|%)\s*\][^.;]*",
        "",
        s,
        flags=re.I,
    )
    s = re.sub(
        r"\s+\b(?:by|across|for|over|within|up\s+to|at\s+least)\s+(?:a\s+|an\s+|more\s+than\s+|over\s+)?"
        r"\[\s*(?:x|n|#|number|%)\s*\]\+?%?[^,.;]*",
        "",
        s,
        flags=re.I,
    )
    s = _NUMERIC_BLANK_RE.sub("", s)
    s = re.sub(r"\s+\b(?:by|in|of|at|for|with|to|across|and)\s*(?=[,.;]|$)", "", s, flags=re.I)
    s = re.sub(r"\s+([,.;])", r"\1", s)
    s = re.sub(r"[,;]+\s*([,.;])", r"\1", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" ,;:")
    if s and had_period and not s.endswith((".", "!", "?")):
        s += "."
    return s


def _repair_summary_grammar(text: str, y_int: int = 0, role_title: str = "") -> str:
    """Repairs dangling 'with <gerund>' phrasing and preserves verified years of experience when omitted."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return ""
    has_yrs = bool(re.search(r"\b(?:\d{1,2}\+?\s*(?:years?|yrs?)|years?\s+of\s+experience)\b", s, re.I))

    def _fix_with(m):
        nonlocal has_yrs
        comma, verb = m.group(1) or "", m.group(2)
        if y_int >= 1 and not has_yrs:
            has_yrs = True
            return f"{comma}with {y_int}+ years of experience {verb.lower()}"
        if comma:
            return f", {verb.lower()}"
        return verb.lower() if m.start() > 0 else verb[:1].upper() + verb[1:]

    s = _DANGLING_WITH_GERUND.sub(_fix_with, s)
    s = re.sub(r"\bwith\s+of\s+experience\b", "with experience", s, flags=re.I)
    if y_int >= 2 and not re.search(r"\b(?:years?|yrs?)\b", s, re.I):
        rt = one_line(role_title, 70)
        if re.match(r"^(?:Skilled|Experienced|Proficient)\s+(?:in|with|at)\b", s, re.I):
            lead = f"{rt} with {y_int}+ years of experience, " if rt and rt.lower() not in s.lower() else f"With {y_int}+ years of experience, "
            s = lead + s[:1].lower() + s[1:]
        elif rt and rt.lower() not in s.lower():
            s = f"{rt} with {y_int}+ years of experience. {s}"
        else:
            s = f"With {y_int}+ years of experience, {s[:1].lower() + s[1:]}"
    s = re.sub(r"\s+([,.;])", r"\1", re.sub(r"\s{2,}", " ", s)).strip()
    return s[:1].upper() + s[1:] if s else ""


def clean_summary(ai: dict, f: Facts) -> str:
    text = f.safe(ai.get("summary"), 900)
    text = _PRAISE.sub("", text)
    text = re.sub(r"\b(a|an) (track record|history) of\b", "", text, flags=re.I)
    role_title = one_line(f.data.get("targetRole") or f.resume.get("title") or "", 70)
    text = _repair_summary_grammar(text, f.verified_years_int, role_title)
    # a summary is never left with a blank: a sentence with a number we could not check is dropped; strictly 1-2 crisp lines (<= 44 words)
    sents = [s for s in re.split(r"(?<=[.!?])\s+", text) if s and "[X]" not in s]
    keep, words = [], 0
    for s in sents[:2]:
        n = len(s.split())
        if keep and words + n > 44:
            break
        keep.append(s)
        words += n
    if keep and len(keep) == 1 and words > 44:
        keep[0] = " ".join(keep[0].split()[:44]).rstrip(",;:") + "."
    text = re.sub(r"\s{2,}", " ", " ".join(keep)).strip()
    if text:
        text = text[0].upper() + text[1:]
    if len(text) < 25:
        return ""
    text = scoring.finish_prose(text, scoring.years_in(f.resume), f.resume.get("name", ""))
    return _repair_summary_grammar(text, f.verified_years_int, role_title)


def _skill_keys(item: str) -> set[str]:
    nk = norm(item)
    keys = {nk} if nk else set()
    for sk in scoring.terms_in(item):
        keys.update(scoring.aliases(sk))
    return keys


def clean_skills(ai: dict, f: Facts) -> list:
    cert_blob = " ".join(str(c or "") for c in (f.resume.get("certifications") or [])).lower()
    cert_implied = [sk for pat_k, lst in scoring.CERT_SKILLS.items() if pat_k in cert_blob for sk in lst]
    aug_norm = norm(_clean_text_mechanics(f.check.src) + " " + " ".join(cert_implied))
    jd_pref_map: list[tuple[set[str], str, int]] = [
        (_skill_keys(k["keyword"]), k["keyword"], int(k.get("importance") or 3))
        for k in f.keywords
        if scoring.proves(k["keyword"], aug_norm)
    ]

    def _prefer_jd_name(skill_str: str) -> str:
        ks = _skill_keys(skill_str)
        for j_keys, j_name, _ in jd_pref_map:
            if ks and (ks & j_keys) and norm(skill_str) in j_keys:
                return j_name
        return skill_str

    groups, seen_keys = [], set()
    for g in _list(ai.get("skills"))[:6]:
        if not isinstance(g, dict):
            continue
        raw_items = f.check.skill_list(", ".join(str(i) for i in _list(g.get("items"))))
        items = []
        for x in raw_items:
            if scoring.PLACEHOLDER_TOKEN_RE.match(x) or scoring.SOFT_SKILL_FLUFF_RE.match(x):
                continue
            x_std = _prefer_jd_name(x)
            keys = _skill_keys(x_std)
            if keys & seen_keys:
                continue
            seen_keys.update(keys)
            items.append(x_std)
            if len(items) >= 25:
                break
        if items:
            # Sort items inside each group so JD-matched skills lead
            items.sort(key=lambda s: -max((imp for jk, _, imp in jd_pref_map if _skill_keys(s) & jk), default=0))
            groups.append({"category": one_line(g.get("category"), 40) or "Skills", "items": items})
    # Order AI skill groups so the group carrying the highest JD relevance sits first
    groups.sort(
        key=lambda grp: -sum(max((imp for jk, _, imp in jd_pref_map if _skill_keys(it) & jk), default=0) for it in grp["items"])
    )
    # Preserve verified JD-matching terms proved in experience/projects/certs in exact JD phrasing, plus compound & dropped core skills
    seen_exact = {norm(it) for grp in groups for it in grp["items"]}
    proven_jd = []
    for _, kw, _ in jd_pref_map:
        nkw = norm(kw)
        is_compound = len(scoring.terms_in(kw)) >= 2 and nkw not in scoring.VOCAB
        keys = _skill_keys(kw)
        if (is_compound and nkw not in seen_exact) or (not is_compound and not (keys & seen_keys)):
            seen_keys.update(keys)
            seen_exact.add(nkw)
            proven_jd.append(kw)
    if proven_jd:
        if groups:
            groups[0]["items"] = (proven_jd + groups[0]["items"])[:25]
        else:
            groups.append({"category": "Core Job-Matched Skills", "items": proven_jd[:25]})
    kept_orig = []
    for g in f.resume.get("skills") or []:
        if re.search(r"\bsoft\s*skills?\b", str(g.get("category") or ""), re.I):
            continue
        for x in g.get("items") or []:
            xs = one_line(x, 60)
            if not xs or scoring.PLACEHOLDER_TOKEN_RE.match(xs) or scoring.SOFT_SKILL_FLUFF_RE.match(xs):
                continue
            if not (_skill_keys(xs) & seen_keys) and scoring.proves(xs, f.check.src_norm):
                seen_keys.update(_skill_keys(xs))
                kept_orig.append(xs)
    if kept_orig:
        groups.append({"category": "Additional Technical Skills", "items": kept_orig[:20]})
    return groups


def _match_supported_req(bullet_text: str, f: Facts) -> str:
    bn = scoring.norm(bullet_text)
    b_terms = set(scoring.terms_in(bullet_text))
    for r in f.data.get("requirements") or []:
        if not isinstance(r, dict) or not r.get("text"):
            continue
        r_terms = set(scoring.terms_in(r["text"]))
        if b_terms and (b_terms & r_terms):
            return one_line(r["text"], 140)
        if any(scoring.proves(t, bn) for t in r_terms):
            return one_line(r["text"], 140)
    for k in f.keywords:
        if scoring.proves(k["keyword"], bn):
            return f"JD skill: {k['keyword']}"
    return "Clarity & measurable impact"


def _rewrite_reason(orig_line: str, new_line: str, f: Facts | None = None) -> str:
    of = scoring.bullet_facts(orig_line, [])
    nf = scoring.bullet_facts(new_line, [])
    ow, nw = len(str(orig_line or "").split()), len(str(new_line or "").split())
    bits = []
    tag = "[Improved]"
    if of["weakStart"] and not nf["weakStart"]:
        bits.append("removed passive opener and added a strong action verb")
        tag = "[Removed Filler & Improved]"
    elif nf["strongVerb"] and not of["strongVerb"]:
        bits.append("replaces weak opening with a strong action verb")
    if of["cliches"] > nf["cliches"]:
        bits.append("removed cliché wording")
        tag = "[Removed Filler & Improved]"
    if ow >= 26 and nw <= ow - 5:
        bits.append(f"shortened {ow}→{nw} words")
        tag = "[Shortened & Improved]"
    if scoring.COMMON_TYPO_RE.search(orig_line or "") and not scoring.COMMON_TYPO_RE.search(new_line or ""):
        bits.append("fixed spelling/casing")
        if tag == "[Improved]":
            tag = "[Grammar Fixed & Improved]"
    if f is not None:
        added_kws = [
            k["keyword"] for k in f.keywords[:18]
            if re.search(rf"(?<![a-z0-9]){re.escape(k['keyword'].lower())}(?![a-z0-9])", new_line.lower())
            and not re.search(rf"(?<![a-z0-9]){re.escape(k['keyword'].lower())}(?![a-z0-9])", orig_line.lower())
        ]
        if added_kws:
            bits.append("added verified JD phrasing (" + ", ".join(added_kws[:2]) + ")")
            if tag == "[Improved]":
                tag = "[Improved & JD-Aligned]"
    if "[" in new_line and "[" not in orig_line:
        bits.append("adds a metric slot for you to fill with real impact")
    if nf["scope"] and not of["scope"]:
        bits.append("clarifies delivery scope")
    return f"{tag} " + ((", ".join(bits)[:1].upper() + ", ".join(bits)[1:] + ".") if bits else "Tightens structure, action verb, and ATS specificity.")


def _bullets(ai_items, items: list, f: Facts, sec: str) -> tuple:
    """New bullets per item (same items, same order of original bullets), checked changes, and echoed/already-strong slots."""
    new = [list(it.get("bullets") or []) for it in items]
    changes, too_similar_slots, already_strong = [], [], []
    for entry in _list(ai_items):
        if not isinstance(entry, dict):
            continue
        i = _int(entry.get("index"))
        if not 0 <= i < len(items):
            continue
        ctx_label = items[i].get("role") or items[i].get("name") or sec
        orig, used = items[i].get("bullets") or [], set()
        for b in _list(entry.get("bullets")):
            if not isinstance(b, dict):
                continue
            j = _int(b.get("from"))
            if not 0 <= j < len(orig) or j in used:
                continue
            text = f.safe(b.get("text"), 500, own=orig[j])
            if _NUMERIC_BLANK_RE.search(text) and not _NUMERIC_BLANK_RE.search(orig[j]):
                text = _strip_blank_clauses(text)
            if len(text) < 12:
                pol = _polish_bullet(orig[j], f)
                if not pol:
                    continue
                text = pol
            ok_q, why_q = truth.verify_rewrite_quality(orig[j], text, f.source)
            if not ok_q and why_q == "too_similar":
                bf_o, bf_n = scoring.bullet_facts(orig[j], []), scoring.bullet_facts(text, [])
                improved_signals = (
                    (bf_o["weakStart"] and not bf_n["weakStart"])
                    or (scoring.swap_cliches(orig[j])[1] > scoring.swap_cliches(text)[1])
                    or any(scoring.has_term(k["keyword"], norm(text)) and not scoring.has_term(k["keyword"], norm(orig[j])) for k in f.keywords[:20])
                )
                if improved_signals:
                    ok_q, why_q = truth.verify_rewrite_quality(orig[j], text, f.source, allow_grammar_close=True)
            if not ok_q:
                if why_q in ("too_similar", "identical"):
                    too_similar_slots.append((f"{sec}:{i}:b:{j}", orig[j], text))
                    if scoring.bullet_impact(orig[j], [k["keyword"] for k in f.keywords]) >= 75:
                        already_strong.append(f"{sec}:{i}:b:{j}")
                continue
            used.add(j)
            new[i][j] = text
            changes.append({
                "id": _id(),
                "slot": f"{sec}:{i}:b:{j}",
                "before": orig[j],
                "after": text,
                "reason": _rewrite_reason(orig[j], text, f),
                "supportsRequirement": _match_supported_req(text, f),
                "evidenceUsed": f"{ctx_label}: “{one_line(orig[j], 120)}”",
            })
    return new, changes, too_similar_slots, already_strong


_NA_TOKEN_RE = re.compile(r"^\s*(?:n/?a|nil|none|null|not\s+applicable|-+)\s*$", re.I)


def clean_issues(ai: dict, f: Facts, live_mode: bool = False) -> list:
    out, seen = [], set()
    has_summary = bool(f.resume.get("summary"))
    for x in _list(ai.get("issues")):
        if not isinstance(x, dict) or x.get("kind") not in KIND_LABEL:
            continue
        kind, quote = x["kind"], one_line(x.get("quote"), 400)
        if kind == "missing_summary":
            if has_summary:
                continue
            quote = ""
        elif not quote or quote not in f.original_text:
            continue          # the words must really be in the resume, so the mark is in the right place
        key = (kind, norm(quote))
        if key in seen:
            continue
        seen.add(key)
        fix = one_line(x.get("fix"), 400)
        if kind in ("spelling", "grammar", "structure"):
            fix = f.safe(fix, 400)
            if not fix or norm(fix) == norm(quote) or "[X]" in fix:
                fix = ""
        out.append({"id": _id(), "kind": kind, "label": KIND_LABEL[kind], "quote": quote, "problem": one_line(x.get("problem"), 300),
                    "why": one_line(x.get("why"), 300), "fix": fix})

    # Deterministic point-by-point scan for 'N/A' placeholders and passive/unquantified bullets so zero real issues are missed
    r = f.resume
    for field_val in (
        [r.get("title", "")]
        + list(r.get("contact") or [])
        + [e.get(k, "") for e in (r.get("experience") or []) for k in ("location", "company", "dates")]
        + [e.get(k, "") for e in (r.get("education") or []) for k in ("school", "dates", "details")]
    ):
        fv = str(field_val or "").strip()
        if fv and _NA_TOKEN_RE.match(fv):
            key = ("structure", norm(fv))
            if key not in seen:
                seen.add(key)
                out.insert(0, {
                    "id": _id(),
                    "kind": "structure",
                    "label": "Placeholder text",
                    "quote": fv,
                    "problem": f"'{fv}' is a placeholder that looks unfinished to recruiters and confuses ATS location/entity parsers.",
                    "why": "Leaving 'N/A' in resume headers lowers perceived polish; empty optional fields should simply be omitted.",
                    "fix": "",
                })
    kw_names = [k["keyword"] for k in f.keywords]
    if len(out) <= 1:
        for sec_key in ("experience", "projects"):
            for item in (r.get(sec_key) or []):
                for b in (item.get("bullets") or []):
                    bs = str(b or "").strip()
                    if len(bs) < 12 or len(out) >= 16:
                        continue
                    bf = scoring.bullet_facts(bs, kw_names)
                    if bf["weakStart"]:
                        key = ("structure", norm(bs))
                        if key not in seen:
                            seen.add(key)
                            out.append({
                                "id": _id(),
                                "kind": "structure",
                                "label": "Weak opening verb",
                                "quote": bs,
                                "problem": "Starts with passive wording instead of a decisive action verb and concrete deliverable.",
                                "why": "ATS and recruiters scan the first 3 words of each bullet for ownership and impact.",
                                "fix": "",
                            })
                    elif not bf["metric"]:
                        key = ("unclear", norm(bs))
                        if key not in seen:
                            seen.add(key)
                            out.append({
                                "id": _id(),
                                "kind": "unclear",
                                "label": "Missing measurable impact",
                                "quote": bs,
                                "problem": "Describes the task without a measurable number, scale, or concrete outcome.",
                                "why": "Quantified outcomes (volume, %, hours saved, users, datasets) make work verifiable.",
                                "fix": "",
                            })

    if not has_summary and not any(i["kind"] == "missing_summary" for i in out):
        out.insert(0, {"id": _id(), "kind": "missing_summary", "label": KIND_LABEL["missing_summary"], "quote": "",
                       "problem": "Your resume has no professional summary.", "why": "Recruiters read the top of a resume first. A short "
                       "summary tells them in two lines why you fit this job.", "fix": "Your Dream CV has a suggested summary. Edit or refresh it."})
    if live_mode:
        # Full-resume grammar, boilerplate, fluff, repetition, and hidden-skill diagnostics
        for g_hit in _code_checks(lines_of(r)):
            q = g_hit["text"].strip()
            if len(q) >= 2 and q in f.original_text:
                k_kind = "spelling" if g_hit["kind"] == "spelling" else "structure"
                key = (k_kind, norm(q))
                if key not in seen and len(out) < 20:
                    seen.add(key)
                    out.append({
                        "id": _id(),
                        "kind": k_kind,
                        "label": KIND_LABEL[k_kind],
                        "quote": q,
                        "problem": g_hit["why"],
                        "why": "ATS keyword matchers and recruiters penalize spelling, casing, and repeated-word errors.",
                        "fix": g_hit["fix"].strip(),
                    })
        diag = scoring.audit_resume_content(r, f.keywords, f.data.get("targetRole") or "")
        for _, b_line in diag["boilerplate"][:4]:
            if b_line in f.original_text and ("structure", norm(b_line)) not in seen and len(out) < 20:
                seen.add(("structure", norm(b_line)))
                out.append({
                    "id": _id(),
                    "kind": "structure",
                    "label": "Unnecessary boilerplate",
                    "quote": b_line,
                    "problem": "Personal PII or declaration boilerplate adds clutter and is not used by modern ATS.",
                    "why": "Removing personal declarations and non-ATS lines keeps recruiter focus on verified skills and results.",
                    "fix": "",
                })
        for _, fl_sk in diag["fluffSkills"][:4]:
            if fl_sk in f.original_text and ("structure", norm(fl_sk)) not in seen and len(out) < 20:
                seen.add(("structure", norm(fl_sk)))
                out.append({
                    "id": _id(),
                    "kind": "structure",
                    "label": "Non-technical skill filler",
                    "quote": fl_sk,
                    "problem": f"'{fl_sk}' is generic soft-skill/filler text inside your technical Skills section.",
                    "why": "ATS parsers index hard tools and domain methods in Skills; soft traits belong in demonstrated work bullets.",
                    "fix": "",
                })
        for _, rep_b, rep_why in diag["repetitiveBullets"][:3]:
            if rep_b in f.original_text and ("structure", norm(rep_b)) not in seen and len(out) < 20:
                seen.add(("structure", norm(rep_b)))
                out.append({
                    "id": _id(),
                    "kind": "structure",
                    "label": "Repetitive wording",
                    "quote": rep_b,
                    "problem": f"{rep_why} — vary action verbs or consolidate duplicate points.",
                    "why": "Varied action verbs and distinct deliverables improve ATS relevance and human readability.",
                    "fix": "",
                })
        return out[:20]
    return out[:16]


def _search(q: str) -> str:
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(q)






def clean_develop(ai: dict, f: Facts) -> list:
    out = []
    for s in _list(ai.get("skillsToDevelop")):
        if not isinstance(s, dict):
            continue
        skill = one_line(s.get("skill"), 60)
        # only skills this job really asks for, and only ones the resume does not already show
        if not skill or not scoring.has_term(skill, f.job_text) or scoring.has_term(skill, f.check.src_norm):
            continue
        if norm(skill) not in (norm(x["skill"]) for x in out):
            out.append({"skill": skill, "why": one_line(s.get("why"), 300), "links": scoring.course_links(skill)})
    for k in sorted(f.keywords, key=lambda k: -(k.get("importance") or 0)):      # the job's own gaps, if the AI missed them
        if len(out) >= 6:
            break
        if (k.get("label") or "Not found") == "Not found" and norm(k["keyword"]) not in (norm(x["skill"]) for x in out) \
                and not scoring.has_term(k["keyword"], f.check.src_norm):
            out.append({"skill": k["keyword"], "why": "The job asks for it and your resume does not show it yet.", "links": scoring.course_links(k["keyword"])})
    return out[:6]


def _with_extra(groups: list, extra: list) -> list:
    have = {norm(i) for g in groups for i in g["items"]}
    add = [x for x in extra if norm(x) not in have]
    return groups + ([{"category": "Additional Skills", "items": add}] if add else [])


# ---------------------------------------------------------------- build and refresh
def blank_doc() -> dict:
    """The Dream CV starts empty: the user builds it from the suggestions, one at a time, or types it."""
    return pipeline.tidy_resume({})


_WEAK_REWRITES = (
    (re.compile(r"^(?:was\s+)?responsible\s+for\s+([a-z]+)ing\b", re.I), lambda m: {"build": "Built", "creat": "Created", "develop": "Developed", "maintain": "Maintained", "design": "Designed", "writ": "Wrote", "mak": "Built", "runn": "Executed", "test": "Tested", "optimiz": "Optimized", "autom": "Automated", "manag": "Managed", "prepar": "Prepared", "handl": "Handled", "check": "Audited", "teach": "Taught"}.get(m.group(1).lower(), m.group(1).capitalize() + "ed")),
    (re.compile(r"^duties\s+included\s+([a-z]+)ing\b", re.I), lambda m: {"build": "Built", "creat": "Created", "develop": "Developed", "maintain": "Maintained", "manag": "Managed", "prepar": "Prepared", "process": "Processed", "analyz": "Analyzed"}.get(m.group(1).lower(), m.group(1).capitalize() + "ed")),
    (re.compile(r"^(?:worked|working)\s+(?:closely\s+)?on\s+([a-z]+)ing\b", re.I), lambda m: {"build": "Built", "creat": "Created", "develop": "Developed", "maintain": "Maintained", "design": "Designed", "implement": "Implemented", "optimiz": "Optimized", "optimis": "Optimized", "autom": "Automated", "migrat": "Migrated", "integrat": "Integrated", "analyz": "Analyzed", "analys": "Analyzed", "test": "Tested", "manag": "Managed", "track": "Tracked"}.get(m.group(1).lower(), m.group(1).capitalize() + "ed")),
    (re.compile(r"^worked\s+on\s+", re.I), lambda _: "Executed "),
    (re.compile(r"^(?:helped|assisted|supported)\s+(?:with|in)\s+", re.I), lambda _: "Contributed to "),
    (re.compile(r"^tasked\s+with\s+", re.I), lambda _: "Executed "),
    (re.compile(r"^involved\s+in\s+", re.I), lambda _: "Contributed to "),
    (re.compile(r"^handling\s+", re.I), lambda _: "Managed "),
    (re.compile(r"^making\s+", re.I), lambda _: "Created "),
    (re.compile(r"^did\s+ci/cd\s+with\b", re.I), lambda _: "Automated CI/CD pipelines with"),
    (re.compile(r"^did\s+", re.I), lambda _: "Executed "),
    (re.compile(r"^made\s+(?:a|an)\s+", re.I), lambda _: "Built a "),
)

_SURFACE_MIRRORS = (
    (re.compile(r"\bREST\s+services?\b", re.I), "RESTful APIs", ("rest", "restful")),
    (re.compile(r"\bPostgres\b", re.I), "PostgreSQL", ("postgres", "postgresql")),
    (re.compile(r"\bNodeJS\b"), "Node.js", ("node",)),
    (re.compile(r"\bReactjs\b", re.I), "React.js", ("react",)),
    (re.compile(r"\bGithub\b"), "GitHub", ()),
    (re.compile(r"\bPowerBI\b", re.I), "Power BI", ("power bi", "powerbi")),
    (re.compile(r"\bK8s\b", re.I), "Kubernetes", ("kubernetes", "k8s")),
    (re.compile(r"\bTS\b"), "TypeScript", ("typescript",)),
    (re.compile(r"\bJS\b"), "JavaScript", ("javascript",)),
    (re.compile(r"\bAWS\b"), "Amazon Web Services (AWS)", ("amazon web services",)),
    (re.compile(r"\bGA4\b"), "Google Analytics (GA4)", ("google analytics",)),
    (re.compile(r"\bSFDC\b", re.I), "Salesforce CRM", ("salesforce",)),
    (re.compile(r"\bTally\s+ERP(?:\s*9)?\b", re.I), "Tally Prime", ("tally prime",)),
    (re.compile(r"\bICD\s*10\b", re.I), "ICD-10", ("icd-10",)),
    (re.compile(r"\bUX/UI\b", re.I), "UI/UX", ("ui/ux",)),
    (re.compile(r"\boptimizing\s+bundle\s+size\b", re.I), "optimizing web performance and bundle size", ("web performance",)),
    (re.compile(r"\bOptimized\s+bundle\s+size\b"), "Optimized web performance and bundle size", ("web performance",)),
    (re.compile(r"\bdata\s+processing\b", re.I), "data processing pipelines (ETL)", ("etl",)),
)

_PAST_TENSE_MAP = {
    "manage": "Managed", "develop": "Developed", "build": "Built", "create": "Created",
    "analyze": "Analyzed", "analyse": "Analysed", "lead": "Led", "design": "Designed",
    "prepare": "Prepared", "maintain": "Maintained", "conduct": "Conducted", "handle": "Handled",
    "process": "Processed", "coordinate": "Coordinated", "teach": "Taught", "sell": "Sold",
    "monitor": "Monitored", "review": "Reviewed", "support": "Supported", "assist": "Assisted",
    "work": "Worked", "implement": "Implemented", "optimize": "Optimized", "optimise": "Optimised",
    "automate": "Automated", "deliver": "Delivered", "write": "Wrote", "test": "Tested",
    "track": "Tracked", "report": "Reported", "reconcile": "Reconciled", "audit": "Audited",
    "recruit": "Recruited", "screen": "Screened", "chart": "Charted", "diagnose": "Diagnosed",
    "plan": "Planned", "execute": "Executed", "run": "Ran", "check": "Checked",
}


def _fix_past_tense_opener(text: str, is_ended_job: bool) -> str:
    if not is_ended_job or not text:
        return text
    m = re.match(r"^([A-Za-z]+)(\b.*)$", text.strip(), re.S)
    if not m:
        return text
    rep = _PAST_TENSE_MAP.get(m.group(1).lower())
    return (rep + m.group(2)) if rep else text


def _polish_bullet(orig: str, f: Facts, is_ended_job: bool = False) -> str:
    """Deterministic fallback rescue for typos, spacing, tense, passive openers, clichés, and JD phrasing."""
    text = _clean_text_mechanics(str(orig or "").strip())
    if len(text) < 12:
        return ""
    for pat, repl in _WEAK_REWRITES:
        if pat.match(text):
            text = pat.sub(repl, text, count=1)
            break
    text = _fix_past_tense_opener(text, is_ended_job)
    job_n = norm(f.job_text)
    for pat, repl, gate_terms in _SURFACE_MIRRORS:
        if gate_terms and not any(scoring.has_term(gt, job_n) for gt in gate_terms):
            continue
        if pat.search(text) and repl.lower() not in text.lower():
            text = pat.sub(repl, text, count=1)
    # Dynamic multi-industry JD terminology mirroring for any alias-matched JD keyword proved in this bullet
    bn = norm(text)
    for m in scoring.literal_mismatches(
        [{"keyword": k["keyword"], "where": "work" if scoring.proves(k["keyword"], bn) else ""} for k in f.keywords[:20]],
        text,
    ):
        jd_ph, res_var = m["jdPhrase"], m["resumeVariant"]
        if res_var and res_var != "a synonym/related tool" and jd_ph.lower() not in text.lower():
            var_pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(res_var)}(?![A-Za-z0-9])", re.I)
            if var_pat.search(text):
                text = var_pat.sub(jd_ph, text, count=1)
    text, _ = scoring.swap_cliches(text)
    text = f.safe(text, 500, own=orig)
    if text[:1].islower():
        text = text[:1].upper() + text[1:]
    if norm(text) == norm(orig):
        return ""
    ok, _ = truth.verify_rewrite_quality(orig, text, f.source, allow_grammar_close=True)
    return text if ok else ""


def _missing_improvable_slots(items: list, changes: list, f: Facts, sec: str) -> list[str]:
    done = {c["slot"] for c in changes}
    kw_names = [k["keyword"] for k in f.keywords]
    slots = []
    for i, it in enumerate(items):
        for j, b in enumerate(it.get("bullets") or []):
            slot = f"{sec}:{i}:b:{j}"
            if slot in done:
                continue
            bs = str(b or "").strip()
            bf = scoring.bullet_facts(bs, kw_names)
            if bf["weakStart"] or scoring.swap_cliches(bs)[1] or any(
                scoring.has_term(k["keyword"], norm(bs)) and not re.search(re.escape(k["keyword"]), bs, re.I) for k in f.keywords[:15]
            ):
                slots.append(f"{slot}: {bs}")
    return slots


def build(settings, data: dict, edits: dict) -> dict:
    """All suggestions for this job (nothing is put on the Dream CV). Returns {"meta": ..., "doc": the full suggested
    resume, used only to make the suggestion cards}."""
    f = Facts(data, edits)
    deadline = time.time() + 75.0
    ai = _ask(settings, "dream", f.prompt("all", f.resume), prompts.DREAM_SYSTEM, prompts.dream_schema("all"), 0.3, 55)
    r = f.resume
    doc = copy.deepcopy(r)
    roles = clean_roles(ai, f) or [{"title": t, "reason": ""} for t in [one_line(data.get("targetRole"), 80), r.get("title")] if t][:1]
    titles = [x["title"] for x in roles]
    doc["title"] = titles[0] if titles else r.get("title", "")
    doc["summary"] = clean_summary(ai, f) or r.get("summary", "")
    doc["skills"] = _with_extra(clean_skills(ai, f) or copy.deepcopy(r.get("skills") or []), f.extra)
    exp, ch1, sim1, strong1 = _bullets(ai.get("experience"), r.get("experience") or [], f, "exp")
    proj, ch2, sim2, strong2 = _bullets(ai.get("projects"), r.get("projects") or [], f, "proj")
    if not getattr(settings, "fake_ai", False):
        missed = _missing_improvable_slots(r.get("experience") or [], ch1, f, "exp") + _missing_improvable_slots(r.get("projects") or [], ch2, f, "proj")
        echo_lines = [f"{slot}: {cand}" for slot, _, cand in (sim1 + sim2)[:8]] + missed[:8]
        rem = deadline - time.time()
        if echo_lines and rem >= 22:
            try:
                retry_ai = _ask(settings, "dream-retry",
                                f.prompt("all", f.resume, avoid="Upgrade ALL remaining weak/un-mirrored bullets cleanly without inventing facts:\n" + "\n".join(echo_lines)),
                                prompts.DREAM_SYSTEM, prompts.dream_schema("all"), 0.5, min(35.0, rem))
            except ApiError:
                retry_ai = {}
            if retry_ai.get("experience"):
                _, ch1_r, _, strong1_r = _bullets(retry_ai.get("experience"), r.get("experience") or [], f, "exp")
                have_slots = {c["slot"] for c in ch1}
                for c in ch1_r:
                    if c["slot"] not in have_slots:
                        ch1.append(c)
                        _, ii_s, _, jj_s = c["slot"].split(":")
                        exp[int(ii_s)][int(jj_s)] = c["after"]
                strong1 = list(dict.fromkeys(strong1 + [s for s, _, _ in sim1 if s not in {c["slot"] for c in ch1}] + strong1_r))
            if retry_ai.get("projects"):
                _, ch2_r, _, strong2_r = _bullets(retry_ai.get("projects"), r.get("projects") or [], f, "proj")
                have_slots = {c["slot"] for c in ch2}
                for c in ch2_r:
                    if c["slot"] not in have_slots:
                        ch2.append(c)
                        _, ii_s, _, jj_s = c["slot"].split(":")
                        proj[int(ii_s)][int(jj_s)] = c["after"]
                strong2 = list(dict.fromkeys(strong2 + [s for s, _, _ in sim2 if s not in {c["slot"] for c in ch2}] + strong2_r))
        # Deterministic honest polish rescue for any bullet that STILL starts passively or misses verified JD surface phrasing
        for sec_name, items_list, out_bullets, out_changes in (
            ("exp", r.get("experience") or [], exp, ch1),
            ("proj", r.get("projects") or [], proj, ch2),
        ):
            have = {c["slot"] for c in out_changes}
            for i, it in enumerate(items_list):
                ctx_label = it.get("role") or it.get("name") or sec_name
                for j, orig_b in enumerate(it.get("bullets") or []):
                    slot = f"{sec_name}:{i}:b:{j}"
                    if slot in have:
                        continue
                    dt_s = str(it.get("dates") or "")
                    is_end = bool(dt_s.strip()) and not scoring.ONGOING_RE.search(dt_s) and scoring.parse_range(dt_s) is not None
                    polished = _polish_bullet(orig_b, f, is_ended_job=is_end and sec_name == "exp")
                    if polished:
                        out_bullets[i][j] = polished
                        out_changes.append({
                            "id": _id(),
                            "slot": slot,
                            "before": orig_b,
                            "after": polished,
                            "reason": _rewrite_reason(orig_b, polished, f),
                            "supportsRequirement": _match_supported_req(polished, f),
                            "evidenceUsed": f"{ctx_label}: “{one_line(orig_b, 120)}”",
                        })
    else:
        strong1 = list(dict.fromkeys(strong1 + [s for s, _, _ in sim1]))
        strong2 = list(dict.fromkeys(strong2 + [s for s, _, _ in sim2]))
    for i, b in enumerate(exp):
        doc["experience"][i]["bullets"] = b
    for i, b in enumerate(proj):
        doc["projects"][i]["bullets"] = b
    certs = list(r.get("certifications") or []) + [c for c in edits.get("addedCerts") or [] if isinstance(c, str)]
    doc["certifications"] = list(dict.fromkeys(certs))
    live_mode = not getattr(settings, "fake_ai", False)
    if live_mode:
        doc, rec_order = enhance_deterministic(doc, f, field=str(data.get("field") or ""))
    else:
        fld = str(data.get("field") or "") or scoring.infer_field(r, data.get("targetRole") or "", f.full_jd)
        rec_order = scoring.expected_section_order(fld, scoring.years_in(r))
    changes = ch1 + ch2
    if doc["summary"] and doc["summary"] != r.get("summary"):
        sum_tag = "[Added]" if not str(r.get("summary") or "").strip() else (
            "[Shortened & Improved]" if len(str(r.get("summary") or "").split()) > len(doc["summary"].split()) + 6 else "[Improved & JD-Aligned]"
        )
        changes.insert(0, {"id": _id(), "slot": "summary", "before": r.get("summary", ""), "after": doc["summary"],
                           "reason": f"{sum_tag} Tailored 2-line ATS summary built strictly from your verified profile & JD skills.",
                           "supportsRequirement": data.get("targetRole") or "Role overview", "evidenceUsed": "Confirmed profile summary & skills"})
    if doc["title"] and doc["title"] != r.get("title"):
        t_tag = "[Added]" if not str(r.get("title") or "").strip() else "[Improved & JD-Aligned]"
        changes.insert(0, {"id": _id(), "slot": "title", "before": r.get("title", ""), "after": doc["title"],
                           "reason": f"{t_tag} Aligns your headline role with the target job without inflating seniority.",
                           "supportsRequirement": data.get("targetRole") or "Target role", "evidenceUsed": "Confirmed work history"})
    clean_doc = pipeline.tidy_resume(doc)
    audit_summary = build_audit_summary(r, clean_doc, f.keywords, (data.get("core") or {}).get("layoutFlags"))
    meta = {"at": int(time.time()), "titleOptions": titles, "roles": roles, "issues": clean_issues(ai, f, live_mode=live_mode), "changes": changes,
            "alreadyStrong": strong1 + strong2, "recommendedSectionOrder": rec_order,
            "summary": clean_doc["summary"], "skills": clean_doc["skills"], "skillsToDevelop": clean_develop(ai, f),
            "auditSummary": audit_summary,
            "factCheck": {"numbers": f.check.fixes["numbers"], "leadership": f.check.fixes["leadership"],
                          "skillsKeptOut": list(dict.fromkeys(f.check.fixes["skillsKeptOut"]))[:10]}}
    return {"meta": meta, "doc": clean_doc}


def refresh(settings, data: dict, edits: dict, part: str, current: dict | None) -> dict:
    """New suggestions for one part. Returns {"meta": updated keys, "value": the new suggestion}."""
    if part not in PARTS or part == "all":
        raise ApiError(400, "Choose what to refresh.")
    meta = data.get("dream") or {}
    cur = pipeline.tidy_resume(current) if isinstance(current, dict) else pipeline.tidy_resume(data.get("resume"))
    f = Facts(data, edits, cur)
    if part == "research":
        return {"meta": research(settings, data), "value": True}
    avoid = {"title": "\n".join((meta.get("titleOptions") or []) + [cur.get("title", "")]),
             "summary": "\n".join(x for x in [meta.get("summary", ""), cur.get("summary", "")] if x),
             "skills": "; ".join(", ".join(g["items"]) for g in (meta.get("skills") or cur.get("skills") or [])),
             "experience": "\n".join(b for e in (cur.get("experience") or []) for b in (e.get("bullets") or []))}[part]
    # the facts are the original profile; the user's current Dream CV shapes the wording (its words are theirs or already checked)
    profile = {**f.resume, "summary": cur.get("summary") or f.resume.get("summary", ""), "title": cur.get("title") or f.resume.get("title", "")}
    ai = _ask(settings, f"dream-{part}", f.prompt(part, profile, avoid), prompts.DREAM_SYSTEM, prompts.dream_schema(part), 0.8, 90)
    if part == "title":
        roles = clean_roles(ai, f)
        if not roles:
            raise ApiError(502, "We could not get a good new suggestion this time. Please try again.", "ai")
        return {"meta": {"roles": roles, "titleOptions": [x["title"] for x in roles]}, "value": roles}
    elif part == "summary":
        value = clean_summary(ai, f)
        key = "summary"
    elif part == "experience":
        exp, ch1, sim1, _ = _bullets(ai.get("experience"), (f.resume.get("experience") or []), f, "exp")
        if not ch1 and sim1 and not getattr(settings, "fake_ai", False):
            retry_ai = _ask(settings, "dream-experience-retry",
                            f.prompt("experience", profile, avoid + "\nThe previous attempt was too similar; restructure the bullet."),
                            prompts.DREAM_SYSTEM, prompts.dream_schema("experience"), 0.85, 90)
            _, ch1, _, _ = _bullets(retry_ai.get("experience"), (f.resume.get("experience") or []), f, "exp")
        if not ch1:
            raise ApiError(502, "We could not get a good new phrasing this time. Please try again.", "ai")
        other_changes = [c for c in (meta.get("changes") or []) if not str(c.get("slot") or "").startswith("exp:")]
        return {"meta": {"changes": ch1 + other_changes}, "value": ch1}
    else:
        value = _with_extra(clean_skills(ai, f), f.extra)
        key = "skills"
    if not value:
        raise ApiError(502, "We could not get a good new suggestion this time. Please try again.", "ai")
    return {"meta": {key: value} if key else {}, "value": value}


# ---------------------------------------------------------------- research: certifications and projects, with sources
_GENERIC = {"certification", "certifications", "certificate", "official", "training", "documentation", "docs", "developer",
            "associate", "professional", "guide", "page", "site", "course", "courses", "learning", "program", "website"}


def _squash(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(t or "").lower())


def _same_site(names: list, title: str) -> bool:
    """True when a name the AI gave ("Linux Foundation Training", "web.dev") is the site the search returned ("linuxfoundation.org")."""
    host = str(title or "").lower().removeprefix("www.")
    full, core = _squash(host), _squash(host.rsplit(".", 1)[0]) if "." in host else _squash(host)
    for name in names:
        n = _squash(name)
        if not n:
            continue
        if full and full in n or (len(core) >= 5 and core in n):
            return True
        if len(core) >= 5 and any(len(w) >= 5 and w not in _GENERIC and w in core for w in re.findall(r"[a-z0-9]+", str(name).lower())):
            return True
    return False


def _source_link(names: list, sources: list, fallback: str) -> dict:
    """The page the web search really returned for this item, or a search link built in code."""
    for s in sources:
        if _same_site([n for n in names if n], s["title"]):
            return {"title": s["title"], "url": s["url"], "found": True}
    return {"title": "Search for it", "url": fallback, "found": False}


def research(settings, data: dict) -> dict:
    f = Facts(data)
    gaps = ", ".join(k["keyword"] for k in f.keywords if (k.get("label") or "Not found") == "Not found")[:800] or "none"
    usage, deadline, status = Usage(), time.time() + 100, "failed"
    try:
        if settings.fake_ai:
            text = pipeline._fake("research")
            sources = [{"title": "AWS Certification - Amazon Web Services", "url": "https://aws.amazon.com/certification/"},
                       {"title": "web.dev - Core Web Vitals", "url": "https://web.dev/articles/vitals"}]
        else:
            body = prompts.research_prompt(data.get("targetRole") or "", data.get("company") or "", data.get("jobExcerpt") or "",
                                           pipeline.profile_summary(f.resume, data.get("field") or "other"), gaps)
            # the main model may answer without searching; the research model really searches, and flash-lite is the fallback
            searching = dataclasses.replace(settings, model=getattr(settings, "research_model", "") or settings.model)
            _, text, raw = Gemini(searching).generate("research", [{"text": body}], {"temperature": 0.3}, usage, deadline,
                                                      tools=[{"google_search": {}}], timeout_cap=90)
            sources = pipeline._grounding_sources(raw)
        status = "ok"
    except AIError as e:
        raise ApiError(502, "We could not research certifications and projects right now. Please try again in a minute.", "ai") from e
    finally:
        usage.write(settings.log_dir, status, settings.usd_inr)
    held = norm(" ".join(f.resume.get("certifications") or []))
    certs, projects = [], []
    for p in pipeline._lines(text, "CERT"):
        name, issuer = one_line(p[1] if len(p) > 1 else "", 120), one_line(p[2] if len(p) > 2 else "", 80)
        if len(name) < 4 or norm(name) in held or norm(name) in (norm(c["name"]) for c in certs):
            continue
        src = _source_link([one_line(p[5] if len(p) > 5 else "", 120), issuer], sources, _search(f"{name} {issuer} official certification"))
        certs.append({"id": _id(), "name": name, "issuer": issuer, "skill": one_line(p[3] if len(p) > 3 else "", 60),
                      "why": one_line(p[4] if len(p) > 4 else "", 300), "source": src})
    for p in pipeline._lines(text, "PROJECT"):
        title = one_line(p[1] if len(p) > 1 else "", 100)
        steps = [one_line(x, 200) for x in (p[5] if len(p) > 5 else "").split(";") if one_line(x, 200)][:6]
        if len(title) < 4 or norm(title) in (norm(x["title"]) for x in projects):
            continue
        src = _source_link([one_line(p[6] if len(p) > 6 else "", 120)], sources, _search(f"{title} tutorial documentation"))
        projects.append({"id": _id(), "title": title, "summary": one_line(p[2] if len(p) > 2 else "", 300),
                         "skills": [one_line(x, 40) for x in (p[3] if len(p) > 3 else "").split(",") if one_line(x, 40)][:6],
                         "why": one_line(p[4] if len(p) > 4 else "", 300), "steps": steps, "source": src})
    if not certs and not projects:
        raise ApiError(502, "We could not research certifications and projects right now. Please try again in a minute.", "ai")
    return {"certifications": certs[:5], "projectIdeas": projects[:4], "sources": sources[:8], "researchedAt": int(time.time())}


# ---------------------------------------------------------------- How to build: the guide for one project idea
_CODEY = re.compile(r"`|</?[a-z]+>|\b(npm|pip|import|def |function\s*\(|=>|console\.|SELECT\s|CREATE TABLE)\b", re.I)


def guide(settings, data: dict, project_id: str) -> dict:
    idea = next((p for p in (data.get("dream") or {}).get("projectIdeas") or [] if p.get("id") == project_id), None)
    if not idea:
        raise ApiError(404, "This project idea is no longer in your suggestions.")
    body = prompts.guide_prompt(idea.get("title", ""), idea.get("summary", ""), ", ".join(idea.get("skills") or []), idea.get("why", ""),
                                data.get("targetRole") or "", data.get("company") or "", data.get("jobExcerpt") or "")
    ai = _ask(settings, "guide", body, prompts.GUIDE_SYSTEM, prompts.guide_schema, 0.4, 120, fake="guide")
    t = lambda v, n=500: "" if _CODEY.search(str(v or "")) else one_line(v, n)          # no code in a guide
    tl = lambda v, k, n=300: [x for x in (t(i, n) for i in _list(v)) if x][:k]
    out = {"what": t(ai.get("what"), 700), "problem": t(ai.get("problem"), 600), "why": t(ai.get("why"), 600), "users": t(ai.get("users"), 300),
           "features": [{"name": t(x.get("name"), 80), "detail": t(x.get("detail"), 300)} for x in _list(ai.get("features"))[:10] if isinstance(x, dict) and t(x.get("name"), 80)],
           "workflow": tl(ai.get("workflow"), 10),
           "architecture": [{"part": t(x.get("part"), 80), "role": t(x.get("role"), 300)} for x in _list(ai.get("architecture"))[:8] if isinstance(x, dict) and t(x.get("part"), 80)],
           "plan": [{"phase": t(x.get("phase"), 100), "goal": t(x.get("goal"), 300), "tasks": tl(x.get("tasks"), 8)} for x in _list(ai.get("plan"))[:8] if isinstance(x, dict) and t(x.get("phase"), 100)],
           "outcome": t(ai.get("outcome"), 700), "showcase": t(ai.get("showcase"), 500),
           "resumeLine": Facts(data).check.numbers(t(ai.get("resumeLine"), 300)),
           "at": int(time.time())}
    if not (out["what"] and out["features"] and out["plan"]):
        raise ApiError(502, "We could not write a good guide this time. Please try again.", "ai")
    return out


# ---------------------------------------------------------------- grammar and spelling in the Dream CV
_SKIP = re.compile(r"^(name|contact|exp:\d+:(company|dates|location)|proj:\d+:tech|edu:\d+:(school|dates))$")


def lines_of(doc: dict) -> list:
    """(slot, text) for every line of a resume-shaped dict. Slot names match frontend/js/resume.js."""
    out = [("title", doc.get("title", "")), ("summary", doc.get("summary", ""))]
    for i, g in enumerate(doc.get("skills") or []):
        out.append((f"skill:{i}", ", ".join(g.get("items") or [])))
    for sec, key in (("exp", "experience"), ("proj", "projects")):
        for i, it in enumerate(doc.get(key) or []):
            out += [(f"{sec}:{i}:role", it.get("role", ""))] if sec == "exp" else [(f"proj:{i}:name", it.get("name", ""))]
            out += [(f"{sec}:{i}:b:{j}", b) for j, b in enumerate(it.get("bullets") or [])]
    for i, e in enumerate(doc.get("education") or []):
        out += [(f"edu:{i}:degree", e.get("degree", "")), (f"edu:{i}:details", e.get("details", ""))]
    out += [(f"cert:{i}", c) for i, c in enumerate(doc.get("certifications") or [])]
    out += [(f"ach:{i}", a) for i, a in enumerate(doc.get("achievements") or [])]
    return [(s, t) for s, t in out if t and not _SKIP.match(s)]


_BRAND_CASING = (
    (re.compile(r"\bGithub\b"), "GitHub"),
    (re.compile(r"\bgithub\b(?=\s+actions\b)", re.I), "GitHub"),
    (re.compile(r"\bLinkedin\b"), "LinkedIn"),
    (re.compile(r"\bPowerbi\b"), "Power BI"),
    (re.compile(r"\bPostgresql\b"), "PostgreSQL"),
    (re.compile(r"\bJavascript\b"), "JavaScript"),
    (re.compile(r"\bTypescript\b"), "TypeScript"),
    (re.compile(r"\bOpenai\b"), "OpenAI"),
    (re.compile(r"\bLangchain\b"), "LangChain"),
    (re.compile(r"\bDynamodb\b"), "DynamoDB"),
    (re.compile(r"\bMongodb\b"), "MongoDB"),
    (re.compile(r"\bMysql\b"), "MySQL"),
    (re.compile(r"\bNodejs\b"), "Node.js"),
    (re.compile(r"\bReactjs\b"), "React.js"),
    (re.compile(r"\bNextjs\b"), "Next.js"),
)


def _code_checks(lines: list) -> list:
    """Mistakes code can find for sure: repeated words, lowercase starts, lone 'i', common resume typos, and brand casing."""
    out = []
    for slot, text in lines:
        m = re.search(r"\b(\w{2,})\s+\1\b", text, re.I)
        if m and not m.group(1).isdigit():
            out.append({"slot": slot, "text": m.group(0), "fix": m.group(1), "kind": "grammar", "why": "The same word is written twice."})
        if (slot == "summary" or ":b:" in slot or slot.startswith("ach:")) and text[:1].islower():
            word = text.split(" ", 1)[0]
            out.append({"slot": slot, "text": word, "fix": word[:1].upper() + word[1:], "kind": "style", "why": "Start the line with a capital letter."})
        m = re.search(r"(?:^|\s)(i)(?=\s|')", text)
        if m:
            out.append({"slot": slot, "text": f" i " if m.group(0).startswith(" ") else "i ", "fix": " I " if m.group(0).startswith(" ") else "I ",
                        "kind": "grammar", "why": "\"I\" is always a capital letter."})
        for tm in scoring.COMMON_TYPO_RE.finditer(text):
            raw_w = tm.group(0)
            corr = scoring.COMMON_TYPO_MAP.get(raw_w.lower(), "")
            if corr:
                fixed_w = (corr[:1].upper() + corr[1:]) if raw_w[:1].isupper() and not corr[:1].isupper() else corr
                if fixed_w != raw_w:
                    out.append({"slot": slot, "text": raw_w, "fix": fixed_w, "kind": "spelling", "why": f"\"{raw_w}\" is misspelled; write \"{fixed_w}\"."})
        for pat, brand in _BRAND_CASING:
            bm = pat.search(text)
            if bm and bm.group(0) != brand and "http" not in text[max(0, bm.start() - 12):bm.end() + 4].lower():
                out.append({"slot": slot, "text": bm.group(0), "fix": brand, "kind": "spelling", "why": f"Standardize official tool casing to \"{brand}\"."})
    return out


_KEEP_UPPER_WORDS = set(truth._SAFE_ACRONYMS) | {
    "aws", "sql", "bi", "mis", "ai", "ml", "etl", "crm", "erp", "kpi", "kpis", "sop", "sops", "hr", "hris", "ats",
    "lms", "ui", "ux", "html", "css", "js", "ts", "pdf", "ga4", "icd", "cpt", "ehr", "emr", "hipaa", "gaap", "ifrs",
    "b2b", "b2c", "api", "apis", "ci", "cd", "roi", "cfa", "pmp", "shrm", "ms", "it", "sde", "rpa", "sfdc",
}


def _clean_text_mechanics(text: str) -> str:
    """Applies safe deterministic typo, ALL-CAPS, comma-spacing, brand-casing, and repeated-word fixes."""
    s = str(text or "").strip()
    if not s:
        return ""
    words_alpha = re.findall(r"[A-Za-z]+", s)
    if len(words_alpha) >= 5 and sum(w.isupper() for w in words_alpha) >= len(words_alpha) * 0.75:
        def _decap(m):
            tok = m.group(0)
            low = tok.lower()
            if low in _KEEP_UPPER_WORDS or (len(tok) <= 4 and tok.isupper() and any(ch.isdigit() for ch in s)):
                return tok.upper() if low in _KEEP_UPPER_WORDS else tok.lower()
            return low
        s = re.sub(r"\b[A-Za-z]+\b", _decap, s)
        s = s[:1].upper() + s[1:]
    s = re.sub(r"([A-Za-z]),([A-Za-z]{2,})", r"\1, \2", s)
    s = re.sub(r"(?:^|\s)i(?=\s|')", lambda m: " I" if m.group(0).startswith(" ") else "I", s)
    s = re.sub(r"\b([A-Za-z]{2,})\s+\1\b", r"\1", s, flags=re.I)
    for tm in list(scoring.COMMON_TYPO_RE.finditer(s)):
        raw_w = tm.group(0)
        corr = scoring.COMMON_TYPO_MAP.get(raw_w.lower(), "")
        if corr:
            fixed_w = (corr[:1].upper() + corr[1:]) if raw_w[:1].isupper() and not corr[:1].isupper() else corr
            s = re.sub(rf"\b{re.escape(raw_w)}\b", fixed_w, s)
    for pat, brand in _BRAND_CASING:
        if "http" not in s.lower():
            s = pat.sub(brand, s)
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def _clean_date_str(dt: str) -> str:
    s = str(dt or "").strip()
    if scoring.PLACEHOLDER_TOKEN_RE.match(s):
        return ""
    # Normalize "Jan'23 -Mar'24" -> "Jan 2023 - Mar 2024", "August. 2024 – October, 2024" -> "August 2024 – October 2024"
    s = re.sub(r"\b([A-Za-z]{3,9})'(\d{2})\b", lambda m: f"{m.group(1)} {'19' if int(m.group(2)) > 40 else '20'}{m.group(2)}", s)
    s = re.sub(r"\b([A-Za-z]{3,9})[.,]\s*((?:19|20)\d{2})\b", r"\1 \2", s)
    s = re.sub(r"\s*[-–—]\s*", " - ", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def _sort_key_date(it: dict) -> tuple[int, int]:
    dt = str(it.get("dates") or "").strip()
    if not dt:
        return (-1, -1)
    found = list(scoring.DATE_RE.finditer(dt))
    if not found:
        return (-1, -1)
    start = scoring._month(found[0], False)
    if scoring.ONGOING_RE.search(dt):
        return (999999, start)
    end = scoring._month(found[1], True) if len(found) >= 2 else (start + (0 if (found[0].group(1) or found[0].group(2)) else 11))
    return (end, start)


_NOISE_BULLET_RE = re.compile(
    r"^\s*(?:attended\s+(?:daily|weekly|team|regular)\s+meetings?|"
    r"checked\s+emails?\s*(?:daily|regularly)?|"
    r"used\s+(?:ms\s+)?(?:word|email)\s+and\s+(?:email|internet)|"
    r"completed\s+assigned\s+(?:tasks?|duties)(?:\s+on\s+time)?|"
    r"worked\s+as\s+a\s+team\s+member)\s*[.!]?\s*$",
    re.I,
)


_INST_KW_RE = re.compile(r"\b(university|institute|college|school|academy|polytechnic|iit|nit|iiit|iim|bits|vidyapeeth)\b", re.I)
_GRADE_EMBED_RE = re.compile(r"\s*(?:\(|[|–—,-]\s*)((?:c?gpa|cpi|grade|percentage|aggregate)\s*[:=]?\s*[\d.]+(?:\s*/\s*\d+(?:\.\d+)?)?%?|\d{2}(?:\.\d+)?%)(?:\))?\s*$", re.I)
_YEAR_EMBED_RE = re.compile(r"\s*(?:\(|[|,–—-]\s*)((?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+)?(?:19|20)\d{2}(?:\s*[-–—to]+\s*(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+)?(?:(?:19|20)\d{2}|present|current|expected|ongoing))?)\)?\s*$", re.I)
_DEG_ACRONYM_RE = re.compile(
    r"^(MBA|BBA|BCA|MCA|B\.?\s*Tech\.?|M\.?\s*Tech\.?|B\.?\s*Sc\.?|M\.?\s*Sc\.?|B\.?\s*Com\.?|M\.?\s*Com\.?|B\.?\s*E\.?|M\.?\s*E\.?|Ph\.?\s*D\.?)(?=\s|$|[-–—,:;(])"
)
_DEG_FULL_MAP = {
    "MBA": "Master of Business Administration (MBA)",
    "BBA": "Bachelor of Business Administration (BBA)",
    "BCA": "Bachelor of Computer Applications (BCA)",
    "MCA": "Master of Computer Applications (MCA)",
    "BTECH": "Bachelor of Technology (B.Tech)",
    "MTECH": "Master of Technology (M.Tech)",
    "BSC": "Bachelor of Science (B.Sc)",
    "MSC": "Master of Science (M.Sc)",
    "BCOM": "Bachelor of Commerce (B.Com)",
    "MCOM": "Master of Commerce (M.Com)",
    "BE": "Bachelor of Engineering (B.E.)",
    "ME": "Master of Engineering (M.E.)",
    "PHD": "Doctor of Philosophy (Ph.D.)",
}


def _format_edu_entry(edu: dict) -> dict:
    """Normalizes an education entry into clean ATS Degree / Institution / Dates / Details without fabrication."""
    out = dict(edu)
    for fld in ("degree", "school", "dates", "details"):
        v = str(out.get(fld) or "").strip()
        out[fld] = "" if scoring.PLACEHOLDER_TOKEN_RE.match(v) else _clean_text_mechanics(v)

    deg, sch, dts, det = out["degree"], out["school"], out["dates"], out["details"]
    if not sch and deg:
        for sep in (" — ", " – ", " | ", " - "):
            if sep in deg:
                left_p, right_p = [x.strip() for x in deg.split(sep, 1)]
                if _INST_KW_RE.search(right_p):
                    deg, sch = left_p, right_p
                    break
        if not sch and ", " in deg:
            left_p, right_p = [x.strip() for x in deg.split(", ", 1)]
            if _INST_KW_RE.search(right_p):
                deg, sch = left_p, right_p

    for src_name, txt in (("school", sch), ("degree", deg)):
        if not det and txt:
            gm = _GRADE_EMBED_RE.search(txt)
            if gm:
                det = _clean_text_mechanics(gm.group(1))
                cleaned = txt[:gm.start()].rstrip(" ,|-–—")
                if src_name == "school":
                    sch = cleaned
                else:
                    deg = cleaned
        cur = sch if src_name == "school" else deg
        if not dts and cur:
            ym = _YEAR_EMBED_RE.search(cur)
            if ym:
                dts = ym.group(1).strip()
                cleaned = cur[:ym.start()].rstrip(" ,|-–—")
                if src_name == "school":
                    sch = cleaned
                else:
                    deg = cleaned

    if deg and not re.search(r"\b(bachelor|master|doctor|associate|diploma)\b", deg, re.I):
        m = _DEG_ACRONYM_RE.match(deg)
        if m:
            canon = re.sub(r"[\s.]+", "", m.group(1)).upper()
            full_deg = _DEG_FULL_MAP.get(canon)
            if full_deg:
                rest = re.sub(r"^[\s,:;\-–—]+", "", deg[m.end():]).strip()
                rest = re.sub(r"^in\s+", "", rest, flags=re.I).strip()
                deg = f"{full_deg} — {rest}" if rest else full_deg
    if deg:
        deg = re.sub(r"\s+[-–]\s+", " — ", deg, count=1)

    if sch:
        sch = re.sub(
            r"^([^,]+?(?:university|institute|college|school|academy|polytechnic|iit|nit|iiit|iim|bits)[^,]*),\s*(.+)$",
            r"\1 · \2",
            sch,
            flags=re.I,
        )

    out["degree"] = deg
    out["school"] = sch
    out["dates"] = _clean_date_str(dts) if dts else ""
    out["details"] = det
    return out


def prune_and_clean_doc(doc: dict) -> dict:
    """Removes placeholders, PII/declaration/hobbies clutter, soft-skill fluff, and duplicate/noise lines; fixes grammar, tense, dates & order."""
    d = copy.deepcopy(doc if isinstance(doc, dict) else {})
    if scoring.PLACEHOLDER_TOKEN_RE.match(str(d.get("title") or "").strip()):
        d["title"] = ""
    d["contact"] = [
        str(c).strip() for c in (d.get("contact") or [])
        if str(c).strip() and not scoring.PLACEHOLDER_TOKEN_RE.match(str(c).strip()) and not scoring.BOILERPLATE_RESUME_RE.search(str(c))
    ]
    if d.get("summary"):
        sents = [s for s in re.split(r"(?<=[.!?])\s+", str(d["summary"])) if s and not scoring.BOILERPLATE_RESUME_RE.search(s)]
        d["summary"] = _clean_text_mechanics(" ".join(sents))
    clean_groups = []
    seen_sk: set[str] = set()
    seen_exact_sk: set[str] = set()
    for g in d.get("skills") or []:
        if not isinstance(g, dict) or re.search(r"\bsoft\s*skills?\b", str(g.get("category") or ""), re.I):
            continue
        kept = []
        for it in g.get("items") or []:
            for raw_part in re.split(r"[,;]+", str(it)):
                s = _clean_text_mechanics(raw_part)
                if not s or scoring.PLACEHOLDER_TOKEN_RE.match(s) or scoring.SOFT_SKILL_FLUFF_RE.match(s):
                    continue
                ns = norm(s)
                is_comp = len(scoring.terms_in(s)) >= 2 and ns not in scoring.VOCAB
                keys = _skill_keys(s)
                if (is_comp and ns in seen_exact_sk) or (not is_comp and (keys & seen_sk)):
                    continue
                seen_sk.update(keys)
                if ns:
                    seen_exact_sk.add(ns)
                kept.append(s)
        if kept:
            clean_groups.append({"category": str(g.get("category") or "Skills").strip(), "items": kept})
    d["skills"] = clean_groups
    for sec in ("experience", "projects"):
        cleaned_items = []
        for it in d.get(sec) or []:
            if not isinstance(it, dict):
                continue
            it = dict(it)
            for fld in ("role", "company", "location", "name", "tech"):
                if fld in it and scoring.PLACEHOLDER_TOKEN_RE.match(str(it.get(fld) or "").strip()):
                    it[fld] = ""
            is_ended_job = False
            if "dates" in it:
                it["dates"] = _clean_date_str(it.get("dates", ""))
                is_ended_job = bool(it["dates"]) and not scoring.ONGOING_RE.search(it["dates"]) and scoring.parse_range(it["dates"]) is not None
            dedup_b: list[str] = []
            for b in it.get("bullets") or []:
                bs = _clean_text_mechanics(str(b))
                if not bs or scoring.PLACEHOLDER_TOKEN_RE.match(bs) or scoring.BOILERPLATE_RESUME_RE.search(bs):
                    continue
                if _NUMERIC_BLANK_RE.search(bs):
                    bs = _strip_blank_clauses(bs)
                if sec == "experience":
                    bs = _fix_past_tense_opener(bs, is_ended_job)
                if bs[:1].islower():
                    bs = bs[:1].upper() + bs[1:]
                if any(truth.similarity_ratio(prev, bs) >= 0.92 for prev in dedup_b):
                    continue
                dedup_b.append(bs)
            if len(dedup_b) >= 2:
                non_noise = [x for x in dedup_b if not _NOISE_BULLET_RE.match(x)]
                if non_noise:
                    dedup_b = non_noise
            if not dedup_b and (it.get("bullets") or []):
                dedup_b = [_clean_text_mechanics(str(it["bullets"][0]))]
            it["bullets"] = dedup_b
            cleaned_items.append(it)
        if sec == "experience" and sum(1 for x in cleaned_items if _sort_key_date(x)[0] >= 0) >= 2:
            cleaned_items.sort(key=_sort_key_date, reverse=True)
        d[sec] = cleaned_items
    edu_cleaned = []
    for edu in d.get("education") or []:
        if isinstance(edu, dict):
            edu_cleaned.append(_format_edu_entry(edu))
    if sum(1 for x in edu_cleaned if _sort_key_date(x)[0] >= 0) >= 2:
        edu_cleaned.sort(key=_sort_key_date, reverse=True)
    d["education"] = edu_cleaned
    if d.get("customSections"):
        d["customSections"] = [
            cs for cs in d["customSections"]
            if isinstance(cs, dict) and not scoring._CLUTTER_HEAD_RE.search(str(cs.get("title") or ""))
        ]
    certs, seen_c = [], set()
    for c in d.get("certifications") or []:
        cs = _clean_text_mechanics(str(c))
        if cs and not scoring.PLACEHOLDER_TOKEN_RE.match(cs) and not scoring.BOILERPLATE_RESUME_RE.search(cs) and norm(cs) not in seen_c:
            seen_c.add(norm(cs))
            certs.append(cs)
    d["certifications"] = certs
    achs, seen_a = [], set()
    for a in d.get("achievements") or []:
        as_ = _clean_text_mechanics(str(a))
        if as_ and not scoring.PLACEHOLDER_TOKEN_RE.match(as_) and not scoring.BOILERPLATE_RESUME_RE.search(as_) and norm(as_) not in seen_a:
            seen_a.add(norm(as_))
            achs.append(as_)
    d["achievements"] = achs
    return d


def enhance_deterministic(doc: dict, f: Facts, field: str = "") -> tuple[dict, list[str]]:
    """Deterministic zero-fabrication enhancement pass: aligns title/summary, surfaces verified/compound/cert skills,
    polishes passive/misspelled/wrong-tense bullets, prunes N/A/hobbies clutter, sorts timeline, and chooses industry section order."""
    d = copy.deepcopy(doc if isinstance(doc, dict) else {})
    seniority_ok = {w.lower().rstrip(".") for w in SENIOR_RE.findall(f.source)}
    cur_t = str(d.get("title") or "").strip()
    if not cur_t or scoring.PLACEHOLDER_TOKEN_RE.match(cur_t) or (len(cur_t.split()) == 1 and cur_t.lower() in ("executive", "associate", "fresher", "staff")):
        cand_t = one_line(f.data.get("targetRole"), 80)
        if cand_t:
            cand_clean = " ".join(w for w in cand_t.split() if not SENIOR_RE.fullmatch(w) or w.lower().rstrip(".") in seniority_ok).strip(" -/|")
            if cand_clean:
                d["title"] = cand_clean
    cur_s = str(d.get("summary") or "").strip()
    if not cur_s or scoring.OBJECTIVE_FLUFF_RE.search(cur_s) or len(cur_s.split()) < 8 or not any(scoring.proves(k["keyword"], norm(cur_s)) for k in f.keywords[:10]):
        fb_sum = _fallback_summary(f)
        if fb_sum:
            d["summary"] = fb_sum
    d["skills"] = _with_extra(clean_skills({"skills": d.get("skills") or []}, f) or list(d.get("skills") or []), f.extra)
    for sec in ("experience", "projects"):
        items = d.get(sec) or []
        for idx, it in enumerate(items):
            if not isinstance(it, dict):
                continue
            dt_s = str(it.get("dates") or "")
            is_end = (sec == "experience") and bool(dt_s.strip()) and not scoring.ONGOING_RE.search(dt_s) and scoring.parse_range(dt_s) is not None
            new_buls = []
            for b in it.get("bullets") or []:
                pol = _polish_bullet(b, f, is_ended_job=is_end)
                new_buls.append(pol or b)
            items[idx]["bullets"] = new_buls
    d = prune_and_clean_doc(d)
    fld = str(field or "").strip().lower()
    if not fld or fld == "other":
        fld = scoring.infer_field(d, f.data.get("targetRole") or "", f.full_jd)
    rec_order = scoring.expected_section_order(fld, scoring.years_in(d))
    return pipeline.tidy_resume(d), rec_order


def build_audit_summary(orig: dict, doc: dict, keywords: list | None = None, layout_flags: dict | None = None) -> dict:
    """Computes an exact, transparent audit diff of what was Removed, Shortened, Improved, and Added on Dream CV."""
    o = orig if isinstance(orig, dict) else {}
    d = doc if isinstance(doc, dict) else {}
    kws = [k for k in (keywords or []) if isinstance(k, dict) and k.get("keyword")]
    diag_o = scoring.audit_resume_content(o, kws, "", layout_flags)
    removed, shortened, improved, added = [], [], [], []

    for h_lbl in diag_o["templateHazards"]:
        removed.append(f"Template hazard removed: converted {h_lbl} into a single-column ATS-parseable structure")
    d_text = pipeline.resume_as_text(d)
    o_text = pipeline.resume_as_text(o)
    for slot, pv in diag_o["placeholders"]:
        removed.append(f"Removed placeholder '{pv}' from {slot}")
    for slot, bv in diag_o["boilerplate"]:
        if bv not in d_text:
            removed.append(f"Removed non-ATS boilerplate/PII from {slot}: “{one_line(bv, 70)}”")
    d_skill_items = [str(x) for g in (d.get("skills") or []) if isinstance(g, dict) for x in (g.get("items") or [])]
    d_skill_norms = {norm(x) for x in d_skill_items}
    for _, fl in diag_o["fluffSkills"]:
        if norm(fl) not in d_skill_norms:
            removed.append(f"Removed soft-skill/filler item '{fl}' from Skills")
    for _, dup in diag_o["duplicateSkills"]:
        removed.append(f"Deduplicated repeated skill '{dup}'")
    o_cliches = sorted({m.lower() for m in scoring.CLICHE_RE.findall(o_text)})
    d_cliches = {m.lower() for m in scoring.CLICHE_RE.findall(d_text)}
    gone_cliches = [c for c in o_cliches if c not in d_cliches]
    if gone_cliches:
        removed.append("Removed overused clichés: " + ", ".join(gone_cliches[:6]))

    # Headline & Summary additions / improvements
    o_title, d_title = str(o.get("title") or "").strip(), str(d.get("title") or "").strip()
    if d_title and not o_title:
        added.append(f"Added target-aligned headline role: '{d_title}'")
    elif d_title and norm(d_title) != norm(o_title):
        improved.append(f"Aligned headline role: '{o_title}' → '{d_title}'")

    o_sum, d_sum = str(o.get("summary") or "").strip(), str(d.get("summary") or "").strip()
    if d_sum and not o_sum:
        added.append(f"Added tailored 2-line ATS professional summary ({len(d_sum.split())} words)")
    elif d_sum and norm(d_sum) != norm(o_sum):
        ow, nw = len(o_sum.split()), len(d_sum.split())
        if ow > nw + 6:
            shortened.append(f"Shortened bloated summary ({ow} → {nw} words)")
        improved.append("Rewrote professional summary around verified JD tools and delivery strengths")

    # Skills added from verified profile evidence
    o_skill_keys: set[str] = set()
    for g in o.get("skills") or []:
        for x in (g.get("items") or []) if isinstance(g, dict) else []:
            o_skill_keys.update(_skill_keys(str(x)))
    newly_surfaced_skills = [x for x in d_skill_items if not (_skill_keys(x) & o_skill_keys)]
    if newly_surfaced_skills:
        added.append("Added profile-verified skills to Skills section: " + ", ".join(newly_surfaced_skills[:10]))

    # Section-wise bullet improvements, shortenings, passive-opener removals & grammar fixes
    for sec, pfx in (("experience", "exp"), ("projects", "proj")):
        o_list = o.get(sec) or []
        d_list = d.get(sec) or []
        for i, o_it in enumerate(o_list):
            if not isinstance(o_it, dict):
                continue
            label = o_it.get("role") or o_it.get("name") or f"{sec}[{i}]"
            d_it = next(
                (x for x in d_list if isinstance(x, dict) and norm(x.get("role") or x.get("name")) == norm(o_it.get("role") or o_it.get("name"))),
                d_list[i] if i < len(d_list) and isinstance(d_list[i], dict) else None,
            )
            if not d_it:
                continue
            o_buls = [str(b) for b in (o_it.get("bullets") or [])]
            d_buls = [str(b) for b in (d_it.get("bullets") or [])]
            if len(d_buls) < len(o_buls):
                removed.append(f"Pruned {len(o_buls) - len(d_buls)} redundant/boilerplate line(s) in {label}")
            for j, (ob, db) in enumerate(zip(o_buls, d_buls)):
                if norm(ob) == norm(db):
                    continue
                ow, nw = len(ob.split()), len(db.split())
                of, nf = scoring.bullet_facts(ob, []), scoring.bullet_facts(db, [])
                if of["weakStart"] and not nf["weakStart"]:
                    first_two = " ".join(ob.split()[:2])
                    removed.append(f"Removed passive opener '{first_two}' in {pfx}:{i}:b:{j}")
                if ow >= 26 and nw <= ow - 5:
                    shortened.append(f"Shortened {pfx}:{i}:b:{j} ({ow} → {nw} words)")
                improved.append(f"Upgraded {pfx}:{i}:b:{j} ({label}): stronger action verb, clarity & JD alignment")

    for oc, dc in zip(o.get("certifications") or [], d.get("certifications") or []):
        if str(oc).strip() != str(dc).strip():
            improved.append(f"Corrected certification formatting/spelling: '{oc}' → '{dc}'")

    # Track removed clutter custom sections & fixed reverse-chronological ordering
    for cs in (o.get("customSections") or []):
        if isinstance(cs, dict) and scoring._CLUTTER_HEAD_RE.search(str(cs.get("title") or "")):
            removed.append(f"Removed non-ATS clutter section '{cs.get('title')}'")
    tl_o = scoring.validate_timeline(o)
    tl_d = scoring.validate_timeline(d)
    if tl_o["outOfOrder"] and not tl_d["outOfOrder"]:
        improved.append("Sorted work experience into standard reverse-chronological order (newest first)")
    if tl_o["malformed"] and not tl_d["malformed"]:
        improved.append("Standardized date formatting across Experience and Education")

    # Surface exact JD keywords newly matched or promoted to active work context on Dream CV
    o_norm, d_norm = norm(o_text), norm(d_text)
    promoted_jd = []
    missing_jd = []
    for k in kws:
        kw = k["keyword"]
        in_d = scoring.proves(kw, d_norm)
        if not in_d:
            missing_jd.append(kw)
        elif not re.search(rf"(?<![a-z0-9]){re.escape(kw.lower())}(?![a-z0-9])", o_text.lower()) and re.search(rf"(?<![a-z0-9]){re.escape(kw.lower())}(?![a-z0-9])", d_text.lower()):
            promoted_jd.append(kw)
    if promoted_jd:
        added.append("Mirrored exact JD keywords from verified profile work: " + ", ".join(promoted_jd[:10]))

    return {
        "removed": list(dict.fromkeys(removed))[:25],
        "shortened": list(dict.fromkeys(shortened))[:15],
        "improved": list(dict.fromkeys(improved))[:25],
        "added": list(dict.fromkeys(added))[:20],
        "missingForJd": list(dict.fromkeys(missing_jd))[:15],
        "counts": {
            "removed": len(dict.fromkeys(removed)),
            "shortened": len(dict.fromkeys(shortened)),
            "improved": len(dict.fromkeys(improved)),
            "added": len(dict.fromkeys(added)),
        },
    }


def grammar(settings, doc: dict) -> list:
    doc = pipeline.tidy_resume(doc)
    lines = lines_of(doc)
    if not lines:
        return []
    by_slot = dict(lines)
    found = _code_checks(lines)
    ai = _ask(settings, "grammar", prompts.grammar_prompt("\n".join(f"{s}: {t}" for s, t in lines)), prompts.GRAMMAR_SYSTEM,
              prompts.grammar_schema, 0, 75, fake="grammar")
    for x in _list(ai.get("issues")):
        if not isinstance(x, dict):
            continue
        slot, text, fix = one_line(x.get("slot"), 40), one_line(x.get("text"), 200), one_line(x.get("fix"), 240)
        line = by_slot.get(slot)
        if not line or not text or text not in line or not fix or fix == text:
            continue
        if truth.Check(line).numbers(fix) != fix:        # a correction may never change or add a number
            continue
        found.append({"slot": slot, "text": text, "fix": fix, "kind": x.get("kind") if x.get("kind") in ("spelling", "grammar", "style") else "grammar",
                      "why": one_line(x.get("why"), 200)})
    out, seen = [], set()
    for x in found:
        key = (x["slot"], x["text"])
        if key not in seen:
            seen.add(key)
            out.append({"id": _id(), **x, "line": by_slot[x["slot"]]})
    return out[:40]


# ---------------------------------------------------------------- the job description from a PDF
def pdf_text(settings, pdf_b64: str) -> str:
    usage, deadline, status = Usage(), time.time() + 90, "failed"
    try:
        if settings.fake_ai:
            text = (pipeline._fake("role_skills") or "") * 3
        else:
            parts = [{"inline_data": {"mime_type": "application/pdf", "data": pdf_b64}}, {"text": prompts.JD_FROM_PDF}]
            text = Gemini(settings).generate("jd-pdf", parts, {"temperature": 0}, usage, deadline, timeout_cap=90)[1]
        status = "ok"
    except AIError as e:
        raise ApiError(502, "We could not read this PDF right now. Please try again, or paste the text.", "ai") from e
    finally:
        usage.write(settings.log_dir, status, settings.usd_inr)
    return clean(str(text or "")).strip()
