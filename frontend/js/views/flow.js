// The middle of the flow: check what we read (the profile), then add the job (file, link or text) or pick a role.
// After that the check runs and the CV Studio opens.
import { get, post, put, del } from '../api.js';
import { h, fill, icon, toast, busy, fmtDate, confirmDialog } from '../dom.js';
import { SAMPLE } from '../sample.js';

const lines = text => String(text || '').split('\n').map(x => x.trim()).filter(Boolean);
const FIELD_NAMES = { software: 'Software', data: 'Data', sales: 'Sales', marketing: 'Marketing', finance: 'Finance', hr: 'HR',
  operations: 'Operations', design: 'Design', other: 'General' };

function input(value, onInput, attrs = {}) {
  const el = h('input', { class: 'input', type: 'text', maxlength: 300, ...attrs });
  el.value = value ?? '';
  el.addEventListener('input', () => onInput(el.value));
  return el;
}
function area(value, onInput, rows = 3, attrs = {}) {
  const el = h('textarea', { class: 'input', rows, ...attrs });
  el.value = value ?? '';
  el.addEventListener('input', () => onInput(el.value));
  return el;
}
const field = (label, el) => h('label', { class: 'field' }, h('span', { text: label }), el);
const stepper = (n, label) => h('ol', { class: 'flow-steps', 'aria-label': 'Where you are' },
  ['Your resume', 'Check what we read', 'The job', 'CV Studio'].map((t, i) =>
    h('li', { class: i + 1 < n ? 'done' : i + 1 === n ? 'now' : '', 'aria-current': i + 1 === n ? 'step' : null }, h('span', { class: 'dot tnum', text: String(i + 1) }), t)));
const spinnerCard = (title, sub) => h('div', { class: 'page' }, h('div', { class: 'run card3d', 'aria-live': 'polite' },
  h('div', { class: 'run-orb', 'aria-hidden': 'true' }, h('span', { class: 'spinner' })), h('h1', { text: title }), h('p', { text: sub })));
const failCard = (ex, back) => h('div', { class: 'page' }, h('div', { class: 'empty card3d' }, h('span', { class: 'empty-ic' }, icon('i-alert', 'ic-lg')),
  h('h2', { text: 'We could not open this' }), h('p', { text: ex.message }), h('a', { class: 'btn btn-primary', href: back || '#/check' }, 'Back')));


