"""All /api routes. Every route returns (status, body, headers). Body is a dict (JSON) or bytes."""
from __future__ import annotations

import copy
import re
import threading
import time

import auth
import catalog
import docx_export
import dream
import drive
import jobpost
import jobs
import pipeline
import scoring
import store
import truth
from errors import ApiError
from textutil import clean, norm, one_line, read_upload

SLOT_RE = re.compile(r"^(name|title|summary|contact|skill:\d{1,2}|cert:\d{1,2}|ach:\d{1,2}|custom:\d{1,2}:\d{1,2}|exp:\d{1,2}:(role|company|dates|location|b:\d{1,2})"
                     r"|proj:\d{1,2}:(name|tech|b:\d{1,2})|edu:\d{1,2}:(degree|school|dates|details))$")
PRO_TEMPLATES = ("slate", "serif", "mono", "ocean", "jake", "moderncv", "awesome")
TEMPLATES = ("word", "aurora", "classic", "slate", "serif", "mono", "ocean", "jake", "moderncv", "awesome")
MIN_TARGET_JD = 80
VERSION_ID_RE = re.compile(r"^[a-z0-9]{6,16}$")
PROOF_RE = re.compile(r"^https?://[^\s]{4,280}$")
SECTION_KEY_RE = re.compile(r"^(summary|skills|experience|projects|education|certifications|achievements|custom:\d{1,2})$")


class Request:
    def __init__(self, method, path, query, headers, body, ip, secure):
        self.method, self.path, self.query, self.headers, self.body, self.ip, self.secure = method, path, query, headers, body, ip, secure
        self._user, self._token, self._looked = None, "", False

    def user(self):
        if not self._looked:
            self._user, self._token = auth.user_from_cookie(self.headers.get("Cookie", ""))
            self._looked = True
        return self._user

    def need_user(self) -> dict:
        u = self.user()
        if not u:
            raise ApiError(401, "Please log in to continue.", "login")
        return u


def _me(user, s) -> dict:
    if not user:
        return {"user": None}
    used, limit = store.user_quota(user["id"])
    owner = user["email"].lower() in s.owner_emails
    plan = auth.user_plan(user, s)
    plan_meta = auth.PLANS.get(plan, auth.PLANS["free"])
    return {
        "user": {k: user[k] for k in ("name", "email", "role", "createdAt")},
        "plan": plan,
        "planName": plan_meta["name"],
        "paid": auth.is_paid(user, s),
        "pro": auth.is_pro(user, s),
        "features": auth.plan_features(plan),
        "proUntil": user.get("proUntil", 0),
        "checksUsed": used,
        "checkLimit": None if owner else limit,
        "checksLeft": None if owner else max(0, limit - used),
    }


def _login_response(req, s, user, token, exp):
    return 200, {"ok": True, **_me(user, s)}, {"Set-Cookie": auth.session_cookie(token, exp, req.secure)}


def _redact_report_for_free(data: dict, edits: dict, live: dict) -> tuple[dict, dict, dict]:
    """Server-side paywall redaction for Start (Free) users:
    - Preserves Current CV ATS score, red-line issue quote positions (no problem/fix text), and high-level keyword counts.
    - Strips exact keyword names, issue explanations/fixes, Dream CV content/ATS score, suggestions, and Pro tools."""
    d = copy.deepcopy(data)
    ed = {**edits, "dream": None, "versions": []}
    lv = copy.deepcopy(live)
    kws_src = [k for k in (lv.get("baseKeywords") or lv.get("keywords") or d.get("keywords") or []) if not k.get("satisfiedAlternative")]
    matched_n = sum(1 for k in kws_src if k.get("label") in ("Demonstrated", "Mentioned only"))
    total_n = len(kws_src)
    missing_n = max(0, total_n - matched_n)

    cur_score = int(lv.get("currentCvScore") or lv.get("beforeScore") or (d.get("score") or {}).get("overall") or 0)
    lv["overall"] = cur_score
    lv["currentCvScore"] = cur_score
    lv["beforeScore"] = cur_score
    lv["dreamCvScore"] = None
    lv["dreamStarted"] = False
    lv["dreamComplete"] = False
    lv["dreamLocked"] = True
    lv["keywordsLocked"] = True
    lv["keywordStats"] = {"total": total_n, "matched": matched_n, "missing": missing_n}
    lv["keywords"] = []
    lv["baseKeywords"] = []
    lv["requirements"] = []
    lv["skillGaps"] = []
    lv["auditSummary"] = None
    lv["literalMismatches"] = []
    lv["listedOnlyMessage"] = ""

    raw_issues = d.get("issues") or []
    d["issues"] = [
        {"severity": i.get("severity", "medium"), "area": "", "original": i.get("original", ""), "problem": "", "fix": "", "locked": True}
        for i in raw_issues if isinstance(i, dict) and i.get("original")
    ]
    if isinstance(d.get("dream"), dict):
        dr = d["dream"]
        dr_issues = [
            {"id": x.get("id", ""), "kind": x.get("kind", "structure"), "label": "Locked issue", "quote": x.get("quote", ""),
             "problem": "", "why": "", "fix": "", "locked": True}
            for x in (dr.get("issues") or []) if isinstance(x, dict)
        ]
        d["dream"] = {
            "at": dr.get("at"), "issues": dr_issues, "changes": [], "alreadyStrong": [],
            "titleOptions": [], "roles": [], "summary": "", "skills": [], "skillsToDevelop": [],
            "certifications": [], "projectIdeas": [], "locked": True,
        }
    d["keywords"] = []
    d["requirements"] = []
    d["skillRadar"] = []
    d["skillGaps"] = []
    d["suggestions"] = []
    d["learningPlan"] = []
    d["coverLetter"] = ""
    d["interview"] = []
    d["topActions"] = []
    d["verdict"] = ""
    d["strengths"] = []
    d["bullets"] = [
        {"slot": b.get("slot"), "where": b.get("where"), "text": b.get("text"),
         "facts": {"weakStart": bool((b.get("facts") or {}).get("weakStart")), "metric": bool((b.get("facts") or {}).get("metric"))},
         "locked": True}
        for b in (d.get("bullets") or []) if isinstance(b, dict)
    ]
    if isinstance(d.get("score"), dict):
        d["score"] = {**d["score"], "overall": cur_score, "projected": cur_score, "literalMismatches": []}
    return d, ed, lv


def _report(req, rid):
    got = store.get_report(req.need_user()["id"], str(rid))
    if not got:
        raise ApiError(404, "We could not find this report. It may have been deleted.")
    return got


