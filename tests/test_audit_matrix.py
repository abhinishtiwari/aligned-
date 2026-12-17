"""Comprehensive 10-Department Zero-to-100 ATS Scoring, Dream CV Enhancement & API Benchmark Suite.

Covers:
1. All 10 industry departments (Software, Data/BI, Finance, Marketing, Sales, Operations, Healthcare, Teaching, HR, Design).
2. Five tiers (0 -> 100%) per department:
   - T1: Sparse / unrelated resume (stays < 50%, Relevance Guard enforced, zero fabricated skills)
   - T2: Qualified candidate with messy CV (PDF/layout hazards, wrong section order, N/A, HOBBIES clutter, typos,
         wrong past-job tense, passive openers, reversed timeline, un-mirrored aliases, split compound phrases & held certs)
         -> rises by >= +12 pts into >= 80% organically via Dream CV enhancement with zero fabrication
   - T3: Partial match (honest mid-range score, exact missing skills flagged)
   - T4: Solid resume with light friction -> improved cleanly on Dream CV
   - T5: 100% JD-matched Gold resume (scores >= 90%, .docx round-trip stays within +/- 5%)
3. Targeted regression tests for PDF multi-column/table heuristics, METRIC_RE version/code exclusions, clutter isolation,
   compound JD phrase + certificate skill synthesis, timeline ordering validation, and Relevance Guard.
4. End-to-end Skill-Gap HTTP & SQLite persistence + independent Current vs Dream CV checks.
"""
from __future__ import annotations

import copy
import datetime
import io
import os
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import api  # noqa: E402
import auth  # noqa: E402
import config  # noqa: E402
import docx_export  # noqa: E402
import dream  # noqa: E402
import pipeline  # noqa: E402
import scoring  # noqa: E402
import store  # noqa: E402
import textutil  # noqa: E402
from errors import ApiError  # noqa: E402

TODAY = datetime.date(2026, 12, 16)
SETTINGS = config.load(overrides={"FAKE_AI": "1", "GEMINI_API_KEY": ""})


def _jd_block(role: str, overview: str, must_lines: list[str], nice_lines: list[str]) -> str:
    return (
        f"Job Title: {role}\n\n"
        f"Role Overview\n{overview}\n\n"
        f"Requirements\n" + "\n".join(f"- {x}" for x in must_lines) + "\n\n"
        f"Nice to have\n" + "\n".join(f"- {x}" for x in nice_lines) + "\n"
    )


