// New check (form) and the progress view while it runs.
import { get, post } from '../api.js';
import { h, s, icon, toast, busy } from '../dom.js';
import { app, refreshMe, legalDialog } from '../session.js';
import { SAMPLE } from '../sample.js';

const MAX_FILE = 8 * 1024 * 1024;
let draft = { file: null, resume: '', drive: '' }; // kept while you move around the app

const toBase64 = file => new Promise((resolve, reject) => {
  const r = new FileReader();
  r.onload = () => resolve(String(r.result).split(',')[1]);
  r.onerror = () => reject(new Error('Could not read the file.'));
  r.readAsDataURL(file);
});

export function renderCheck(main) {
  const err = h('p', { class: 'err', role: 'alert' });
  const fileInput = h('input', { type: 'file', accept: '.pdf,.docx,.txt', class: 'drop-input', 'aria-label': 'Upload your resume (PDF, Word or text)' });
  const dropTitle = h('strong');
  const dropSub = h('small');
  const removeBtn = h('button', { class: 'btn btn-ghost btn-sm drop-remove', type: 'button', hidden: true }, icon('i-x'), 'Remove file');
  const drop = h('div', { class: 'drop' },
    h('label', { class: 'drop-hit' }, fileInput,
      h('span', { class: 'drop-ic' }, icon('i-upload', 'ic-lg')), dropTitle, dropSub),
    removeBtn);
  const paste = h('textarea', { class: 'input', rows: 10, 'aria-label': 'Resume text', placeholder: 'Or paste your resume text here\u2026' });
  const driveInput = h('input', { class: 'input', type: 'url', inputmode: 'url', spellcheck: 'false', 'aria-label': 'Google Drive link', placeholder: 'https://drive.google.com/file/d/\u2026' });
  driveInput.value = draft.drive;
  driveInput.addEventListener('input', () => {
    draft.drive = driveInput.value.trim();
    if (draft.drive && draft.file) {
      draft.file = null;
      fileInput.value = '';
      showFile(null);
    }
    paintHints();
  });
  const go = h('button', { class: 'btn btn-primary btn-lg', type: 'submit' }, 'Read my resume', icon('i-arrow'));
  const left = app.me.checksLeft;
  const planSlug = app.me.plan || (app.me.pro ? 'pro' : app.me.paid ? 'paid' : 'free');
  const quota = left == null ? null
    : left === 0
      ? h('a', { class: 'quota none', href: '#/account' }, icon('i-lock'), h('b', { class: 'tnum', text: '0' }), ' credits left \u00b7 Upgrade')
      : h('span', { class: 'quota' }, h('b', { class: 'tnum', text: String(left) }), planSlug === 'free' ? ' free check left (1 per account)' : ` resume credit${left === 1 ? '' : 's'} left`);

  const pasteHint = h('small', { class: 'char-hint tnum' });
  const paintHints = () => {
    const rLen = paste.value.trim().length;
    pasteHint.textContent = draft.file ? '\u2713 File attached (pasted text ignored)' : draft.drive ? '\u2713 Google Drive link added (pasted text ignored)' : rLen >= 80 ? `\u2713 ${rLen} characters \u00b7 ready` : rLen ? `${rLen}/80 characters minimum` : 'Minimum 80 characters if pasting';
    pasteHint.className = `char-hint tnum ${draft.file || draft.drive || rLen >= 80 ? 'ok' : ''}`.trim();
  };
  const showFile = f => {
    drop.classList.toggle('has', !!f);
    removeBtn.hidden = !f;
    dropTitle.textContent = f ? f.name : 'Drop your resume here or click to upload';
    dropSub.textContent = f ? `${Math.max(1, Math.round(f.size / 1024))} KB \u00b7 ready (the file is used, not the pasted text)` : 'PDF, Word (.docx) or text \u00b7 up to 8 MB';
    paste.classList.toggle('dim', !!f);
    paintHints();
  };
  const setFile = f => {
    if (!f) return;
    if (!/\.(pdf|docx|txt)$/i.test(f.name)) { toast('Please choose a PDF, Word (.docx) or text file.', true); return; }
    if (f.size > MAX_FILE) { toast('This file is larger than 8 MB.', true); return; }
    draft.file = f;
    if (draft.drive) {
      draft.drive = '';
      driveInput.value = '';
    }
    showFile(f);
  };
  removeBtn.addEventListener('click', e => {
    e.preventDefault();
    draft.file = null;
    fileInput.value = ''; // so the same file can be chosen again
    showFile(null);
    fileInput.focus();
    toast('File removed. Upload another or paste the text.');
  });
  fileInput.addEventListener('change', () => setFile(fileInput.files[0]));
  drop.addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('drag'); });
  drop.addEventListener('dragleave', e => { if (!drop.contains(e.relatedTarget)) drop.classList.remove('drag'); });
  drop.addEventListener('drop', e => { e.preventDefault(); drop.classList.remove('drag'); setFile(e.dataTransfer.files[0]); });
  paste.addEventListener('input', () => { draft.resume = paste.value; paintHints(); });
  paste.value = draft.resume;
  showFile(draft.file);

  const fillSample = () => {
    draft = { file: null, resume: SAMPLE.resume, drive: '' };
    driveInput.value = '';
    paste.value = draft.resume;
    fileInput.value = '';
    showFile(null);
    toast('Sample resume filled in.');
  };

  async function submit(e) {
    e.preventDefault();
    err.textContent = '';
    if (left === 0) {
      app.focusPromo = true;
      location.hash = '#/account';
      toast('You have no resume credits left. Upgrade to Elevate (₹149) or Infinite (₹499).', true);
      return;
    }
    draft.resume = paste.value;
    draft.drive = driveInput.value.trim();
    if (draft.drive && !/^https?:\/\//i.test(draft.drive) && /^(drive|docs)\.google\.com\//i.test(draft.drive)) {
      draft.drive = `https://${draft.drive}`;
      driveInput.value = draft.drive;
    } else if (/^http:\/\/(drive|docs)\.google\.com\//i.test(draft.drive)) {
      draft.drive = draft.drive.replace(/^http:\/\//i, 'https://');
      driveInput.value = draft.drive;
    }
    if (!draft.file && !draft.drive && draft.resume.trim().length < 80) { err.textContent = 'Please upload your resume, add a Google Drive link, or paste its text.'; return; }
    if (!draft.file && draft.drive && !/^https:\/\/(drive|docs|drive\.usercontent)\.google\.com\//i.test(draft.drive)) { err.textContent = 'Please paste a Google Drive link (it starts with https://drive.google.com).'; return; }
    busy(go, true, draft.file ? 'Uploading\u2026' : draft.drive ? 'Getting it from Google Drive\u2026' : 'Starting\u2026');
    try {
      // only the resume goes up here. The job, role and date are chosen on the next screens, after you confirm what we read.
      const body = {};
      if (draft.file) { body.fileName = draft.file.name; body.fileBase64 = await toBase64(draft.file); } else if (draft.drive) body.driveUrl = draft.drive; else body.resumeText = draft.resume;
      const res = await post('/api/profiles', body);
      // the same resume again: the saved profile is reused, no waiting
      location.hash = res.profileId ? `#/profile/${encodeURIComponent(res.profileId)}` : `#/run/${encodeURIComponent(res.job.id)}`;
    } catch (ex) {
      err.textContent = ex.message;
      busy(go, false);
    }
  }

  const noCredits = left === 0;
  const lockBanner = noCredits ? h('div', { class: 'box warn credit-lock-box', role: 'status' },
    icon('i-lock'),
    h('div', { class: 'stack' },
      h('b', { text: planSlug === 'free' ? 'You have used your 1 free resume check on Start (₹0)' : 'All resume credits on your current plan are used' }),
      h('span', { text: 'Upgrade to Elevate (₹149 · 3 resumes) or Infinite (₹499 · 15 resumes + Word export & all 10 themes) to continue checking resumes.' })),
    h('a', { class: 'btn btn-primary btn-sm', href: '#/account', onclick: () => { app.focusPromo = true; } }, 'Upgrade Plan')) : null;

  main.replaceChildren(h('div', { class: 'page' },
    h('div', { class: 'page-head' },
      h('div', {}, h('h1', { text: 'New resume' }), h('p', { text: 'Start with your resume. Next you check what we read and add the job. Then your CV Studio opens.' })),
      h('button', { class: 'btn btn-glass', type: 'button', onclick: fillSample }, icon('i-file'), 'Try a sample')),
    lockBanner,
    h('form', { onsubmit: submit, novalidate: true },
      h('div', { class: 'form-grid single' },
        h('section', { class: 'panel' }, h('div', { class: 'panel-h' }, h('span', { class: 'step-no', text: '1' }), h('h2', { text: 'Your resume' })),
          drop,
          h('div', { class: 'or', text: 'or from Google Drive' }), driveInput,
          h('small', { class: 'char-hint', text: 'In Drive: Share \u2192 General access \u2192 \u201cAnyone with the link\u201d. PDF, Word or a Google Doc.' }),
          h('div', { class: 'or', text: 'or paste' }), paste, pasteHint)),
      h('div', { class: 'form-actions' },
        h('p', { class: 'form-note' }, icon('i-lock'), h('span', {}, 'Your resume text is sent to Google Gemini only to create your report. The file itself is not kept. ',
          h('button', { type: 'button', class: 'linkish', onclick: () => legalDialog('privacy') }, 'Privacy'))),
        h('div', { class: 'nav-right' }, quota, go)),
      err)));
}

// ---------------------------------------------------------------- progress
let pollTimer = 0, secTimer = 0;
export function stopPolling() { clearTimeout(pollTimer); clearInterval(secTimer); pollTimer = 0; secTimer = 0; }

export function renderRun(main, jobId) {
  stopPolling();
  const t0 = Date.now();
  const title = h('h1', { text: 'Checking your resume' });
  const sub = h('p', { text: 'About a minute. You can leave this page; your resume will be in My Resumes.' });
  const timerBadge = h('span', { class: 'run-timer tnum' }, '00:00 elapsed');
  secTimer = setInterval(() => {
    if (!timerBadge.isConnected) { clearInterval(secTimer); return; }
    const sCount = Math.floor((Date.now() - t0) / 1000);
    timerBadge.textContent = `${String(Math.floor(sCount / 60)).padStart(2, '0')}:${String(sCount % 60).padStart(2, '0')} elapsed`;
  }, 1000);
  const progFill = h('i', { style: { width: '12%' } });
  const progBar = h('div', { class: 'run-progress', 'aria-hidden': 'true' }, progFill);
  const list = h('ol', { class: 'steps-list' });
  const orb = h('div', { class: 'run-orb', 'aria-hidden': 'true' }, svgOrb(), h('span', { class: 'orb-core' }));
  const card = h('div', { class: 'run card3d', 'aria-live': 'polite' }, orb, title, sub, timerBadge, progBar, list);
  main.replaceChildren(h('div', { class: 'page' }, card));

  // When a check stops, the spinning orb is swapped for a small status badge (no empty box left behind).
  const stopped = (heading, text, actions) => {
    clearInterval(secTimer);
    title.textContent = heading;
    sub.textContent = text;
    timerBadge.hidden = true;
    progBar.hidden = true;
    orb.replaceWith(h('span', { class: 'run-badge bad', 'aria-hidden': 'true' }, icon('i-alert', 'ic-lg')));
    card.classList.add('is-error');
    if (actions) list.after(actions);
  };

  let fails = 0;
  const tick = async () => {
    try {
      const { job } = await get(`/api/jobs/${encodeURIComponent(jobId)}`);
      fails = 0;
      if (job.kind === 'parse') { title.textContent = 'Reading your resume'; sub.textContent = 'About 20 seconds. Next you will check what we read.'; }
      const idx = job.steps.findIndex(x => x.key === job.step);
      const pct = job.status === 'done' ? 100 : Math.max(12, Math.round(((Math.max(0, idx) + 0.5) / Math.max(1, job.steps.length)) * 100));
      progFill.style.width = `${pct}%`;
      list.replaceChildren(...job.steps.map((st, i) => {
        const state = job.status === 'done' || i < idx ? 'done' : i === idx && job.status === 'running' ? 'now' : '';
        return h('li', { class: state }, h('span', { class: 'dot' }, state === 'done' ? icon('i-check') : null), st.label);
      }));
      if (job.status === 'queued') sub.textContent = `Waiting for a free slot (number ${job.position} in line). It starts by itself.`;
      if (job.status === 'done') {
        refreshMe();
        location.replace(job.profileId ? `#/profile/${encodeURIComponent(job.profileId)}` : `#/studio/${encodeURIComponent(job.reportId)}`);
        return;
      }
      if (job.status === 'error') {
        refreshMe();
        stopped('We could not finish this check', job.error,
          h('div', { class: 'run-actions' }, h('a', { class: 'btn btn-primary', href: '#/check' }, 'Change inputs'), h('a', { class: 'btn btn-ghost', href: '#/reports' }, 'My Resumes')));
        return;
      }
    } catch (ex) {
      if (ex.status === 404 || ex.status === 401) { stopped('This check is not running', ex.message, h('div', { class: 'run-actions' }, h('a', { class: 'btn btn-primary', href: '#/check' }, 'New check'))); return; }
      if (++fails > 20) { sub.textContent = 'We lost the connection. Your resume will still appear in My Resumes.'; return; }
    }
    pollTimer = setTimeout(tick, 1200);
  };
  tick();
}

function svgOrb() {
  const C = 2 * Math.PI * 50;
  const c = extra => s('circle', { cx: 60, cy: 60, r: 50, fill: 'none', 'stroke-width': 8, ...extra });
  return s('svg', { viewBox: '0 0 120 120' }, c({ class: 'track' }), c({ class: 'arc', stroke: 'url(#ring-grad)', 'stroke-dasharray': `${C * 0.28} ${C}` }),
    s('circle', { class: 'arc2', cx: 60, cy: 60, r: 38, fill: 'none', 'stroke-width': 3, 'stroke-dasharray': `${2 * Math.PI * 38 * 0.18} ${2 * Math.PI * 38}` }));
}