def _clean_edits(body: dict, data: dict) -> dict:
    ids = {x["id"] for x in data.get("suggestions") or []}
    applied = [str(x) for x in (body.get("applied") or []) if str(x) in ids][:60] if isinstance(body.get("applied"), list) else []
    manual = {}
    if isinstance(body.get("manual"), dict):
        for k, v in list(body["manual"].items())[:300]:
            if SLOT_RE.match(str(k)) and isinstance(v, str):
                manual[str(k)] = re.sub(r"\s+", " ", clean(v)).strip()[:3000]
    extra = [one_line(x, 60) for x in (body.get("extraSkills") or [])][:30] if isinstance(body.get("extraSkills"), list) else []
    template = body.get("template") if body.get("template") in TEMPLATES else "aurora"
    dismissed = [str(x) for x in (body.get("dismissed") or []) if str(x) in ids][:60] if isinstance(body.get("dismissed"), list) else []
    certs = [one_line(x, 200) for x in (body.get("addedCerts") or []) if isinstance(x, str)][:10] if isinstance(body.get("addedCerts"), list) else []
    out = {"applied": list(dict.fromkeys(applied)), "manual": manual, "extraSkills": [x for x in extra if x], "template": template,
           "dismissed": [x for x in dict.fromkeys(dismissed) if x not in applied],   # a suggestion you accepted is not dismissed
           "addedCerts": list(dict.fromkeys(c for c in certs if c)),                  # certificates the user typed themselves
           "eduAccepted": bool(body.get("eduAccepted"))}
    if isinstance(body.get("dream"), dict):          # the Dream CV the user edits (a new resume, same shape as the profile)
        out["dream"] = pipeline.tidy_resume(body["dream"])
    versions = []
    for v in (body.get("versions") or [])[:12] if isinstance(body.get("versions"), list) else []:
        if isinstance(v, dict) and isinstance(v.get("dream"), dict) and VERSION_ID_RE.match(str(v.get("id") or "")):
            versions.append({"id": str(v["id"]), "name": one_line(v.get("name"), 60) or "Saved version",
                             "at": int(v.get("at") or 0) if str(v.get("at") or "0").isdigit() else 0,
                             "template": v.get("template") if v.get("template") in TEMPLATES else "aurora",
                             "dream": pipeline.tidy_resume(v["dream"])})
    out["versions"] = versions
    if isinstance(body.get("rejected"), list):     # suggestions the user dismissed (shown apart, restorable)
        out["rejected"] = [str(x)[:120] for x in body["rejected"][:300] if isinstance(x, str) and re.fullmatch(r"[\w:.\- ]{1,120}", x)]
    if isinstance(body.get("coverLetter"), str):     # the user's own edited cover letter (absent = use the original)
        out["coverLetter"] = clean(body["coverLetter"]).replace("\r", "").strip("\n")[:6000]
    if isinstance(body.get("certLinks"), dict):
        cl = {}
        for k, v in list(body["certLinks"].items())[:30]:
            ck, uv = one_line(k, 200), one_line(v, 400)
            if ck and PROOF_RE.match(uv):
                cl[ck] = uv
        out["certLinks"] = cl
    if isinstance(body.get("sectionOrder"), list):
        so = []
        for x in body["sectionOrder"][:20]:
            sx = str(x or "").strip()
            if SECTION_KEY_RE.match(sx) and sx not in so:
                so.append(sx)
        if so:
            out["sectionOrder"] = so
    return out


def _has_dream_body(doc) -> bool:
    if not isinstance(doc, dict):
        return False
    return bool(
        str(doc.get("title") or "").strip()
        or str(doc.get("summary") or "").strip()
        or (doc.get("skills") or [])
        or (doc.get("experience") or [])
        or (doc.get("projects") or [])
        or (doc.get("certifications") or [])
        or (doc.get("achievements") or [])
        or (doc.get("customSections") or [])
    )


def _dream_started(edits: dict) -> bool:
    doc = edits.get("dream") if isinstance(edits, dict) else None
    return isinstance(doc, dict) and (_has_dream_body(doc) or bool(edits.get("eduAccepted") and (doc.get("education") or [])))


def _orig_substantive_bullets(item: dict) -> list[str]:
    raw = [str(b or "").strip() for b in (item.get("bullets") or []) if str(b or "").strip()]
    clean = [
        b for b in raw
        if not scoring.BOILERPLATE_RESUME_RE.search(b) and not scoring.PLACEHOLDER_TOKEN_RE.match(b)
    ]
    non_noise = [b for b in clean if not dream._NOISE_BULLET_RE.match(b)]
    return non_noise or clean


def _bullet_already_handled(ob: str, after_b: str, d_raw_bullets: list[str], d_norm_bullets: set[str], o_sub_count: int) -> bool:
    obs = str(ob or "").strip()
    if not obs or scoring.BOILERPLATE_RESUME_RE.search(obs) or scoring.PLACEHOLDER_TOKEN_RE.match(obs):
        return True
    if dream._NOISE_BULLET_RE.match(obs) and d_raw_bullets:
        return True
    if norm(obs) in d_norm_bullets or norm(after_b) in d_norm_bullets:
        return True
    if o_sub_count and len(d_raw_bullets) >= o_sub_count:
        return True
    return any(truth.similarity_ratio(obs, db) >= 0.45 for db in d_raw_bullets)


def _is_dream_complete(base_resume: dict, dream_doc: dict | None, dream_meta: dict | None = None, rejected=()) -> bool:
    """True only when every required/present section of the resume has been completed on Dream CV."""
    if not isinstance(dream_doc, dict) or not _has_dream_body(dream_doc):
        return False
    base = pipeline.tidy_resume(base_resume or {})
    doc = pipeline.tidy_resume(dream_doc or {})
    rej = set(rejected or ())
    if not str(doc.get("title") or "").strip():
        return False
    if not str(doc.get("summary") or "").strip():
        return False
    if not (doc.get("skills") or []):
        return False
    change_map = {
        str(c.get("slot") or ""): str(c.get("after") or "")
        for c in ((dream_meta or {}).get("changes") or [])
        if isinstance(c, dict)
    }
    for prefix, key, match_keys in (
        ("exp", "experience", ("role", "company")),
        ("proj", "projects", ("name",)),
    ):
        orig_items = base.get(key) or []
        if not orig_items:
            continue
        doc_items = doc.get(key) or []
        if not doc_items:
            return False
        for i, o_it in enumerate(orig_items):
            if f"{prefix}:{i}" in rej:
                continue
            d_it = next(
                (
                    x
                    for x in doc_items
                    if all(norm(x.get(mk)) == norm(o_it.get(mk)) for mk in match_keys)
                ),
                None,
            )
            if d_it is None:
                return False
            d_raw_bullets = [str(b or "") for b in (d_it.get("bullets") or [])]
            d_bullets = {norm(b) for b in d_raw_bullets}
            o_sub_count = len(_orig_substantive_bullets(o_it))
            for j, ob in enumerate(o_it.get("bullets") or []):
                slot = f"{prefix}:{i}:b:{j}"
                if slot in rej:
                    continue
                after_b = change_map.get(slot) or ob
                if not _bullet_already_handled(ob, after_b, d_raw_bullets, d_bullets, o_sub_count):
                    return False
    orig_edu = base.get("education") or []
    if orig_edu and any(f"edu:{i}" not in rej for i in range(len(orig_edu))) and not (doc.get("education") or []):
        return False
    return True


