// Career tracks for the interactive Hero Matcher + zero-login Live Demo report & local score calculator.
import { clamp } from './dom.js';

export const HERO_TRACKS = {
  frontend: {
    label: 'Frontend',
    roleTitle: 'Frontend Engineer',
    scores: { before: 72, after: 81 },
    gradeBefore: 'C',
    gradeAfter: 'B',
    typedTarget: 'Shipped TS · −32% load',
    oldStrike: 'Skills list: TS',
    rows: [
      { req: 'React & Next.js', before: { st: 'met', proof: ['', 'Next.js', ' dashboard'] }, after: { st: 'met', proof: ['', '18k+ users', ' · Next.js'] } },
      { req: '4+ yrs JavaScript', before: { st: 'met', proof: ['', '5.3 yrs', ' in jobs'] }, after: { st: 'met', proof: ['', '5.3 yrs', ' verified'] } },
      { req: 'TypeScript', before: { st: 'part', proof: ['Skills list: ', 'TS'] }, after: { st: 'met', proof: ['Shipped ', 'TS', ' · −32% load'] } },
      { req: 'Playwright', before: { st: 'miss', proof: null }, after: { st: 'miss', proof: null, note: 'Roadmap · +7 pts' } },
    ],
  },
  backend: {
    label: 'Backend',
    roleTitle: 'Python Backend',
    scores: { before: 66, after: 83 },
    gradeBefore: 'C',
    gradeAfter: 'B',
    typedTarget: 'Indexed SQL · 85ms p95',
    oldStrike: 'Skills list: SQL',
    rows: [
      { req: 'Python & FastAPI', before: { st: 'met', proof: ['', 'FastAPI', ' services'] }, after: { st: 'met', proof: ['', '2.4k req/s', ' · FastAPI'] } },
      { req: 'Docker & CI/CD', before: { st: 'met', proof: ['', 'Docker', ' deploys'] }, after: { st: 'met', proof: ['', '12 services', ' · CI/CD'] } },
      { req: 'PostgreSQL tuning', before: { st: 'part', proof: ['Skills list: ', 'SQL'] }, after: { st: 'met', proof: ['Indexed ', 'SQL', ' · 85ms p95'] } },
      { req: 'Kafka streaming', before: { st: 'miss', proof: null }, after: { st: 'miss', proof: null, note: 'Roadmap · +8 pts' } },
    ],
  },
  ai: {
    label: 'Data & AI',
    roleTitle: 'Applied AI Engineer',
    scores: { before: 68, after: 85 },
    gradeBefore: 'C',
    gradeAfter: 'A',
    typedTarget: 'Hybrid RAG · 91% acc',
    oldStrike: 'Built RAG bot',
    rows: [
      { req: 'PyTorch & LLMs', before: { st: 'met', proof: ['', 'PyTorch', ' models'] }, after: { st: 'met', proof: ['', '−44% latency', ' · PyTorch'] } },
      { req: 'Python ML APIs', before: { st: 'met', proof: ['', 'FastAPI', ' endpoints'] }, after: { st: 'met', proof: ['', '99.9% SLA', ' · ML APIs'] } },
      { req: 'RAG evaluation', before: { st: 'part', proof: ['Built ', 'RAG', ' bot'] }, after: { st: 'met', proof: ['Hybrid ', 'RAG', ' · 91% acc'] } },
      { req: 'CUDA kernels', before: { st: 'miss', proof: null }, after: { st: 'miss', proof: null, note: 'Roadmap · +6 pts' } },
    ],
  },
};

