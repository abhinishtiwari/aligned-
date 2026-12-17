# Aligned: product spec (given by the user; do not change without the user's say-so)

Audience: students and freshers in India. Tech and non-tech fields (data entry, sales, HR, finance).

## Part 2: Hard rules for the whole product

- The AI must never invent skills, experience, numbers, salaries, or requirements.
- Every number shown to the user must show its source and date, or be labelled as a calculated value or an AI estimate.
- Only skills that appear in the job description (JD) may be treated as requirements.
- The API key lives only in an environment variable on the backend. It never appears in front-end code, logs, or git.
- Store minimal personal data. The user can delete their data, and later export it.
- The parsed resume profile is saved once and reused by every later step. It is not re-processed each time.
- Course links are built in code, not written by the AI. Do not hard-code prices or course hours. Use the word "estimate" where a duration is shown.
- Every change to the user's resume must be shown as before and after, and the user accepts or rejects each one.

## Part 3: The full flow

**Step 1. Upload and input.** Resume as PDF, DOCX or TXT. Then the user pastes a JD, or enters only a target role. JD given: job-matching path. Only a role or nothing: career discovery first (Step 4).

**Step 2. Resume understanding.** Extract text and build a structured profile: education, skills, projects, work experience, internships, certifications, achievements. Handles non-tech fields as well as tech. Scanned PDFs show a clear error. The profile is cached.

**Step 3. Profile confirmation.** The user sees the extracted profile, edits anything wrong, adds missing items, and confirms. Only the confirmed profile is used in the rest of the flow.

**Step 4. Career discovery (no JD).** From the confirmed profile, suggest 5 to 10 suitable roles across industries, each with a short reason (for example data entry, data analysis, sales support). Use real market data where available; say clearly when it is not. The user picks one role, which becomes the target.

**Step 5. Deadline.** Ask for the interview date or last date to apply. Visible option: **I don't know**. If unknown, assume **2 days** and build a quick plan. Days left controls the size of the learning plan.

**Step 6. Question bot.** 5 to 7 short questions based on the resume and its field, only about things the resume does not make clear. Examples: years of experience and career gaps; internships (paid or unpaid); tools, languages and datasets used; cloud platforms such as AWS for tech roles; targets, products and clients for sales roles; courses or certificates not on the resume. Each answer is saved and treated as user-confirmed evidence. The user can skip any question.

**Step 7. Skill matching and gap analysis.** The AI extracts required skills from the JD; code keeps only terms that actually appear in the JD. Each required skill is checked against the profile and the user's answers and gets one label:
- **Demonstrated**: used in work, projects, or confirmed by the user.
- **Mentioned only**: listed in a skills section without evidence.
- **Not found**: nothing in the resume or answers.
The match score is calculated by code from these labels. Radar and bar chart numbers come from the labels, not from AI guesses.

**Step 8. Market research.** Demand, salary range and companies hiring for the target role. Each item has its own source and the date of the data. If nothing reliable is found, say "not available". Salary is always an estimate unless it comes from a named source.

**Step 9. Learning plan.** For each skill labelled Mentioned only or Not found, give a learning step with course links to Udemy and free resources. Links are generated in code and shown as search links unless a verified course source exists. Only JD skills. Plan size depends on days left. With two days: only the most important skills, short resources, resume fixes and interview practice first. Also show a longer roadmap separately.

**Step 10. Resume rewrite.** Rewrite using only facts from the original resume and the user's answers. Never add skills, numbers, tools or experience the user did not confirm. Before and after for each change; the user accepts or rejects each. A fact check runs on the result. The user picks a clean, modern template and exports PDF (and Word).

**Step 11. Report.** What was wrong in the original resume and what to change; match score and how it was calculated; charts (radar for skill match, bar for gaps, line for readiness over time); the learning plan and the market research, each with sources.

**Step 12. Interview preparation.** Interview questions for the target role and the candidate's profile, short preparation guidance, and a cover letter based only on confirmed facts.

**Step 13. Progress tracking.** The user marks learning steps done and can add proof (certificate or project link). The readiness score updates when skills move from Not found to Demonstrated; the line chart shows progress over time.

## Part 4: Build order

1. Fix known bugs: report score and grade not saved; non-tech JDs getting free keyword points.
2. Show the three labels everywhere, and compute chart numbers from them.
3. Limit the learning plan to JD skills, build course links in code, and add the days-left field.
4. Add source labels to every number.
5. Add profile confirmation with a saved profile.
6. Add the question bot and feed its answers into the rewrite.
7. Add career discovery for role-only input.
8. Add more charts, structured market research, and more templates.
9. Add interview preparation and progress tracking.

After each step: update brain.md and show the user a short summary. Wait for approval before moving to the next step.
