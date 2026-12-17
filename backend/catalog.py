"""Curated, verified Skill Gap & Learning catalog (Phase 10).

Rules enforced in code:
- Never emit LLM-invented courses, instructors, durations, or prices.
- Every course comes strictly from backend/data/course_catalog.json and must have verified=True.
- Scheduled/on-demand verify_catalog() checks HTTP 200 and title match; failing entries are hidden (verified=False).
- If a skill has no verified catalog entry, return zero courses + official documentation address (if known) + clear note.
- Drafted resume bullets for 'Yes, I already have this skill' use ONLY the candidate's own typed words (fact-checked).
"""
from __future__ import annotations

import datetime
import html
import json
import re
import urllib.request
from pathlib import Path

import scoring
import truth
from errors import ApiError
from textutil import clean, one_line

CATALOG_PATH = Path(__file__).resolve().parent / "data" / "course_catalog.json"
HONESTY_LINE = ("Adding this skill to your resume without having used it will not help you in an interview. "
                "Learn it first, build something, then add it.")
APPROVED_PROVIDERS = {
    "Google Career Certificates (Coursera)",
    "Microsoft Learn",
    "AWS Skill Builder",
    "DeepLearning.AI",
    "IBM (Coursera)",
    "Meta (Coursera)",
    "GitLab University",
    "MongoDB University",
}


_CATALOG_CACHE: tuple[float, dict] | None = None


def load_catalog() -> dict:
    global _CATALOG_CACHE
    try:
        mtime = CATALOG_PATH.stat().st_mtime
        if _CATALOG_CACHE and _CATALOG_CACHE[0] == mtime:
            return _CATALOG_CACHE[1]
        parsed = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        _CATALOG_CACHE = (mtime, parsed)
        return parsed
    except (OSError, ValueError):
        return {"metadata": {}, "courses": [], "official_docs": {}}