// ---------------------------------------------------------------- check what we read
export async function renderProfile(main, id) {
  fill(main, spinnerCard('Opening your profile', 'One moment.'));
  let prof;
  try { prof = (await get(`/api/profiles/${encodeURIComponent(id)}`)).profile; } catch (ex) { fill(main, failCard(ex)); return; }
  const r = structuredClone(prof.resume);
  const err = h('p', { class: 'err', role: 'alert' });
  const rows = (host, items, build) => fill(host, ...items.map((it, i) => build(it, i)));
  const removeBtn = (list, i, redraw, label) => h('button', { class: 'btn btn-quiet btn-sm', type: 'button', 'aria-label': `Remove ${label}`,
    onclick: () => { list.splice(i, 1); redraw(); } }, icon('i-x'), 'Remove');

  // about you
  const about = h('section', { class: 'panel' }, h('div', { class: 'panel-h' }, h('h2', { text: 'About you' })),
    h('div', { class: 'row2' }, field('Name', input(r.name, v => { r.name = v; })), field('Headline', input(r.title, v => { r.title = v; }, { placeholder: 'e.g. Data Entry Operator' }))),
    field('Contact (separate with  |  )', input((r.contact || []).join(' | '), v => { r.contact = v.split(/\s*[|\u2022]\s*/).filter(Boolean); })),
    field('Summary', area(r.summary, v => { r.summary = v; }, 4)));

  // skills
  const skillsHost = h('div', { class: 'stack' });
  const drawSkills = () => rows(skillsHost, r.skills, (g, i) => h('div', { class: 'item-card' },
    h('div', { class: 'row2' }, field('Group', input(g.category, v => { g.category = v; })),
      field('Skills (separate with commas)', input((g.items || []).join(', '), v => { g.items = v.split(',').map(x => x.trim()).filter(Boolean); }))),
    removeBtn(r.skills, i, drawSkills, 'skill group')));
  drawSkills();
  const skills = h('section', { class: 'panel' }, h('div', { class: 'panel-h' }, h('h2', { text: 'Skills' })), skillsHost,
    h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => { r.skills.push({ category: 'Skills', items: [] }); drawSkills(); } }, icon('i-pen'), 'Add a skill group'));

  // experience and internships
  const expHost = h('div', { class: 'stack' });
  const drawExp = () => rows(expHost, r.experience, (e, i) => h('div', { class: 'item-card' },
    h('div', { class: 'row2' }, field('Role (keep "Intern" if it was an internship)', input(e.role, v => { e.role = v; })), field('Company', input(e.company, v => { e.company = v; }))),
    h('div', { class: 'row2' }, field('Dates', input(e.dates, v => { e.dates = v; }, { placeholder: 'Jun 2025 - Aug 2025' })), field('Location', input(e.location, v => { e.location = v; }))),
    field('What you did (one line each)', area((e.bullets || []).join('\n'), v => { e.bullets = lines(v); }, 4)),
    removeBtn(r.experience, i, drawExp, 'this job')));
  drawExp();
  const exp = h('section', { class: 'panel' }, h('div', { class: 'panel-h' }, h('h2', { text: 'Work and internships' })), expHost,
    h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => { r.experience.push({ role: '', company: '', location: '', dates: '', bullets: [] }); drawExp(); } }, icon('i-pen'), 'Add a job or internship'));

  // projects
  const projHost = h('div', { class: 'stack' });
  const drawProj = () => rows(projHost, r.projects, (p, i) => h('div', { class: 'item-card' },
    h('div', { class: 'row2' }, field('Project', input(p.name, v => { p.name = v; })), field('Tools used', input(p.tech, v => { p.tech = v; }))),
    field('What you did (one line each)', area((p.bullets || []).join('\n'), v => { p.bullets = lines(v); }, 3)),
    removeBtn(r.projects, i, drawProj, 'this project')));
  drawProj();
  const proj = h('section', { class: 'panel' }, h('div', { class: 'panel-h' }, h('h2', { text: 'Projects' })), projHost,
    h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => { r.projects.push({ name: '', tech: '', bullets: [] }); drawProj(); } }, icon('i-pen'), 'Add a project'));

  // education, certificates, achievements
  const eduHost = h('div', { class: 'stack' });
  const drawEdu = () => rows(eduHost, r.education, (e, i) => h('div', { class: 'item-card' },
    h('div', { class: 'row2' }, field('Degree or course', input(e.degree, v => { e.degree = v; })), field('School or college', input(e.school, v => { e.school = v; }))),
    h('div', { class: 'row2' }, field('Dates', input(e.dates, v => { e.dates = v; })), field('Details (marks, CGPA)', input(e.details, v => { e.details = v; }))),
    removeBtn(r.education, i, drawEdu, 'this education')));
  drawEdu();
  const edu = h('section', { class: 'panel' }, h('div', { class: 'panel-h' }, h('h2', { text: 'Education' })), eduHost,
    h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => { r.education.push({ degree: '', school: '', dates: '', details: '' }); drawEdu(); } }, icon('i-pen'), 'Add education'));
  const extras = h('section', { class: 'panel' }, h('div', { class: 'panel-h' }, h('h2', { text: 'Certificates and achievements' })),
    field('Certificates and courses (one line each)', area((r.certifications || []).join('\n'), v => { r.certifications = lines(v); }, 3)),
    field('Achievements (one line each)', area((r.achievements || []).join('\n'), v => { r.achievements = lines(v); }, 3)));

  const status = h('span', { class: `chip ${prof.confirmed ? 'chip-met' : 'chip-part'}`, text: prof.confirmed ? 'Confirmed' : 'Not confirmed yet' });
  const confirmBtn = h('button', { class: 'btn btn-primary btn-lg', type: 'button' }, 'Confirm and add the job', icon('i-arrow'));
  const saveBtn = h('button', { class: 'btn btn-glass', type: 'button' }, 'Save for later');
  const save = async confirm => {
    err.textContent = '';
    const btn = confirm ? confirmBtn : saveBtn;
    busy(btn, true, 'Saving…');
    try {
      const res = await put(`/api/profiles/${encodeURIComponent(id)}`, { resume: r, confirm });
      busy(btn, false);
      if (confirm) { location.hash = `#/job/${encodeURIComponent(res.profile.id)}`; return; }
      status.textContent = 'Not confirmed yet';
      toast('Saved. Confirm it when it is right.');
    } catch (ex) { err.textContent = ex.message; busy(btn, false); }
  };
  confirmBtn.addEventListener('click', () => save(true));
  saveBtn.addEventListener('click', () => save(false));
  const delBtn = h('button', { class: 'btn btn-quiet', type: 'button', onclick: async () => {
    if (!await confirmDialog({ title: 'Delete this profile?', text: 'The saved reading of your resume is removed. Resumes you already made stay in My Resumes.', ok: 'Delete', tone: 'warn' })) return;
    try { await del(`/api/profiles/${encodeURIComponent(id)}`); toast('Profile deleted.'); location.hash = '#/check'; } catch (ex) { toast(ex.message, true); }
  } }, 'Delete this profile');

  fill(main, h('div', { class: 'page' }, stepper(2),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', { text: 'Check what we read' }),
      h('p', { text: 'This is your resume as we understood it. Fix anything that is wrong and add what is missing. Only this confirmed version is used from here on. Next you add the job.' })),
      h('div', { class: 'chips' }, status, h('span', { class: 'chip chip-plain', text: `Field: ${FIELD_NAMES[prof.field] || 'General'}` }))),
    h('div', { class: 'stack' }, about, skills, exp, proj, edu, extras),
    h('div', { class: 'form-actions' }, h('p', { class: 'form-note' }, icon('i-lock'), h('span', { text: `Saved until ${fmtDate(prof.expiresAt)}. You can delete it any time. From here on, your phone, email and links are replaced by labels before anything is sent to the AI.` })),
      h('div', { class: 'nav-right' }, delBtn, saveBtn, confirmBtn)),
    err));
}

