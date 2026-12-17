# v1 plan (written before any code)

Repo: https://github.com/abhinishtiwari/resume-analy · `old/` holds everything built before (TrueAlign up to v9.1) and is not touched. `v1/` is a fresh build.

## 1. What v1 is
**One sentence:** you give it a resume and a job description; it tells you how well they line up (score, A–D grade, proof for every requirement), what to fix, and lets you fix it on the resume itself.

**Name:** *Aligned* (working name). Idea: two sets of lines snapping into alignment. It drives the logo, the hero animation and the "selection box" look of the editor.

**Rules you gave me (kept as hard requirements):**
- One single-page web app. No multi-page site. Backend in Python, frontend in plain JavaScript.
- Clean, eye-catching, own design (no copying other sites). Colour must mean something.
- Simple words. Text matches what the picture beside it shows.
- Login only when the user logs in. After logout, stay out until they log in again.
- Local database folder holds people (name, role, email) and their saved reports with edits, so they can open them again.
- Suggestions: no "Edit" button; show the whole old line struck out in red and the whole new line in green. Editing happens by clicking the line on the resume.
- Never invent facts. Never leave `[X]` in text meant to be sent to a recruiter.

## 2. Day-one scope
| In v1 | Not in v1 (said honestly on the site) |
|---|---|
| Sign up, log in, log out, delete account | Email check, password reset (needs an email service) |
| Check: upload PDF/Word/TXT or paste, paste job, optional title/company | Payments (plans shown as "not on sale yet") |
| Report: score, grade, requirements with proof, keywords, bullet check, learning plan, cover letter, interview questions | Company deep research, job-link import |
| Edit: suggestions (apply/undo), click-to-edit resume, 4 templates, live score, PDF, Word (Pro), copy | Google login, campus bulk tools |
| My reports (saved 90 days, open again, delete) | Database encryption (needs an extra package; stated in Privacy) |
| Market notes with sources, on demand | |
| Pro by promo code, stored on the account | |

## 3. Architecture
```
v1/
  backend/   Python standard library only (no installs)
    main.py        start the server
    config.py      settings from v1/.env, safe defaults, startup warnings
    errors.py      ApiError(status, message)
    textutil.py    cleaning, file reading (PDF/DOCX/TXT checks, zip-bomb guard)
    auth.py        password hashing (scrypt), sessions, cookies, login guard
    store.py       SQLite: users, sessions, reports, daily usage
    scoring.py     the score engine (pure Python, same input -> same score)
    truth.py       fact check: numbers, leadership words, skills, tone
    prompts.py     the AI instructions and answer shape
    ai.py          Gemini client (fallback models, retries, cost log)
    pipeline.py    one check from file to saved report, with progress steps
    jobs.py        background checks with progress (no long-held requests)
    docx_export.py Word file per template
    api.py         all /api routes
    web.py         HTTP server, static files, security headers
  frontend/  one index.html + ES modules + CSS (no build step)
  tests/     unit, HTTP (fake AI, free) and browser tests
  docs/      PLAN.md, AFTER_FIXING.md
  data/      database (ignored by git)        logs/  cost log (ignored)
```
Run: `cd v1` then `py backend/main.py` → http://127.0.0.1:4200 (old app stays on 4180).

## 4. How a check works
1. Browser sends the form (file as base64, or text). Server answers at once with a job id.
2. Worker thread: read the file (PDF is read by Gemini into plain text; Word/TXT locally) → fix the job's requirement list from its own bullets → one AI call (temperature 0) that **judges** (does the resume prove each requirement? quote the line) and writes edits → fact check → Python **calculates** all scores, grade, knockouts → save to the account.
3. Browser polls the job and shows real steps. Closing the tab does not lose the report; it appears in My reports.
Cost target about INR 1 per check. Market notes (web search) cost more, so they run only when the user clicks.

## 5. Data (SQLite in `data/`)
`users(id, email unique, name, role, pw_salt, pw_hash, pro_until, created_at)` · `sessions(token_hash, user_id, expires_at)` · `reports(id, user_id, role, company, score, grade, data_json, core_json, edits_json, created/updated/expires)` · `usage_daily(user_id, day, checks)`.
Passwords: scrypt. Session token: random, only its hash is stored, sent as an HttpOnly SameSite=Strict cookie (JavaScript cannot read it). Logout deletes the row, so the token is dead at once.

## 6. Security and abuse limits
Origin and content-type checks on every write · body size limits per route · login limit counts only wrong passwords per email+network (8, then 15 min) · sign-up limit per network · daily checks per user (default 5) and for the whole site (default 300) · max 3 checks at once · strict CSP (no inline script or style) · uploads checked by type, size, signature, zip size · prompt text fenced · server errors never show details · owner emails (env) skip the daily limit.

## 7. Frontend design
- **Look:** deep-navy hero with an animated "alignment" scene; light, airy app pages. Blue-to-teal brand gradient for data, amber for emphasis, and status colours that never change meaning: green = met, amber = partial, red = missing, violet = learning.
- **Signature details:** thin guide lines with end handles (like design-tool snap guides) as dividers; the clicked resume line gets a selection box; score ring with tick marks; grade badge with a soft glow.
- **Single page:** hash routes `#/`, `#/pricing`, `#/check`, `#/run/:job`, `#/reports`, `#/report/:id`, `#/account`; login/sign-up and Privacy/Terms are dialogs on the same page.
- **Quality:** keyboard works everywhere, focus is moved on route change, `prefers-reduced-motion` respected, text contrast at least 4.5:1, mobile first (menu button, no sideways scroll).

## 8. Known problems from the old build, and the v1 answer (full list in AFTER_FIXING.md)
Login token in browser storage → HttpOnly cookie · logout only cleared the browser → server deletes the session · lock-out hit everyone on one WiFi → counts only wrong passwords per email · Pro lock lived in the browser → Pro is on the account and checked on the server · Word file ignored the template → per-template colours and fonts · `[X]` in cover letter → sentences with blanks dropped, years from the program · three different "years" in one report → one number computed by the program and given to the AI · no cost cap → per-user and site daily caps · report lost with the tab → saved to the account · Google not mentioned → stated in the form, FAQ and Privacy · one 1500-line server file → small modules with tests.

## 9. Definition of done
All unit and HTTP tests pass · browser test passes on desktop and phone width with no console errors · one real check end to end (about INR 1) · same input twice gives the same score · logout really logs out · nothing secret or personal in git · README and AFTER_FIXING written.
