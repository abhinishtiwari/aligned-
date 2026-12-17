# Aligned v1

Aligned checks a resume against one job post, or against a role when there is no job post. Every skill the job names is labelled **Demonstrated**, **Mentioned only** or **Not found**. It then suggests rewrites you accept or reject one by one, builds a learning plan sized to the days you have left, and tracks your progress.

## The flow

1. **Upload** a PDF, Word or text resume. Add a job description, or only a target role, or nothing. Add the interview or last-apply date (or tick "I don't know" = 2 days).
2. **Read**: the AI copies the resume into a structured profile. It is saved once and reused (the same resume again costs nothing).
3. **Confirm**: you fix anything wrong and confirm. Only the confirmed profile is used from here on.
4. **Roles** (only with no job or role): roles that fit your profile, from a web search, with sources. If no data is found it says so.
5. **Questions**: 5 to 7 short questions about what the resume does not make clear. Skip any. Your answers count as facts you confirmed (an answer that says no or none is kept but not counted).
6. **Report**: score and grade calculated by code, requirement proof lines, gaps bar chart, skill radar, readiness line chart, learning plan with course search links, resume rewrite with before/after, cover letter, interview questions, market research (demand, salary, companies, each with a source and data date).
7. **Progress**: mark learning steps done with a proof link. The score and the readiness line update.

The AI never decides a number. Code checks every quote, removes numbers and skills the resume or your answers do not contain, and calculates the score. Parts of the score that the job gives nothing to measure (no requirement lines, no skill words, no years) are left out and the rest are scaled to 100, so nothing gets free points.

It is a single-page web app. The backend uses only the Python standard library, and the frontend is plain JavaScript with no build step.

## Run it

```powershell
cd v1
copy .env.example .env     # then put your GEMINI_API_KEY in .env
py backend/main.py         # opens on http://127.0.0.1:4200
```

Python 3.10 or newer is enough. Nothing needs to be installed.

## Settings (`v1/.env`)

| Key | What it does |
|---|---|
| `GEMINI_API_KEY` | Google Gemini key. Without it the site runs but checks are refused. |
| `GEMINI_MODEL` | Default `gemini-3.1-flash-lite`. |
| `PORT` | Default `4200`. |
| `PROMO_CODES` | Comma-separated codes that unlock Pro for 30 days. |
| `OWNER_EMAILS` | Accounts with no daily limit and Pro always on. |
| `CHECKS_PER_USER_PER_DAY` | Default `5`. |
| `CONTACT_EMAIL` | Shown in Privacy/Terms. Empty means "not set yet". |
| `DATA_DIR` | Where the SQLite database lives. Default `v1/data/`. |
| `FAKE_AI=1` | Uses a fixed sample answer instead of Gemini (for tests). |

Values in the `.env` file win over system environment variables, because this machine has an unrelated system `GEMINI_API_KEY`.

## Where data is stored

- `v1/data/aligned.db` (SQLite) stores accounts, sessions, saved profiles (the parsed resume, your answers), reports, edits, learning progress and the readiness history. Passwords are hashed with scrypt. The uploaded file itself is not kept.
- Delete a profile or report in the app, delete the whole account in Account, or download everything at `GET /api/me/export` (while logged in). Profiles and reports expire after `RETENTION_DAYS` (default 90).
- Before anything is sent to the AI after the read step, phone, email and links are replaced by labels such as `[email address]`.
- `v1/logs/usage.jsonl` stores token use and cost per AI call.

Both folders and `v1/.env` are git-ignored.

## Tests

```powershell
cd v1
py -m unittest discover -s tests            # 48 engine + HTTP tests, no AI cost
```

Browser test (needs Microsoft Edge and Node 18+). Start a fake-AI server first:

```powershell
$env:ALIGNED_ENV_FILE="$env:TEMP\fake.env"   # a file with FAKE_AI=1 and PROMO_CODES=UI-TEST-CODE-77
py backend/main.py 4290
# in a second terminal
$env:PROMO="UI-TEST-CODE-77"; node tests/ui_test.mjs 4290 $env:TEMP\aligned-ui
```

One real run of the whole flow (read, questions, check: about ₹1; add `full` for role ideas and market research, which use web search and cost more): `py tests/live_check.py 4200 full` against a running server. It deletes its throw-away account at the end.

## Layout

```
v1/
  backend/    config, store (SQLite), auth, scoring, truth (fact checks),
              prompts, ai (Gemini), pipeline, jobs, docx_export, api, web, main
  frontend/   index.html, css/app.css, js/ (router, api, dom, session, charts,
              resume, views/*)
  tests/      test_engine.py, test_http.py, ui_test.mjs, live_check.py, fixtures/
  docs/       PLAN.md, AFTER_FIXING.md
```

See `docs/PLAN.md` for the design and `docs/AFTER_FIXING.md` for what was fixed.