DEPARTMENTS = [
    {
        "dept": "Software Engineering",
        "field": "software",
        "role": "Full-Stack Engineer",
        "jd": _jd_block(
            "Full-Stack Engineer",
            "Build scalable web applications and cloud APIs using React.js, TypeScript, Node.js, PostgreSQL, Docker, and CI/CD.",
            [
                "2+ years of experience with React.js, TypeScript, and Node.js",
                "Design and maintain RESTful APIs backed by PostgreSQL databases",
                "Containerize services with Docker and automate CI/CD pipelines",
            ],
            [
                "Experience with Amazon Web Services or Kubernetes",
                "Testing APIs with GraphQL or Jest",
            ],
        ),
        "cert_gold": "AWS Certified Developer - Associate",
        "cert_bad": "AWS Certified Cloud Practitioner",
        "edu": [{"degree": "B.Tech in Computer Science", "school": "MIT Pune", "dates": "2018 - 2022", "details": "8.4 CGPA"}],
        "bad_skills": ["Reactjs", "TS", "NodeJS", "Postgres", "REST services", "Docker", "N/A", "Team player", "Hardworking"],
        "bad_old_role": ("Backend Developer", "PixelCraft Apps", "Jan'20 -Dec'22", [
            "Manage PostgreSQL queries and REST services across 4 microservices for 15,000 users.",
        ]),
        "bad_cur_role": ("Software Engineer", "Northstar Tech", "August. 2023 - Present", [
            "Responsible for building Reactjs and TS dashboards with a passionate mindset,experiance in web UI for 25,000 users.",
            "Worked on optimizing NodeJS REST services and CI/CD with Docker pipelines across 12 deployments weekly.",
            "MANAGED DAILY GIT WORKFLOWS AND ATTENDED STANDUPS FOR SPRINT DELIVERABLES.",
            "I hereby declare that all information above is true.",
        ]),
        "partial_skills": ["React.js", "TypeScript", "MS Office"],
        "partial_bullets": [
            "Built reusable React.js and TypeScript UI components for internal admin portals serving 1,200 users.",
            "Maintained responsive web forms and fixed CSS layout bugs weekly.",
        ],
        "gold_skills": [
            {"category": "Frontend & Backend", "items": ["React.js", "TypeScript", "JavaScript", "Node.js", "RESTful APIs", "PostgreSQL", "SQL"]},
            {"category": "DevOps & Testing", "items": ["Docker", "CI/CD", "Amazon Web Services", "GraphQL", "Jest", "Git"]},
        ],
        "gold_bullets_cur": [
            "Engineered scalable React.js and TypeScript customer dashboards paired with Node.js RESTful APIs and PostgreSQL for 40,000+ monthly users.",
            "Automated CI/CD deployment workflows with Docker and Amazon Web Services, cutting release turnaround time by 45% across 6 services.",
            "Implemented GraphQL endpoints and Jest integration suites covering 120+ regression scenarios with 98% pass reliability.",
        ],
        "gold_bullets_prev": [
            "Developed modular RESTful APIs in Node.js and tuned PostgreSQL indexing, reducing p95 query latency by 38% across 2 million records.",
        ],
        "missing_probe": "GraphQL",
    },
    {
        "dept": "Data Analytics & BI",
        "field": "data",
        "role": "Data Analyst",
        "jd": _jd_block(
            "Data Analyst",
            "Transform business data into executive insights using Python for Data Analysis, SQL, MS Excel, Power BI, and Google Sheets.",
            [
                "2+ years of experience in Data Analysis, MIS Reporting, and Business Analysis",
                "Strong SQL and Python for Data Analysis workflows",
                "Build interactive dashboards in Power BI or Tableau alongside MS Excel reporting",
            ],
            [
                "Experience with Google Sheets, Pivot Tables, and VLOOKUP",
                "Statistical modeling and Data Cleaning across large datasets",
            ],
        ),
        "cert_gold": "Microsoft Certified: Power BI Data Analyst Associate (PL-300)",
        "cert_bad": "Microsoft Certified: Power BI Data Analyst Associate (PL-300)",
        "edu": [{"degree": "B.Com in Analytics", "school": "DAVV Indore", "dates": "2018 - 2021", "details": "79%"}],
        "bad_skills": ["Pyton", "Data Analysis", "Excel,SQL", "Google Sheets", "PowerBI", "Team player", "MS Paint"],
        "bad_old_role": ("Junior Analyst", "Indore Retail Co", "Jan'21 -Dec'22", [
            "Prepare MIS Reporting workbooks and Google Sheets trackers for 6 regional stores daily.",
        ]),
        "bad_cur_role": ("Data Analyst", "Malwa Insights", "August. 2023 - Present", [
            "Responsible for building monthly MIS Reporting and Data Cleaning workflows in MS Excel and Google Sheets across 50,000 rows.",
            "Worked on analyzing SQL exports and Pyton scripts for Business Analysis teams across 8 zones.",
            "CREATED PIVOT TABLES AND VLOOKUP SHEETS WITH GREAT EXPERIANCE FOR MANAGEMENT REVIEWS.",
            "I hereby declare all facts above are accurate.",
        ]),
        "partial_skills": ["MS Excel", "Google Sheets"],
        "partial_bullets": [
            "Maintained weekly MS Excel and Google Sheets sales workbooks for 5 regional teams.",
            "Validated daily spreadsheet totals using Pivot Tables and VLOOKUP formulas.",
        ],
        "gold_skills": [
            {"category": "Analytics & BI", "items": ["Python for Data Analysis", "Python", "SQL", "Power BI", "Tableau", "Data Analysis", "Data Cleaning"]},
            {"category": "Spreadsheets & Reporting", "items": ["MS Excel", "Pivot Tables", "VLOOKUP", "Google Sheets", "MIS Reporting", "Business Analysis", "Statistics"]},
        ],
        "gold_bullets_cur": [
            "Built Python for Data Analysis pipelines and SQL transformations to clean 350,000+ monthly transactions with 99.5% Data Cleaning integrity.",
            "Designed automated Power BI and Tableau dashboards alongside MS Excel Pivot Tables and VLOOKUP trackers, cutting weekly MIS Reporting time by 55%.",
            "Delivered Business Analysis insights from Google Sheets and statistical modeling reports adopted by 18 managers.",
        ],
        "gold_bullets_prev": [
            "Analyzed quarterly store revenue in SQL and MS Excel across 12 outlets, identifying Rs 45 lakhs in margin leaks.",
        ],
        "missing_probe": "Tableau",
    },
    {
        "dept": "Finance & Accounting",
        "field": "finance",
        "role": "Financial Analyst",
        "jd": _jd_block(
            "Financial Analyst",
            "Own budgeting, forecasting, variance analysis, financial modeling, reconciliation, and GAAP financial reporting.",
            [
                "2+ years of experience in Financial Modeling, Financial Reporting, and Variance Analysis",
                "Hands-on expertise in Budgeting, Forecasting, Reconciliation, and MS Excel",
                "Working knowledge of ERP / SAP or Tally Prime for P&L and compliance reporting",
            ],
            [
                "Exposure to GAAP or IFRS standards and Auditing",
                "Valuation and Board Deck reporting in PowerPoint",
            ],
        ),
        "cert_gold": "Chartered Financial Analyst (CFA) Level II",
        "cert_bad": "Chartered Financial Analyst (CFA) Level I",
        "edu": [{"degree": "MBA in Finance", "school": "NMIMS Mumbai", "dates": "2019 - 2021", "details": "8.2 CGPA"}],
        "bad_skills": ["Finacial Modeling", "Budegting", "Forecasting", "Variance Analysis", "Reconciliation", "Exel", "Tally ERP 9", "Hardworking"],
        "bad_old_role": ("Accounts Associate", "Verma & Co CA", "Feb'21 -Nov'22", [
            "Prepare monthly Reconciliation and GST Compliance schedules in Tally ERP for 18 clients.",
        ]),
        "bad_cur_role": ("Financial Analyst", "Horizon FinCorp", "September. 2023 - Present", [
            "Responsible for preparing monthly Financial Reporting, P&L statements, and Variance Analysis models in Exel for 5 business units.",
            "Worked on annual Budgeting and Forecasting trackers alongside SAP reconcilation saving 12 hours monthly.",
            "AUDITED VENDOR INVOICES AND P&L VARIANCE LOGS ACROSS 400 MONTHLY ENTRIES.",
        ]),
        "partial_skills": ["MS Excel", "Reconciliation"],
        "partial_bullets": [
            "Reconciled daily bank ledgers in MS Excel covering 150 monthly transactions.",
            "Assisted senior accountants with quarterly invoice checklists.",
        ],
        "gold_skills": [
            {"category": "FP&A & Valuation", "items": ["Financial Modeling", "Financial Reporting", "Variance Analysis", "Budgeting", "Forecasting", "Valuation", "Profit and Loss"]},
            {"category": "Accounting & Systems", "items": ["Reconciliation", "GAAP", "IFRS", "Auditing", "MS Excel", "SAP", "Tally Prime", "PowerPoint"]},
        ],
        "gold_bullets_cur": [
            "Built three-statement Financial Modeling and Budgeting workbooks in MS Excel across Rs 120 Cr revenue lines, improving Forecasting accuracy by 18%.",
            "Led monthly Financial Reporting, Variance Analysis, and P&L reviews aligned with GAAP and IFRS standards across 6 cost centers.",
            "Automated general-ledger Reconciliation and Auditing checks in SAP and Tally Prime, cutting month-end close cycles by 4 days.",
        ],
        "gold_bullets_prev": [
            "Executed DCF Valuation models and quarterly variance memos in PowerPoint for 12 institutional portfolio reviews.",
        ],
        "missing_probe": "Auditing",
    },
    {
        "dept": "Digital Marketing & Growth",
        "field": "marketing",
        "role": "Digital Marketing Specialist",
        "jd": _jd_block(
            "Digital Marketing Specialist",
            "Drive qualified organic and paid acquisition via SEO, Google Analytics, Google Ads, Meta Ads, Content Marketing, and HubSpot.",
            [
                "2+ years managing SEO, Google Ads, Meta Ads, and Email Marketing campaigns",
                "Track conversion funnels in Google Analytics (GA4) and run A/B Testing experiments",
                "Execute Content Marketing, Copywriting, and CRM lifecycle workflows in HubSpot",
            ],
            [
                "Market Research and Conversion Rate Optimization (CRO)",
                "Lead Generation reporting across Social Media channels",
            ],
        ),
        "cert_gold": "Google Analytics (GA4) & HubSpot Inbound Marketing",
        "cert_bad": "HubSpot Content Marketing Certified",
        "edu": [{"degree": "BBA in Marketing", "school": "Symbiosis Pune", "dates": "2018 - 2021", "details": "81%"}],
        "bad_skills": ["SEO", "GA4", "Google Ads", "Meta Ads", "Email Marketing", "A/B Testing", "Team player", "MS Paint"],
        "bad_old_role": ("Marketing Coordinator", "BrightWave Media", "Mar'21 -Jan'23", [
            "Manage weekly Email Marketing blasts and Meta Ads creatives generating 240 monthly leads.",
        ]),
        "bad_cur_role": ("Digital Marketer", "ScaleUp Brands", "October. 2023 - Present", [
            "Responsible for managing SEO audits, Copywriting landing pages, and Google Ads campagins with Rs 15 lakhs monthly spend.",
            "Worked on GA4 funnel tracking and A/B Testing experiments lifting signups by 28% across 6 landing pages.",
            "EXECUTED SOCIAL MEDIA CALENDARS AND MARKET RESEARCH REPORTS EVERY WEEK.",
        ]),
        "partial_skills": ["Social Media", "Copywriting"],
        "partial_bullets": [
            "Wrote weekly Social Media posts and blog articles generating 4,000 monthly views.",
            "Coordinated influencer giveaways and brand asset approvals.",
        ],
        "gold_skills": [
            {"category": "Acquisition & Analytics", "items": ["SEO", "Google Analytics", "Google Ads", "Meta Ads", "A/B Testing", "Conversion Rate Optimization"]},
            {"category": "Content & Automation", "items": ["Content Marketing", "Email Marketing", "Copywriting", "HubSpot", "Lead Generation", "Market Research", "Social Media"]},
        ],
        "gold_bullets_cur": [
            "Scaled organic SEO traffic by 65% and managed Rs 25 lakhs in monthly Google Ads and Meta Ads budgets at 3.4x blended ROAS.",
            "Analyzed acquisition funnels in Google Analytics and executed 24 A/B Testing experiments across landing pages, lifting Conversion Rate Optimization by 31%.",
            "Built automated HubSpot CRM and Email Marketing Lead Generation nurtures backed by Copywriting and Content Marketing for 40,000 subscribers.",
        ],
        "gold_bullets_prev": [
            "Conducted competitor Market Research and Social Media campaigns driving 1,800 qualified leads in 12 months.",
        ],
        "missing_probe": "Conversion Rate Optimization",
    },
    {
        "dept": "B2B Sales & Business Development",
        "field": "sales",
        "role": "Account Executive",
        "jd": _jd_block(
            "Account Executive",
            "Own outbound B2B Sales, Cold Calling, Lead Qualification, Pipeline Management, and enterprise closing in Salesforce CRM.",
            [
                "2+ years in B2B Sales, Outbound Prospecting, Cold Calling, and Deal Closing",
                "Manage opportunity stages and forecasts inside Salesforce CRM",
                "Lead Pricing Negotiation and Stakeholder Management across SMB & Mid-Market accounts",
            ],
            [
                "Experience with Lead Generation and HubSpot",
                "Consistent track record meeting quarterly sales quotas",
            ],
        ),
        "cert_gold": "Salesforce Certified Administrator",
        "cert_bad": "Salesforce Certified Administrator",
        "edu": [{"degree": "B.Com", "school": "Delhi University", "dates": "2018 - 2021", "details": "76%"}],
        "bad_skills": ["B2B Sales", "Cold Calling", "Lead Qualification", "Negotiation", "Lead Generation", "Hardworking", "Team player"],
        "bad_old_role": ("Inside Sales Rep", "CloudDesk SaaS", "Apr'21 -Feb'23", [
            "Handle 60 Cold Calling outreach dials daily and Lead Qualification for 3 regional directors.",
        ]),
        "bad_cur_role": ("Account Executive", "FinStack India", "August. 2023 - Present", [
            "Responsible for managing B2B Sales pipeline and SFDC opportunity stages closing 22 annual contracts.",
            "Worked on contract Negotiation and Stakeholder Management across 45 enterprise prospects generating Rs 2.4 Cr ARR.",
            "DROVE LEAD GENERATION OUTREACH CAMPAIGNS ACROSS 300 MONTHLY PROSPECT ACCOUNTS.",
        ]),
        "partial_skills": ["Customer Service", "MS Office"],
        "partial_bullets": [
            "Handled inbound client support calls and updated weekly Excel inquiry trackers.",
            "Coordinated product demos with internal engineering specialists.",
        ],
        "gold_skills": [
            {"category": "Sales Execution", "items": ["B2B Sales", "Cold Calling", "Lead Qualification", "Lead Generation", "Negotiation", "Pipeline Management"]},
            {"category": "Systems & Stakeholders", "items": ["Salesforce", "CRM", "HubSpot", "Stakeholder Management", "Account Management"]},
        ],
        "gold_bullets_cur": [
            "Closed Rs 3.6 Cr in annual B2B Sales across 34 mid-market clients, achieving 118% quota attainment over 4 consecutive quarters.",
            "Built outbound Cold Calling and Lead Generation cadences alongside HubSpot sequences, converting 19% into qualified Lead Qualification demos.",
            "Managed 140+ active Pipeline Management deals in Salesforce CRM and led C-suite contract Negotiation and Stakeholder Management.",
        ],
        "gold_bullets_prev": [
            "Generated 220 qualified SaaS opportunities yearly via structured prospecting and CRM hygiene across 3 territories.",
        ],
        "missing_probe": "HubSpot",
    },
    {
        "dept": "Operations & Supply Chain",
        "field": "operations",
        "role": "Operations Coordinator",
        "jd": _jd_block(
            "Operations Coordinator",
            "Optimize Logistics, Procurement, Inventory Management, Vendor Management, Standard Operating Procedures (SOPs), and Lean Six Sigma workflows.",
            [
                "2+ years in Supply Chain Management, Logistics, and Inventory Management",
                "Manage Procurement POs, Vendor Management SLAs, and ERP order tracking",
                "Document Standard Operating Procedures and drive Process Improvement via Root Cause Analysis",
            ],
            [
                "Lean Six Sigma certification and SAP ERP exposure",
                "Operations Management dashboards in MS Excel",
            ],
        ),
        "cert_gold": "Lean Six Sigma Green Belt",
        "cert_bad": "Lean Six Sigma Yellow Belt",
        "edu": [{"degree": "B.E. Mechanical", "school": "RGPV Bhopal", "dates": "2018 - 2022", "details": "7.8 CGPA"}],
        "bad_skills": ["Supply Chain Management", "Logisitics", "Procument", "Inventroy", "Vendor Management", "ERP", "MS Excel", "Hardworking"],
        "bad_old_role": ("Logistics Trainee", "SwiftMove Freight", "Jan'22 -Jun'23", [
            "Monitor daily Inventory Management counts and vendor dispatch manifests across 4 warehouses.",
        ]),
        "bad_cur_role": ("Operations Coordinator", "Kaveri Supply Co", "September. 2023 - Present", [
            "Responsible for coordinating Procurement orders, Logisitics scheduling, and Vendor Management across 35 suppliers.",
            "Worked on documenting Standard Operating Procedures and Process Improvement reducing dispatch delays by 24%.",
            "MANAGED ERP SHIPMENT TRACKING AND INVENTORY AUDIT LOGS ACROSS 800 SKUS WEEKLY.",
        ]),
        "partial_skills": ["MS Excel", "Customer Support"],
        "partial_bullets": [
            "Updated daily dispatch logs in MS Excel across 2 delivery hubs.",
            "Resolved routine customer shipping queries over phone and email.",
        ],
        "gold_skills": [
            {"category": "Supply Chain & Ops", "items": ["Supply Chain Management", "Logistics", "Inventory Management", "Procurement", "Vendor Management", "Operations Management"]},
            {"category": "Quality & Systems", "items": ["Standard Operating Procedures", "Lean Six Sigma", "Process Improvement", "Root Cause Analysis", "SAP", "ERP", "MS Excel"]},
        ],
        "gold_bullets_cur": [
            "Directed Supply Chain Management, Logistics, and Inventory Management across 1,400+ SKUs, maintaining 98.4% OTIF fulfillment across 6 depots.",
            "Negotiated Procurement contracts and Vendor Management SLAs across 42 suppliers in SAP ERP, cutting material lead time by 21%.",
            "Authored 28 Standard Operating Procedures and led Lean Six Sigma Root Cause Analysis sprints, reducing defect rates by 34%.",
        ],
        "gold_bullets_prev": [
            "Streamlined Process Improvement workflows and MS Excel Operations Management trackers saving 14 weekly staff hours.",
        ],
        "missing_probe": "SAP",
    },
    {
        "dept": "Healthcare & Clinical Ops",
        "field": "healthcare",
        "role": "Clinical Data Coordinator",
        "jd": _jd_block(
            "Clinical Data Coordinator",
            "Manage Electronic Health Records (EHR), HIPAA Compliance, Medical Coding (ICD-10 / CPT Coding), and Clinical Documentation audits.",
            [
                "2+ years working with Electronic Health Records (EHR), Patient Records, and HIPAA compliance",
                "Accurate Medical Coding using ICD-10 and CPT standards for Clinical Documentation",
                "Coordinate Patient Care intake, Triage scheduling, and Healthcare Compliance audits",
            ],
            [
                "Experience in Clinical Research protocols or Pharmacovigilance",
                "Certified Professional Coder (CPC) or BLS credential",
            ],
        ),
        "cert_gold": "Certified Professional Coder (CPC)",
        "cert_bad": "Certified Professional Coder (CPC)",
        "edu": [{"degree": "B.Sc in Health Information Management", "school": "Manipal University", "dates": "2018 - 2021", "details": "82%"}],
        "bad_skills": ["Electronic Health Records", "HIPAA", "Patient Records", "Triage", "Clinical Documentation", "Healthcare Compliance", "Team player"],
        "bad_old_role": ("Medical Records Assistant", "CarePlus Clinic", "Mar'21 -Feb'23", [
            "Review Electronic Health Records charts and Patient Care intake forms for 80 daily patients.",
        ]),
        "bad_cur_role": ("Clinical Coordinator", "Apollo Care Hub", "August. 2023 - Present", [
            "Responsible for auditing Electronic Health Records, Patient Records, and HIPAA compliance logs across 4 outpatient clinics.",
            "Worked on Clinical Documentation checks and Triage intake routing with 99.1% chart accuracy.",
            "COORDINATED MEDICAL DOCUMENATION AND HEALTHCARE COMPLIANCE REVIEWS WEEKLY.",
        ]),
        "partial_skills": ["Data Entry", "Patient Care"],
        "partial_bullets": [
            "Entered patient registration forms and updated appointment calendars for 40 daily visitors.",
            "Coordinated follow-up calls with reception staff.",
        ],
        "gold_skills": [
            {"category": "Clinical & Coding", "items": ["Electronic Health Records", "Medical Coding", "ICD-10", "CPT Coding", "Clinical Documentation", "Triage"]},
            {"category": "Compliance & Ops", "items": ["HIPAA", "Healthcare Compliance", "Patient Records", "Patient Care", "Clinical Research"]},
        ],
        "gold_bullets_cur": [
            "Audited 2,500+ monthly Electronic Health Records and Patient Records under strict HIPAA and Healthcare Compliance protocols with 99.4% accuracy.",
            "Executed Medical Coding workflows in ICD-10 and CPT Coding alongside physicians, cutting insurance claim denials by 29% across 5 clinics.",
            "Streamlined Patient Care Triage workflows and Clinical Documentation standards aligned with Clinical Research study protocols.",
        ],
        "gold_bullets_prev": [
            "Maintained compliant EHR audit trails and trained 14 intake staff on Patient Care documentation standards.",
        ],
        "missing_probe": "Clinical Research",
    },
    {
        "dept": "Teaching & Education",
        "field": "teaching",
        "role": "Curriculum & Academic Instructor",
        "jd": _jd_block(
            "Academic Instructor & Curriculum Developer",
            "Design outcomes-driven Curriculum Design modules, manage LMS assessments, and deliver Differentiated Instruction.",
            [
                "2+ years in Classroom Management, Curriculum Design, and Lesson Planning",
                "Build and grade evaluations through LMS platforms such as Google Classroom or Moodle",
                "Track Student Assessment metrics and support Stakeholders and parents",
            ],
            [
                "B.Ed / CTET or Instructional Design credential",
                "Facilitation of Data Analysis or STEM workshops",
            ],
        ),
        "cert_gold": "CTET & B.Ed Teaching Credential",
        "cert_bad": "B.Ed Teaching Credential",
        "edu": [{"degree": "M.Sc in Mathematics", "school": "BHU Varanasi", "dates": "2018 - 2020", "details": "84%"}],
        "bad_skills": ["Curriculm Design", "Assessmnet", "LMS", "Google Classroom", "Hardworking", "Punctual"],
        "bad_old_role": ("Subject Tutor", "Vidya Academy", "Apr'21 -Mar'23", [
            "Teach structured STEM lessons and Student Assessment tests across 3 batches weekly.",
        ]),
        "bad_cur_role": ("Academic Instructor", "BrightFuture School", "July. 2023 - Present", [
            "Responsible for Classroom Management and Lesson Planning for 180 high school students.",
            "Worked on Curriculm Design templates and Moodle and Google Classroom modules raising pass rates by 16%.",
            "CONDUCTED WEEKLY STUDENT ASSESSMNET AND PARENT UPDATES FOR 5 CLASSES.",
        ]),
        "partial_skills": ["MS PowerPoint", "Communication"],
        "partial_bullets": [
            "Conducted classroom doubt sessions for 35 high school students weekly.",
            "Prepared PowerPoint revision handouts before term exams.",
        ],
        "gold_skills": [
            {"category": "Instruction & Curriculum", "items": ["Curriculum Design", "Lesson Planning", "Classroom Management", "Student Assessment", "Differentiated Instruction"]},
            {"category": "EdTech & Reporting", "items": ["LMS", "Google Classroom", "Moodle", "MS PowerPoint", "Stakeholder Management", "Data Analysis"]},
        ],
        "gold_bullets_cur": [
            "Designed competency-based Curriculum Design units and Lesson Planning guides serving 240+ students, raising term exam mastery by 22%.",
            "Managed Classroom Management and Differentiated Instruction across 6 sections while tracking weekly Student Assessment trends.",
            "Administered Google Classroom and Moodle LMS quizzes alongside MS PowerPoint workshops and parent Stakeholder Management reviews.",
        ],
        "gold_bullets_prev": [
            "Facilitated Data Analysis literacy clubs and structured STEM exam readiness labs across 110 learners.",
        ],
        "missing_probe": "Data Analysis",
    },
    {
        "dept": "HR & Talent Acquisition",
        "field": "hr",
        "role": "HR & Talent Acquisition Specialist",
        "jd": _jd_block(
            "HR & Talent Acquisition Specialist",
            "Drive full-cycle Talent Acquisition, Recruitment, Onboarding, Employee Engagement, Employee Relations, and HRIS/ATS workflows.",
            [
                "2+ years in end-to-end Recruitment, Talent Acquisition, and Onboarding",
                "Manage candidate pipelines in an ATS (Greenhouse or Lever) and employee records in HRIS",
                "Lead Employee Engagement initiatives and resolve Employee Relations cases",
            ],
            [
                "Payroll coordination and Performance Management support",
                "SHRM or PHR HR certification preferred",
            ],
        ),
        "cert_gold": "SHRM Certified Professional (SHRM-CP)",
        "cert_bad": "SHRM Certified Professional (SHRM-CP)",
        "edu": [{"degree": "MBA in Human Resources", "school": "XLRI Online", "dates": "2019 - 2021", "details": "8.1 CGPA"}],
        "bad_skills": ["Recruitement", "Talent Acquisition", "Onbaording", "HRIS", "ATS", "Team player", "Good communication"],
        "bad_old_role": ("HR Coordinator", "Zenith Services", "Feb'21 -Jan'23", [
            "Screen resumes and coordinate Onbaording orientation sessions for 60 new hires.",
        ]),
        "bad_cur_role": ("HR Specialist", "PeopleFirst Corp", "September. 2023 - Present", [
            "Responsible for managing full-cycle Talent Acquisition and Greenhouse ATS pipelines closing 48 annual hires.",
            "Worked on HRIS data audits and Employee Engagement surveys across 320 staff members.",
            "COORDINATED ONBOARDING ORIENTATION AND STAKEHOLDER REVIEWS MONTHLY.",
        ]),
        "partial_skills": ["Onboarding", "MS Excel"],
        "partial_bullets": [
            "Scheduled candidate interview panels and collected joining documents for 20 employees.",
            "Maintained attendance trackers in MS Excel.",
        ],
        "gold_skills": [
            {"category": "Talent & People", "items": ["Talent Acquisition", "Recruitment", "Onboarding", "Employee Engagement", "Employee Relations", "Performance Management"]},
            {"category": "HR Systems & Ops", "items": ["HRIS", "ATS", "Greenhouse", "Workday HRIS", "Payroll", "Stakeholder Management"]},
        ],
        "gold_bullets_cur": [
            "Delivered full-cycle Talent Acquisition and Recruitment across engineering and operations roles, closing 64 hires in 12 months with 91% offer acceptance.",
            "Administered Greenhouse ATS and Workday HRIS records alongside structured Onboarding workflows for 140+ new joiners.",
            "Championed Employee Engagement surveys, Performance Management cycles, and Employee Relations mediations, cutting attrition by 14%.",
        ],
        "gold_bullets_prev": [
            "Coordinated monthly Payroll verification and background compliance across 300+ employees with zero audit exceptions.",
        ],
        "missing_probe": "Payroll",
    },
    {
        "dept": "UI/UX & Product Design",
        "field": "design",
        "role": "UI/UX Product Designer",
        "jd": _jd_block(
            "UI/UX Product Designer",
            "Craft intuitive web and mobile workflows using Figma, Wireframing, Prototyping, User Research, Usability Testing, and Design Systems.",
            [
                "2+ years in UI/UX Product Design using Figma, Wireframing, and interactive Prototyping",
                "Conduct User Research interviews and moderated Usability Testing across customer journeys",
                "Maintain scalable Design Systems and partner with engineering on Accessibility (WCAG)",
            ],
            [
                "Familiarity with HTML, CSS, or responsive layout specs",
                "Google UX Design Certificate or Adobe XD experience",
            ],
        ),
        "cert_gold": "Google UX Design Professional Certificate",
        "cert_bad": "Google UX Design Professional Certificate",
        "edu": [{"degree": "B.Des in Interaction Design", "school": "NID Ahmedabad", "dates": "2018 - 2022", "details": "8.5 CGPA"}],
        "bad_skills": ["UX/UI", "Figma", "Wireframs", "Prototying", "Usablity Testing", "Design Systems", "Hardworking"],
        "bad_old_role": ("Junior UI Designer", "StudioLeaf", "Jan'22 -May'23", [
            "Design mobile screen Wireframs and clickable Figma prototypes for 4 consumer apps.",
        ]),
        "bad_cur_role": ("UI/UX Designer", "NovaProduct Labs", "August. 2023 - Present", [
            "Responsible for building Figma Design Systems and Prototying checkout flows for 80,000 monthly shoppers.",
            "Worked on User Research sessions and Usablity Testing cutting cart drop-off by 22%.",
            "DESIGNED ACCESSIBILITY AND RESPONSIVE COMPONENT LIBRARIES ACROSS 60 SCREENS.",
        ]),
        "partial_skills": ["Figma", "Canva"],
        "partial_bullets": [
            "Designed marketing banners and basic page mockups in Figma for 3 product launches.",
            "Updated brand color swatches and icon packs.",
        ],
        "gold_skills": [
            {"category": "Design & Prototyping", "items": ["UI/UX", "Figma", "Wireframing", "Prototyping", "Design Systems", "Adobe XD"]},
            {"category": "Research & Engineering Handoff", "items": ["User Research", "Usability Testing", "Accessibility", "HTML", "CSS"]},
        ],
        "gold_bullets_cur": [
            "Architected an enterprise Figma Design Systems library of 90+ tokens adopted across 14 squads, cutting UI handoff cycles by 40%.",
            "Conducted 36 User Research interviews and moderated Usability Testing sessions using Wireframing and interactive Prototyping, lifting task completion by 29%.",
            "Partnered with frontend engineers on WCAG Accessibility and HTML/CSS specs across 12 SaaS workflows serving 120,000 users.",
        ],
        "gold_bullets_prev": [
            "Delivered responsive Adobe XD and Figma onboarding flows raising trial activation by 18% across 2 mobile releases.",
        ],
        "missing_probe": "HTML",
    },
]