def verify_entry(entry: dict, fetcher=None, timeout: float = 8.0) -> tuple[bool, str]:
    """Checks that a catalog address responds (HTTP 200) and its HTML <title> still matches expectedTitle."""
    url = str(entry.get("address") or entry.get("url") or "").strip()
    provider = str(entry.get("provider") or "").strip()
    expected = str(entry.get("expectedTitle") or entry.get("title") or "").strip().lower()
    if provider not in APPROVED_PROVIDERS:
        return False, f"unapproved provider: {provider}"
    if not url.startswith("https://"):
        return False, "Address must use https://"
    try:
        if fetcher is not None:
            status, body = fetcher(url)
        else:
            req = urllib.request.Request(url, headers={"User-Agent": "Aligned-CatalogVerifier/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.status
                body = resp.read(131072).decode("utf-8", "ignore")
    except Exception as exc:  # noqa: BLE001
        return False, f"unreachable: {exc}"
    if status != 200:
        return False, f"HTTP {status}"
    m = re.search(r"<title[^>]*>(.*?)</title>", body or "", re.I | re.S)
    page_title = html.unescape(m.group(1)).strip().lower() if m else ""
    if expected and page_title and expected not in page_title:
        return False, f"title mismatch ({page_title[:60]})"
    return True, "ok"


def verify_catalog(catalog: dict | None = None, fetcher=None, today: str | None = None) -> dict:
    """Runs verification across every catalog entry; entries that fail are marked verified=False and hidden."""
    cat = json.loads(json.dumps(catalog if catalog is not None else load_catalog()))
    stamp = today or datetime.date.today().isoformat()
    results = []
    for item in cat.get("courses") or []:
        ok, reason = verify_entry(item, fetcher=fetcher)
        item["verified"] = bool(ok)
        if ok:
            item["lastVerified"] = stamp
        results.append({"id": item.get("id"), "ok": ok, "reason": reason})
    cat["lastRunReport"] = results
    return cat


def lookup_skill_plan(skill: str, resume: dict | None = None, catalog: dict | None = None) -> dict:
    """Returns the verified 3-step learning plan for `skill`. Never substitutes a loosely related course."""
    cat = catalog if catalog is not None else load_catalog()
    target_aliases = scoring.aliases(skill)
    matched = []
    for entry in cat.get("courses") or []:
        if not entry.get("verified", False):
            continue
        entry_aliases = set()
        for sk in entry.get("skills") or []:
            entry_aliases |= scoring.aliases(sk)
        if target_aliases & entry_aliases:
            matched.append(entry)

    docs_map = cat.get("official_docs") or {}
    doc_url = ""
    for k, url in docs_map.items():
        if scoring.aliases(k) & target_aliases:
            doc_url = url
            break

    # Personalize Step 2 practice project to candidate's existing stack without inventing anything
    existing_tools = []
    for g in (resume or {}).get("skills") or []:
        if isinstance(g, dict):
            existing_tools.extend(str(x) for x in (g.get("items") or [])[:4])
    bridge = f" alongside {', '.join(existing_tools[:2])}" if existing_tools else ""
    practice = (f"Build one focused mini-project using {skill}{bridge}, push it with a clear README, "
                f"and write one outcome bullet describing what you built and tested.")

    courses_out = []
    certs_out = []
    for c in matched:
        row = {
            "id": c["id"],
            "provider": c["provider"],
            "title": c["title"],
            "type": c["type"],
            "cost": c["cost"],
            "address": c["address"],
            "url": c["address"],
            "lastVerified": c.get("lastVerified") or "unverified",
            "verifier": c.get("verifier") or "catalog",
        }
        if isinstance(c.get("hours"), (int, float)) and c["hours"] > 0:
            row["hours"] = c["hours"]
        courses_out.append(row)
        cert = c.get("certification")
        if isinstance(cert, dict) and cert.get("address"):
            certs_out.append({
                "id": f"{c['id']}-cert",
                "provider": cert["provider"],
                "title": cert["title"],
                "type": "certification",
                "cost": cert["cost"],
                "address": cert["address"],
                "url": cert["address"],
                "lastVerified": c.get("lastVerified") or "unverified",
            })

    no_match = len(courses_out) == 0
    official_docs_obj = (
        {"provider": "Official Documentation", "title": f"{skill} Official Documentation", "type": "official docs", "cost": "free", "address": doc_url, "url": doc_url}
        if doc_url
        else None
    )
    return {
        "skill": skill,
        "honestyLine": HONESTY_LINE,
        "noCatalogMatch": no_match,
        "courses": courses_out,
        "certifications": certs_out,
        "officialDocs": official_docs_obj,
        "note": ("No verified course is on file for this skill yet. Use the official documentation below."
                 if no_match else "Verified courses from approved providers (copy the official address to visit)."),
        "officialDocsAddress": doc_url,
        "step1Fundamentals": courses_out,
        "step2Practice": practice,
        "step3Certifications": certs_out,
    }


def build_skill_gaps(core: dict, resume: dict, current_score_res: dict, today=None, catalog: dict | None = None) -> list:
    """Builds ranked Skill Gap cards for every Missing or Listed-only/Contextual JD skill with exact point gains."""
    cat = catalog if catalog is not None else load_catalog()
    base_score = current_score_res["overall"]
    kws = current_score_res.get("keywords") or []
    gaps = []
    for k in kws:
        ev_level = k.get("evidenceLevel") or ("Demonstrated" if k.get("where") == "work" else "Absent")
        if ev_level == "Demonstrated":
            continue
        skill = k["keyword"]
        imp = int(k.get("importance") or 3)
        status_in_jd = "required" if imp >= 4 else "preferred"
        # Calculate exact score gain if this skill becomes Demonstrated in a real work/project bullet
        tweaked = json.loads(json.dumps(resume or {}))
        exp = list(tweaked.get("experience") or [])
        sample_bullet = f"Implemented {skill} workflows across production services, improving reliability for daily users."
        if exp:
            exp[0]["bullets"] = list(exp[0].get("bullets") or []) + [sample_bullet]
            tweaked["experience"] = exp
        else:
            projs = list(tweaked.get("projects") or [])
            if projs:
                projs[0]["bullets"] = list(projs[0].get("bullets") or []) + [sample_bullet]
                tweaked["projects"] = projs
            else:
                tweaked["projects"] = [{"name": f"{skill} Project", "tech": skill, "bullets": [sample_bullet]}]
        after = scoring.compute(core, tweaked, None, today)
        gain = max(0, after["overall"] - base_score)
        plan = lookup_skill_plan(skill, resume=resume, catalog=cat)
        gaps.append({
            "skill": skill,
            "jdStatus": status_in_jd,
            "required": status_in_jd == "required",
            "currentLevel": ev_level,
            "currentStatus": ev_level,
            "currentCredit": round(float(k.get("credit") or 0.0), 2),
            "currentCreditPct": int(round(100 * (k.get("credit") or 0.0))),
            "possibleGain": gain,
            "gain": gain,
            "importance": imp,
            "honestyNote": plan["honestyLine"],
            "noCatalogMatch": plan["noCatalogMatch"],
            "courses": list(plan["step1Fundamentals"]) + list(plan["step3Certifications"]),
            "officialDocs": plan["officialDocs"],
            "practiceProject": plan["step2Practice"],
            "plan": plan,
        })
    gaps.sort(key=lambda g: (0 if g["jdStatus"] == "required" else 1, -g["possibleGain"], -g["importance"], g["skill"].lower()))
    for idx, g in enumerate(gaps):
        g["topPriority"] = idx < 3  # Phase 10.4: show at most top 3 gaps first, expandable for the rest
    return gaps


def draft_bullet_from_example(skill: str, where_used: str, what_done: str, outcome: str = "") -> str:
    """Drafts a truthful resume bullet strictly from the user's own typed example. Refuses empty/vague claims."""
    sk = one_line(skill, 80)
    where = one_line(where_used, 120).strip(" .")
    what = one_line(what_done, 240).strip(" .")
    res = one_line(outcome, 160).strip(" .")
    if len(sk) < 1 or len(where) < 2 or len(what) < 6:
        raise ApiError(400, "Please share a real example (where you used this skill and what you built or did).")
    user_source = f"{sk} {where} {what} {res}"
    # Start with a clean action verb if the user started with 'I ' or a gerund
    body = re.sub(r"^(?:i\s+|we\s+)", "", what, flags=re.I).strip()
    first = (body.split()[:1] or [""])[0].lower()
    if first in ("used", "using", "worked", "working"):
        body = re.sub(r"^(?:used|using|worked\s+on|working\s+on)\s+", "Applied ", body, flags=re.I)
    if not scoring.has_term(sk, scoring.norm(body)):
        body = f"{body} using {sk}"
    if where and where.lower() not in body.lower():
        body = f"{body} ({where})"
    if res:
        body = f"{body}, achieving {res}" if not re.match(r"^(?:reducing|cutting|improving|saving|increasing|serving|across|for)\b", res, re.I) else f"{body}, {res}"
    body = body[0].upper() + body[1:]
    if not body.endswith("."):
        body += "."
    # Fact-check strictly against the user's own input so zero numbers or claims are invented
    checked = truth.Check(user_source).numbers(clean(body))
    checked, _ = scoring.swap_cliches(checked)
    return one_line(checked, 360)