def _progressive_dream_resume(base_resume: dict, dream_doc: dict, dream_meta: dict | None = None, rejected=()) -> dict:
    """Merges accepted Dream CV items & bullets over un-visited original CV items so partial edits never wipe sibling bullets."""
    base = pipeline.tidy_resume(base_resume or {})
    doc = pipeline.tidy_resume(dream_doc or {})
    if _is_dream_complete(base, doc, dream_meta, rejected):
        return doc
    rej = set(rejected or ())
    change_map = {
        str(c.get("slot") or ""): str(c.get("after") or "")
        for c in ((dream_meta or {}).get("changes") or [])
        if isinstance(c, dict)
    }
    merged = copy.deepcopy(doc)
    if not merged.get("name"):
        merged["name"] = base.get("name", "")
    if not merged.get("contact"):
        merged["contact"] = [
            c for c in (base.get("contact") or [])
            if str(c).strip() and not scoring.PLACEHOLDER_TOKEN_RE.match(str(c).strip()) and not scoring.BOILERPLATE_RESUME_RE.search(str(c))
        ]
    for str_sec in ("title", "summary"):
        if not str(merged.get(str_sec) or "").strip():
            bv = str(base.get(str_sec, "") or "").strip()
            if bv and not scoring.PLACEHOLDER_TOKEN_RE.match(bv):
                merged[str_sec] = bv

    # Skills: keep Dream CV categories first and carry un-migrated original technical skills (excluding alias duplicates, placeholders & soft-skill fluff)
    if not (merged.get("skills") or []):
        clean_base_sk = []
        seen_keys: set[str] = set()
        for g in base.get("skills") or []:
            if not isinstance(g, dict) or re.search(r"\bsoft\s*skills?\b", str(g.get("category") or ""), re.I):
                continue
            its = []
            for x in g.get("items") or []:
                xs = str(x or "").strip()
                if not xs or scoring.PLACEHOLDER_TOKEN_RE.match(xs) or scoring.SOFT_SKILL_FLUFF_RE.match(xs):
                    continue
                ks = dream._skill_keys(xs)
                if ks & seen_keys:
                    continue
                seen_keys.update(ks)
                its.append(xs)
            if its:
                clean_base_sk.append({"category": g.get("category") or "Skills", "items": its})
        merged["skills"] = clean_base_sk
    elif base.get("skills"):
        seen_keys = set()
        for g in merged.get("skills") or []:
            for x in (g.get("items") or []):
                if isinstance(x, str):
                    seen_keys.update(dream._skill_keys(x))
        carry = []
        for g in base.get("skills") or []:
            if not isinstance(g, dict) or re.search(r"\bsoft\s*skills?\b", str(g.get("category") or ""), re.I):
                continue
            for x in g.get("items") or []:
                if not isinstance(x, str):
                    continue
                for xs_part in re.split(r"[,;]+", x):
                    xs = dream._clean_text_mechanics(xs_part.strip())
                    if not xs or scoring.PLACEHOLDER_TOKEN_RE.match(xs) or scoring.SOFT_SKILL_FLUFF_RE.match(xs) or scoring.BOILERPLATE_RESUME_RE.search(xs):
                        continue
                    ks = dream._skill_keys(xs)
                    if not (ks & seen_keys):
                        seen_keys.update(ks)
                        carry.append(xs)
        if carry:
            merged["skills"] = list(merged["skills"]) + [{"category": "Additional CV Skills", "items": carry[:30]}]

    # Experience & Projects: merge job-by-job AND bullet-by-bullet (preserving un-visited, un-rejected bullets!)
    for prefix, key, match_keys in (
        ("exp", "experience", ("role", "company")),
        ("proj", "projects", ("name",)),
    ):
        orig_items = base.get(key) or []
        doc_items = copy.deepcopy(merged.get(key) or [])
        if not doc_items:
            merged[key] = [copy.deepcopy(it) for idx, it in enumerate(orig_items) if f"{prefix}:{idx}" not in rej]
            continue
        out_items = []
        used_doc_idxs = set()
        for i, o_it in enumerate(orig_items):
            d_idx = next(
                (
                    k
                    for k, x in enumerate(doc_items)
                    if k not in used_doc_idxs and all(norm(x.get(mk)) == norm(o_it.get(mk)) for mk in match_keys)
                ),
                -1,
            )
            if d_idx < 0:
                if f"{prefix}:{i}" not in rej:
                    out_items.append(copy.deepcopy(o_it))
                continue
            used_doc_idxs.add(d_idx)
            d_it = copy.deepcopy(doc_items[d_idx])
            cur_bullets = list(d_it.get("bullets") or [])
            cur_norms = {norm(b) for b in cur_bullets}
            o_sub_count = len(_orig_substantive_bullets(o_it))
            for j, ob in enumerate(o_it.get("bullets") or []):
                slot = f"{prefix}:{i}:b:{j}"
                if slot in rej:
                    continue
                after_b = change_map.get(slot) or ob
                if not _bullet_already_handled(ob, after_b, cur_bullets, cur_norms, o_sub_count):
                    cur_bullets.append(ob)
                    cur_norms.add(norm(ob))
            d_it["bullets"] = cur_bullets
            out_items.append(d_it)
        for k, extra_it in enumerate(doc_items):
            if k not in used_doc_idxs:
                out_items.append(extra_it)
        merged[key] = out_items

    for list_sec in ("education", "certifications", "achievements"):
        if not (merged.get(list_sec) or []):
            if list_sec == "education":
                merged[list_sec] = copy.deepcopy(base.get(list_sec) or [])
            else:
                merged[list_sec] = [
                    bx for bx in (base.get(list_sec) or [])
                    if isinstance(bx, str) and bx.strip() and not scoring.PLACEHOLDER_TOKEN_RE.match(bx.strip()) and not scoring.BOILERPLATE_RESUME_RE.search(bx)
                ]
        elif list_sec in ("certifications", "achievements") and (base.get(list_sec) or []):
            have_l = {norm(x) for x in (merged.get(list_sec) or []) if isinstance(x, str)}
            for bx in base.get(list_sec) or []:
                if isinstance(bx, str) and bx.strip() and not scoring.PLACEHOLDER_TOKEN_RE.match(bx.strip()) and not scoring.BOILERPLATE_RESUME_RE.search(bx) and norm(bx) not in have_l:
                    merged[list_sec].append(bx)
                    have_l.add(norm(bx))
    return pipeline.tidy_resume(merged)


def edited_resume(data: dict, edits: dict, progressive: bool = False) -> dict:
    if isinstance(edits.get("dream"), dict):
        if progressive and _dream_started(edits):
            return _progressive_dream_resume(
                data.get("resume") or {},
                edits["dream"],
                data.get("dream") or {},
                edits.get("rejected") or (),
            )
        return pipeline.tidy_resume(edits["dream"])      # independent Dream CV score uses Dream CV's own data only
    base = data["resume"]
    if edits.get("addedCerts"):   # added first, so the suggestions' line numbers (which point at the original) stay right
        base = {**base, "certifications": list(base.get("certifications") or []) + list(edits["addedCerts"])}
    r = pipeline.apply_edits(base, data.get("suggestions"), set(edits.get("applied") or []), edits.get("manual"))
    extra = edits.get("extraSkills") or []
    if extra:
        r["skills"] = list(r.get("skills") or []) + [{"category": "Additional Skills", "items": list(extra)}]
    flags = (data.get("core") or {}).get("layoutFlags") or {}
    if flags:
        r = {**r, "_layoutFlags": flags}
    return r