export const DEMO_REPORT = {
  id: 'demo',
  createdAt: Math.floor(Date.now() / 1000) - 600,
  expiresAt: Math.floor(Date.now() / 1000) + 90 * 86400,
  report: {
    candidateName: 'Aarav Sharma',
    targetRole: 'Senior Frontend Engineer',
    company: 'Lumen Labs',
    seniority: 'Senior · 4+ yrs',
    verdict: 'Strong React & Next.js wins. Add Playwright testing and tighten 2 passive bullets to reach 81.',
    strengths: [
      'React & Next.js (18k+ users)',
      '5.3 yrs across dated roles',
      '32% faster page load',
      'AWS & GitHub Actions CI/CD',
    ],
    topActions: [
      { action: 'Replace passive "Responsible for" starts with action verbs', why: 'Shows direct ownership in the first 3 words.', effort: 'low' },
      { action: 'Link your 32% speedup to Core Web Vitals', why: 'Matches the exact phrase in the job post.', effort: 'low' },
      { action: 'Add Playwright E2E tests to PulseBoard', why: 'Closes the single missing must-have (+7 pts).', effort: 'medium' },
    ],
    score: {
      overall: 69,
      projected: 81,
      years: 5.3,
      grade: { letter: 'C', label: 'Competitive with quick fixes', why: '5 of 6 must-haves proven · testing gap' },
      knockouts: [
        { text: '4+ years JavaScript & TypeScript (5.3 yrs verified)', status: 'pass' },
        { text: 'Automated testing with Jest or Playwright', status: 'fail' },
      ],
      parts: [
        { label: 'Requirements met', weight: 35, score: 72, why: ['5 of 6 must-haves proven with quotes', 'Missing: Playwright or Jest testing'] },
        { label: 'Job keywords', weight: 20, score: 68, why: ['8 of 12 target terms proven in work'] },
        { label: 'Experience depth', weight: 15, score: 92, why: ['5.3 dated years exceed 4+ yr bar'] },
        { label: 'Bullet impact', weight: 15, score: 58, why: ['2 bullets start with passive duty phrases'] },
        { label: 'ATS readability', weight: 10, score: 90, why: ['Clean single-column sections & dates parsed'] },
        { label: 'Writing clarity', weight: 5, score: 84, why: ['Spell out JS/TS abbreviations in full'] },
      ],
    },
    resume: {
      name: 'Aarav Sharma',
      title: 'Frontend Developer',
      contact: ['aarav.sharma@example.com', '+91 98765 43210', 'Bengaluru', 'github.com/aarav-dev'],
      summary: 'Frontend developer with 4+ years building React and TypeScript web applications.',
      skills: [{ category: 'Core Stack', items: ['JS', 'TS', 'React', 'Next.js', 'HTML', 'CSS', 'Tailwind CSS', 'Node.js', 'PostgreSQL', 'AWS', 'Docker', 'Git'] }],
      experience: [
        {
          role: 'Software Engineer',
          company: 'Northwind Cloud',
          location: 'Bengaluru',
          dates: 'Jan 2022 - Present',
          bullets: [
            'Responsible for building React and TS dashboards used by 18,000+ monthly users',
            'Worked on optimizing bundle size, page load time reduced by 32%',
            'Helped with migrating REST services to Node.js and PostgreSQL with team of 5',
            'Built CI/CD workflows with GitHub Actions and Docker',
          ],
        },
        {
          role: 'Frontend Intern',
          company: 'PixelCraft Studio',
          location: 'Remote',
          dates: 'Jun 2021 - Dec 2021',
          bullets: ['Built responsive UI in JavaScript and Tailwind for 12 client pages'],
        },
      ],
      projects: [
        {
          name: 'PulseBoard — Real-Time Analytics',
          tech: 'Next.js, TypeScript, AWS S3',
          bullets: [
            'Built an analytics dashboard using Next.js and TypeScript with interactive charts',
            'Integrated AWS S3 CSV export',
          ],
        },
      ],
      education: [{ degree: 'B.Tech in Computer Science', school: 'National Institute of Technology', dates: '2017 - 2021', details: '' }],
      certifications: ['AWS Certified Cloud Practitioner'],
      achievements: [],
    },
    requirements: [
      { text: '4+ years of professional experience with JavaScript and TypeScript', importance: 'must', status: 'met', evidence: 'building React and TS dashboards used by 18,000+ monthly users', proofFound: true, yearsRequired: 4, knockout: true },
      { text: 'Strong hands-on experience with React.js and Next.js in production', importance: 'must', status: 'met', evidence: 'analytics dashboard using Next.js and TypeScript', proofFound: true, yearsRequired: 0, knockout: false },
      { text: 'Proven track record optimizing web performance and Core Web Vitals', importance: 'must', status: 'partial', evidence: 'page load time reduced by 32%', proofFound: true, note: 'Strong 32% metric — name Core Web Vitals explicitly if measured.', yearsRequired: 0, knockout: false },
      { text: 'Experience integrating RESTful APIs and PostgreSQL', importance: 'must', status: 'met', evidence: 'migrating REST services to Node.js and PostgreSQL', proofFound: true, yearsRequired: 0, knockout: false },
      { text: 'Experience with AWS and CI/CD pipelines', importance: 'must', status: 'met', evidence: 'Built CI/CD workflows with GitHub Actions and Docker', proofFound: true, yearsRequired: 0, knockout: false },
      { text: 'Automated UI testing with Jest, React Testing Library, or Playwright', importance: 'must', status: 'missing', evidence: 'Not shown in your resume yet', proofFound: false, yearsRequired: 0, knockout: false },
      { text: 'GraphQL and real-time streaming dashboards', importance: 'nice', status: 'missing', evidence: 'Not shown in your resume yet', proofFound: false, yearsRequired: 0, knockout: false },
    ],
    keywords: [
      { keyword: 'React.js', importance: 5, where: 'work' },
      { keyword: 'Next.js', importance: 5, where: 'work' },
      { keyword: 'TypeScript', importance: 5, where: 'work' },
      { keyword: 'JavaScript', importance: 4, where: 'work' },
      { keyword: 'Playwright', importance: 5, where: '' },
      { keyword: 'Core Web Vitals', importance: 4, where: '' },
      { keyword: 'Jest', importance: 4, where: '' },
      { keyword: 'PostgreSQL', importance: 3, where: 'work' },
      { keyword: 'REST APIs', importance: 3, where: 'work' },
      { keyword: 'CI/CD', importance: 3, where: 'work' },
      { keyword: 'AWS', importance: 3, where: 'skills' },
      { keyword: 'GraphQL', importance: 2, where: '' },
    ],
    skillRadar: [
      { area: 'React & Next.js', you: 86, job: 85 },
      { area: 'TypeScript', you: 76, job: 82 },
      { area: 'Web Performance', you: 68, job: 80 },
      { area: 'Automated Testing', you: 15, job: 78 },
      { area: 'APIs & Postgres', you: 74, job: 70 },
      { area: 'Cloud & CI/CD', you: 72, job: 65 },
    ],
    bullets: [
      { slot: 'exp:0:b:0', where: 'Software Engineer · Northwind Cloud', text: 'Responsible for building React and TS dashboards used by 18,000+ monthly users', impact: 62, facts: { metric: true, strongVerb: false, weakStart: true, skill: true, scope: true }, note: 'Replace "Responsible for" with "Architected" or "Built".' },
      { slot: 'exp:0:b:1', where: 'Software Engineer · Northwind Cloud', text: 'Worked on optimizing bundle size, page load time reduced by 32%', impact: 70, facts: { metric: true, strongVerb: false, weakStart: true, skill: false, scope: false }, note: 'Lead directly with the 32% speedup.' },
      { slot: 'exp:0:b:2', where: 'Software Engineer · Northwind Cloud', text: 'Helped with migrating REST services to Node.js and PostgreSQL with team of 5', impact: 54, facts: { metric: true, strongVerb: false, weakStart: true, skill: true, scope: true }, note: 'State the specific endpoints you owned.' },
      { slot: 'exp:0:b:3', where: 'Software Engineer · Northwind Cloud', text: 'Built CI/CD workflows with GitHub Actions and Docker', impact: 68, facts: { metric: false, strongVerb: true, weakStart: false, skill: true, scope: false }, note: 'Add deployment time saved.' },
    ],
    atsChecks: [
      { check: 'Contact header', status: 'pass', detail: 'Email, phone, city, and GitHub parsed cleanly.' },
      { check: 'Standard section headings', status: 'pass', detail: 'Summary, Skills, Experience, Projects, Education.' },
      { check: 'Chronological dates', status: 'pass', detail: '5.3 years verified across dated roles.' },
      { check: 'Abbreviation expansion', status: 'warn', detail: 'Spell out JavaScript and TypeScript alongside JS/TS.' },
    ],
    issues: [
      { severity: 'high', area: 'Experience', original: 'Responsible for building React and TS dashboards...', problem: 'Passive duty phrasing hides ownership.', fix: 'Lead with "Architected" and state measurable outcome.' },
      { severity: 'medium', area: 'Skills', original: 'JS, TS', problem: 'Strict ATS parsers may miss short forms.', fix: 'Write JavaScript and TypeScript in full.' },
    ],
    learningPlan: [
      { skill: 'Playwright', priority: 'must', effort: 'practice', hours: 8, hoursRange: '6–10 h', quickWin: true, gain: 7, why: 'Automated UI testing is a must-have requirement for this role.', resources: ['Playwright Official Docs', 'Testing JavaScript — Kent C. Dodds'], project: 'Add end-to-end auth and chart filter tests to PulseBoard.' },
      { skill: 'Core Web Vitals', priority: 'should', effort: 'practice', hours: 5, hoursRange: '4–6 h', quickWin: true, gain: 4, why: 'Connects your existing 32% bundle win to Lighthouse LCP/INP metrics.', resources: ['web.dev Core Web Vitals Guide'], project: 'Benchmark LCP & CLS before/after route code-splitting on PulseBoard.' },
      { skill: 'GraphQL', priority: 'nice', effort: 'framework', hours: 18, hoursRange: '15–20 h', quickWin: false, gain: 3, why: 'Listed as a bonus for real-time streaming dashboards.', resources: ['graphql.org/learn'], project: 'Expose a typed GraphQL query layer for PulseBoard metrics.' },
    ],
    suggestions: [
      { id: 's1', section: 'title', itemIndex: -1, bulletIndex: -1, type: 'Role Match', before: 'Frontend Developer', after: 'Senior Frontend Engineer', reason: 'Aligns headline directly with target posting.' },
      { id: 's2', section: 'summary', itemIndex: -1, bulletIndex: -1, type: 'Summary', before: 'Frontend developer with 4+ years building React and TypeScript web applications.', after: 'Senior Frontend Engineer with 5+ years shipping high-performance React, Next.js, and TypeScript applications for 18,000+ monthly users.', reason: 'Highlights verified tenure, stack, and production scale upfront.' },
      { id: 's3', section: 'experience', itemIndex: 0, bulletIndex: 0, type: 'Impact', before: 'Responsible for building React and TS dashboards used by 18,000+ monthly users', after: 'Architected React and TypeScript analytics dashboards for 18,000+ monthly users, cutting report generation time by [X]%.', reason: 'Replaces passive start with strong ownership verb; [X]% marks optional metric.' },
      { id: 's4', section: 'experience', itemIndex: 0, bulletIndex: 1, type: 'Impact', before: 'Worked on optimizing bundle size, page load time reduced by 32%', after: 'Cut page load time by 32% via route-level code splitting and bundle tree-shaking.', reason: 'Leads directly with the verified 32% result.' },
      { id: 's5', section: 'experience', itemIndex: 0, bulletIndex: 2, type: 'Clarity', before: 'Helped with migrating REST services to Node.js and PostgreSQL with team of 5', after: 'Migrated core REST APIs to Node.js and PostgreSQL in a 5-engineer squad.', reason: 'Removes weak "Helped with" phrasing.' },
      { id: 's6', section: 'skills', itemIndex: 0, bulletIndex: -1, type: 'ATS Keywords', before: 'JS, TS, React, Next.js, HTML, CSS, Tailwind CSS, Node.js, PostgreSQL, AWS, Docker, Git', after: 'JavaScript, TypeScript, React.js, Next.js, HTML5, CSS3, Tailwind CSS, Node.js, PostgreSQL, REST APIs, AWS, Docker, Git', reason: 'Expands JS/TS abbreviations for strict ATS parsers.' },
    ],
    coverLetter: `Dear Hiring Team at Lumen Labs,\n\nI am excited to apply for the Senior Frontend Engineer role. Over the past 5 years, I have built production React, Next.js, and TypeScript dashboards serving 18,000+ monthly users at Northwind Cloud, where I reduced page load time by 32% and helped migrate core services to Node.js and PostgreSQL.\n\nI care deeply about fast, reliable interfaces backed by measurable engineering outcomes, and I would love to bring that focus to Lumen Labs' financial analytics suite.\n\nSincerely,\nAarav Sharma`,
    interview: [
      { question: 'Walk us through how you cut page load time by 32%.', why: 'Verifies hands-on performance diagnosis.', tip: 'Explain bundle inspection, route splitting, and how you measured before/after.' },
      { question: 'How do you approach automated frontend testing?', why: 'Playwright/Jest is a must-have gap on your resume.', tip: 'Be transparent about CI checks you ran and share the Playwright suite you are adding to PulseBoard.' },
    ],
    market: {
      at: Math.floor(Date.now() / 1000) - 300,
      text: '- Senior Frontend roles in Bengaluru heavily prioritize Next.js App Router, TypeScript strict mode, and Playwright E2E coverage.\n- Typical compensation band: ₹22–38 LPA depending on system-design depth.\n- Quantified Core Web Vitals improvements strongly differentiate candidates.',
      sources: [{ title: 'Web.dev Core Web Vitals', url: 'https://web.dev/vitals/' }],
    },
  },
};