def _build_core_for(dept_cfg: dict) -> dict:
    jd = dept_cfg["jd"]
    return {
        "targetRole": dept_cfg["role"],
        "field": dept_cfg["field"],
        "jdText": jd,
        "requirements": scoring.job_requirement_lines(jd),
        "keywords": pipeline.build_keywords(jd, []),
    }


def _make_tier_resumes(dept_cfg: dict) -> dict[str, dict]:
    fld = dept_cfg["field"]
    role = dept_cfg["role"]
    edu = dept_cfg["edu"]
    prof_link = (
        "https://github.com/candidate-dev" if fld in ("software", "data")
        else "https://behance.net/candidate-ux" if fld in ("design", "marketing")
        else "https://linkedin.com/in/candidate-pro"
    )

    # T1: Unrelated / sparse resume (~10-35%)
    t1_unrelated = {
        "name": "Kiran Patel",
        "title": "General Office Assistant",
        "contact": ["kiran.patel@example.com", "+91 98200 11100"],
        "summary": "Hardworking professional seeking an entry-level opportunity.",
        "skills": [{"category": "Skills", "items": ["Typing", "Filing", "Team player"]}],
        "experience": [{
            "role": "Front Desk Assistant",
            "company": "City Library",
            "location": "N/A",
            "dates": "Jan 2024 - Present",
            "bullets": [
                "Responsible for answering front desk phone calls and greeting visitors daily.",
                "Maintained paper visitor logs and organized shelf folders.",
            ],
        }],
        "projects": [],
        "education": [{"degree": "B.A. History", "school": "State University", "dates": "2020 - 2023", "details": "68%"}],
        "certifications": [],
        "achievements": [],
        "_layoutFlags": {"tables": True, "columns": True, "rawSectionOrder": ["clutter", "education", "experience"]},
    }

    # T2: Qualified candidate with messy BAD resume (~40-62% -> 80%+ on Dream CV organically!)
    old_r, old_c, old_dt, old_b = dept_cfg["bad_old_role"]
    cur_r, cur_c, cur_dt, cur_b = dept_cfg["bad_cur_role"]
    t2_bad_qualified = {
        "name": "Meera Nair",
        "title": "Executive",
        "contact": ["meera.nair@example.com", "+91 98111 22334", "N/A", "DOB: 11/04/1999"],
        "summary": "Hardworking professional looking for a challenging role in an esteemed organization.",
        "skills": [
            {"category": "Technical", "items": list(dept_cfg["bad_skills"])},
            {"category": "Soft Skills", "items": ["Punctual", "Quick learner"]},
        ],
        "experience": [
            {"role": old_r, "company": old_c, "location": "N/A", "dates": old_dt, "bullets": list(old_b)},
            {"role": cur_r, "company": cur_c, "location": "Pune, India", "dates": cur_dt, "bullets": list(cur_b)},
        ],
        "projects": [],
        "education": copy.deepcopy(edu),
        "certifications": [dept_cfg["cert_bad"]],
        "achievements": ["References available upon request", "N/A"],
        "customSections": [{"title": "HOBBIES", "items": ["Cricket", "Traveling"]}],
        "_layoutFlags": {
            "tables": True,
            "columns": True,
            "headersFooters": True,
            "rawSectionOrder": ["clutter", "education", "skills", "experience"],
            "nonStandardHeadings": ["MY JOURNEY", "HOBBIES"],
        },
    }

    # T3: Partial match (~45-75%)
    t3_partial = {
        "name": "Rohan Kulkarni",
        "title": role,
        "contact": ["rohan.k@example.com", "+91 98222 33445", "Bengaluru, India", prof_link],
        "summary": f"{role} with 2 years of structured delivery experience.",
        "skills": [{"category": "Core Skills", "items": list(dept_cfg["partial_skills"])}],
        "experience": [{
            "role": role,
            "company": "MetroWorks Pvt Ltd",
            "location": "Bengaluru",
            "dates": "Jan 2024 - Present",
            "bullets": list(dept_cfg["partial_bullets"]),
        }],
        "projects": [],
        "education": copy.deepcopy(edu),
        "certifications": [],
        "achievements": [],
    }

    # T4: Solid resume with light polish friction (~68-85% -> 82-95% Dream)
    t4_solid = copy.deepcopy(t2_bad_qualified)
    t4_solid["title"] = role
    t4_solid["contact"] = ["ananya.deshmukh@example.com", "+91 98333 44556", "Indore, India", prof_link]
    t4_solid["customSections"] = []
    t4_solid["achievements"] = []
    t4_solid["_layoutFlags"] = {"headersFooters": False, "tables": False, "columns": False}
    t4_solid["experience"] = [copy.deepcopy(t2_bad_qualified["experience"][1]), copy.deepcopy(t2_bad_qualified["experience"][0])]
    t4_solid["experience"][0]["dates"] = "Aug 2023 - Present"
    t4_solid["experience"][1]["dates"] = "Jan 2021 - Dec 2022"

    # T5: 100% Gold JD-matched resume (~90-99%)
    flat_gold = ", ".join(x for g in dept_cfg["gold_skills"] for x in g["items"][:4])
    t5_gold = {
        "name": "Aditya Joshi",
        "title": role,
        "contact": ["aditya.joshi@example.com", "+91 98444 55667", "Bengaluru, India", prof_link],
        "summary": f"{role} with 4.5 years of experience delivering measurable outcomes using {flat_gold}.",
        "skills": copy.deepcopy(dept_cfg["gold_skills"]),
        "experience": [
            {
                "role": role,
                "company": "Apex Global Enterprise",
                "location": "Bengaluru, India",
                "dates": "Jan 2023 - Present",
                "bullets": list(dept_cfg["gold_bullets_cur"]),
            },
            {
                "role": old_r,
                "company": old_c,
                "location": "Pune, India",
                "dates": "Jan 2021 - Dec 2022",
                "bullets": list(dept_cfg["gold_bullets_prev"]),
            },
        ],
        "projects": [],
        "education": copy.deepcopy(edu),
        "certifications": [dept_cfg["cert_gold"]],
        "achievements": [],
    }
    return {"t1": t1_unrelated, "t2": t2_bad_qualified, "t3": t3_partial, "t4": t4_solid, "t5": t5_gold}