// ---------------------------------------------------------------- the job: a file, a link or the text, and other roles that fit you
const MAX_FILE = 8 * 1024 * 1024;
const toBase64 = file => new Promise((resolve, reject) => {
  const fr = new FileReader();
  fr.onload = () => resolve(String(fr.result).split(',')[1]);
  fr.onerror = () => reject(new Error('Could not read the file.'));
  fr.readAsDataURL(file);
});

export async function renderJob(main, id) {
  fill(main, spinnerCard('Opening your profile', 'One moment.'));
  let prof;
  try {
    prof = (await get(`/api/profiles/${encodeURIComponent(id)}`)).profile;
    if (!prof.confirmed) { location.replace(`#/profile/${encodeURIComponent(id)}`); return; }
  } catch (ex) { fill(main, failCard(ex, '#/check')); return; }
  const t = prof.target || {};
  const err = h('p', { class: 'err', role: 'alert' });
  const title = input(t.title || t.role, () => {}, { placeholder: 'e.g. Data Analyst', 'aria-label': 'Job title' });
  const company = input(t.company, () => {}, { placeholder: 'e.g. Razorpay (optional)', 'aria-label': 'Company' });
  const text = area('', () => {}, 10, { placeholder: 'Paste the full job description here', 'aria-label': 'Job description' });
  const hint = h('small', { class: 'char-hint' });
  const paintHint = () => { const n = text.value.trim().length; hint.textContent = n >= 80 ? `\u2713 ${n} characters \u00b7 check it, then continue` : n ? `${n}/80 characters minimum` : 'The job description goes here. Upload it, paste a link, or paste the text.'; hint.className = `char-hint ${n >= 80 ? 'ok' : ''}`.trim(); };
  text.addEventListener('input', paintHint);
  paintHint();

  // three ways in: a file, a link, the text
  const fileInput = h('input', { type: 'file', accept: '.pdf,.docx,.txt', class: 'drop-input', 'aria-label': 'Upload the job description (PDF, Word or text)' });
  const fileName = h('small', { class: 'muted', text: 'PDF, Word (.docx) or text \u00b7 up to 8 MB' });
  const readFile = async f => {
    if (!f) return;
    if (!/\.(pdf|docx|txt)$/i.test(f.name)) { toast('Please choose a PDF, Word (.docx) or text file.', true); return; }
    if (f.size > MAX_FILE) { toast('This file is larger than 8 MB.', true); return; }
    err.textContent = '';
    fileName.textContent = `Reading ${f.name}\u2026`;
    try {
      const d = await post('/api/job-text', { kind: 'file', fileName: f.name, fileBase64: await toBase64(f) });
      text.value = d.text; paintHint();
      fileName.textContent = `\u2713 ${f.name} read. Check the text below.`;
      toast('Job description read. Check it below.');
    } catch (ex) { fileName.textContent = 'PDF, Word (.docx) or text \u00b7 up to 8 MB'; err.textContent = ex.message; }
    fileInput.value = '';
  };
  fileInput.addEventListener('change', () => readFile(fileInput.files[0]));
  const drop = h('div', { class: 'drop drop-sm' }, h('label', { class: 'drop-hit' }, fileInput, h('span', { class: 'drop-ic' }, icon('i-upload', 'ic-lg')),
    h('strong', { text: 'Upload the job description' }), fileName));
  drop.addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('drag'); });
  drop.addEventListener('dragleave', e => { if (!drop.contains(e.relatedTarget)) drop.classList.remove('drag'); });
  drop.addEventListener('drop', e => { e.preventDefault(); drop.classList.remove('drag'); readFile(e.dataTransfer.files[0]); });
  const link = h('input', { class: 'input', type: 'url', inputmode: 'url', placeholder: 'https://company.com/careers/data-analyst', 'aria-label': 'Link to the job post' });
  const linkBtn = h('button', { class: 'btn btn-glass', type: 'button' }, 'Read the link');
  const readLink = async () => {
    const u = link.value.trim();
    err.textContent = '';
    if (!/^https?:\/\//i.test(u)) { err.textContent = 'Paste the full link, starting with https://'; link.focus(); return; }
    busy(linkBtn, true, 'Reading\u2026');
    try {
      const d = await post('/api/job-text', { kind: 'url', url: u });
      text.value = d.text; paintHint();
      if (!title.value.trim() && d.title) title.value = d.title.split(/[|\u2013\u2014-]/)[0].trim().slice(0, 120);
      toast('Job page read. Check the text below.');
    } catch (ex) { err.textContent = ex.message; }
    busy(linkBtn, false);
  };
  linkBtn.addEventListener('click', readLink);
  link.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); readLink(); } });
  const sample = h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => { title.value = SAMPLE.title; company.value = SAMPLE.company; text.value = SAMPLE.job; paintHint(); toast('Sample job filled in.'); } }, icon('i-file'), 'Try a sample job');

  const start = async (body, btn, label) => {
    err.textContent = '';
    busy(btn, true, label);
    try {
      await put(`/api/profiles/${encodeURIComponent(id)}/target`, { ...body, deadlineUnknown: true });
      const run = await post('/api/checks', { profileId: id });
      location.hash = `#/run/${encodeURIComponent(run.job.id)}`;
    } catch (ex) { err.textContent = ex.message; busy(btn, false); err.scrollIntoView({ block: 'center' }); }
  };
  const go = h('button', { class: 'btn btn-primary btn-lg', type: 'button' }, 'Create my Dream CV', icon('i-arrow'));
  go.addEventListener('click', () => {
    const jd = text.value.trim(), name = title.value.trim();
    if (jd && jd.length < 80) { err.textContent = 'That job description is very short. Paste the full text.'; text.focus(); return; }
    if (!jd && !name) { err.textContent = 'Add the job description (upload, link or text), or at least type the job title.'; text.focus(); return; }
    start(jd ? { jobDescription: jd, role: '', title: name, company: company.value.trim() } : { role: name, title: '', company: company.value.trim() }, go, 'Starting\u2026');
  });

  const jobPanel = h('section', { class: 'panel' }, h('div', { class: 'panel-h' }, h('h2', { text: 'Add the job description' }), sample),
    h('div', { class: 'job-ways' },
      h('div', { class: 'job-way' }, h('b', { class: 'way-h' }, h('span', { class: 'step-no', text: '1' }), 'Upload a file'), drop),
      h('div', { class: 'job-way' }, h('b', { class: 'way-h' }, h('span', { class: 'step-no', text: '2' }), 'Paste a link'), h('div', { class: 'link-row' }, link, linkBtn),
        h('small', { class: 'muted', text: 'Public job pages only. Pages behind a login, a CAPTCHA or a paywall cannot be read: paste the text instead.' })),
      h('div', { class: 'job-way wide' }, h('b', { class: 'way-h' }, h('span', { class: 'step-no', text: '3' }), 'Or paste the text'), text, hint)),
    h('div', { class: 'row2' }, field('Job title', title), field('Company (optional)', company)),
    h('div', { class: 'form-actions' }, h('p', { class: 'form-note' }, icon('i-lock'), h('span', { text: 'Only skills written in the job description count as requirements. Your Dream CV uses only facts from your confirmed profile.' })), go));

  // other roles that fit the profile (a web search; the page works while it loads)
  const rolesBody = h('div', {}, h('p', { class: 'src-note', text: 'Looking for other roles that fit your skills. This can take up to a minute.' }));
  const drawRoles = found => {
    const cards = (found.roles || []).map(x => {
      const b = h('button', { class: 'btn btn-glass btn-sm', type: 'button' }, 'Make a resume for this role', icon('i-arrow'));
      b.addEventListener('click', () => start({ role: x.role, title: '', company: '' }, b, 'Starting\u2026'));
      return h('article', { class: 'item-card role-card' }, h('h3', { text: x.role }), h('p', { text: x.reason || 'Matches your profile.' }),
        x.demand ? h('p', { class: 'src-note', text: `Hiring: ${x.demand}` }) : null, b);
    });
    const again = h('button', { class: 'btn btn-quiet btn-sm', type: 'button' }, '\u21bb Suggest again');
    again.addEventListener('click', async () => {
      busy(again, true, 'Searching\u2026');
      try { drawRoles((await post(`/api/profiles/${encodeURIComponent(id)}/roles`, { refresh: true })).profile.roles); }
      catch (ex) { toast(ex.message, true); busy(again, false); }
    });
    fill(rolesBody, 
      h('p', { class: 'muted', text: 'Based on your skills and experience, you could also apply for these. Pick one to make a separate resume for it; your other resumes stay in My Resumes.' }),
      cards.length ? h('div', { class: 'grid2' }, cards) : h('p', { class: 'muted', text: 'No other roles found right now.' }),
      found.marketAvailable === false ? h('p', { class: 'src-note warn', text: 'We could not check hiring demand right now, so these ideas come from your profile only.' }) : null,
      (found.sources || []).length ? h('div', { class: 'sources' }, h('b', { text: 'Sources' }), found.sources.map(s => h('a', { href: s.url, target: '_blank', rel: 'noopener noreferrer' }, icon('i-globe'), s.title))) : null,
      h('div', { class: 'form-actions' }, h('span', {}), again));
  };
  (async () => {
    try { drawRoles(prof.roles || (await post(`/api/profiles/${encodeURIComponent(id)}/roles`, {})).profile.roles); }
    catch (ex) { fill(rolesBody, h('p', { class: 'src-note warn', text: `${ex.message} You can still add a job above.` })); }
  })();

  fill(main, h('div', { class: 'page' }, stepper(3),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', { text: 'The job you want' }),
      h('p', { text: 'Add the job description in any of three ways. We write a new resume for it, using only the facts you confirmed.' }))),
    h('div', { class: 'stack' }, jobPanel, err,
      h('section', { class: 'panel' }, h('div', { class: 'panel-h' }, h('h2', { text: 'Other roles you could apply for' })), rolesBody))));
}