export function computeDemoLive(report, edits) {
  const base = report.score.overall || 69;
  const sugCount = Math.max(1, (report.suggestions || []).length);
  const appliedGain = Math.round(((edits.applied || []).length / sugCount) * 11);
  const manualGain = Math.min(3, Object.keys(edits.manual || {}).length);
  const skillGain = (edits.extraSkills || []).reduce((acc, sk) => {
    const p = (report.learningPlan || []).find((x) => x.skill.toLowerCase() === sk.toLowerCase());
    return acc + (p?.gain || 3);
  }, 0);
  const overall = clamp(base + appliedGain + manualGain + skillGain, 0, 98);
  const letter = overall >= 85 ? 'A' : overall >= 75 ? 'B' : overall >= 58 ? 'C' : 'D';
  const label = letter === 'A' ? 'Strong fit · Ready to shortlist' : letter === 'B' ? 'Good fit · Ready to apply' : 'Competitive with quick fixes';
  const extraLower = new Set((edits.extraSkills || []).map((s) => s.toLowerCase()));
  const keywords = (report.keywords || []).map((k) => (!k.where && extraLower.has(k.keyword.toLowerCase()) ? { ...k, where: 'skills' } : k));
  const parts = (report.score.parts || []).map((p) => ({ ...p, score: clamp(p.score + Math.round((overall - base) * 0.85)) }));
  return { overall, grade: { letter, label, why: report.score.grade.why }, parts, keywords };
}