def _score(data: dict, edits: dict, done=()) -> dict:
    """Calculates Your CV and Dream CV independently, each strictly using its own resume data."""
    extra = list(dict.fromkeys(list(edits.get("extraSkills") or []) + list(done or [])))
    raw_core = data.get("core") or {}
    core = {
        "targetRole": raw_core.get("targetRole") or data.get("targetRole") or "",
        "field": raw_core.get("field") or data.get("field") or "",
        "jdText": raw_core.get("jdText") or data.get("jobExcerpt") or "",
        **raw_core,
    }
    if not core.get("targetRole") and data.get("targetRole"):
        core["targetRole"] = data["targetRole"]
    if not core.get("jdText") and data.get("jobExcerpt"):
        core["jdText"] = data["jobExcerpt"]
    has_dream_doc = isinstance(edits.get("dream"), dict)
    dream_started = _dream_started(edits) if has_dream_doc else bool(edits.get("applied") or edits.get("manual") or extra)
    cur_resume = edited_resume(data, edits, progressive=True) if dream_started else edited_resume(data, {}, False)
    orig_resume = edited_resume(data, {}, False)
    if not core.get("field"):
        core["field"] = scoring.infer_field(orig_resume, core.get("targetRole") or "", core.get("jdText") or "")
    res = scoring.compute(core, cur_resume, extra, evidence=data.get("evidence"))
    # "before" = Your CV scored strictly on the original uploaded resume by the SAME formula
    base_res = scoring.compute(core, orig_resume, [], evidence=data.get("evidence"))
    before_overall = int(base_res["overall"])
    dream_raw = int(res["overall"])
    dream_complete = _is_dream_complete(
        data.get("resume") or {},
        edits.get("dream"),
        data.get("dream") or {},
        edits.get("rejected") or (),
    )
    base_parts = {p.get("key"): p.get("score", 0) for p in base_res["parts"] + base_res["jobMatch"]["parts"] if isinstance(p, dict)}
    comp_changes = [
        {
            "key": p["key"],
            "label": p["label"],
            "before": int(base_parts.get(p["key"], p["score"])),
            "after": int(p["score"]),
            "delta": int(p["score"]) - int(base_parts.get(p["key"], p["score"])),
            "counted": bool(p.get("counted", True)),
            "weight": int(p.get("weight", 0)),
        }
        for p in res["parts"] + [q for q in res["jobMatch"]["parts"] if q.get("counted")]
    ]
    listed_only_kws = [k["keyword"] for k in res["keywords"] if k.get("where") in ("skills", "summary", "learning")]
    listed_msg = (
        "These skills appear only in a list. Add a bullet showing where you used them to earn full credit: "
        + ", ".join(listed_only_kws[:6])
        if listed_only_kws
        else ""
    )
    audit_summary = (
        dream.build_audit_summary(orig_resume, cur_resume, res["keywords"], raw_core.get("layoutFlags"))
        if dream_started
        else dream.build_audit_summary(orig_resume, orig_resume, base_res["keywords"], raw_core.get("layoutFlags"))
    )
    kw_stats_src = [k for k in (res["keywords"] or []) if not k.get("satisfiedAlternative")]
    kw_matched_n = sum(1 for k in kw_stats_src if k.get("label") in ("Demonstrated", "Mentioned only"))
    kw_total_n = len(kw_stats_src)
    return {
        "overall": dream_raw,
        "beforeScore": before_overall,
        "currentCvScore": before_overall,
        "dreamCvScore": dream_raw if dream_started else None,
        "dreamStarted": dream_started,
        "dreamComplete": dream_complete,
        "dreamLocked": False,
        "keywordsLocked": False,
        "keywordStats": {"total": kw_total_n, "matched": kw_matched_n, "missing": max(0, kw_total_n - kw_matched_n)},
        "currentCvQuality": int((base_res.get("resumeQuality") or {}).get("score", 0)),
        "delta": dream_raw - before_overall,
        "baseKeywords": base_res["keywords"],
        "band": res.get("band"),
        "matchLabel": res.get("matchLabel"),
        "jobMatch": res.get("jobMatch"),
        "resumeQuality": res.get("resumeQuality"),
        "atsReadability": res.get("atsReadability"),
        "origAtsReadability": base_res.get("atsReadability"),
        "origAtsChecks": base_res.get("atsChecks"),
        "auditSummary": audit_summary,
        "grade": res["grade"],
        "parts": res["parts"],
        "componentChanges": comp_changes,
        "keywords": res["keywords"],
        "stuffing": res.get("stuffing"),
        "listedOnlyMessage": listed_msg,
        "atsChecks": res.get("atsChecks"),
        "literalMismatches": res.get("literalMismatches") or [],
        "knockoutNote": res.get("knockoutNote") or "",
        "skillGaps": catalog.build_skill_gaps(core, cur_resume, res),
        "requirements": [
            {
                "text": r.get("text"),
                "status": r.get("status"),
                "label": r.get("label"),
                "evidenceLevel": r.get("evidenceLevel"),
                "credit": r.get("credit"),
            }
            for r in res["requirements"]
        ],
    }


def _done_skills(progress: dict) -> list:
    return [k for k, v in progress.items() if v.get("done")]


def _log_readiness(rid: str, live: dict) -> None:
    kws = live.get("keywords") or []
    store.add_readiness(rid, live["overall"], sum(1 for k in kws if k.get("label") == "Demonstrated"), len(kws))


_dream_lock = threading.Lock()


def _merge_dream(user_id: int, rid: str, new: dict, keep: tuple = ()) -> dict:
    """Saves new Dream CV suggestions into the newest stored report. Keys in `keep` that are already stored win
    (research done meanwhile is not thrown away by a slower "all" call). Returns the stored data."""
    with _dream_lock:
        latest = store.get_report(user_id, rid)
        if not latest:
            raise ApiError(404, "We could not find this report. It may have been deleted.")
        data = latest["data"]
        old = data.get("dream") or {}
        merged = {**old, **new}
        if "guides" in new:                                   # guides for different projects are kept side by side
            merged["guides"] = {**(old.get("guides") or {}), **new["guides"]}
        for k in keep:
            if old.get(k) is not None:
                merged[k] = old[k]
        data["dream"] = merged
        store.update_report_data(user_id, rid, data)
    return data


def _profile_out(p: dict) -> dict:
    t = p["target"]
    q = p["questions"]
    return {"id": p["id"], "field": p["data"].get("field", "other"), "resume": p["data"]["resume"], "confirmed": p["confirmed"],
            "target": {"hasJd": bool(t.get("jd")), "role": t.get("role", ""), "title": t.get("title", ""), "company": t.get("company", ""),
                       "deadline": t.get("deadline", ""), "deadlineUnknown": bool(t.get("deadlineUnknown", True))},
            "questionsMade": isinstance(q, dict) and bool(q.get("made")) and q.get("v") == pipeline.QUESTIONS_VERSION,
            "questions": q.get("items", []) if isinstance(q, dict) else [], "answers": p["answers"],
            "roles": t.get("roles"), "expiresAt": p["expiresAt"]}


def _own_profile(req, pid: str) -> dict:
    p = store.get_profile(req.need_user()["id"], str(pid))
    if not p:
        raise ApiError(404, "We could not find this profile. It may have been deleted.")
    return p


def _confirmed_profile(req, pid: str) -> dict:
    p = _own_profile(req, pid)
    if not p["confirmed"]:
        raise ApiError(409, "Please check and confirm your profile first.", "confirm")
    return p