class TenDepartmentZeroToHundredBenchmarkTests(unittest.TestCase):
    def test_01_all_10_departments_zero_to_hundred_benchmark_and_dream_recovery(self):
        for cfg in DEPARTMENTS:
            with self.subTest(department=cfg["dept"]):
                core = _build_core_for(cfg)
                tiers = _make_tier_resumes(cfg)

                # T1: Unrelated / sparse must stay low even after Dream cleanup (zero fabrication)
                f1 = dream.Facts({"resume": tiers["t1"], "targetRole": cfg["role"], "jobExcerpt": cfg["jd"], "core": core, "keywords": core["keywords"]})
                enh1, _ = dream.enhance_deterministic(tiers["t1"], f1, field=cfg["field"])
                s1_cur = scoring.compute(copy.deepcopy(core), tiers["t1"], today=TODAY)["overall"]
                s1_drm = scoring.compute(copy.deepcopy(core), enh1, today=TODAY)["overall"]
                self.assertLess(s1_cur, 42, f"{cfg['dept']} T1 Current should be <42%, got {s1_cur}%")
                self.assertLess(s1_drm, 48, f"{cfg['dept']} T1 Dream should stay <48% (no fake skills), got {s1_drm}%")

                # T2: Qualified candidate with messy BAD resume rises cleanly >= +12 pts and reaches >= 80% organically
                report_t2 = {"resume": tiers["t2"], "targetRole": cfg["role"], "field": cfg["field"], "jobExcerpt": cfg["jd"], "core": core, "keywords": core["keywords"]}
                f2 = dream.Facts(report_t2)
                enh2, rec_order2 = dream.enhance_deterministic(tiers["t2"], f2, field=cfg["field"])
                live2 = api._score(report_t2, {"dream": enh2}, [])
                cur2, drm2 = live2["currentCvScore"], live2["dreamCvScore"]
                self.assertGreaterEqual(drm2 - cur2, 12, f"{cfg['dept']} T2 gain expected >= +12%, got {cur2}% -> {drm2}%")
                self.assertGreaterEqual(drm2, 80, f"{cfg['dept']} T2 Dream expected >= 80%, got {drm2}% ({live2['jobMatch']['parts']})")
                self.assertTrue(rec_order2 and rec_order2[0] == "summary")
                # Missing probe must NOT be fabricated into Dream CV
                drm2_flat = pipeline.resume_as_text(enh2).lower()
                if cfg["missing_probe"].lower() not in pipeline.resume_as_text(tiers["t2"]).lower():
                    self.assertNotIn(cfg["missing_probe"].lower(), drm2_flat, f"{cfg['dept']} fabricated {cfg['missing_probe']}")
                audit2 = live2["auditSummary"]
                self.assertTrue(audit2["removed"] and audit2["improved"] and audit2["added"], f"{cfg['dept']} auditSummary incomplete")

                # T3: Partial match stays in honest middle band
                s3_cur = scoring.compute(copy.deepcopy(core), tiers["t3"], today=TODAY)["overall"]
                self.assertGreaterEqual(s3_cur, 32, f"{cfg['dept']} T3 expected >= 32%, got {s3_cur}%")
                self.assertLessEqual(s3_cur, 78, f"{cfg['dept']} T3 expected <= 78%, got {s3_cur}%")

                # T4: Solid resume with light friction improves on Dream CV
                report_t4 = {"resume": tiers["t4"], "targetRole": cfg["role"], "field": cfg["field"], "jobExcerpt": cfg["jd"], "core": core, "keywords": core["keywords"]}
                f4 = dream.Facts(report_t4)
                enh4, _ = dream.enhance_deterministic(tiers["t4"], f4, field=cfg["field"])
                live4 = api._score(report_t4, {"dream": enh4}, [])
                self.assertGreater(live4["dreamCvScore"], live4["currentCvScore"], f"{cfg['dept']} T4 Dream must exceed Current")
                self.assertGreaterEqual(live4["dreamCvScore"], 82, f"{cfg['dept']} T4 Dream expected >= 82%, got {live4['dreamCvScore']}%")

                # T5: 100% Gold resume reaches >= 90% and holds within +/- 5% across .docx export round-trip
                res5 = scoring.compute(copy.deepcopy(core), tiers["t5"], today=TODAY)
                self.assertGreaterEqual(res5["overall"], 90, f"{cfg['dept']} T5 Gold expected >= 90%, got {res5['overall']}% ({res5['jobMatch']['parts']})")
                docx_bytes = docx_export.build(tiers["t5"], "aurora")
                reparsed5 = pipeline.parse_resume_text(textutil.docx_text(docx_bytes))
                res5_rt = scoring.compute(copy.deepcopy(core), reparsed5, today=TODAY)
                self.assertLessEqual(abs(res5_rt["overall"] - res5["overall"]), 5, f"{cfg['dept']} .docx round-trip drifted: {res5['overall']}% vs {res5_rt['overall']}%")

    def test_02_pdf_multicolumn_and_table_layout_detection(self):
        # Craft a real compressed PDF stream containing 12 split x-column rows + 8 cell rectangles
        rows = []
        for idx in range(12):
            y = 700 - idx * 18
            rows.append(f"1 0 0 1 42 {y} Tm (LeftCol{idx}) Tj")
            rows.append(f"1 0 0 1 285 {y} Tm (RightCol{idx}) Tj")
        rects = [f"40 {680 - i * 24} 220 18 re" for i in range(8)]
        stream_body = ("BT /F1 10 Tf " + " ".join(rows) + " ET " + " ".join(rects)).encode("latin1")
        comp = zlib.compress(stream_body)
        pdf_bytes = (
            b"%PDF-1.4\n1 0 obj << /Type /Page >> endobj\n"
            b"2 0 obj << /Filter /FlateDecode >>\nstream\n" + comp + b"\nendstream\nendobj\n%%EOF"
        )
        flags = textutil.pdf_layout_flags(pdf_bytes)
        self.assertTrue(flags["columns"], "Compressed split-column PDF text must trigger columns=True")
        self.assertTrue(flags["tables"], "PDF drawing cell rectangles must trigger tables=True")

    def test_03_metric_re_rejects_version_codes_and_clutter_sections_isolated(self):
        # Tool version/standard codes must NOT count as quantified impact metrics
        for line in (
            "Maintained legacy Python 3 scripts and GA4 tags cleanly",
            "Configured Amazon S3 and EC2 instances under ISO 9001 guidelines",
            "Updated ICD-10 medical lookup tables and AZ-900 documentation",
        ):
            bf = scoring.bullet_facts(line, [])
            self.assertFalse(bf["metric"], f"Tool version/standard falsely flagged as metric: {line!r}")

        for real in (
            "Reduced API latency by 42% across 18,000+ monthly users",
            "Delivered Rs 1.8 Cr revenue lift across 12 retail branches in 6 months",
        ):
            bf = scoring.bullet_facts(real, [])
            self.assertTrue(bf["metric"], f"Real metric missed: {real!r}")

        # Clutter customSections must NEVER leak into work credit
        res = {
            "experience": [],
            "projects": [],
            "customSections": [{"title": "HOBBIES", "items": ["Built Python and React apps for 500 users"]}],
        }
        parts = scoring.resume_parts(res)
        self.assertEqual(parts["work"], "")
        self.assertIn("python", parts["clutter"])

    def test_04_compound_jd_phrases_and_certificate_skills_and_timeline_penalties(self):
        cfg = DEPARTMENTS[1]  # Data Analytics
        core = _build_core_for(cfg)
        # Reversed timeline + future date checks (without penalizing career gaps!)
        bad_tl = {
            "experience": [
                {"role": "Analyst", "company": "A", "dates": "Jan 2020 - Dec 2021"},
                {"role": "Senior Analyst", "company": "B", "dates": "Jan 2023 - Present"},
            ]
        }
        tl = scoring.validate_timeline(bad_tl, today=TODAY)
        self.assertTrue(tl["outOfOrder"])
        self.assertLessEqual(tl["score"], 75)

        future_tl = {"experience": [{"role": "Analyst", "dates": "Jan 2029 - Present"}]}
        self.assertTrue(scoring.validate_timeline(future_tl, today=TODAY)["future"])

        # Compound phrase + certificate blueprint skills synthesis in Dream CV
        t2 = _make_tier_resumes(cfg)["t2"]
        f2 = dream.Facts({"resume": t2, "targetRole": cfg["role"], "jobExcerpt": cfg["jd"], "core": core, "keywords": core["keywords"]})
        enh2, _ = dream.enhance_deterministic(t2, f2, field="data")
        flat_skills = [x.lower() for g in enh2["skills"] for x in g["items"]]
        self.assertIn("python for data analysis", flat_skills)
        self.assertIn("power bi", flat_skills)
        # Career-gap tolerance: clean dates with a 2-year prep gap between edu (2020) and job (2022) must suffer ZERO timeline penalty
        gap_cv = {
            "education": [{"degree": "B.Com", "dates": "2017 - 2020"}],
            "experience": [{"role": "Data Analyst", "dates": "Jun 2022 - Present", "bullets": ["Built 10 dashboards for 20 managers."]}],
        }
        self.assertEqual(scoring.validate_timeline(gap_cv, today=TODAY)["score"], 100)

    def test_05_keyword_stuffing_and_relevance_guard_across_industries(self):
        core = _build_core_for(DEPARTMENTS[0])  # Software JD
        unrelated = _make_tier_resumes(DEPARTMENTS[0])["t1"]
        stuffed = copy.deepcopy(unrelated)
        stuffed["skills"].append({"category": "All JD Keywords", "items": [k["keyword"] for k in core["keywords"]]})
        res = scoring.compute(copy.deepcopy(core), stuffed, today=TODAY)
        self.assertTrue(res["stuffing"])
        self.assertLess(res["overall"], 45, f"Keyword-stuffed unrelated CV must stay < 45%, got {res['overall']}%")


class SkillGapHttpAndPersistenceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        os.environ["DATA_DIR"] = self._tmp.name
        os.environ["FAKE_AI"] = "1"
        self.settings = config.load()
        store.init(self.settings.data_dir)
        auth.reset_limits()

    def tearDown(self):
        self._tmp.cleanup()

    def _call(self, cookie: str, method: str, path: str, body: dict | None = None):
        headers = {"Content-Type": "application/json", "Cookie": cookie} if cookie else {"Content-Type": "application/json"}
        req = api.Request(method, path, {}, headers, body or {}, "127.0.0.1", False)
        return api.handle(req, self.settings)

    def test_06_skill_gap_endpoint_sqlite_sync_and_ui_safety(self):
        st, _, hdrs = self._call("", "POST", "/api/signup", {
            "name": "Test Analyst",
            "email": "analyst@example.com",
            "password": "Password123!",
        })
        self.assertEqual(st, 200)
        cookie = hdrs["Set-Cookie"].split(";", 1)[0]
        u = store.user_secret("analyst@example.com")[0]
        store.activate_plan(u["id"], "pro", 15, int(time.time()) + 86400)

        cfg = DEPARTMENTS[1]
        core = _build_core_for(cfg)
        partial_r = _make_tier_resumes(cfg)["t3"]
        base_res = scoring.compute(copy.deepcopy(core), partial_r, today=TODAY)
        report_data = {
            "candidateName": partial_r["name"],
            "targetRole": cfg["role"],
            "field": cfg["field"],
            "company": "Malwa Insights",
            "jobExcerpt": cfg["jd"],
            "score": base_res,
            "grade": base_res["grade"],
            "keywords": base_res["keywords"],
            "requirements": base_res["requirements"],
            "resume": partial_r,
            "learningPlan": [],
            "suggestions": [],
            "core": core,
        }
        rid = store.save_report(u["id"], report_data, 30)

        with self.assertRaises(ApiError) as ctx:
            self._call(cookie, "POST", f"/api/reports/{rid}/skill-gap", {
                "action": "draft", "skill": "Power BI", "where": "", "what": "", "outcome": ""
            })
        self.assertEqual(ctx.exception.status, 400)

        st, drafted, _ = self._call(cookie, "POST", f"/api/reports/{rid}/skill-gap", {
            "action": "draft",
            "skill": "Power BI",
            "where": "Data Analyst at MetroWorks",
            "what": "Built automated Power BI sales and branch performance dashboards",
            "outcome": "cutting manual weekly reporting by 50%",
        })
        self.assertEqual(st, 200)
        self.assertGreater(drafted["previewScore"], base_res["overall"])

        st, approved, _ = self._call(cookie, "POST", f"/api/reports/{rid}/skill-gap", {
            "action": "approve",
            "mode": "demonstrated",
            "skill": "Power BI",
            "where": "Data Analyst at MetroWorks",
            "bullet": drafted["bullet"],
        })
        self.assertEqual(st, 200)
        self.assertGreater(approved["live"]["overall"], base_res["overall"])
        listed = self._call(cookie, "GET", "/api/reports")[1]["reports"]
        self.assertEqual(listed[0]["score"], approved["live"]["overall"])

    def test_07_your_cv_and_dream_cv_score_independently(self):
        cfg = DEPARTMENTS[1]
        core = _build_core_for(cfg)
        t2 = _make_tier_resumes(cfg)["t2"]
        data = {"targetRole": cfg["role"], "field": cfg["field"], "jobExcerpt": cfg["jd"], "core": core, "resume": t2}
        empty_dream = {
            "name": t2["name"], "title": "", "contact": t2["contact"], "summary": "",
            "skills": [], "experience": [], "projects": [], "education": t2["education"], "certifications": [], "achievements": [],
        }
        live_empty = api._score(data, {"dream": empty_dream}, [])
        self.assertIsNone(live_empty["dreamCvScore"])
        self.assertFalse(live_empty["dreamStarted"])

        enh, _ = dream.enhance_deterministic(t2, dream.Facts(data), field=cfg["field"])
        live_enh = api._score(data, {"dream": enh}, [])
        self.assertEqual(live_enh["currentCvScore"], live_empty["currentCvScore"])
        self.assertTrue(live_enh["dreamStarted"])
        self.assertGreater(live_enh["dreamCvScore"], live_enh["currentCvScore"] + 12)


