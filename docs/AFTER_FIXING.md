# Aligned v1: after fixing

Date: 2 December 2026

This document lists the problems in the old app (TrueAlign, now in `old/`), how v1 handles each one, the bugs found while building v1 and their causes, and how everything was verified.

## 1. Old-app problems and the v1 answer

| Old problem | v1 answer |
|---|---|
| Many separate HTML pages, with state lost between them | One page with hash routes (`#/check`, `#/report/:id/:tab`, `#/account`). Login and legal text open as dialogs. |
| One 1500-line `server.py` | Small stdlib modules in `v1/backend/`, each with one job. |
| Login token kept in localStorage, so logout couldn't really end a session | Random token in an HttpOnly, SameSite=Strict cookie. Only its SHA-256 is stored. Logout deletes the session row. Changing the password ends the other sessions. |
| The user was logged in again after logout | The session is removed on the server, so the user stays logged out until they log in. Verified in the browser test. |
| Login lock was per IP, so it could block a whole college WiFi | Lock is per (IP, email): 8 wrong passwords cause a 15-minute pause. Correct passwords never count. |
| Pro decided in the browser | Pro is stored on the account (`pro_until`) and checked on the server for Word export and Pro templates. |
| Rescore trusted resume data sent by the browser | The server rescores from its own stored result plus the saved edits. |
| Long checks blocked the request and timed out | Checks run as background jobs that the page polls. At most 3 run at once. Each user gets 5 checks a day and the whole site 300. Failed or cached checks don't use up a check. |
| Cover letter showed `[X] years` and `[Your Name]` | `finish_prose` fills them with the computed years and the name, and drops any sentence that still has a blank. |
| Years of experience differed between the score, the tips and the letter | One calculation (`merged_months`, overlapping jobs merged) is used everywhere. |
| AI quoted "evidence" that isn't in the resume | Each quote is checked against the resume text. An invented quote is removed, and "met" becomes "partial" with a note. |
| Score rewarded keyword stuffing (40% keywords) | Weights are 35/20/15/15/10/5 (requirements, keywords, experience, impact, ATS, writing). A failed must-have caps the grade at C. |
| Suggestions had an "Edit" button | No edit button. The old line is shown struck through in red and the new text in full. You edit by clicking on the resume. |
| Prices showed ₹0 or an invented plan | Real plan list: Free ₹0 (5 checks/day), Job Pass ₹49, 10-Pack ₹99, 30-Day ₹299, Campus ₹149/student. Paid plans are marked "Not on sale yet". |
| Mobile menu broke and pages scrolled sideways | Tested at phone width: no sideways scroll on home, report or editor, and the menu opens. |
| Old server process on 4180 served stale code | v1 runs on its own port (4200) and prints the database path and AI status at start. |

## 2. Bugs found while building v1

| Bug | Cause | Fix |
|---|---|---|
| Test server ignored the fake-AI settings and called the real Gemini with an unrelated system key | PowerShell `Set-Content -Encoding utf8` writes a BOM, so the first key read as `\ufeffFAKE_AI` | `.env` is read with `utf-8-sig`, and file values win over system variables. The server also warns at start when fake AI is on. No cost came from this. |
| Page reload sometimes gave `ERR_CONNECTION_REFUSED` | The stdlib server's listen queue was 5 and the browser opens many connections at once | `request_queue_size = 128`. |
| Hero board rows were drawn wrongly | The class `.part` was used by both the board and the layout | Board classes renamed to `is-met`, `is-part`, `is-miss`. |
| Opening a report link always showed the first tab | The tab was not read from the URL | The tab follows `#/report/:id/:tab`. |
| Report and editor scrolled sideways on phones | Grid and flex children default to `min-width: auto` | `min-width: 0` on `.rep-layout`, `.view` and `.hs-copy`. |
| Knockout chips cut off text | Fixed width | Chips wrap. |
| Cliché swap removed commas and line breaks | The regex ate surrounding whitespace | `_SWAP_RE` keeps the punctuation and newlines. Words that are only flagged are not replaced. |
| Cover letter lost its paragraphs | Text cleaning collapsed newlines | Paragraph breaks are kept. |
| Real run: the AI changed "4+ years" to "5.3 years" inside the copied resume | The years rule in the prompt applied to the whole output | The prompt now says the copied resume must keep the user's own numbers. Only tips and the letter use computed years. |
| Real run: "Helped with migrating" became "Migrated" | The AI raised the claim | `truth.py` adds a warning (`HELPER_RE`) when a helper phrase becomes a doer verb, so the user decides. Covered by `test_helper_turned_doer_is_flagged`. |

## 3. Verification

| Check | Result |
|---|---|
| `py -m unittest discover -s tests` (scoring, truth checks, HTTP API, auth, limits, Pro, Word) | 29/29 OK |
| `tests/ui_test.mjs`, headless Edge with fake AI: signup, check, all report tabs, click-to-edit, save, promo, Word, phone width, logout and login again, JS errors | 44/44 passed (re-run after the last fixes) |
| One real Gemini check (`tests/live_check.py`) | 16 s, 1 AI call, 1,750 input / 5,791 output tokens, $0.0091 (about ₹0.80). Score 70 → 73 after suggestions, grade C, 5.3 years, 5 suggestions, no blanks in the letter. |

The prompt fix for "4+ years" was made after the real run. It is covered by unit tests but has not had a second real run yet.

## 4. Known limits (stated on the site)

- No payments. Paid plans show "Not on sale yet".
- No password reset by email and no Google login.
- The database is not encrypted. It is a local SQLite file.
- Pro templates are locked in the browser for the PDF print. The server enforces Pro for Word export and for saved edits.
- 5 checks per user per day. Market notes (Google Search) are limited to 5 per day.
- The AI can still vary a little between runs. Identical input within 24 hours comes from the cache.

## 5. Decisions needed from you

1. `CONTACT_EMAIL` for the Privacy/Terms dialog.
2. A payment provider (for example Razorpay) before paid plans go on sale.
3. Hosting with HTTPS. The server already sends HSTS when it runs behind an HTTPS proxy.
4. Whether to auto-create the owner account (`abhi@gmail.com`). Today it gets no limit and Pro once you sign up with that email.