def handle(req: Request, s):
    m, p = req.method, req.path
    if p == "/api/health" and m == "GET":
        return 200, {"ok": True, "ready": bool(s.api_key) or s.fake_ai, "contactEmail": s.contact_email,
                     "retentionDays": s.retention_days, "checksPerDay": s.checks_per_user_day}, {}
    if p == "/api/me":
        if m == "GET":
            return 200, {"ok": True, **_me(req.user(), s)}, {}
        if m == "PUT":
            u = req.need_user()
            name = one_line(req.body.get("name"), 80)
            if len(name) < 2:
                raise ApiError(400, "Please enter your name.")
            return 200, {"ok": True, **_me(store.update_user(u["id"], name, one_line(req.body.get("role"), 120)), s)}, {}
    if p == "/api/signup" and m == "POST":
        user, (token, exp) = auth.signup(req.body, req.ip, s)
        return _login_response(req, s, user, token, exp)
    if p == "/api/login" and m == "POST":
        user, (token, exp) = auth.login(req.body, req.ip, s)
        return _login_response(req, s, user, token, exp)
    if p == "/api/logout" and m == "POST":
        req.user()
        auth.logout(req._token)
        return 200, {"ok": True}, {"Set-Cookie": auth.clear_cookie(req.secure)}
    if p == "/api/me/password" and m == "POST":
        u = req.need_user()
        auth.change_password(u, req._token, req.body)
        return 200, {"ok": True}, {}
    if p == "/api/me/delete" and m == "POST":
        u = req.need_user()
        if not auth.check_password(u, req.body.get("password")):
            raise ApiError(401, "Wrong password.")
        store.delete_user(u["id"])
        return 200, {"ok": True}, {"Set-Cookie": auth.clear_cookie(req.secure)}
    if p == "/api/promo" and m == "POST":
        u = req.need_user()
        auth.rate_limit(("promo", u["id"]), 8, 3600, "Too many tries. Please try again later.")
        code = one_line(req.body.get("code"), 60).upper()
        want_plan = str(req.body.get("plan") or "").strip().lower()
        if code and code in s.paid_promo_codes:
            target_plan = "paid"
        elif code and code in s.promo_codes:
            target_plan = "paid" if want_plan == "paid" else "pro"
        else:
            raise ApiError(400, "That promo code is not valid.")
        until = int(time.time()) + s.pro_days * 86400
        store.activate_plan(u["id"], target_plan, auth.PLANS[target_plan]["credits"], until)
        return 200, {"ok": True, **_me(store.get_user(u["id"]), s)}, {}

    if p == "/api/me/export" and m == "GET":
        u = req.need_user()
        import json
        raw = json.dumps(store.export_user(u["id"]), ensure_ascii=False, indent=1).encode("utf-8")
        return 200, raw, {"Content-Type": "application/json; charset=utf-8", "Content-Disposition": 'attachment; filename="aligned-my-data.json"'}

    # ---------------------------------------------------------------- profiles: read once, confirm, ask, discover roles
    if p == "/api/profiles" and m == "POST":
        u = req.need_user()
        auth.rate_limit(("parse", u["id"]), 15, 3600, "You have read many resumes in the last hour. Please try again a little later.")
        auth.rate_limit(("parse-ip", req.ip), 40, 3600, "Too many uploads from this network. Please wait a while.")
        body = req.body
        if body.get("driveUrl"):     # a Google Drive share link: download it, then read it like an uploaded file
            auth.rate_limit(("drive", u["id"]), 20, 3600, "Too many Drive links in a short time. Please wait a little.")
            name, data = drive.fetch(str(body.get("driveUrl"))[:2000])
            body = {**body, "fileName": name, "fileBase64": data}
        up = pipeline.validate_upload(body)
        same = store.find_profile(u["id"], up["hash"])
        if same:   # the same resume again: reuse the saved profile (no AI call, no cost)
            store.update_profile(u["id"], same["id"], target=up["target"])
            return 200, {"ok": True, "profileId": same["id"], "cached": True}, {}
        return 202, {"ok": True, "job": jobs.start(s, u, up)}, {}
    mp = re.fullmatch(r"/api/profiles/([A-Za-z0-9_-]{6,40})(/questions|/answers|/roles|/target)?", p)
    if mp:
        pid, sub = mp.group(1), mp.group(2) or ""
        if sub == "" and m == "GET":
            return 200, {"ok": True, "profile": _profile_out(_own_profile(req, pid))}, {}
        if sub == "" and m == "DELETE":
            if not store.delete_profile(req.need_user()["id"], pid):
                raise ApiError(404, "We could not find this profile.")
            return 200, {"ok": True}, {}
        if sub == "" and m == "PUT":      # the user's edits; confirm=true means "this is right, use it"
            u = req.need_user()
            prof = _own_profile(req, pid)
            resume = pipeline.tidy_resume(req.body.get("resume"))
            if not (resume["experience"] or resume["projects"] or resume["summary"] or resume["skills"] or resume["education"]):
                raise ApiError(400, "The profile is empty. Add at least a summary, skills, a project or a job.")
            changed = pipeline.resume_as_text(resume) != pipeline.resume_as_text(prof["data"]["resume"])
            fields = {"data": {**prof["data"], "resume": resume}, "confirmed": bool(req.body.get("confirm"))}
            if changed:   # the questions were about the old profile
                fields.update(questions=[], answers={})
            store.update_profile(u["id"], pid, **fields)
            return 200, {"ok": True, "profile": _profile_out(store.get_profile(u["id"], pid))}, {}
        if sub == "/target" and m == "PUT":
            u = req.need_user()
            prof = _own_profile(req, pid)
            t = dict(prof["target"])
            if "role" in req.body:
                t["role"] = one_line(req.body.get("role"), 120)
                if "jobDescription" not in req.body:
                    t["jd"] = ""     # choosing only a role replaces any job description chosen before
            if "jobDescription" in req.body:
                jd = clean(req.body.get("jobDescription")).strip()[:20000]
                if jd and len(jd) < MIN_TARGET_JD:
                    raise ApiError(400, "That job description is very short. Paste the full text.")
                t["jd"] = jd
            for key, field in (("title", "title"), ("company", "company")):
                if key in req.body:
                    t[field] = one_line(req.body.get(key), 120)
            if "deadline" in req.body or "deadlineUnknown" in req.body:
                dl = pipeline.parse_deadline(req.body.get("deadline"), req.body.get("deadlineUnknown"))   # a past date is refused
                t["deadline"], t["deadlineUnknown"] = dl["date"], dl["assumed"]
            store.update_profile(u["id"], pid, target=t)
            return 200, {"ok": True, "profile": _profile_out(store.get_profile(u["id"], pid))}, {}
        if sub == "/questions" and m == "POST":
            u = req.need_user()
            prof = _confirmed_profile(req, pid)
            q = prof["questions"]
            if not (isinstance(q, dict) and q.get("made") and q.get("v") == pipeline.QUESTIONS_VERSION):
                auth.rate_limit(("questions", u["id"]), 10, 3600, "You asked for questions many times. Please try again a little later.")
                items = pipeline.make_questions(s, prof["data"]["resume"], prof["data"].get("field", "other"))
                store.update_profile(u["id"], pid, questions={"made": True, "v": pipeline.QUESTIONS_VERSION, "items": items}, answers={})
            return 200, {"ok": True, "profile": _profile_out(store.get_profile(u["id"], pid))}, {}
        if sub == "/answers" and m == "PUT":
            u = req.need_user()
            prof = _confirmed_profile(req, pid)
            q = prof["questions"]
            items = q.get("items", []) if isinstance(q, dict) else []
            store.update_profile(u["id"], pid, answers=pipeline.clean_answers(items, req.body.get("answers")))
            return 200, {"ok": True, "profile": _profile_out(store.get_profile(u["id"], pid))}, {}
        if sub == "/roles" and m == "POST":
            u = req.need_user()
            prof = _confirmed_profile(req, pid)
            t = dict(prof["target"])
            if not t.get("roles") or req.body.get("refresh"):
                auth.rate_limit(("roles", u["id"]), 6, 3600, "You asked for role ideas many times. Please try again a little later.")
                t["roles"] = pipeline.discover_roles(s, prof["data"]["resume"], prof["data"].get("field", "other"))
                store.update_profile(u["id"], pid, target=t)
            return 200, {"ok": True, "profile": _profile_out(store.get_profile(u["id"], pid))}, {}

    # ---------------------------------------------------------------- checks
    if p == "/api/checks" and m == "POST":
        u = req.need_user()
        auth.rate_limit(("check", req.ip), 30, 3600, "Too many checks from this network. Please wait a while.")
        prof = _confirmed_profile(req, req.body.get("profileId"))
        t = prof["target"]
        role = one_line(req.body.get("role") or t.get("role") or t.get("title"), 120)
        if not t.get("jd") and not role:
            raise ApiError(400, "Please choose a target role or paste a job description first.", "target")
        checked = {"kind": "check", "profileId": prof["id"], "resume": prof["data"]["resume"],
                   "field": prof["data"].get("field", "other"),
                   "layoutFlags": prof["data"].get("layoutFlags") or {},
                   "answers": pipeline.confirmed_answers(prof["answers"]), "jd": t.get("jd", ""), "role": role,
                   "title": t.get("title") or role, "company": t.get("company", ""), "deadline": pipeline.deadline_of(t)}  # errors come before anything is counted
        ok, _, why = store.take_check(u["id"], s.free_checks_per_account, s.checks_per_day_total, u["email"].lower() in s.owner_emails)
        if not ok:
            if why == "user":
                raise ApiError(429, "You have no resume credits left on your current plan. Upgrade to Elevate (₹149 for 3 resumes) or Infinite (₹499 for 15 resumes) to continue.", "upgrade")
            raise ApiError(429, "We have reached today's limit for everyone. Please try again tomorrow.")
        try:
            return 202, {"ok": True, "job": jobs.start(s, u, checked)}, {}
        except ApiError:
            store.give_back_check(u["id"])
            raise
    if p == "/api/job-text" and m == "POST":       # a job description from a file or a public link, for the user to check
        u = req.need_user()
        auth.rate_limit(("job-text", u["id"]), 30, 3600, "You have added many job descriptions in a short time. Please wait a little.")
        if req.body.get("kind") == "url":
            page = jobpost.fetch(str(req.body.get("url") or "")[:2000])
            return 200, {"ok": True, "text": page["text"], "title": page.get("title", ""), "url": page["url"]}, {}
        if req.body.get("kind") != "file":
            raise ApiError(400, "Choose a file or paste a link.")
        kind, value = read_upload(req.body.get("fileName"), req.body.get("fileBase64"))
        text = dream.pdf_text(s, value) if kind == "pdf" else value
        text = clean(text).strip()[:20000]
        if len(text) < MIN_TARGET_JD:
            raise ApiError(400, "We found almost no text in this file. Paste the job description instead.")
        return 200, {"ok": True, "text": text, "title": ""}, {}
    if p.startswith("/api/jobs/") and m == "GET":
        return 200, {"ok": True, "job": jobs.get(req.need_user(), p.rsplit("/", 1)[1])}, {}

    # ---------------------------------------------------------------- reports
    if p == "/api/reports" and m == "GET":
        u = req.need_user()
        return 200, {"ok": True, "reports": store.list_resumes(u["id"]), "retentionDays": s.retention_days}, {}
    if p == "/api/admin/help-requests" and m == "GET":     # the owner sees who asked for live help
        u = req.need_user()
        if u["email"].lower() not in s.owner_emails:
            raise ApiError(403, "This page is for the owner only.")
        return 200, {"ok": True, "requests": store.all_help()}, {}
    mr = re.fullmatch(r"/api/reports/([A-Za-z0-9_-]{6,40})(/edits|/market|/docx|/progress|/mock|/help|/dream|/grammar|/quiz|/quiz/[A-Za-z0-9_-]{6,40}|/skill-gap)?", p)
    if mr:
        rid, sub = mr.group(1), mr.group(2) or ""
        if sub == "" and m == "GET":
            u = req.need_user()
            got = _report(req, rid)
            data = {k: v for k, v in got["data"].items() if k != "core"}
            if not data.get("layoutFlags"):
                lf = (got["data"].get("core") or {}).get("layoutFlags")
                if lf:
                    data["layoutFlags"] = lf
            if data.get("profileId") and len(data.get("jobExcerpt") or "") <= 2000:
                prof = store.get_profile(u["id"], data["profileId"])
                full_jd = ((prof or {}).get("target") or {}).get("jd") or ""
                if full_jd and (not data.get("jobExcerpt") or full_jd.startswith(data["jobExcerpt"])):
                    data["jobExcerpt"] = full_jd
            edits = {"applied": [], "manual": {}, "extraSkills": [], "template": "aurora", "dismissed": [], "addedCerts": [], "certLinks": {}, **got["edits"]}
            data["skillTests"] = store.quiz_results(got["id"])
            progress = store.get_progress(got["id"])
            live = _score(got["data"], edits, _done_skills(progress))
            if got.get("score") != live["overall"]:
                store.save_edits(u["id"], rid, got["edits"], live["overall"], (live.get("grade") or {}).get("letter"))
            readiness = store.get_readiness(got["id"]) or [{"at": got["createdAt"], "score": got["data"]["score"]["overall"], "demonstrated": 0, "total": 0}]
            if "interviewLinks" not in data:      # reports made before the interview section existed
                data["interviewLinks"] = scoring.interview_links(data.get("targetRole", ""), [x["skill"] for x in (data.get("learningPlan") or [])][:3])
            plan = auth.user_plan(u, s)
            if plan == "free":
                data, edits, live = _redact_report_for_free(data, edits, live)
            return 200, {"ok": True, "id": got["id"], "plan": plan, "report": data, "edits": edits, "live": live, "progress": progress,
                         "readiness": readiness, "help": store.get_help(got["id"]), "createdAt": got["createdAt"], "expiresAt": got["expiresAt"]}, {}
        if sub == "" and m == "DELETE":
            if not store.delete_report(req.need_user()["id"], rid):
                raise ApiError(404, "We could not find this report.")
            return 200, {"ok": True}, {}
        if sub == "/edits" and m == "PUT":
            u = req.need_user()
            got = _report(req, rid)
            plan = auth.user_plan(u, s)
            if plan == "free":
                raise ApiError(403, "Dream CV editing and fixes are locked on Start (Free). Upgrade to Elevate (₹149) or Infinite (₹499).", "upgrade")
            edits = _clean_edits(req.body, got["data"])
            if edits["template"] in PRO_TEMPLATES and plan != "pro":
                edits["template"] = "aurora"
            if plan != "pro":
                edits["versions"] = got["edits"].get("versions") or []
            live = _score(got["data"], edits, _done_skills(store.get_progress(rid)))
            store.save_edits(u["id"], rid, edits, live["overall"], (live.get("grade") or {}).get("letter"))
            _log_readiness(rid, live)
            return 200, {"ok": True, "live": live, "template": edits["template"], "readiness": store.get_readiness(rid)}, {}
        if sub == "/skill-gap" and m == "POST":    # Phase 10: verified skill-gap drafter & approval flow
            u = req.need_user()
            got = _report(req, rid)
            if auth.user_plan(u, s) != "pro":
                raise ApiError(403, "Skill-gap guided builder is part of Infinite (₹499). Upgrade to unlock all Premium Quality tools.", "pro")
            action = one_line(req.body.get("action"), 24).lower()
            skill = one_line(req.body.get("skill"), 80)
            if not skill:
                raise ApiError(400, "Please specify a skill.")
            edits = {"applied": [], "manual": {}, "extraSkills": [], "template": "aurora", "dismissed": [], "addedCerts": [], "certLinks": {}, **got["edits"]}
            done_list = _done_skills(store.get_progress(rid))
            cur_live = _score(got["data"], edits, done_list)
            if action == "draft":
                bullet = catalog.draft_bullet_from_example(
                    skill,
                    str(req.body.get("where") or ""),
                    str(req.body.get("what") or ""),
                    str(req.body.get("outcome") or ""),
                )
                base_doc = copy.deepcopy(edited_resume(got["data"], edits))
                if not (base_doc.get("experience") or base_doc.get("projects") or base_doc.get("skills")):
                    base_doc = copy.deepcopy(got["data"]["resume"])
                base_doc.pop("_layoutFlags", None)
                where_lbl = one_line(req.body.get("where"), 120) or "Relevant Experience"
                target_kind = one_line(req.body.get("targetSection"), 20).lower()
                if target_kind == "experience" or (target_kind != "projects" and base_doc.get("experience")):
                    exps = list(base_doc.get("experience") or [])
                    if exps:
                        exps[0] = {**exps[0], "bullets": list(exps[0].get("bullets") or []) + [bullet]}
                    else:
                        exps = [{"role": where_lbl, "company": "", "location": "", "dates": "", "bullets": [bullet]}]
                    base_doc["experience"] = exps
                else:
                    projs = list(base_doc.get("projects") or [])
                    matched_idx = next((idx for idx, pr in enumerate(projs) if pr.get("name", "").lower() == where_lbl.lower()), -1)
                    if matched_idx >= 0:
                        projs[matched_idx] = {**projs[matched_idx], "bullets": list(projs[matched_idx].get("bullets") or []) + [bullet]}
                    else:
                        projs.append({"name": where_lbl, "tech": skill, "link": "", "bullets": [bullet]})
                    base_doc["projects"] = projs
                preview_edits = {**edits, "dream": pipeline.tidy_resume(base_doc)}
                preview_live = _score(got["data"], preview_edits, done_list)
                return 200, {
                    "ok": True,
                    "skill": skill,
                    "bullet": bullet,
                    "beforeScore": cur_live["overall"],
                    "previewScore": preview_live["overall"],
                    "gain": max(0, preview_live["overall"] - cur_live["overall"]),
                }, {}
            if action == "approve":
                mode = one_line(req.body.get("mode"), 24).lower() or "demonstrated"
                base_doc = copy.deepcopy(edited_resume(got["data"], edits))
                if not (base_doc.get("experience") or base_doc.get("projects") or base_doc.get("skills")):
                    base_doc = copy.deepcopy(got["data"]["resume"])
                base_doc.pop("_layoutFlags", None)
                if mode == "demonstrated":
                    bullet = one_line(req.body.get("bullet"), 360)
                    if not bullet or len(bullet.split()) < 5:
                        raise ApiError(400, "Please draft and review a real example bullet before approving.")
                    where_lbl = one_line(req.body.get("where"), 120) or "Relevant Project"
                    target_kind = one_line(req.body.get("targetSection"), 20).lower()
                    if target_kind == "experience" or (target_kind != "projects" and base_doc.get("experience")):
                        exps = list(base_doc.get("experience") or [])
                        if exps:
                            exps[0] = {**exps[0], "bullets": list(exps[0].get("bullets") or []) + [bullet]}
                        else:
                            exps = [{"role": where_lbl, "company": "", "location": "", "dates": "", "bullets": [bullet]}]
                        base_doc["experience"] = exps
                    else:
                        projs = list(base_doc.get("projects") or [])
                        matched_idx = next((idx for idx, pr in enumerate(projs) if pr.get("name", "").lower() == where_lbl.lower()), -1)
                        if matched_idx >= 0:
                            projs[matched_idx] = {**projs[matched_idx], "bullets": list(projs[matched_idx].get("bullets") or []) + [bullet]}
                        else:
                            projs.append({"name": where_lbl, "tech": skill, "link": "", "bullets": [bullet]})
                        base_doc["projects"] = projs
                elif mode == "learning":
                    entry = f"Currently learning {skill}"
                    groups = list(base_doc.get("skills") or [])
                    idx = next((i for i, g in enumerate(groups) if "learning" in (g.get("category") or "").lower()), -1)
                    if idx >= 0:
                        if entry not in (groups[idx].get("items") or []):
                            groups[idx] = {**groups[idx], "items": list(groups[idx].get("items") or []) + [entry]}
                    else:
                        groups.append({"category": "Currently Learning", "items": [entry]})
                    base_doc["skills"] = groups
                elif mode == "certification":
                    cert_title = one_line(req.body.get("certification"), 200)
                    if not cert_title:
                        raise ApiError(400, "Please provide the completed certification title.")
                    certs = list(base_doc.get("certifications") or [])
                    if cert_title not in certs:
                        certs.append(cert_title)
                    base_doc["certifications"] = certs
                else:
                    raise ApiError(400, "Unsupported skill-gap mode.")
                edits["dream"] = pipeline.tidy_resume(base_doc)
                live = _score(got["data"], edits, done_list)
                store.save_edits(u["id"], rid, edits, live["overall"], (live.get("grade") or {}).get("letter"))
                _log_readiness(rid, live)
                return 200, {"ok": True, "doc": edits["dream"], "edits": edits, "live": live, "readiness": store.get_readiness(rid)}, {}
            raise ApiError(400, "Choose action 'draft' or 'approve'.")
        if sub == "/dream" and m == "POST":       # build the Dream CV, or refresh one part of it
            u = req.need_user()
            got = _report(req, rid)
            plan = auth.user_plan(u, s)
            if plan == "free":
                raise ApiError(403, "Dream CV suggestions are locked on Start (Free). Upgrade to Elevate (₹149) or Infinite (₹499).", "upgrade")
            part = str(req.body.get("part") or "")
            if part not in dream.PARTS:
                raise ApiError(400, "Choose what to build or refresh.")
            if plan != "pro" and part != "all":
                raise ApiError(403, "AI Refresh, Research, and Project Build Guides are Premium Quality tools in Infinite (₹499).", "pro")
            auth.rate_limit(("dream", u["id"]), 80, 86400, "You have asked for many new suggestions today. Please come back tomorrow.")
            edits = {"applied": [], "manual": {}, "extraSkills": [], "template": "aurora", "dismissed": [], "addedCerts": [], **got["edits"]}
            data = dict(got["data"])
            if data.get("profileId") and len(data.get("jobExcerpt") or "") <= 2000:
                prof = store.get_profile(u["id"], data["profileId"])
                full_jd = ((prof or {}).get("target") or {}).get("jd") or ""
                if full_jd and (not data.get("jobExcerpt") or full_jd.startswith(data["jobExcerpt"])):
                    data["jobExcerpt"] = full_jd
            if part == "all":
                # Paid (Elevate) gets initial Dream CV suggestions once per report; unlimited regenerations require Infinite (Pro)
                if plan != "pro" and isinstance(data.get("dream"), dict) and data["dream"].get("issues") is not None:
                    live = _score(data, edits, _done_skills(store.get_progress(rid)))
                    return 200, {"ok": True, "dream": data["dream"], "doc": edits.get("dream") or dream.blank_doc(), "template": edits.get("template"), "live": live}, {}
                res = dream.build(s, data, edits)
                data = _merge_dream(u["id"], rid, res["meta"], keep=("certifications", "projectIdeas", "sources", "researchedAt"))
                if not isinstance(got["edits"].get("dream"), dict):     # the first time: a blank Dream CV to build step by step
                    edits = {**edits, "dream": dream.blank_doc()}
                    if edits.get("template", "aurora") == "aurora":
                        edits["template"] = "word"
                    live = _score(data, edits, _done_skills(store.get_progress(rid)))
                    store.save_edits(u["id"], rid, edits, live["overall"], (live.get("grade") or {}).get("letter"))
                else:
                    live = _score(data, edits, _done_skills(store.get_progress(rid)))
                return 200, {"ok": True, "dream": data["dream"], "doc": edits["dream"], "template": edits.get("template"), "live": live}, {}
            if part == "guide":                     # How to build: written once per project idea, then kept
                pid = one_line(req.body.get("projectId"), 40)
                have = ((data.get("dream") or {}).get("guides") or {}).get(pid)
                if have:
                    return 200, {"ok": True, "part": part, "value": have}, {}
                g = dream.guide(s, data, pid)
                _merge_dream(u["id"], rid, {"guides": {pid: g}})
                return 200, {"ok": True, "part": part, "value": g}, {}
            res = dream.refresh(s, data, edits, part, req.body.get("dream") if isinstance(req.body.get("dream"), dict) else edits.get("dream"))
            if res["meta"]:
                data = _merge_dream(u["id"], rid, res["meta"])
            return 200, {"ok": True, "part": part, "value": res["value"], "dream": data.get("dream") or {}}, {}
        if sub == "/grammar" and m == "POST":     # spelling and grammar in the Dream CV the user is editing
            u = req.need_user()
            got = _report(req, rid)
            if auth.user_plan(u, s) == "free":
                raise ApiError(403, "Grammar fixes are locked on Start (Free). Upgrade to Elevate (₹149) or Infinite (₹499).", "upgrade")
            doc = req.body.get("dream") if isinstance(req.body.get("dream"), dict) else got["edits"].get("dream")
            if not isinstance(doc, dict):
                raise ApiError(400, "Build your Dream CV first.")
            auth.rate_limit(("grammar", u["id"]), 40, 86400, "You have checked many times today. Please come back tomorrow.")
            return 200, {"ok": True, "issues": dream.grammar(s, doc)}, {}
        if sub == "/quiz" and m == "POST":        # a 10-question skill test; the answer key stays on the server
            u = req.need_user()
            got = _report(req, rid)
            if auth.user_plan(u, s) != "pro":
                raise ApiError(403, "Skill Tests are Premium Quality features in Infinite (₹499).", "pro")
            skill = one_line(req.body.get("skill"), 80)
            auth.rate_limit(("quiz", u["id"]), 12, 86400, "You have taken 12 skill tests today. Please come back tomorrow.")
            quiz = pipeline.make_quiz(s, got["data"], skill)
            qid = store.add_quiz(u["id"], rid, skill, quiz)
            return 200, {"ok": True, "quiz": {"id": qid, "skill": skill, "pass": quiz["pass"], "questions": quiz["questions"]}}, {}
        if sub.startswith("/quiz/") and m == "POST":   # submit the answers once; a pass adds the skill as one you proved
            u = req.need_user()
            got = _report(req, rid)
            if auth.user_plan(u, s) != "pro":
                raise ApiError(403, "Skill Tests are Premium Quality features in Infinite (₹499).", "pro")
            q = store.get_quiz(u["id"], rid, sub.split("/")[2])
            if not q:
                raise ApiError(404, "We could not find this test. Please start a new one.")
            if q["doneAt"]:
                raise ApiError(409, "This test is already marked. Start a new one to try again.")
            result = pipeline.grade_quiz(q["quiz"], req.body.get("answers"))
            store.finish_quiz(q["id"], result["right"], result["total"], result["passed"])
            edits = {"applied": [], "manual": {}, "extraSkills": [], "template": "aurora", "dismissed": [], "addedCerts": [], **got["edits"]}
            if result["passed"] and q["skill"] not in edits["extraSkills"]:
                edits["extraSkills"] = (list(edits["extraSkills"]) + [q["skill"]])[:30]
            live = _score(got["data"], edits, _done_skills(store.get_progress(rid)))
            store.save_edits(u["id"], rid, edits, live["overall"], (live.get("grade") or {}).get("letter"))
            _log_readiness(rid, live)
            return 200, {"ok": True, "result": result, "skill": q["skill"], "extraSkills": edits["extraSkills"], "live": live,
                         "skillTests": store.quiz_results(rid), "readiness": store.get_readiness(rid)}, {}
        if sub == "/mock" and m == "POST":        # coaching on one typed answer to one of the report's questions (nothing is stored)
            u = req.need_user()
            got = _report(req, rid)
            if auth.user_plan(u, s) != "pro":
                raise ApiError(403, "Interview Coach is a Premium Quality feature in Infinite (₹499).", "pro")
            auth.rate_limit(("mock", u["id"]), 30, 86400, "You have used today's 30 practice answers. Please come back tomorrow.")
            fb = pipeline.mock_feedback(s, got["data"], str(req.body.get("question") or ""), str(req.body.get("answer") or ""))
            return 200, {"ok": True, "feedback": fb}, {}
        if sub == "/help" and m == "POST":        # opt-in: the user asks for a live mock interview or course guidance
            u = req.need_user()
            got = _report(req, rid)
            wants = [w for w in dict.fromkeys(req.body.get("wants") or []) if w in ("mock", "courses")] if isinstance(req.body.get("wants"), list) else []
            if not wants:
                raise ApiError(400, "Choose at least one: a live mock interview, or course guidance.")
            auth.rate_limit(("help", u["id"]), 10, 86400, "You have sent several requests today. Please try again tomorrow.")
            store.set_help(u["id"], rid, wants, one_line(req.body.get("note"), 500), one_line(req.body.get("preferred"), 100), got["data"].get("targetRole", ""))
            return 200, {"ok": True, "help": store.get_help(rid)}, {}
        if sub == "/help" and m == "DELETE":
            store.delete_help(req.need_user()["id"], rid)
            return 200, {"ok": True, "help": None}, {}
        if sub == "/progress" and m == "PUT":     # a learning step marked done, with an optional proof link
            u = req.need_user()
            got = _report(req, rid)
            skill = one_line(req.body.get("skill"), 80)
            if skill not in {x.get("skill") for x in got["data"].get("learningPlan") or []}:
                raise ApiError(400, "That skill is not in this learning plan.")
            proof = one_line(req.body.get("proof"), 300)
            if proof and not PROOF_RE.match(proof):
                raise ApiError(400, "The proof must be a link that starts with https://")
            store.set_progress(u["id"], rid, skill, bool(req.body.get("done")), proof)
            progress = store.get_progress(rid)
            edits = {"applied": [], "manual": {}, "extraSkills": [], "template": "aurora", **got["edits"]}
            live = _score(got["data"], edits, _done_skills(progress))
            store.save_edits(u["id"], rid, edits, live["overall"], (live.get("grade") or {}).get("letter"))
            _log_readiness(rid, live)
            return 200, {"ok": True, "live": live, "progress": progress, "readiness": store.get_readiness(rid)}, {}
        if sub == "/market" and m == "POST":
            u = req.need_user()
            got = _report(req, rid)
            auth.rate_limit(("market", u["id"]), 5, 86400, "You can ask for market notes 5 times a day. Please try again tomorrow.")
            notes = pipeline.market(s, got["data"])
            got["data"]["market"] = notes
            store.update_report_data(u["id"], rid, got["data"])
            return 200, {"ok": True, "market": notes}, {}
        if sub == "/docx" and m == "POST":
            u = req.need_user()
            got = _report(req, rid)
            if not auth.is_pro(u, s):
                raise ApiError(403, "Editable Word (.docx) download is a Premium Quality feature in Infinite (₹499). Upgrade to unlock it.", "pro")
            edits = _clean_edits({**got["edits"], **(req.body or {})}, got["data"])
            resume = edited_resume(got["data"], edits)
            all_resume_lines = (
                [resume.get("title", ""), resume.get("summary", "")]
                + [b for e in resume.get("experience", []) for b in e.get("bullets", [])]
                + [b for pr in resume.get("projects", []) for b in pr.get("bullets", [])]
                + [it for g in resume.get("skills", []) for it in g.get("items", [])]
                + list(resume.get("certifications", []))
                + list(resume.get("achievements", []))
                + [it for cs in resume.get("customSections", []) for it in cs.get("items", [])]
            )
            if any("[" in str(x) for x in all_resume_lines):
                if not req.body.get("allowBlanks"):
                    raise ApiError(409, "Your resume still has blanks like [X]. Fill them in, or download anyway.", "blanks")
            data = docx_export.build(resume, edits["template"], edits.get("sectionOrder"))
            safe = re.sub(r"[^A-Za-z0-9_-]+", "_", resume.get("name") or "Resume").strip("_") or "Resume"
            return 200, data, {"Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                               "Content-Disposition": f'attachment; filename="{safe}_Resume.docx"'}
    raise ApiError(404, "Not found.")