def print_benchmark_table():
    print("\n=== 10-DEPARTMENT ZERO-TO-100 ATS BENCHMARK TABLE ===")
    print(f"{'Department':32s} | {'T1 Spar':>7s} | {'T2 Bad -> Dream':>17s} | {'T3 Part':>7s} | {'T4 Solid->Dream':>17s} | {'T5 Gold':>7s}")
    print("-" * 102)
    for cfg in DEPARTMENTS:
        core = _build_core_for(cfg)
        tiers = _make_tier_resumes(cfg)
        s1 = scoring.compute(copy.deepcopy(core), tiers["t1"], today=TODAY)["overall"]
        rep2 = {"resume": tiers["t2"], "targetRole": cfg["role"], "field": cfg["field"], "jobExcerpt": cfg["jd"], "core": core, "keywords": core["keywords"]}
        enh2, _ = dream.enhance_deterministic(tiers["t2"], dream.Facts(rep2), field=cfg["field"])
        l2 = api._score(rep2, {"dream": enh2}, [])
        s3 = scoring.compute(copy.deepcopy(core), tiers["t3"], today=TODAY)["overall"]
        rep4 = {"resume": tiers["t4"], "targetRole": cfg["role"], "field": cfg["field"], "jobExcerpt": cfg["jd"], "core": core, "keywords": core["keywords"]}
        enh4, _ = dream.enhance_deterministic(tiers["t4"], dream.Facts(rep4), field=cfg["field"])
        l4 = api._score(rep4, {"dream": enh4}, [])
        s5 = scoring.compute(copy.deepcopy(core), tiers["t5"], today=TODAY)["overall"]
        t2_str = f"{l2['currentCvScore']:2d}% -> {l2['dreamCvScore']:2d}% (+{l2['delta']:2d})"
        t4_str = f"{l4['currentCvScore']:2d}% -> {l4['dreamCvScore']:2d}% (+{l4['delta']:2d})"
        print(f"{cfg['dept']:32s} | {s1:6d}% | {t2_str:>17s} | {s3:6d}% | {t4_str:>17s} | {s5:6d}%")


if __name__ == "__main__":
    print_benchmark_table()
    unittest.main(verbosity=2)
