// The CV Studio page for one saved resume: 50-50 split (Your CV | Dream CV) + contextual Roll-out Pop-up Editor.
//   Your CV   - the resume as uploaded, never changed; weak lines are marked red — click any line or section to roll out its editor pop-up.
//   Dream CV  - starts with your name, contact/address & section structure; updates live as you accept suggestions or edit lines inline.
//   Roll-out  - contextual pop-up for the clicked role/section/line, plus full Suggestions, Templates, Certificates & Skill tests from the toolbar.
// Clicking a line in any panel lights it up in the others (red = your original, green = your Dream CV).
// The AI writes suggestions; the server checks every word against your facts before they are shown (backend/dream.py).
import { get, post, put, api } from '../api.js';
import { h, s, fill, icon, toast, fmtDate, debounce, busy, confirmDialog, scrollWithin, reducedMotion, openDialog, closeDialog, norm } from '../dom.js';
import { app } from '../session.js';
import { TEMPLATES, renderSheet, bindEditing, plainText, blanksIn, setSlot, deleteSlot, textOfSlot } from '../resume.js';
import { openQuiz } from '../quiz.js';

let S = null;   // the open resume: { id, plan, report, edits, live, past, future, dirty, saveState, midTab, panel, ... }
let editor = null;   // the open studio's repaint functions, or null

const PRO_TPL = new Set(TEMPLATES.filter(t => t.pro).map(t => t.id));
const DREAM_EMPTY = /^(exp:\d+:(company|location|dates|b:\d+)|proj:\d+:(tech|b:\d+)|edu:\d+:(school|details|dates)|cert:\d+|ach:\d+|summary|title|contact|skill:\d+)$/;
const NEW_LINE = '[Describe what you did, with which tool, and the result]';
const FIXABLE = new Set(['spelling', 'grammar', 'structure']);
const clone = x => JSON.parse(JSON.stringify(x));
const NUMERIC_BLANK_RE = /\[\s*(?:x|n|#|number|%|xx+|\d*)\s*\]\+?%?/i;
const DANGLING_WITH_GERUND = /(,\s*)?\bwith\s+(delivering|driving|leading|building|managing|scaling|executing|optimizing|developing|creating|supporting|improving|designing|implementing|maintaining|analyzing|overseeing)\b/gi;
function fixSummaryGrammar(text) {
  let s = String(text || '').replace(/\s+/g, ' ').trim();
  if (!s) return '';
  s = s.replace(DANGLING_WITH_GERUND, (_, comma, verb, offset) => (comma ? `, ${verb.toLowerCase()}` : (offset > 0 ? verb.toLowerCase() : verb[0].toUpperCase() + verb.slice(1))));
  s = s.replace(/\bwith\s+of\s+experience\b/gi, 'with experience');
  return s.replace(/\s+([,.;])/g, '$1').replace(/\s{2,}/g, ' ').trim();
}
function stripNumericBlanks(text) {
  let s = String(text || '').trim();
  if (!NUMERIC_BLANK_RE.test(s)) return s;
  const hadPeriod = s.endsWith('.');
  s = s.replace(/,?\s*\b(?:resulting\s+in|driving|achieving|leading\s+to|delivering|yielding|generating|saving|cutting|reducing|increasing|improving|lifting|boosting)\b[^.;]*\[\s*(?:x|n|#|number|%)\s*\][^.;]*/gi, '');
  s = s.replace(/\s+\b(?:by|across|for|over|within|up\s+to|at\s+least)\s+(?:a\s+|an\s+|more\s+than\s+|over\s+)?\[\s*(?:x|n|#|number|%)\s*\]\+?%?[^,.;]*/gi, '');
  s = s.replace(/\[\s*(?:x|n|#|number|%|xx+|\d*)\s*\]\+?%?/gi, '');
  s = s.replace(/\s+\b(?:by|in|of|at|for|with|to|across|and)\s*(?=[,.;]|$)/gi, '');
  s = s.replace(/\s+([,.;])/g, '$1').replace(/[,;]+\s*([,.;])/g, '$1').replace(/\s{2,}/g, ' ').replace(/^[\s,;]+|[\s,;]+$/g, '');
  if (s && hadPeriod && !/[.!?]$/.test(s)) s += '.';
  return fixSummaryGrammar(s);
}
const currentPlan = () => S?.plan || app.me?.plan || (app.me?.pro ? 'pro' : app.me?.paid ? 'paid' : 'free');
const isFreePlan = () => currentPlan() === 'free' && !app.me?.pro && !app.me?.paid;
const isProPlan = () => currentPlan() === 'pro' || !!app.me?.pro;

const UPGRADE_COPY = {
  issue: ['Issue details & fixes are locked on Start', 'Free users see where issues sit in red on Your CV. Upgrade to inspect exact descriptions, apply fixes, and build your Dream CV.'],
  keywords: ['JD keyword details are locked on Start', 'Upgrade to Elevate or Infinite to reveal every matched & missing JD keyword and learn how to close gaps honestly.'],
  dream: ['Dream CV & AI rewrites require Elevate or Infinite', 'Start includes 1 current CV ATS audit. Upgrade to Elevate (₹149 · 3 resumes) or Infinite (₹499 · 15 resumes) to unlock your Dream CV.'],
  pro_theme: ['Designer themes require Infinite', 'Elevate includes 3 clean layouts (Original, Aurora, Classic). Upgrade to Infinite for all 10 designer resume templates.'],
  word: ['Editable Word (.docx) export requires Infinite', 'Elevate includes A4 PDF download. Upgrade to Infinite (₹499) for editable .docx downloads, all 10 themes, and Unlimited AI Refresh.'],
  refresh: ['Unlimited AI Refresh is part of Infinite', 'Upgrade to Infinite (₹499) to regenerate Summary and Experience wording until every bullet feels right.'],
  versions: ['Saved CV versions require Infinite', 'Upgrade to Infinite (₹499) to save and switch between up to 12 tailored resume versions.'],
  tests: ['10-Question Skill Tests require Infinite', 'Upgrade to Infinite (₹499) to verify missing JD skills via short skill assessments.'],
  projects: ['Project Build Guides require Infinite', 'Upgrade to Infinite (₹499) to open step-by-step project planning guides for JD skills you want to build.'],
  skillgap: ['Guided Skill-Gap Drafting requires Infinite', 'Upgrade to Infinite (₹499) to turn missing JD tools into truthful, fact-checked resume bullets.'],
  export: ['Clean A4 exports unlock with Elevate or Infinite', 'Upgrade from Start (Free) to tailor your Dream CV and download clean A4 resumes.'],
  feature: ['Unlock full CV Studio capabilities', 'Choose Elevate for focused tailoring or Infinite for 15 resume credits and full export tools.'],
};

function openUpgradeDialog(reason = 'feature', proOnly = false) {
  const [title, sub] = UPGRADE_COPY[reason] || UPGRADE_COPY.feature;
  const plan = currentPlan();
  const goAccount = key => {
    try { localStorage.setItem('aligned_selected_plan', key); } catch { /* ignore */ }
    app.focusPromo = true;
    closeDialog();
    location.hash = '#/account';
  };
  const body = h('div', { class: 'stack upgrade-dlg' },
    h('div', { class: 'upg-head' },
      h('small', { class: 'muted', text: proOnly ? 'Infinite Plan' : 'Upgrade Plan' }),
      h('h2', { text: title }),
      h('p', { class: 'sub', text: sub })),
    h('div', { class: 'upg-cards' },
      !proOnly ? h('article', { class: `upg-card ${plan === 'paid' ? 'is-cur' : ''}`.trim() },
        h('div', { class: 'upg-card-top' },
          h('strong', { text: 'Elevate' }),
          h('span', { class: 'upg-price', text: '₹149' })),
        h('small', { class: 'muted', text: '3 tailored resumes · ₹50/resume' }),
        h('ul', { class: 'upg-list' },
          h('li', { text: 'Full issue explanations & instant fixes' }),
          h('li', { text: 'All matched & missing JD keywords' }),
          h('li', { text: 'Dream CV builder + A4 PDF download' }),
          h('li', { text: '3 clean themes (Original, Aurora, Classic)' })),
        plan === 'paid'
          ? h('span', { class: 'chip chip-met', text: 'Current plan' })
          : h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => goAccount('paid') }, 'Choose Elevate · ₹149')) : null,
      h('article', { class: 'upg-card is-hot' },
        h('div', { class: 'upg-card-top' },
          h('strong', {}, 'Infinite ', h('span', { class: 'price-badge', text: 'Best Value' })),
          h('span', { class: 'upg-price', text: '₹499' })),
        h('small', { text: '15 tailored resumes · Word (.docx) & all 10 themes' }),
        h('ul', { class: 'upg-list' },
          h('li', { text: '15 JD-tailored resume credits (5x Elevate)' }),
          h('li', { text: 'Editable Word (.docx) + A4 PDF exports' }),
          h('li', { text: 'All 10 designer themes + Unlimited AI Refresh' }),
          h('li', { text: 'Skill Tests, Project Build Guides & 12 Versions' })),
        h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => goAccount('pro') }, 'Unlock Infinite · ₹499'))),
    h('div', { class: 'ro-foot-row' },
      h('a', { class: 'btn btn-quiet btn-sm', href: '#/pricing', onclick: () => closeDialog() }, 'Compare all 3 plans \u2192'),
      h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => closeDialog() }, 'Not now')));
  openDialog(body, { wide: true });
}

export async function renderReport(main, id) {
  if (!S || S.id !== id) {
    fill(main, h('div', { class: 'boot' }, h('span', { class: 'spinner' })));
    try {
      const d = await get(`/api/reports/${encodeURIComponent(id)}`);
      S = { id, plan: d.plan, report: d.report, edits: { versions: [], extraSkills: [], ...d.edits }, live: d.live, createdAt: d.createdAt,
        past: [], future: [], dirty: false, saveSeq: 0, saveState: 'saved', midTab: 'sug', panel: 'dream', leftHidden: false,
        atsView: 'dream', openIssuesParts: new Set(), openIssueSlots: new Set(), grammar: null, ignored: new Set(), zoom: 'fit' };
    } catch (ex) {
      fill(main, h('div', { class: 'page' }, h('div', { class: 'empty card3d' }, h('span', { class: 'empty-ic' }, icon('i-alert', 'ic-lg')),
        h('h2', { text: 'We could not open this resume' }), h('p', { text: ex.message }), h('a', { class: 'btn btn-primary', href: '#/reports' }, 'My Resumes'))));
      return;
    }
  }
  let shell = main.querySelector('.rep-shell');
  if (!shell || shell.dataset.id !== id) { shell = buildShell(); fill(main, shell); }
  shell.classList.add('is-edit-mode');
  showView();
  openSavedVersion();
}
export const forgetReport = () => { S = null; };

// The page: a slim header (brand, the job, links) and the studio below it.
function buildShell() {
  const r = S.report;
  const pid = r.profileId;
  return h('div', { class: 'rep-shell studio-full', 'data-id': S.id, 'data-full': 'true' },
    h('header', { class: 'sf-bar' },
      h('a', { class: 'sf-brand', href: '#/overview', 'aria-label': 'Aligned home' }, s('svg', { class: 'brand-mark sf-brand-mark', width: '24', height: '24', viewBox: '0 0 32 32', 'aria-hidden': 'true' }, s('use', { href: '#logo' })), h('b', { text: 'Aligned' })),
      h('div', { class: 'sf-title' }, h('b', { text: r.targetRole || 'Your resume' }),
        h('small', { text: [r.candidateName, r.company].filter(Boolean).join(' \u00b7 ') })),
      h('nav', { class: 'sf-links', 'aria-label': 'Aligned navigation' },
        pid ? h('a', { class: 'sf-link', href: `#/job/${encodeURIComponent(pid)}`, title: 'Make a resume for a different job or role' }, 'Another role') : null,
        h('a', { class: 'sf-link', href: '#/check' }, 'New resume')),
      h('a', { class: 'sf-back', href: '#/reports' }, '\u2190 My Resumes')),
    h('div', { class: 'view' }));
}
function showView() {
  const view = document.querySelector('.rep-shell .view');
  if (view) fill(view, edit(S.report));
}
// My Resumes can open a saved version: it is restored here (Undo brings the newer one back)
function openSavedVersion() {
  const want = sessionStorage.getItem('cvs.openVersion');
  if (!want || !S) return;
  const [rid, vid] = want.split(':');
  if (rid !== S.id) return;
  sessionStorage.removeItem('cvs.openVersion');
  const v = (S.edits.versions || []).find(x => x.id === vid);
  if (v && S.edits.dream) { change(() => { S.edits.dream = clone(v.dream); S.edits.template = v.template; }); toast(`Opened \u201c${v.name}\u201d. Press Undo to go back.`); }
}

// ---------------------------------------------------------------- saving (the server re-scores from its own copy)
let chain = Promise.resolve();
const queueSave = () => { if (!S) return; S.dirty = true; setPill('pending'); save(); };
const save = debounce(() => saveNow(), 600);
function saveNow() {
  save.cancel();
  chain = chain.then(async () => {
    if (!S || !S.dirty) return;
    const id = S.id, body = clone(S.edits), seqAtSend = S.saveSeq || 0;
    S.dirty = false;
    setPill('saving');
    try {
      const d = await put(`/api/reports/${encodeURIComponent(id)}/edits`, body);
      if (!S || S.id !== id) return;
      if ((S.saveSeq || 0) === seqAtSend) {
        S.live = d.live;
        if (d.template !== S.edits.template && !S.dirty) { S.edits.template = d.template; editor?.refresh(); }
        editor?.refreshInfo();
      }
      setPill(S.dirty ? 'pending' : 'saved');
    } catch (ex) {
      if (S && S.id === id) { S.dirty = true; setPill('error'); }
      toast(ex.message, true);
    }
  });
  return chain;
}
window.addEventListener('pagehide', () => {
  if (!S?.dirty) return;
  save.cancel();
  put(`/api/reports/${encodeURIComponent(S.id)}/edits`, S.edits, { keepalive: true }).catch(() => {});
  S.dirty = false;
});
const PILL = { saved: ['', 'ok'], pending: ['Saving\u2026', 'wait'], saving: ['Saving\u2026', 'wait'], error: ['Save failed \u2014 retry', 'bad'] };
function setPill(state) {
  if (S) S.saveState = state;
  const el = document.getElementById('save-pill');
  if (!el) return;
  const [text, cls] = PILL[state];
  el.hidden = state === 'saved';
  el.className = `save-pill ${cls}`;
  fill(el, ...(state === 'saving' || state === 'pending' ? [h('span', { class: 'btn-spin', 'aria-hidden': 'true' })] : []), text);
  el.disabled = state !== 'error';
}
const capAts = n => Math.max(0, Math.min(100, Math.round(Number(n) || 0)));
function paintLive() {
  const el = document.getElementById('live-score');
  if (!el || !S) return;
  const live = S.live || S.report.score || {};
  const curAts = capAts(live.currentCvScore ?? live.beforeScore ?? S.report.score?.overall ?? 0);
  const freeLocked = !!live.dreamLocked || isFreePlan();
  if (freeLocked) {
    fill(el,
      h('span', { class: 'ats-pair-pill is-your' },
        h('small', { text: 'Your CV' }),
        h('strong', { class: 'tnum', text: `${curAts}%` })),
      h('span', { class: 'ats-pair-arrow', 'aria-hidden': 'true', text: '\u2192' }),
      h('span', { class: 'ats-pair-pill is-dream is-locked' },
        h('small', { text: 'Dream CV' }),
        h('strong', { class: 'ats-lock-val' }, icon('i-lock', 'ic'), 'Locked')));
    return;
  }
  const started = live.dreamStarted ?? hasDreamContent(S.edits?.dream);
  const dreamVal = live.dreamCvScore ?? (started ? live.overall : null);
  const hasDreamScore = started && dreamVal != null;
  const dreamAts = hasDreamScore ? capAts(dreamVal) : null;
  const d = hasDreamScore ? (dreamAts - curAts) : 0;
  const dreamPillCls = `ats-pair-pill is-dream ${hasDreamScore && d < 0 ? 'is-below' : !hasDreamScore ? 'is-idle' : ''}`.trim();
  fill(el,
    h('span', { class: 'ats-pair-pill is-your' },
      h('small', { text: 'Your CV' }),
      h('strong', { class: 'tnum', text: `${curAts}%` })),
    h('span', { class: 'ats-pair-arrow', 'aria-hidden': 'true', text: '\u2192' }),
    h('span', { class: dreamPillCls },
      h('small', { text: 'Dream CV' }),
      h('strong', { class: 'tnum', text: hasDreamScore ? `${dreamAts}%` : '\u2014' }),
      hasDreamScore && d !== 0 ? h('em', { class: `ats-inc-badge tnum ${d > 0 ? 'is-pos' : 'is-neg'}`, text: d > 0 ? `+${d}%` : `${d}%` }) : null));
}

// ---------------------------------------------------------------- undo / redo (every change to the Dream CV)
const snap = () => JSON.stringify({ dream: S.edits.dream, template: S.edits.template, sectionOrder: S.edits.sectionOrder || null, extraSkills: S.edits.extraSkills || [], rejected: S.edits.rejected || [], certLinks: S.edits.certLinks || {}, eduAccepted: !!S.edits.eduAccepted });
function change(mutate, { sheet = true } = {}) {
  S.past.push(snap());
  if (S.past.length > 100) S.past.shift();
  S.future = [];
  if (mutate() === false) { S.past.pop(); return false; }
  S.saveSeq = (S.saveSeq || 0) + 1;
  queueSave();
  editor?.refresh({ sheet });
  return true;
}
function travel(from, to) {
  if (!S || !from.length) return;
  to.push(snap());
  Object.assign(S.edits, JSON.parse(from.pop()));
  queueSave();
  editor?.refresh();
}
const undo = () => travel(S.past, S.future);
const redo = () => travel(S.future, S.past);
document.addEventListener('keydown', e => {
  if (!S || !editor || !(e.ctrlKey || e.metaKey) || document.querySelector('dialog[open]')) return;
  if (e.target.closest?.('input, textarea, [contenteditable="true"]')) return;   // the line you are typing in has its own undo
  const k = e.key.toLowerCase();
  if (k === 'z' && !e.shiftKey) { e.preventDefault(); undo(); }
  else if (k === 'y' || (k === 'z' && e.shiftKey)) { e.preventDefault(); redo(); }
});

// ---------------------------------------------------------------- helpers on the Dream CV
// wraps the first place `text` appears inside `el` in a <mark>; returns the mark or null
function markText(el, text, attrs) {
  const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const at = n.data.indexOf(text);
    if (at < 0) continue;
    const range = document.createRange();
    range.setStart(n, at);
    range.setEnd(n, at + text.length);
    const m = h('mark', attrs);
    range.surroundContents(m);
    return m;
  }
  return null;
}
function addSkillToDream(name) {
  return change(() => {
    const d = S.edits.dream;
    d.skills ||= [];
    if (d.skills.some(g => (g.items || []).some(x => norm(x) === norm(name)))) return false;
    const g = d.skills.find(x => /additional|other/i.test(x.category)) || d.skills[d.skills.length - 1];
    if (g) g.items.push(name); else d.skills.push({ category: 'Skills', items: [name] });
    return true;
  });
}

// ---------------------------------------------------------------- the studio
// Your CV (red marks and short comments) -> Editor (suggestions, each with an arrow) -> Dream CV (starts blank, green when built)
const NAMES = { summary: 'Summary', experience: 'Experience', skills: 'Skills', projects: 'Projects', education: 'Education', certifications: 'Certifications', achievements: 'Achievements' };
const atsOrder = tpl => (tpl === 'jake' || tpl === 'moderncv')
  ? ['summary', 'education', 'experience', 'projects', 'skills', 'certifications', 'achievements']
  : ['summary', 'experience', 'skills', 'projects', 'education', 'certifications', 'achievements'];
const blankDoc = () => ({ name: '', title: '', contact: [], summary: '', skills: [], experience: [], projects: [], education: [], certifications: [], achievements: [], customSections: [] });
const sameJob = (a, b) => !!a && !!b && norm(a.role) === norm(b.role) && norm(a.company) === norm(b.company);
const sameProj = (a, b) => !!a && !!b && norm(a.name) === norm(b.name);
const short = (t, n = 64) => (String(t).length <= n ? String(t) : `${String(t).slice(0, n).replace(/\s+\S*$/, '')}\u2026`);
const COLS = 'cvs.cols50';
const SYNC = 'cvs.sync';
const HEADING_ONLY = /^(summary|profile|objective|about|about me|professional summary|career objective|profile summary|career summary)$/;
const NA_TOKEN_RE = /^\s*(?:n\/?a|nil|none|null|not\s+applicable|-+)\s*$/i;
const NA_INLINE_RE = /\b(?:N\/A|NA|Nil)\b/g;
const PASSIVE_START_RE = /^\s*(?:worked\s+on|helped(?:\s+with|\s+in)?|responsible\s+for|involved\s+in|assisted(?:\s+with|\s+in)?|participated\s+in|handled|did|made|was\s+part\s+of)\b/i;
const cleanNa = v => (NA_TOKEN_RE.test(String(v ?? '').trim()) ? '' : String(v ?? '').trim());
const INST_KW_RE = /\b(university|institute|college|school|academy|polytechnic|iit|nit|iiit|iim|bits|vidyapeeth)\b/i;
const GRADE_EMBED_RE = /\s*(?:\(|[|–—,-]\s*)((?:c?gpa|cpi|grade|percentage|aggregate)\s*[:=]?\s*[\d.]+(?:\s*\/\s*\d+(?:\.\d+)?)?%?|\d{2}(?:\.\d+)?%)(?:\))?\s*$/i;
const YEAR_EMBED_RE = /\s*(?:\(|[|,–—-]\s*)((?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+)?(?:19|20)\d{2}(?:\s*[-–—to]+\s*(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+)?(?:(?:19|20)\d{2}|present|current|expected|ongoing))?)\)?\s*$/i;
const DEG_ACRONYM_RE = /^(MBA|BBA|BCA|MCA|B\.?\s*Tech\.?|M\.?\s*Tech\.?|B\.?\s*Sc\.?|M\.?\s*Sc\.?|B\.?\s*Com\.?|M\.?\s*Com\.?|B\.?\s*E\.?|M\.?\s*E\.?|Ph\.?\s*D\.?)(?=\s|$|[-–—,:;(])/;
const DEG_FULL_MAP = {
  MBA: 'Master of Business Administration (MBA)',
  BBA: 'Bachelor of Business Administration (BBA)',
  BCA: 'Bachelor of Computer Applications (BCA)',
  MCA: 'Master of Computer Applications (MCA)',
  BTECH: 'Bachelor of Technology (B.Tech)',
  MTECH: 'Master of Technology (M.Tech)',
  BSC: 'Bachelor of Science (B.Sc)',
  MSC: 'Master of Science (M.Sc)',
  BCOM: 'Bachelor of Commerce (B.Com)',
  MCOM: 'Master of Commerce (M.Com)',
  BE: 'Bachelor of Engineering (B.E.)',
  ME: 'Master of Engineering (M.E.)',
  PHD: 'Doctor of Philosophy (Ph.D.)',
};
function formatEduEntry(o) {
  let deg = cleanNa(o?.degree), sch = cleanNa(o?.school), dts = cleanNa(o?.dates), det = cleanNa(o?.details);
  if (!sch && deg) {
    for (const sep of [' \u2014 ', ' \u2013 ', ' | ', ' - ']) {
      const idx = deg.indexOf(sep);
      if (idx > 0) {
        const l = deg.slice(0, idx).trim(), rp = deg.slice(idx + sep.length).trim();
        if (INST_KW_RE.test(rp)) { deg = l; sch = rp; break; }
      }
    }
    if (!sch && deg.includes(', ')) {
      const idx = deg.indexOf(', ');
      const l = deg.slice(0, idx).trim(), rp = deg.slice(idx + 2).trim();
      if (INST_KW_RE.test(rp)) { deg = l; sch = rp; }
    }
  }
  for (const src of ['school', 'degree']) {
    let txt = src === 'school' ? sch : deg;
    if (!det && txt) {
      const gm = GRADE_EMBED_RE.exec(txt);
      if (gm) {
        det = gm[1].trim();
        txt = txt.slice(0, gm.index).replace(/[\s,|\-\u2013\u2014]+$/, '').trim();
      }
    }
    if (!dts && txt) {
      const ym = YEAR_EMBED_RE.exec(txt);
      if (ym) {
        dts = ym[1].trim();
        txt = txt.slice(0, ym.index).replace(/[\s,|\-\u2013\u2014]+$/, '').trim();
      }
    }
    if (src === 'school') sch = txt;
    else deg = txt;
  }
  if (deg && !/\b(bachelor|master|doctor|associate|diploma)\b/i.test(deg)) {
    const m = DEG_ACRONYM_RE.exec(deg);
    if (m) {
      const canon = m[1].replace(/[\s.]+/g, '').toUpperCase();
      const full = DEG_FULL_MAP[canon];
      if (full) {
        const rest = deg.slice(m[0].length).replace(/^[\s,:;\-\u2013\u2014]+/, '').replace(/^in\s+/i, '').trim();
        deg = rest ? `${full} \u2014 ${rest}` : full;
      }
    }
  }
  if (deg) deg = deg.replace(/\s+[-\u2013]\s+/, ' \u2014 ');
  if (sch) {
    sch = sch.replace(/^([^,]+?(?:university|institute|college|school|academy|polytechnic|iit|nit|iiit|iim|bits)[^,]*),\s*(.+)$/i, '$1 \u00b7 $2');
  }
  if (dts) dts = dts.replace(/\s+-\s+/g, ' \u2013 ');
  return { degree: deg, school: sch, dates: dts, details: det };
}
const eduKey = e => {
  if (!e) return '';
  const f = formatEduEntry(e);
  return `${norm(f.degree)}|${norm(f.school)}`;
};
const sameEdu = (a, b) => {
  if (!a || !b) return false;
  if (norm(a.degree) === norm(b.degree) && norm(a.school) === norm(b.school)) return true;
  const ka = eduKey(a), kb = eduKey(b);
  return !!ka && ka === kb;
};
function cleanOrig(r) {
  const c = clone(r || {});
  if (HEADING_ONLY.test(norm(c.summary))) c.summary = '';
  return c;
}
const PART_OF = { name: 'details', contact: 'details', title: 'title', summary: 'summary', skill: 'skills', exp: 'experience', proj: 'projects',
  edu: 'education', cert: 'certifications', ach: 'achievements' };
const partOf = slot => {
  if (!slot) return null;
  if (slot.startsWith('custom:')) return slot.split(':').slice(0, 2).join(':');
  return PART_OF[slot] || PART_OF[slot.split(':')[0]] || null;
};
const hasNonEduDream = d => !!(d && (d.title || d.summary || ['skills', 'experience', 'projects', 'certifications', 'achievements', 'customSections'].some(k => (d[k] || []).length)));
const hasDreamContent = d => !!(d && (hasNonEduDream(d) || (d.education || []).length));
// every section of a rendered sheet gets data-part, so a click on a heading can light up the same section everywhere
function tagParts(sh) {
  sh.querySelector('.r-head, .r-side')?.setAttribute('data-part', 'details');
  for (const sec of sh.querySelectorAll('section.r-sec')) {
    const first = sec.querySelector('[data-slot]');
    const part = first ? partOf(first.dataset.slot) : sec.dataset.part;
    if (part) sec.dataset.part = part;
  }
}

function edit(r) {
  const userPlan = currentPlan();
  const isFree = isFreePlan();
  const pro = isProPlan();
  const wide = () => matchMedia('(min-width: 900px)').matches;   // 50-50 split: Your CV | Dream CV
  const meta = () => S.report.dream || {};
  const R = cleanOrig(r.resume);
  const plan = new Set((r.learningPlan || []).map(p => p.skill));
  const seedBase = doc => ({
    ...blankDoc(), ...(doc || {}),
    name: cleanNa(doc?.name || R.name || ''),
    contact: (doc?.contact?.length ? doc.contact : [...(R.contact || [])]).map(cleanNa).filter(Boolean),
    education: (doc?.education || []).map(e => ({
      ...e,
      degree: cleanNa(e.degree),
      school: cleanNa(e.school),
      dates: cleanNa(e.dates),
      details: cleanNa(e.details),
    })),
  });
  function effectiveOrder(d = D()) {
    const base = atsOrder(S.edits.template);
    const customKeys = (d?.customSections || []).map((_, i) => `custom:${i}`);
    const allKeys = [...base, ...customKeys];
    const saved = Array.isArray(S.edits.sectionOrder) ? S.edits.sectionOrder.filter(k => allKeys.includes(k)) : [];
    return [...saved, ...allKeys.filter(k => !saved.includes(k))];
  }
  function moveSection(part, targetPart, placeAfter = false) {
    if (!part || !targetPart || part === targetPart) return;
    const cur = effectiveOrder();
    const fromIdx = cur.indexOf(part);
    if (fromIdx < 0) return;
    cur.splice(fromIdx, 1);
    const toIdx = cur.indexOf(targetPart);
    if (toIdx < 0) return;
    cur.splice(placeAfter ? toIdx + 1 : toIdx, 0, part);
    change(() => { S.edits.sectionOrder = cur; });
  }
  function nudgeSection(part, dir) {
    const cur = effectiveOrder();
    const idx = cur.indexOf(part);
    const nextIdx = idx + dir;
    if (idx < 0 || nextIdx < 0 || nextIdx >= cur.length) return;
    [cur[idx], cur[nextIdx]] = [cur[nextIdx], cur[idx]];
    change(() => { S.edits.sectionOrder = cur; });
  }
  const isRawAutoSeededEdu = list => (list || []).length > 0 && (list || []).length === (R.education || []).length
    && (list || []).every((e, idx) => {
      const o = R.education[idx] || {};
      return cleanNa(e.degree) === cleanNa(o.degree) && cleanNa(e.school) === cleanNa(o.school)
        && cleanNa(e.dates) === cleanNa(o.dates) && cleanNa(e.details) === cleanNa(o.details);
    });
  S.edits.certLinks ||= {};
  if (!S.edits.dream) {
    S.edits.dream = seedBase(null);
    S.edits.eduAccepted = false;
  } else {
    if (!hasDreamContent(S.edits.dream) && !S.edits.dream.name && (R.name || (R.contact || []).length)) {
      S.edits.dream = seedBase(S.edits.dream);
      S.edits.eduAccepted = false;
    } else if (!S.edits.eduAccepted && isRawAutoSeededEdu(S.edits.dream.education)) {
      S.edits.dream.education = [];
    } else if ((S.edits.dream.education || []).length) {
      S.edits.eduAccepted = true;
    }
  }
  const D = () => S.edits.dream;
  if (!['sug', 'certs', 'tests'].includes(S.midTab)) S.midTab = 'sug';
  let sheet = null, cards = [], slotNotes = new Map(), roState = null;

  // --- top bar + roll-out editor triggers
  const undoBtn = h('button', { class: 'btn btn-quiet-ed btn-sm btn-icon', type: 'button', 'aria-label': 'Undo', title: 'Undo (Ctrl+Z)', onclick: undo }, icon('i-undo'));
  const redoBtn = h('button', { class: 'btn btn-quiet-ed btn-sm btn-icon', type: 'button', 'aria-label': 'Redo', title: 'Redo (Ctrl+Y)', onclick: redo }, icon('i-redo'));
  const pill = h('button', { class: 'save-pill ok is-quiet', id: 'save-pill', type: 'button', hidden: true, 'aria-live': 'polite', disabled: true, onclick: () => saveNow() });
  let syncOn = localStorage.getItem(SYNC) !== '0';
  async function recheckAts(btn = null) {
    if (isFree) { openUpgradeDialog('dream'); return; }
    if (btn) busy(btn, true, 'Checking\u2026');
    try {
      S.dirty = true;
      await saveNow();
      paintLive();
      const curS = capAts(S.live?.currentCvScore ?? S.live?.beforeScore);
      const hasD = (S.live?.dreamStarted ?? hasDreamContent(S.edits?.dream)) && S.live?.dreamCvScore != null;
      const dS = hasD ? capAts(S.live.dreamCvScore) : null;
      toast(hasD ? `ATS checked: Dream CV ${dS}% vs Your CV ${curS}%.` : `Your CV ATS: ${curS}%. Apply suggestions to score your Dream CV.`);
    } catch (ex) {
      toast(ex.message, true);
    } finally {
      if (btn?.isConnected) busy(btn, false);
    }
  }
  function openScoreBreakdown() {
    const dlgBody = h('div', { class: 'stack score-info-dlg' });
    const renderScoreBody = () => {
      const sc = S.live || S.report.score || {};
      const curAts = capAts(sc.currentCvScore ?? sc.beforeScore ?? S.report.score?.overall ?? 0);
      const freeLocked = !!sc.dreamLocked || isFree;
      const kwLocked = !!sc.keywordsLocked || freeLocked;
      const ks = sc.keywordStats || null;
      const started = !freeLocked && (sc.dreamStarted ?? hasDreamContent(D()));
      const dreamVal = freeLocked ? null : (sc.dreamCvScore ?? (started ? sc.overall : null));
      const hasDreamScore = started && dreamVal != null;
      const dreamAts = hasDreamScore ? capAts(dreamVal) : null;
      const delta = hasDreamScore ? (dreamAts - curAts) : 0;
      const dreamNote = freeLocked
        ? 'Unlock tailored Dream CV edits & lifted ATS score on Elevate or Infinite'
        : !hasDreamScore
          ? 'Add role, summary, or bullets to calculate Dream CV ATS'
          : delta > 0
            ? `+${delta}% increment over Your CV`
            : delta < 0
              ? `${delta}% below Your CV — review deleted sections or keywords`
              : 'Equal to Your CV — apply stronger JD rewrites or skills';
      const rawKws = (sc.keywords || S.report.keywords || []).filter(k => !k.satisfiedAlternative);
      const matchedKws = rawKws.filter(k => k.label === 'Demonstrated' || k.label === 'Mentioned only');
      const missingKws = rawKws.filter(k => k.label !== 'Demonstrated' && k.label !== 'Mentioned only');
      const baseRawKws = (sc.baseKeywords || []).filter(k => !k.satisfiedAlternative);
      const baseMatchedN = baseRawKws.filter(k => k.label === 'Demonstrated' || k.label === 'Mentioned only').length;
      const matchedCount = ks ? ks.matched : matchedKws.length;
      const missingCount = ks ? ks.missing : missingKws.length;
      const totalCount = ks ? ks.total : rawKws.length;
      const recheckBtn = freeLocked
        ? h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => { closeDialog(); openUpgradeDialog('dream'); } }, icon('i-lock', 'ic'), 'Unlock Dream CV')
        : h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: async e => { await recheckAts(e.currentTarget); renderScoreBody(); } }, '\u21bb Refresh');
      fill(dlgBody,
        h('div', { class: 'sp-head' },
          h('h2', { text: 'ATS Score' }),
          recheckBtn),
        h('div', { class: 'two-score-grid' },
          h('div', { class: 'three-score-card' },
            h('span', { class: 'ts-kicker', text: 'Your CV ATS (Original)' }),
            h('strong', { class: 'ts-num tnum', text: `${curAts}%` }),
            h('b', { text: baseRawKws.length ? `${baseMatchedN} of ${baseRawKws.length} JD skills matched` : totalCount ? `${matchedCount} of ${totalCount} JD skills matched` : 'Uploaded Resume Score' })),
          h('div', { class: `three-score-card is-primary ${freeLocked ? 'is-locked' : hasDreamScore && delta < 0 ? 'is-below' : ''}`.trim() },
            h('span', { class: 'ts-kicker', text: 'Dream CV ATS (Updated)' }),
            freeLocked
              ? h('strong', { class: 'ts-num ts-lock-row' }, icon('i-lock', 'ic'), 'Locked')
              : h('strong', { class: 'ts-num tnum', text: hasDreamScore ? `${dreamAts}%` : '\u2014' }),
            h('b', { text: dreamNote }))),
        sc.stuffing ? h('div', { class: 'score-alert is-warn', role: 'status' },
          h('b', { text: 'Note: ' }), h('span', { text: sc.stuffing })) : null,
        kwLocked && totalCount > 0 ? h('div', { class: 'kw-lock-card' },
          h('div', { class: 'kw-lock-head' },
            h('h3', { text: `JD Keyword Match (${matchedCount} Matched \u00b7 ${missingCount} Missing)` }),
            h('div', { class: 'chips' },
              h('span', { class: 'chip chip-met', text: `${matchedCount} Matched` }),
              h('span', { class: 'chip chip-missing', text: `${missingCount} Missing` }))),
          h('div', { class: 'kw-blur-wrap' },
            h('div', { class: 'kw-blur-pills', 'aria-hidden': 'true' },
              ['\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022', '\u2022\u2022\u2022\u2022\u2022\u2022', '\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022', '\u2022\u2022\u2022\u2022\u2022\u2022\u2022', '\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022', '\u2022\u2022\u2022\u2022\u2022']
                .map(mask => h('span', { class: 'chip chip-plain kw-mask', text: mask }))),
            h('div', { class: 'kw-lock-cta' },
              h('p', { class: 'muted small', text: 'Exact matched & missing JD keywords are hidden on Start (Free).' }),
              h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => { closeDialog(); openUpgradeDialog('keywords'); } }, icon('i-lock', 'ic'), 'Unlock Exact Keywords'))))
          : rawKws.length ? h('div', { class: 'stack' },
            h('h3', { text: `${hasDreamScore ? 'Dream CV' : 'Your CV'} JD Skills (${matchedKws.length} Matched \u00b7 ${missingKws.length} Missing)` }),
            h('div', { class: 'chips' }, [
              ...matchedKws.map(k => h('span', {
                class: 'chip chip-met',
                text: k.keyword,
              })),
              ...missingKws.map(k => h('span', {
                class: 'chip chip-missing',
              }, k.keyword,
              h('button', {
                class: 'chip-learn-btn', type: 'button',
                onclick: e => { e.stopPropagation(); openLearningPath(k.keyword); },
              }, 'Learn'))),
            ])) : null);
    };
    renderScoreBody();
    const dlg = openDialog(dlgBody, { wide: true, onClose: () => dlg.classList.remove('score-info-wrap') });
    dlg.classList.add('score-info-wrap');
  }
  function openJdModal() {
    const kws = isFree ? [] : (S.live?.keywords || r.keywords || []);
    const reqs = isFree ? [] : (S.live?.requirements || r.requirements || []);
    const uploadedJd = (r.jobExcerpt || '').trim();
    const jdStatus = uploadedJd
      ? `Exact uploaded/pasted Job Description active for scoring & suggestions (${uploadedJd.length.toLocaleString()} characters).`
      : 'No custom Job Description text was uploaded for this check — scored against target role title.';
    openDialog(h('div', { class: 'jd-modal-body' },
      h('div', {},
        h('h2', { text: r.targetRole || 'Target Job Description' }),
        r.company ? h('p', { class: 'sub', text: r.company }) : null),
      h('p', { class: 'muted small', text: jdStatus }),
      r.jobSource ? h('p', { class: 'muted small' }, 'Source: ', /^https?:\/\//i.test(r.jobSource)
        ? h('a', { href: r.jobSource, target: '_blank', rel: 'noopener noreferrer', text: r.jobSource })
        : r.jobSource) : null,
      h('div', { class: 'stack' }, h('b', { text: 'Uploaded Job Description (Exact text used)' }),
        h('div', { class: 'jd-raw-box', text: uploadedJd || 'No uploaded job description text found.' })),
      isFree ? h('div', { class: 'kw-lock-card' },
        h('b', { text: 'Extracted JD skills & requirements are locked on Start (Free)' }),
        h('p', { class: 'muted small', text: 'Upgrade to Elevate or Infinite to inspect every extracted keyword and requirement.' }),
        h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => { closeDialog(); openUpgradeDialog('keywords'); } }, icon('i-lock', 'ic'), 'Unlock JD Breakdown')) : null,
      kws.length ? h('div', { class: 'stack' }, h('b', { text: 'JD skills mentioned' }),
        h('div', { class: 'chips' }, kws.map(k => h('span', {
          class: `chip ${k.label === 'Demonstrated' ? 'chip-met' : k.label === 'Mentioned only' ? 'chip-partial' : 'chip-missing'}`,
          text: k.keyword,
        })))) : null,
      reqs.length ? h('div', { class: 'stack' }, h('b', { text: `Key requirements (${reqs.length})` }),
        h('ul', { class: 'lp-steps' }, reqs.map(q => h('li', { text: q.text })))) : null), { wide: true });
  }
  const live = h('button', { id: 'live-score', class: 'tb-score', type: 'button', title: 'Click to view ATS Score & JD Skills', onclick: openScoreBreakdown });
  const atsRefreshBtn = h('button', {
    class: 'btn btn-glass btn-sm ats-recheck-btn',
    type: 'button',
    title: 'Recalculate Dream CV ATS vs Current CV ATS right now',
    onclick: e => recheckAts(e.currentTarget),
  }, '\u21bb');
  const atsGroup = h('div', { class: 'ats-tb-wrap' }, live, atsRefreshBtn);
  const sugCount = h('span', { class: 'cnt tnum', hidden: true });
  const applyAllBtn = h('button', { class: `btn btn-primary btn-sm apply-all-btn ${isFree ? 'is-locked-btn' : ''}`.trim(), type: 'button',
    title: isFree ? 'Locked on Start (Free) — upgrade to apply tailored fixes' : 'Apply all verified suggestions to your Dream CV at once',
    onclick: () => (isFree ? openUpgradeDialog('dream') : addAll()) }, isFree ? icon('i-lock', 'ic') : null, 'Apply all');
  const undoAllBtn = h('button', { class: 'btn btn-quiet-ed btn-sm undo-all-btn', type: 'button',
    title: 'Reset Dream CV back to your base details (Ctrl+Z restores)',
    onclick: () => (isFree ? openUpgradeDialog('dream') : undoAll()) }, 'Undo all');
  const openEdBtn = h('button', { class: `btn btn-quiet-ed btn-sm ro-open-btn ${isFree ? 'is-locked-btn' : ''}`.trim(), type: 'button',
    title: isFree ? 'Locked on Start (Free) — upgrade to unlock Suggestions & Fixes' : 'Open section-wise suggestions & skill tests',
    onclick: () => (isFree ? openUpgradeDialog('dream') : openRolloutAll('sug')) }, icon(isFree ? 'i-lock' : 'i-audit'), 'Suggestions', sugCount);
  const tplSwatch = h('i', { class: 'sw' });
  const tplLabel = h('span', { text: 'Themes' });
  const tplOpenBtn = h('button', { class: 'btn btn-quiet-ed btn-sm theme-open-btn', type: 'button', title: 'Choose a visual resume theme (includes Original)',
    onclick: () => openThemes() }, tplSwatch, tplLabel, isFree ? icon('i-lock', 'ic') : null);
  // Single compact Download dropdown button replacing PDF + Word + Copy + noisy status pills
  const dlMenu = h('div', { class: 'dl-menu', role: 'menu', hidden: true });
  const dlBtn = h('button', { class: 'btn btn-dark-ed btn-sm dl-btn', type: 'button', 'aria-haspopup': 'menu', 'aria-expanded': 'false',
    title: isFree ? 'Upgrade to unlock clean PDF & Word exports' : 'Download as PDF, Word (.docx), or Copy resume text',
    onclick: e => { e.stopPropagation(); const open = dlMenu.hidden; dlMenu.hidden = !open; dlBtn.setAttribute('aria-expanded', String(open)); } },
  icon(isFree ? 'i-lock' : 'i-down'), 'Click download ', h('span', { class: 'dl-caret', 'aria-hidden': 'true', text: '\u25be' }));
  const closeDlMenu = () => { dlMenu.hidden = true; dlBtn.setAttribute('aria-expanded', 'false'); };
  const syncToggleInput = h('input', { type: 'checkbox', checked: syncOn, onchange: e => {
    syncOn = !!e.target.checked;
    localStorage.setItem(SYNC, syncOn ? '1' : '0');
    if (syncOn) { syncFrom?.(left); paintArrows?.(); }
  } });
  fill(dlMenu,
    h('button', { type: 'button', role: 'menuitem', class: 'dl-item', onclick: () => { closeDlMenu(); if (isFree) { openUpgradeDialog('export'); return; } pdf(); } },
      icon('i-down'), h('span', {}, h('b', { text: 'Download PDF (A4)' }), h('small', { text: 'Clean print-ready A4 PDF in active theme' })),
      isFree ? h('span', { class: 'plan-ic-badge is-elevate', title: 'Requires Elevate or Infinite plan', 'aria-label': 'Requires Elevate or Infinite plan' }, icon('i-elevate', 'ic')) : null),
    h('button', { type: 'button', role: 'menuitem', class: 'dl-item', onclick: () => { closeDlMenu(); word(dlBtn); } },
      icon('i-file'), h('span', {}, h('b', { text: 'Download Word (.docx)' }), h('small', { text: 'Editable clean A4 Word file in active theme' })),
      pro ? null : h('span', { class: 'plan-ic-badge is-infinite', title: 'Requires Infinite plan', 'aria-label': 'Requires Infinite plan' }, icon('i-infinite', 'ic'))),
    h('button', { type: 'button', role: 'menuitem', class: 'dl-item', onclick: () => { closeDlMenu(); if (isFree) { openUpgradeDialog('export'); return; } copy(plainText(D(), S.edits.sectionOrder), 'Resume text copied.'); } },
      icon('i-copy'), h('span', {}, h('b', { text: 'Copy resume text' }), h('small', { text: 'Copy formatted plain text to clipboard' })),
      isFree ? h('span', { class: 'plan-ic-badge is-elevate', title: 'Requires Elevate or Infinite plan', 'aria-label': 'Requires Elevate or Infinite plan' }, icon('i-elevate', 'ic')) : null),
    h('label', { class: 'dl-sync-row' }, syncToggleInput, h('span', { text: 'Sync scroll both panels' })));
  const dlWrap = h('div', { class: 'dl-menu-wrap' }, dlBtn, dlMenu);
  const onDocClickDl = e => { if (!dlWrap.isConnected) { document.removeEventListener('click', onDocClickDl); return; } if (!dlWrap.contains(e.target)) closeDlMenu(); };
  document.addEventListener('click', onDocClickDl);
  const toolbar = h('div', { class: 'ed-toolbar studio-bar', role: 'toolbar', 'aria-label': 'CV Studio' },
    h('div', { class: 'tb-group tb-main' }, atsGroup, applyAllBtn,
      h('div', { class: 'tb-secondary' },
        openEdBtn, tplOpenBtn,
        h('button', { class: `btn btn-quiet-ed btn-sm ${!pro ? 'is-locked-btn' : ''}`.trim(), type: 'button', onclick: openProjects }, icon(pro ? 'i-layers' : 'i-lock'), 'Projects'),
        h('button', { class: 'btn btn-quiet-ed btn-sm view-jd-btn', type: 'button', title: 'Inspect the exact uploaded Job Description going into this check', onclick: openJdModal }, icon('i-file'), 'Job Description'),
        h('button', { class: `btn btn-quiet-ed btn-sm ${!pro ? 'is-locked-btn' : ''}`.trim(), type: 'button', onclick: openVersions }, !pro ? icon('i-lock', 'ic') : null, 'Versions'),
        undoAllBtn)),
    h('div', { class: 'tb-group tb-export' }, undoBtn, redoBtn, pill,
      h('button', { class: 'btn btn-glass btn-sm show-left', type: 'button', onclick: () => { S.leftHidden = false; paintPanel(); } }, 'Show Your CV'),
      dlWrap));

  // --- roll-out editor contents: full Editor tabs (Suggestions / Certificates / Skill tests) + contextual focus mode
  const info = h('div', { class: 'ed-info' });
  const MID = [['sug', 'Suggestions'], ['certs', 'Certificates'], ['tests', 'Skill tests']];
  const midTabs = h('div', { class: 'st-tabs', role: 'tablist', 'aria-label': 'Editor' }, MID.map(([k, label]) =>
    h('button', { type: 'button', role: 'tab', class: 'st-tab', 'data-mid': k, onclick: () => { S.midTab = k; paintMid(); } }, label, h('span', { class: 'cnt tnum', hidden: true }))));
  const panes = Object.fromEntries(MID.map(([k]) => [k, h('div', { class: 'st-pane', role: 'tabpanel' })]));
  const side = h('div', { class: 'ed-side ro-all-body' },
    h('div', { class: 'ed-bar' }, h('p', { class: 'muted small ro-bar-note', text: 'Suggestions are ordered by section. Fixed items move down as Done.' }), h('div', { class: 'btns' },
      h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => openThemes() }, 'Themes'),
      h('button', { class: 'btn btn-primary btn-sm', type: 'button', title: 'If you want to apply all suggested changes at once', onclick: () => addAll() }, 'Apply all changes'))),
    info, midTabs, Object.values(panes));
  const roTitle = h('h3', { class: 'ro-title' });
  const roSub = h('p', { class: 'ro-sub muted small' });
  const roHeadTag = h('span', { class: 'ro-tag' });
  const roBody = h('div', { class: 'ro-body' });
  roBody.addEventListener('click', e => {
    const blankEl = e.target.closest?.('mark.blank, .blank');
    if (!blankEl) return;
    e.preventDefault();
    e.stopPropagation();
    const cardElNode = blankEl.closest('[data-key]');
    const cKey = cardElNode?.dataset.key;
    const cardObj = cards.find(c => c.key === cKey);
    const parentBody = blankEl.closest('.swap-new, .swap-same') || blankEl.parentElement;
    const blankIdx = Math.max(0, [...(parentBody?.querySelectorAll('mark.blank, .blank') || [])].indexOf(blankEl));
    if (cardObj) {
      let slot = cardObj.where(D());
      if (!slot) { change(() => { cardObj.add(D()); }); slot = cardObj.where(D()); }
      if (slot) openBlankMetricModal(slot, blankIdx);
    }
  });
  const roFoot = h('div', { class: 'ro-foot' });
  const roPanel = h('aside', { class: 'ro-panel', role: 'dialog', 'aria-modal': 'false', 'aria-label': 'Section editor' },
    h('div', { class: 'ro-head' },
      h('div', { class: 'ro-head-txt' }, h('div', { class: 'ro-head-top' }, roHeadTag, roTitle), roSub),
      h('button', { class: 'btn btn-quiet btn-sm ro-close', type: 'button', 'aria-label': 'Close editor pop-up', onclick: () => closeRollout() }, icon('i-x'))),
    roBody, roFoot);
  const rollout = h('div', { class: 'ro-wrap', hidden: true },
    h('div', { class: 'ro-backdrop', onclick: () => closeRollout() }),
    roPanel);

  // ---------------------------------------------------------------- left: Your CV with red marks — click any line/section to roll out editor
  const orig = renderSheet(R, 'word', new Set(), false, { id: 'orig-sheet' });
  const legend = h('p', { class: 'st-legend' });
  const banner = h('div', { class: 'orig-banner' });
  const jumpBar = h('nav', { class: 'sec-jump-bar', 'aria-label': 'Resume sections' });
  const left = h('section', { class: 'st-col st-orig', 'aria-label': 'Your CV' },
    h('div', { class: 'st-head' }, h('div', {}, h('h3', {}, h('span', { class: 'st-dot red', 'aria-hidden': 'true' }), 'Your CV'), h('small', { class: 'muted', text: 'Click any section to open callout below' })),
      h('span', { class: 'st-actions' }, h('button', { class: 'btn btn-quiet btn-sm hide-left-btn', type: 'button', title: 'Hide this panel', onclick: () => { S.leftHidden = true; paintPanel(); } }, 'Hide'))),
    jumpBar, legend, banner, h('div', { class: 'doc-wrap' }, orig));
  function scrollElToTop(scroller, target) {
    if (!scroller) return;
    if (!target) { scroller.scrollTop = 0; syncFrom?.(scroller); paintArrows?.(); return; }
    const bar = scroller.querySelector('.sec-jump-bar');
    const pad = (bar ? Math.max(38, bar.offsetHeight) : 0) + 12;
    const sr = scroller.getBoundingClientRect();
    const tr = target.getBoundingClientRect();
    const dest = Math.max(0, scroller.scrollTop + (tr.top - sr.top) - pad);
    scroller.scrollTop = dest;
    syncFrom?.(scroller);
    requestAnimationFrame(() => { syncFrom?.(scroller); paintArrows?.(); });
  }
  function paintJumpBar() {
    const d = D();
    const LABELS = { summary: 'Summary', experience: 'Experience', skills: 'Skills', projects: 'Projects', education: 'Education', certifications: 'Certs', achievements: 'Awards' };
    const stdOrder = effectiveOrder(d).filter(k => LABELS[k]);
    const defs = [['title', 'Role'], ...stdOrder.map(k => [k, LABELS[k]])];
    const items = defs.filter(([part]) => part === 'title' || part === 'achievements'
      || !!orig.querySelector(`section.r-sec[data-part="${CSS.escape(part)}"]`));
    const customPills = (d.customSections || []).map((cs, i) => {
      const part = `custom:${i}`;
      return h('button', { type: 'button', class: `sj-pill is-done ${S.activePart === part ? 'is-active' : ''}`.trim(),
        'data-jump': part, title: `Edit ${cs.title || 'custom section'}`,
        onclick: () => {
          S.activePart = part;
          paintJumpBar();
          const target = sheet?.querySelector(`section.r-sec[data-part="${CSS.escape(part)}"]`);
          if (!wide()) { S.panel = 'dream'; paintPanel(); target?.scrollIntoView({ block: 'start' }); }
          else if (target) scrollElToTop(canvas, target);
          editCustomSection(i);
        } }, cs.title || 'Section');
    });
    fill(jumpBar,
      h('button', { type: 'button', class: 'sj-pill sj-top', title: 'Back to top', onclick: () => { left.scrollTop = 0; closeRollout(); syncFrom?.(left); paintArrows?.(); } }, '\u2191 Top'),
      ...items.map(([part, label]) => {
        const done = !isFree && isPartDone(part, d);
        const active = S.activePart === part;
        return h('button', { type: 'button', class: `sj-pill ${done ? 'is-done' : ''} ${active ? 'is-active' : ''}`.trim(),
          'data-jump': part,
          onclick: () => {
            if (isFree) {
              S.activePart = part;
              paintJumpBar();
              const target = part === 'title' ? orig.querySelector('[data-slot="title"]') : orig.querySelector(`[data-part="${CSS.escape(part)}"]`);
              scrollElToTop(left, target);
              return;
            }
            if (part === 'title') {
              linkFrom('orig', 'title');
              openRolloutForSlot('title', orig.querySelector('[data-slot="title"]'));
            } else {
              linkPart(part, 'orig');
              openRolloutForPart(part, orig.querySelector(`[data-part="${CSS.escape(part)}"]`));
            }
          } }, label);
      }),
      ...customPills,
      h('button', { type: 'button', class: 'sj-pill sj-add', title: 'Add a new resume section or custom section', onclick: () => (isFree ? openUpgradeDialog('dream') : openAddSectionModal()) }, isFree ? icon('i-lock', 'ic') : null, '+ Add section'));
  }
  function isPartDone(part, d) {
    if (part === 'details') return !!d.name;
    if (part === 'title') return !!d.title;
    if (part === 'summary') return !!d.summary;
    if (part === 'skills') return !!(d.skills || []).length;
    const g = GROUP_BY_PART[part] || part;
    const no = rejected();
    const pendingInSec = cards.filter(c => c.group === g && !c.idea && !c.secondary && !no.has(c.key) && !c.where(d));
    const key = { experience: 'experience', projects: 'projects', education: 'education', certifications: 'certifications', achievements: 'achievements' }[g];
    return key ? (d[key] || []).length > 0 && pendingInSec.length === 0 : false;
  }
  function paintOrig() {
    orig.querySelectorAll('.weak-tag, .done-diff-tag, .fix-pop-btn, .sec-pop-btn, .sec-done-chip, .sec-refresh-btn, .orig-missing-sec').forEach(x => x.remove());
    orig.querySelectorAll('.weak, .is-done, .is-sec-done').forEach(x => { x.classList.remove('weak', 'is-done', 'is-sec-done'); x.removeAttribute('title'); });
    orig.querySelectorAll('mark.issue').forEach(m => m.replaceWith(...m.childNodes));
    const notes = new Map();
    const note = (slot, text, kind = 'bad') => {
      if (!slot) return;
      if (!notes.has(slot)) notes.set(slot, []);
      if (!notes.get(slot).some(x => x.text === text)) notes.get(slot).push({ text, kind });
    };
    // 1. Flag ALL issues in red on Your CV (Free shows position lines only — zero problem/fix text leaked!)
    const freeIssues = (meta().issues || []).length
      ? meta().issues
      : (r.issues || []).map(x => ({ kind: x.severity === 'high' ? 'unclear' : 'structure', label: 'Locked', quote: x.original || x.quote || '', problem: '', fix: '' }));
    for (const x of freeIssues) {
      if (!x.quote) continue;
      const el = [...orig.querySelectorAll('[data-slot]')].find(e => e.textContent.includes(x.quote));
      if (!el) continue;
      markText(el, x.quote, isFree
        ? { class: `issue k-${x.kind}` }
        : { class: `issue k-${x.kind}`, title: `${x.label}: ${x.problem}` });
      note(el.dataset.slot, isFree ? 'Locked issue'
        : (FIXABLE.has(x.kind) && x.fix ? `${x.label}: ${x.problem} \u2192 write \u201c${x.fix}\u201d` : `${x.label}: ${x.problem}`), x.kind);
    }
    // 2. Point-wise deterministic scan for 'N/A' placeholders, unclear student-company labels, passive openings, missing numbers, & scattered skills
    const changeBySlot = isFree ? {} : Object.fromEntries((meta().changes || []).map(c => [c.slot, c]));
    const bulletFactsBySlot = Object.fromEntries((r.bullets || []).map(b => [b.slot, b]));
    for (const el of orig.querySelectorAll('[data-slot]')) {
      const slot = el.dataset.slot || '';
      const txt = el.textContent.trim();
      if (!txt || slot === 'name') continue;
      if (NA_TOKEN_RE.test(txt) || NA_INLINE_RE.test(txt)) {
        const naMatch = txt.match(/\b(?:N\/A|NA|Nil)\b/i)?.[0] || txt;
        markText(el, naMatch, isFree ? { class: 'issue k-structure' } : { class: 'issue k-structure', title: 'Remove N/A placeholder from resume' });
        note(slot, isFree ? 'Locked issue' : `Placeholder \u201c${naMatch}\u201d \u2014 remove or replace with real info`, 'structure');
      }
      if (/^exp:\d+:company$/.test(slot) && /academic|personal\s+project|self|college\s+project|student/i.test(txt)) {
        markText(el, txt, isFree ? { class: 'issue k-unclear' } : { class: 'issue k-unclear', title: 'List academic/personal work under Projects or as Independent Analyst/Developer' });
        note(slot, isFree ? 'Locked issue' : `Unclear employer \u201c${short(txt, 36)}\u201d \u2014 format cleanly for ATS`, 'unclear');
      }
      if (/^(exp|proj):\d+:b:\d+$/.test(slot)) {
        const bf = bulletFactsBySlot[slot]?.facts;
        const chg = changeBySlot[slot];
        if (PASSIVE_START_RE.test(txt) || bf?.weakStart) {
          note(slot, isFree ? 'Locked issue' : 'Weak opening verb \u2014 start with a decisive action verb & JD skill', 'structure');
        } else if (!/\d/.test(txt) && !bf?.metric) {
          note(slot, isFree ? 'Locked issue' : 'Missing measurable number/result \u2014 add scale, volume, or % impact', 'unclear');
        } else if (!isFree && chg && chg.after && chg.after !== txt) {
          note(slot, `Stronger JD-aligned rewrite ready (${short(chg.reason || 'sharper phrasing', 52)})`, 'structure');
        }
      }
    }
    if ((R.skills || []).length > 4 && (isFree || (meta().skills || []).length) && !notes.has('skill:0')) {
      note('skill:0', isFree ? 'Locked issue' : `${R.skills.length} scattered skill groups \u2014 reorganize & prioritize JD tools first`, 'structure');
    }
    if (R.summary && !isFree && meta().summary && meta().summary !== R.summary && !notes.has('summary')) {
      note('summary', 'Generic summary \u2014 tailor directly to target JD role & top tools', 'weak_summary');
    }
    (R.education || []).forEach((edu, idx) => {
      const slot = `edu:${idx}:degree`;
      const fmt = formatEduEntry(edu);
      if (!cleanNa(edu.dates)) {
        note(slot, isFree ? 'Locked issue' : 'Missing graduation/study year \u2014 add dates for ATS timeline verification', 'structure');
      } else if (!cleanNa(edu.school) && fmt.school) {
        note(slot, isFree ? 'Locked issue' : 'Degree and institution combined \u2014 separate onto structured lines for ATS', 'structure');
      } else if ((fmt.degree !== cleanNa(edu.degree) || fmt.school !== cleanNa(edu.school)) && !notes.has(slot)) {
        note(slot, isFree ? 'Locked issue' : 'Format education with full degree title & clean institution line for ATS', 'structure');
      }
    });
    slotNotes = notes;
    const d = D();
    const dreamSkillSet = new Set((d.skills || []).flatMap(g => g.items || []).map(norm));
    const isSlotDone = slot => {
      if (/^exp:\d+:(location|company|dates|role)$/.test(slot)) {
        const idx = Number(slot.split(':')[1]), field = slot.split(':')[2];
        const origJob = R.experience?.[idx];
        const dreamJob = (d.experience || []).find(x => sameJob(x, origJob) || norm(x.role) === norm(origJob?.role));
        if (!dreamJob) return false;
        return !NA_TOKEN_RE.test(dreamJob[field] || '') && (field !== 'location' || dreamJob.location !== origJob?.location);
      }
      if (/^edu:\d+:\w+$/.test(slot)) {
        const idx = Number(slot.split(':')[1]);
        const origEdu = R.education?.[idx];
        return (d.education || []).some(x => sameEdu(x, origEdu));
      }
      if (slot === 'contact') return (d.contact || []).length > 0 && !(d.contact || []).some(c => NA_TOKEN_RE.test(c));
      const m = /^(exp|proj):(\d+):b:(\d+)$/.exec(slot);
      const list = m ? cards.filter(c => c.key === slot) : cardsForSlot(slot);
      if (list.some(c => stateOf(c, d) === 'accepted')) return true;
      const p = partOf(slot);
      if (p && isPartDone(p, d)) return true;
      const issList = (meta().issues || []).filter(x => x.quote && orig.querySelector(`[data-slot="${CSS.escape(slot)}"]`)?.textContent?.includes(x.quote));
      if (issList.length && issList.every(x => x.kind === 'missing_skill' && dreamSkillSet.has(norm(x.quote)))) return true;
      return false;
    };
    S.openIssuesParts ||= new Set();
    S.openIssueSlots ||= new Set();
    const issueCountByPart = new Map();
    let n = 0;
    for (const [slot, list] of notes) {
      const el = orig.querySelector(`[data-slot="${CSS.escape(slot)}"]`);
      if (!el) continue;
      n++;
      const p = partOf(slot) || 'details';
      issueCountByPart.set(p, (issueCountByPart.get(p) || 0) + 1);
      const done = !isFree && isSlotDone(slot);
      const showDetail = !isFree && (S.openIssuesParts.has(p) || S.openIssueSlots.has(slot));
      const target = el.closest('li') || el.closest('.r-sub') || el.closest('.r-skill') || el.closest('p') || el;
      target.classList.add('weak');
      target.classList.toggle('is-done', done);
      target.classList.toggle('show-issue', showDetail);
      target.dataset.issueSlot = slot;
      if (!isFree) target.title = list.map(x => x.text).join('\n');
      if (showDetail) {
        target.append(
          h('span', { class: 'weak-tag', text: `Issue: ${short(list[0].text, 68)}${list.length > 1 ? ` (+${list.length - 1})` : ''}` }),
          done ? h('span', { class: 'done-diff-tag', text: '\u2713 Fixed in Dream CV' }) : null,
          h('button', {
            class: `fix-pop-btn ${done ? 'is-done' : ''}`.trim(),
            type: 'button',
            'aria-label': done ? 'Inspect fixed issue' : 'Fix this issue',
            onclick: e => {
              e.stopPropagation();
              if (/^exp:\d+:location$/.test(slot) && NA_TOKEN_RE.test(el.textContent.trim())) {
                const idx = Number(slot.split(':')[1]);
                change(() => {
                  const k = ensure(D().experience, R.experience, sameJob, idx, jobOf);
                  D().experience[k].location = '';
                });
                toast('Removed \u201cN/A\u201d location in Dream CV.');
                return;
              }
              linkFrom('orig', slot);
              openRolloutForSlot(slot, target);
            },
          }, done ? 'View fix \u25be' : 'Fix \u25be'));
      }
    }
    const origBody = orig.querySelector('.r-main') || orig.querySelector('.r-body') || orig;
    const missingChecks = [
      [!R.summary, 'summary', 'Summary', 'No summary in your uploaded CV.', () => !!d.summary, 'Add summary \u25be'],
      [!(R.skills || []).length, 'skills', 'Skills', 'No skills section in your uploaded CV.', () => !!(d.skills || []).length, 'Skills for Learning \u25be'],
      [!(R.projects || []).length, 'projects', 'Projects', 'No projects in your uploaded CV.', () => !!(d.projects || []).length, 'View JD ideas \u25be'],
      [!(R.achievements || []).length, 'achievements', 'Achievements', 'Optional: highlight awards, hackathons, rankings, or key wins.', () => !!(d.achievements || []).length, '\u2726 Add optional achievement'],
    ];
    const missingEls = [];
    for (const [isMissing, part, heading, msg, isFixedFn, btnTxt] of missingChecks) {
      if (!isMissing) continue;
      const done = !isFree && isFixedFn();
      const box = h('section', { class: `r-sec orig-missing-sec ${done ? 'is-done is-sec-done' : ''}`.trim(), 'data-part': part },
        h('h2', {}, heading, done ? h('span', { class: 'sec-done-chip' }, '\u2713 Done') : null),
        h('p', { class: 'orig-missing-line' },
          h('span', { class: 'orig-missing-msg', text: isFree ? 'Section improvement locked on Start (Free).' : done ? `Added to Dream CV (${msg.replace(/\.$/, '')})` : msg }),
          h('button', { class: isFree ? 'sec-pop-btn is-locked' : (part === 'achievements' && !done ? 'ach-prompt-btn' : done ? 'sec-pop-btn' : 'fix-pop-btn'), type: 'button',
            onclick: e => { e.stopPropagation(); if (isFree) { openUpgradeDialog('dream'); return; } if (part === 'achievements' && !done) addAchievement(); else { linkPart(part, 'orig'); openRolloutForPart(part, box); } } },
          isFree ? [icon('i-lock', 'ic'), ' Unlock fix'] : (done ? 'Edit \u25be' : btnTxt))));
      missingEls.push(box);
    }
    if (missingEls.length) origBody.prepend(...missingEls);
    const PART_ORDER = atsOrder('word');
    const orderRank = el => {
      const idx = PART_ORDER.indexOf(el.dataset?.part || '');
      return idx < 0 ? 999 : idx;
    };
    const origSecs = [...origBody.querySelectorAll(':scope > section.r-sec')];
    origSecs.sort((a, b) => orderRank(a) - orderRank(b));
    for (const sEl of origSecs) origBody.append(sEl);
    for (const sec of orig.querySelectorAll('section.r-sec[data-part]:not(.orig-missing-sec)')) {
      if (sec.closest('.ro-panel')) continue;
      const part = sec.dataset.part, h2 = sec.querySelector('h2'), secDone = !isFree && isPartDone(part, d);
      sec.classList.toggle('is-sec-done', secDone);
      if (h2) {
        h2.append(h('button', {
          class: `sec-pop-btn ${isFree ? 'is-locked' : ''}`.trim(),
          type: 'button',
          onclick: e => { e.stopPropagation(); if (isFree) { openUpgradeDialog('dream'); return; } linkPart(part, 'orig'); openRolloutForPart(part, sec); },
        }, isFree ? [icon('i-lock', 'ic'), ' Unlock fixes'] : (secDone ? 'Edit \u25be' : part === 'experience' ? 'Manage \u25be' : part === 'skills' ? 'Skills & Learning \u25be' : 'Suggestions \u25be')));
        if ((part === 'summary' || part === 'experience') && !isFree) {
          h2.append(h('button', { class: `sec-pop-btn sec-refresh-btn ${!pro ? 'is-locked' : ''}`.trim(), type: 'button',
            title: !pro ? 'Infinite feature — refresh wording' : (part === 'summary' ? 'Generate a fresh 1-2 line summary' : 'Generate alternative wording for Experience'),
            onclick: e => { e.stopPropagation(); refreshPart(part, e.currentTarget); } }, !pro ? [icon('i-lock', 'ic'), ' \u21bb Refresh'] : '\u21bb Refresh'));
        }
        const secIssCount = issueCountByPart.get(part) || 0;
        if (secIssCount > 0) {
          const isOpen = !isFree && S.openIssuesParts.has(part);
          h2.append(h('button', {
            class: `sec-pop-btn sec-issues-btn ${isOpen ? 'is-open' : ''} ${isFree ? 'is-locked' : ''}`.trim(),
            type: 'button',
            'aria-pressed': String(isOpen),
            title: isFree ? 'Upgrade to inspect detected issues in this section' : (isOpen ? 'Hide inline issue details for this section' : 'Show detected issues in this section'),
            onclick: e => {
              e.stopPropagation();
              if (isFree) { openUpgradeDialog('issue'); return; }
              if (S.openIssuesParts.has(part)) S.openIssuesParts.delete(part);
              else S.openIssuesParts.add(part);
              paintOrig();
            },
          }, isFree ? [icon('i-lock', 'ic'), ` Issues (${secIssCount})`] : (isOpen ? `Hide issues (${secIssCount})` : `Issues (${secIssCount})`)));
        }
        if (secDone) h2.append(h('span', { class: 'sec-done-chip' }, '\u2713 Done'));
      }
    }
    const titleEl = orig.querySelector('[data-slot="title"]');
    if (titleEl && !titleEl.parentElement.querySelector('.sec-pop-btn')) {
      const roleDone = !isFree && isPartDone('title', d);
      titleEl.parentElement.classList.toggle('is-done', roleDone);
      // titleEl.after inserts before previous siblings, so add Done first then Role options to put Role options left & Done rightmost
      if (roleDone) titleEl.after(h('span', { class: 'sec-done-chip' }, '\u2713 Done'));
      titleEl.after(h('button', { class: `sec-pop-btn ${isFree ? 'is-locked' : ''}`.trim(), type: 'button',
        onclick: e => { e.stopPropagation(); if (isFree) { openUpgradeDialog('dream'); return; } linkFrom('orig', 'title'); openRolloutForSlot('title', titleEl); } },
      isFree ? [icon('i-lock', 'ic'), ' Role options'] : 'Role options \u25be'));
    }
    const detIssCount = issueCountByPart.get('details') || 0;
    const headBox = orig.querySelector('.r-head, .r-side');
    if (detIssCount > 0 && headBox && !headBox.querySelector('.sec-issues-btn')) {
      const isOpen = !isFree && S.openIssuesParts.has('details');
      headBox.append(h('button', {
        class: `sec-pop-btn sec-issues-btn ${isOpen ? 'is-open' : ''} ${isFree ? 'is-locked' : ''}`.trim(),
        type: 'button',
        onclick: e => {
          e.stopPropagation();
          if (isFree) { openUpgradeDialog('issue'); return; }
          if (S.openIssuesParts.has('details')) S.openIssuesParts.delete('details');
          else S.openIssuesParts.add('details');
          paintOrig();
        },
      }, isFree ? [icon('i-lock', 'ic'), ` Issues (${detIssCount})`] : (isOpen ? `Hide contact issues (${detIssCount})` : `Issues (${detIssCount})`)));
    }
    fill(banner, null);
    fill(legend, !isFree && !meta().issues ? 'Scanning your resume\u2026'
      : isFree
        ? `${n} flagged line${n === 1 ? '' : 's'} outlined in red \u00b7 Upgrade to inspect exact issues & unlock your Dream CV.`
        : n ? `${n} flagged line${n === 1 ? '' : 's'} outlined in red \u00b7 click Issues next to Manage/Refresh or click any red line to view details.` : 'Click any section or line to edit.');
    paintJumpBar();
    requestAnimationFrame(() => paintArrows?.());
  }
  tagParts(orig);
  orig.addEventListener('click', e => {
    if (e.target.closest?.('.ro-panel')) return;
    if (isFree) {
      openUpgradeDialog(e.target.closest?.('.weak, mark.issue') ? 'issue' : 'dream');
      return;
    }
    const weakEl = e.target.closest?.('.weak[data-issue-slot]');
    if (weakEl && weakEl.dataset.issueSlot && !S.openIssueSlots?.has(weakEl.dataset.issueSlot)) {
      S.openIssueSlots ||= new Set();
      S.openIssueSlots.add(weakEl.dataset.issueSlot);
      paintOrig();
    }
    const el = e.target.closest?.('[data-slot]');
    if (el) {
      linkFrom('orig', el.dataset.slot);
      openRolloutForSlot(el.dataset.slot, e.target.closest('.weak') || el);
      return;
    }
    const partEl2 = e.target.closest?.('[data-part]');
    const part = partEl2?.dataset.part;
    if (part) {
      linkPart(part, 'orig');
      openRolloutForPart(part, partEl2);
    }
  });

  // ---------------------------------------------------------------- right: the Dream CV (50% right), name + structure ready, live updated
  const zoomBox = h('div', { class: 'zoom-wrap' });
  const zoomBtn = h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => { S.zoom = S.zoom === 'fit' ? 1 : 'fit'; applyZoom(); } });
  const canvas = h('section', { class: 'st-col st-dream ed-canvas', 'aria-label': 'Dream CV' },
    h('div', { class: 'st-head' }, h('div', {}, h('h3', {}, h('span', { class: 'st-dot green', 'aria-hidden': 'true' }), 'Dream CV'), h('small', { class: 'muted', text: 'Updates live \u00b7 click any line to edit directly' })),
      h('span', { class: 'st-actions' }, zoomBtn, h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: fullSize }, icon('i-scan'), 'Full size'))),
    zoomBox);
  function applyZoom() {
    const w = zoomBox.clientWidth - 26;
    zoomBox.style.setProperty('--z', String(S.zoom === 'fit' ? (w > 0 ? Math.min(1, w / 800) : 1) : 1));
    zoomBox.classList.toggle('is-full', S.zoom !== 'fit');
    zoomBtn.textContent = S.zoom === 'fit' ? '100%' : 'Fit';
    zoomBtn.title = S.zoom === 'fit' ? 'Show the page at full size' : 'Fit the page to this panel';
  }
  new ResizeObserver(applyZoom).observe(zoomBox);
  function fullSize() {
    if (!sheet) return;
    const copyOf = sheet.cloneNode(true);
    copyOf.removeAttribute('id');
    copyOf.querySelectorAll('[contenteditable]').forEach(x => x.removeAttribute('contenteditable'));
    copyOf.querySelectorAll('.no-print').forEach(x => x.remove());
    copyOf.querySelectorAll('.chg, .spot-green, .part-green, .in-view').forEach(x => x.classList.remove('chg', 'spot-green', 'part-green', 'in-view'));
    const dlg = openDialog(h('div', {}, h('h2', { text: 'Your Dream CV' }), h('p', { class: 'sub', text: 'Full size, as it will print. Close this to keep editing.' }), copyOf), { wide: true, onClose: () => dlg.classList.remove('full-cv') });
    dlg.classList.add('full-cv');
  }
  function focusLine(el) {
    if (!el) return;
    if (!wide()) { S.panel = 'dream'; paintPanel(); }
    el.focus();
    const sel = getSelection(), range = document.createRange();
    range.selectNodeContents(el);
    if (!/^\[.*\]$/.test(el.textContent.trim())) range.collapse(false);   // a blank like [Describe ...] is selected so you can type over it
    sel.removeAllRanges(); sel.addRange(range);
    if (wide()) scrollWithin(canvas, el); else el.scrollIntoView({ block: 'center' });
  }
  const focusSlot = slot => focusLine(sheet?.querySelector(`[data-slot="${CSS.escape(slot)}"]`));
  const tool = (label, fn, title) => h('button', { class: 'sec-btn', type: 'button', title: title || label, onclick: e => { e.preventDefault(); e.stopPropagation(); fn(e.currentTarget); } }, label);

  function paintSheet() {
    if (isFree) {
      const ghostDoc = {
        ...blankDoc(),
        name: R.name || 'Candidate Name',
        title: r.targetRole || 'Tailored Target Role',
        contact: (R.contact || []).slice(0, 3),
        summary: 'Tailored JD-aligned executive summary and keyword positioning.',
        skills: [{ category: 'Matched Skills', items: ['Unlocked with Elevate', 'Full Keyword Map'] }],
        experience: [{ role: 'Tailored Experience Rewrites', company: 'Dream CV Studio', dates: 'Instant Fix', bullets: ['Rewritten role highlights matched directly to your target JD requirements.'] }],
      };
      const blurredSheet = renderSheet(ghostDoc, 'aurora', new Set(), false, { id: '' });
      blurredSheet.classList.add('is-dream');
      sheet = blurredSheet;
      const overlay = h('div', { class: 'dream-lock-overlay' },
        h('div', { class: 'dream-lock-card' },
          h('span', { class: 'pq-pill', text: 'Start Plan · Free Preview' }),
          h('span', { class: 'dream-lock-ic', 'aria-hidden': 'true' }, icon('i-lock', 'ic-lg')),
          h('h3', { text: 'Dream CV & Fixes Are Locked' }),
          h('p', { class: 'muted', text: 'Your Current CV ATS score and red issue locations are visible on the left. Upgrade to unlock issue descriptions, JD keywords, interactive Dream CV editing, and exports.' }),
          h('div', { class: 'btns' },
            h('button', { class: 'btn btn-primary', type: 'button', onclick: () => openUpgradeDialog('dream') }, 'Unlock Dream CV'),
            h('a', { class: 'btn btn-glass', href: '#/pricing' }, 'Compare plans'))));
      fill(zoomBox, h('div', { class: 'dream-lock-wrap' },
        h('div', { class: 'dream-lock-stage', 'aria-hidden': 'true' }, blurredSheet),
        overlay));
      applyZoom();
      return;
    }
    const d = D();
    const added = new Set(cards.map(c => c.where(d)).filter(Boolean));
    const top = canvas.scrollTop;
    const next = renderSheet(d, S.edits.template, added, true);
    next.classList.add('is-dream');
    if (!d.title) {
      const head = next.querySelector('.r-head, .r-side');
      const rolePick = h('button', { class: 'role-pick-btn no-print', type: 'button', 'data-part': 'title',
        onclick: () => openRolloutForPart('title') }, '+ Choose target role for this CV');
      const h1 = head?.querySelector('h1');
      if (h1) h1.after(rolePick); else head?.prepend(rolePick);
    }
    bindEditing(next, commitLine, msg => toast(msg, true), { mayBeEmpty: DREAM_EMPTY });
    next.addEventListener('focusin', e => { const el = e.target.closest?.('[data-slot]'); if (el) linkFrom('dream', el.dataset.slot); });
    addTools(next, d);
    // Respect user's Drag-and-Drop custom sectionOrder on Dream CV
    const sideCol = next.querySelector('.r-side');
    const mainBody = next.querySelector('.r-main') || next.querySelector('.r-body') || next;
    const SLATE_SIDE = new Set(['skills', 'education', 'certifications']);
    const CANON_ORDER = effectiveOrder(d);
    tagParts(next);
    for (const k of atsOrder(S.edits.template)) {
      const empty = k === 'summary' ? !d.summary : !(d[k] || []).length;
      if (!empty) continue;
      const own = k === 'certifications' ? addCertificate : k === 'achievements' ? addAchievement : () => typeOwn(k);
      const targetCol = (sideCol && SLATE_SIDE.has(k)) ? sideCol : mainBody;
      if (k === 'achievements') {
        targetCol.append(h('section', { class: 'r-sec empty-sec no-print', 'data-part': k }, h('h2', { text: NAMES[k] }),
          h('p', { class: 'empty-hint' },
            h('button', { class: 'ach-prompt-btn', type: 'button', onclick: addAchievement }, '\u2726 Add optional achievement'))));
      } else {
        targetCol.append(h('section', { class: 'r-sec empty-sec no-print', 'data-part': k }, h('h2', { text: NAMES[k] }),
          h('p', { class: 'empty-hint' }, h('button', { class: 'linkish', type: 'button', onclick: () => jumpGroup(k) }, k === 'skills' ? 'Skills & Learning Path' : 'Add from suggestions'),
            ' \u00b7 ', h('button', { class: 'linkish', type: 'button', onclick: own }, 'Type it yourself'))));
      }
    }
    const orderRank = part => {
      if (!part) return 9999;
      const i = CANON_ORDER.indexOf(part);
      return i < 0 ? 9999 : i;
    };
    const sortSecs = container => {
      if (!container) return;
      const list = [...container.querySelectorAll(':scope > section.r-sec')];
      list.sort((a, b) => orderRank(a.dataset?.part) - orderRank(b.dataset?.part));
      for (const sEl of list) container.append(sEl);
    };
    sortSecs(mainBody);
    sortSecs(sideCol);
    // Attach Drag-and-Drop + Up/Down controls to every Dream CV section (including empty placeholder sections)
    let draggedPart = null;
    const allDreamSecs = [...next.querySelectorAll('section.r-sec[data-part]')];
    allDreamSecs.forEach(secEl => {
      const part = secEl.dataset.part;
      if (!part) return;
      let toolsBar = secEl.querySelector(':scope > .sec-tools');
      if (!toolsBar) {
        toolsBar = h('div', { class: 'sec-tools no-print' });
        secEl.prepend(toolsBar);
      }
      const dragChip = h('span', {
        class: 'sec-btn sec-drag-handle',
        title: 'Drag this section up or down to reorder your Dream CV',
        'aria-label': 'Drag section to reorder',
        onpointerdown: () => { secEl.draggable = true; },
      }, '\u22ee\u22ee Drag');
      const upBtn = tool('\u2191', () => nudgeSection(part, -1), 'Move section up');
      const downBtn = tool('\u2193', () => nudgeSection(part, 1), 'Move section down');
      toolsBar.prepend(dragChip, upBtn, downBtn);

      secEl.addEventListener('dragstart', ev => {
        if (!secEl.draggable) { ev.preventDefault(); return; }
        draggedPart = part;
        secEl.classList.add('is-dragging');
        if (ev.dataTransfer) {
          ev.dataTransfer.effectAllowed = 'move';
          ev.dataTransfer.setData('text/plain', part);
        }
      });
      secEl.addEventListener('dragend', () => {
        secEl.draggable = false;
        draggedPart = null;
        allDreamSecs.forEach(s2 => s2.classList.remove('is-dragging', 'drop-above', 'drop-below'));
      });
      secEl.addEventListener('dragover', ev => {
        if (!draggedPart || draggedPart === part) return;
        ev.preventDefault();
        const rect = secEl.getBoundingClientRect();
        const after = ev.clientY > rect.top + rect.height / 2;
        secEl.classList.toggle('drop-above', !after);
        secEl.classList.toggle('drop-below', after);
      });
      secEl.addEventListener('dragleave', () => {
        secEl.classList.remove('drop-above', 'drop-below');
      });
      secEl.addEventListener('drop', ev => {
        if (!draggedPart || draggedPart === part) return;
        ev.preventDefault();
        const rect = secEl.getBoundingClientRect();
        const after = ev.clientY > rect.top + rect.height / 2;
        const src = draggedPart;
        draggedPart = null;
        allDreamSecs.forEach(s2 => s2.classList.remove('is-dragging', 'drop-above', 'drop-below'));
        moveSection(src, part, after);
        toast(`Moved ${NAMES[src] || 'section'} ${after ? 'below' : 'above'} ${NAMES[part] || 'section'}.`);
      });
    });
    // Attach optional verification/Drive URL links right beside matching Dream CV certifications
    for (const cEl of next.querySelectorAll('[data-slot^="cert:"]')) {
      const certText = cEl.textContent.trim();
      const url = S.edits.certLinks?.[certText];
      if (url && /^https?:\/\//i.test(url)) {
        cEl.after(h('span', { class: 'r-cert-proof' }, ' ', h('a', { href: url, target: '_blank', rel: 'noopener noreferrer', text: '[Certificate link \u2197]' })));
      }
    }
    // Mark Done-mapped sections in Dream CV so the green dotted arrow locates them clearly
    const dreamRoleEl = next.querySelector('.r-title');
    if (dreamRoleEl) dreamRoleEl.classList.toggle('is-done-mapped', isPartDone('title', d));
    for (const sec of next.querySelectorAll('section.r-sec[data-part]')) {
      const part = sec.dataset.part;
      sec.classList.toggle('is-done-mapped', !sec.classList.contains('empty-sec') && isPartDone(part, d));
    }
    next.addEventListener('mousedown', e => {
      const targetEl = e.target?.nodeType === 3 ? e.target.parentElement : e.target;
      if (targetEl?.closest?.('mark.blank, .blank')) e.preventDefault();
    }, true);
    next.addEventListener('click', e => {
      const targetEl = e.target?.nodeType === 3 ? e.target.parentElement : e.target;
      const blankEl = targetEl?.closest?.('mark.blank, .blank');
      if (blankEl) {
        e.preventDefault();
        e.stopPropagation();
        const slotEl = blankEl.closest('[data-slot]');
        if (slotEl) {
          const allBlanks = [...slotEl.querySelectorAll('mark.blank, .blank')];
          openBlankMetricModal(slotEl.dataset.slot, Math.max(0, allBlanks.indexOf(blankEl)));
        }
        return;
      }
      if (e.target.closest?.('[data-slot], button, a')) return;
      const part = e.target.closest?.('[data-part]')?.dataset.part;
      if (part) linkPart(part, 'dream');
    });
    sheet = next;
    fill(zoomBox, sheet);
    applyZoom();
    canvas.scrollTop = top;
    requestAnimationFrame(() => paintArrows?.());
  }
  function commitLine(slot, text) {
    const gone = !text;
    change(() => {
      const ok = gone ? deleteSlot(D(), slot) : setSlot(D(), slot, text);
      if (ok && partOf(slot) === 'education') S.edits.eduAccepted = (D().education || []).length > 0;
      return ok;
    }, { sheet: gone });
    if (gone) toast('Line removed. Press Undo to bring it back.');
  }
  function typeOwn(k) {
    const d = D();
    let slot = null;
    change(() => {
      if (k === 'summary') { d.summary = '[Write 2 or 3 sentences about you for this job]'; slot = 'summary'; }
      else if (k === 'skills') { d.skills.push({ category: 'Skills', items: ['[Your skill]'] }); slot = `skill:${d.skills.length - 1}`; }
      else if (k === 'experience') { d.experience.push({ role: '[Job title]', company: '[Company]', location: '', dates: '[Dates]', bullets: [NEW_LINE] }); slot = `exp:${d.experience.length - 1}:role`; }
      else if (k === 'projects') { d.projects.push({ name: '[Project name]', tech: '', bullets: [NEW_LINE] }); slot = `proj:${d.projects.length - 1}:name`; }
      else if (k === 'education') { d.education.push({ degree: '[Degree]', school: '[College]', dates: '', details: '' }); S.edits.eduAccepted = true; slot = `edu:${d.education.length - 1}:degree`; }
      else return false;
      return true;
    });
    if (k === 'certifications') { addCertificate(); return; }
    if (slot) focusSlot(slot);
  }
  function addTools(sh, d) {
    const head = sh.querySelector('.r-head, .r-side');
    head?.prepend(h('div', { class: 'sec-tools no-print' }, tool('+ Contact', addContact, 'Add a phone, email or link'),
      tool('Suggestions', () => jumpGroup('details'), 'Your details and job title')));
    for (const sec of sh.querySelectorAll('section.r-sec')) {
      const first = sec.querySelector('[data-slot]');
      if (!first) continue;
      const slot = first.dataset.slot, kind = slot.split(':')[0];
      const tools = h('div', { class: 'sec-tools no-print' }, tool('Edit', () => focusLine(first), 'Edit this section'));
      const group = { summary: 'summary', skill: 'skills', exp: 'experience', proj: 'projects', edu: 'education', cert: 'certifications', ach: 'achievements' }[slot === 'summary' ? 'summary' : kind];
      if (group) tools.append(tool(group === 'skills' ? 'Skills & Learning' : 'Manage', () => jumpGroup(group), 'Manage this section'));
      if (kind === 'cert') tools.append(tool('+ Add', addCertificate));
      if (kind === 'ach') tools.append(tool('+ Add', addAchievement));
      if (kind === 'exp') tools.append(tool('+ Job', () => typeOwn('experience')));
      if (kind === 'proj') tools.append(tool('+ Project', () => typeOwn('projects')));
      if (kind === 'edu') tools.append(tool('+ Degree', () => typeOwn('education')));
      if (kind === 'custom') {
        const cIdx = Number(slot.split(':')[1]);
        tools.append(tool('+ Line', () => editCustomSection(cIdx)),
          tool('Delete section', () => {
            change(() => { D().customSections.splice(cIdx, 1); });
            toast('Custom section removed. Undo restores it.');
          }));
      }
      sec.prepend(tools);
    }
    for (const sec of ['exp', 'proj']) {
      const items = sec === 'exp' ? d.experience : d.projects;
      (items || []).forEach((it, i) => {
        const box = sh.querySelector(`[data-slot="${sec}:${i}:${sec === 'exp' ? 'role' : 'name'}"]`)?.closest('.r-item');
        if (!box) return;
        const bar = h('div', { class: 'btns no-print' },
          h('button', { class: 'add-line no-print', type: 'button', onclick: () => {
            change(() => { items[i].bullets = [...(items[i].bullets || []), NEW_LINE]; });
            focusSlot(`${sec}:${i}:b:${items[i].bullets.length - 1}`);
          } }, '+ Add a line'),
          sec === 'proj' ? h('button', { class: 'add-line no-print', type: 'button', onclick: () => editProjectLink(i) }, it.link ? 'Edit GitHub / Live link' : '+ GitHub / Live link (optional)') : null);
        box.append(bar);
      });
    }
  }

  // ---------------------------------------------------------------- the suggestions (each one is a card with an arrow)
  const ensure = (list, origList, same, i, make) => {
    let k = list.findIndex(x => same(x, origList[i]));
    if (k < 0) {
      list.push(make(origList[i]));
      const rank = x => { const j = origList.findIndex(o => same(x, o)); return j < 0 ? 1e9 : j; };
      const sorted = list.map((x, n) => [x, n]).sort((a, b) => rank(a[0]) - rank(b[0]) || a[1] - b[1]).map(p => p[0]);
      list.splice(0, list.length, ...sorted);
      k = list.findIndex(x => same(x, origList[i]));
    }
    return k;
  };
  const jobOf = o => ({ role: cleanNa(o.role), company: cleanNa(o.company), location: cleanNa(o.location), dates: cleanNa(o.dates), bullets: [] });
  const projOf = o => ({ name: cleanNa(o.name), tech: cleanNa(o.tech), bullets: [] });
  function buildCards() {
    const m = meta(), out = [];
    const changeMap = Object.fromEntries((m.changes || []).map(c => [c.slot, c]));
    const improved = Object.fromEntries((m.changes || []).map(c => [c.slot, c.after]));
    const strongSlots = new Set(m.alreadyStrong || []);
    // one central record: every recommendation has an id, and an id is suggested only once across all categories
    const seen = new Set();
    const once = id => { const k = norm(id); if (!k || seen.has(k)) return false; seen.add(k); return true; };
    const card = c => out.push(c);
    // your details (strips N/A tokens automatically)
    const cleanContacts = (R.contact || []).map(cleanNa).filter(Boolean);
    if (R.name || cleanContacts.length) card({ group: 'details', key: 'details', origSlot: 'name', label: 'From your CV',
      body: () => [h('b', { text: cleanNa(R.name) || '' }), h('p', { class: 'muted small', text: cleanContacts.join(' \u00b7 ') })],
      where: d => (d.name ? 'name' : null), add: d => { d.name = cleanNa(R.name) || d.name; d.contact = [...new Set([...(d.contact || []).map(cleanNa), ...cleanContacts])].filter(Boolean); }, remove: d => { d.name = ''; d.contact = []; } });
    // recommended roles: the top 3 from the CV, each once
    const roles = (m.roles || []).length ? m.roles : (m.titleOptions || []).map(t => ({ title: t, reason: '' }));
    for (const ro of roles.slice(0, 3)) {
      if (!once(`role:${ro.title}`)) continue;
      card({ group: 'roles', key: `title:${ro.title}`, origSlot: 'title', label: 'Recommended role',
        body: () => [h('div', { class: 'swap-new role-title' }, h('span', { text: ro.title })), ro.reason ? h('p', { class: 'muted small', text: ro.reason }) : null],
        where: d => (norm(d.title) === norm(ro.title) ? 'title' : null), add: d => { d.title = ro.title; }, remove: d => { d.title = ''; } });
    }
    // summary: strictly ONE refreshable summary card (never 2 stacked)
    const sumText = fixSummaryGrammar(m.summary || R.summary);
    const sumIsNew = !!m.summary && sumText !== R.summary;
    if (sumText && once(`summary:${sumText}`)) card({ group: 'summary', key: 'summary:one', origSlot: 'summary', label: sumIsNew ? 'Tailored summary' : 'Your summary',
      body: () => [h('div', { class: sumIsNew ? 'swap-new' : 'swap-same' }, h('span', { text: sumText }))],
      where: d => (d.summary === sumText ? 'summary' : null), add: d => { d.summary = sumText; }, remove: d => { d.summary = ''; } });
    // skills: Dream CV ONLY takes skills actually verified in the candidate's uploaded resume (never invented / unverified JD gaps)
    const resumeProofCorpus = norm([
      R.title || '', R.summary || '', ...(R.certifications || []),
      ...(R.skills || []).flatMap(g => g.items || []),
      ...(R.experience || []).flatMap(e => [e.role || '', ...(e.bullets || [])]),
      ...(R.projects || []).flatMap(p => [p.name || '', p.tech || '', ...(p.bullets || [])]),
    ].join(' '));
    const provedSet = new Set([
      ...(R.skills || []).flatMap(g => g.items || []).map(norm),
      ...(S.edits.extraSkills || []).map(norm),
    ]);
    const isVerifiedResumeSkill = sk => {
      const k = norm(sk);
      if (!k || NA_TOKEN_RE.test(sk)) return false;
      if (provedSet.has(k)) return true;
      const esc = k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      if (new RegExp(`(?:^|\\W)${esc}(?:$|\\W)`).test(resumeProofCorpus)) return true;
      const toks = k.split(/\s+/).filter(w => w.length >= 2 && !['and', 'with', 'for', 'the', 'tools', 'tool'].includes(w));
      return toks.length > 0 && toks.every(t => resumeProofCorpus.includes(t));
    };
    const hasAiSkillGroups = (m.skills || []).length > 0;
    const rawSkillGroups = hasAiSkillGroups ? m.skills : (R.skills || []);
    rawSkillGroups.forEach((g, gi) => {
      const items = (g.items || []).filter(it => isVerifiedResumeSkill(it) && once(`skill:${it}`));
      if (!items.length) return;
      card({ group: 'skills', key: `skills:${gi}:${g.category}`, origSlot: 'skill:0', label: g.category,
        sub: hasAiSkillGroups ? 'JD-aligned & prioritized from your CV' : 'Matched from your CV',
        body: () => [h('div', { class: 'chips' }, items.map(x => h('span', { class: 'chip chip-plain', text: x })))],
        where: d => { const k = (d.skills || []).findIndex(x => items.every(it => (x.items || []).some(y => norm(y) === norm(it)))); return k < 0 ? null : `skill:${k}`; },
        add: d => { const x = d.skills.find(y => norm(y.category) === norm(g.category)); if (x) x.items = [...new Set([...x.items, ...items])]; else d.skills.push({ category: g.category, items: [...items] }); },
        remove: d => { d.skills = d.skills.map(x => ({ ...x, items: x.items.filter(it => !items.some(y => norm(y) === norm(it))) })).filter(x => x.items.length); } });
    });
    // Bundle any remaining technical tools from R.skills (skipping noisy SOFT SKILLS walls when AI already grouped skills) into one optional secondary card
    const leftoverSkills = (R.skills || [])
      .filter(g => !hasAiSkillGroups || !/soft\s*skill/i.test(g.category || ''))
      .flatMap(g => g.items || [])
      .filter(it => !NA_TOKEN_RE.test(it) && it.split(/\s+/).length <= 5 && once(`skill:${it}`));
    if (leftoverSkills.length) {
      card({ group: 'skills', key: 'skills:cv:leftover', origSlot: 'skill:0', label: 'Other tools from your CV',
        sub: 'Optional additional skills', secondary: hasAiSkillGroups,
        body: () => [h('div', { class: 'chips' }, leftoverSkills.map(x => h('span', { class: 'chip chip-plain', text: x })))],
        where: d => { const k = (d.skills || []).findIndex(x => leftoverSkills.every(it => (x.items || []).some(y => norm(y) === norm(it)))); return k < 0 ? null : `skill:${k}`; },
        add: d => { const x = d.skills.find(y => norm(y.category) === norm('Additional Tools')); if (x) x.items = [...new Set([...x.items, ...leftoverSkills])]; else d.skills.push({ category: 'Additional Tools', items: [...leftoverSkills] }); },
        remove: d => { d.skills = d.skills.map(x => ({ ...x, items: x.items.filter(it => !leftoverSkills.some(y => norm(y) === norm(it))) })).filter(x => x.items.length); } });
    }
    // experience and projects from the CV: clean original lines by default (Experience refreshable on demand; Projects with optional GitHub/Live URL)
    for (const [sec, key, same, make] of [['exp', 'experience', sameJob, jobOf], ['proj', 'projects', sameProj, projOf]]) {
      (R[key] || []).forEach((o, i) => {
        if (sec === 'proj') once(`project:${o.name}`);
        const head = sec === 'exp' ? `${[o.role, o.company].filter(Boolean).join(' \u2014 ')}${o.dates ? ` \u00b7 ${o.dates}` : ''}` : `${o.name}${o.tech ? ` \u00b7 ${o.tech}` : ''}`;
        const at = d => d[key].findIndex(x => same(x, o));
        card({ group: key, key: `${sec}:${i}`, origSlot: `${sec}:${i}:${sec === 'exp' ? 'role' : 'name'}`, label: sec === 'exp' ? 'Job' : 'Your project', head: true, sub: sec === 'proj' ? 'From your CV' : null,
          body: () => [h('b', { text: head }),
            sec === 'proj' ? h('div', { class: 'btns' }, h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: e => {
              e.stopPropagation();
              let k = at(D());
              if (k < 0) { change(() => { k = ensure(D()[key], R[key], same, i, make); (o.bullets || []).forEach(b2 => { if (!D()[key][k].bullets.includes(b2)) D()[key][k].bullets.push(b2); }); }); k = at(D()); }
              if (k >= 0) editProjectLink(k);
            } }, (D()[key]?.[at(D())]?.link ? 'Edit GitHub / Live link' : '+ GitHub / Live link (optional)'))) : null],
          where: d => { const k = at(d); return k < 0 ? null : `${sec}:${k}:${sec === 'exp' ? 'role' : 'name'}`; },
          add: d => { ensure(d[key], R[key], same, i, make); },
          remove: d => { const k = at(d); if (k >= 0) d[key].splice(k, 1); },
          lines: d => { const k = at(d); return k < 0 ? 0 : (d[key][k].bullets || []).length; } });
        (o.bullets || []).forEach((b, j) => {
          const slot = `${sec}:${i}:b:${j}`;
          const chg = changeMap[slot];
          const after = improved[slot] || b;
          const better = after !== b;
          const alreadyStrong = !better && strongSlots.has(slot);
          const where = d => { const k = at(d); if (k < 0) return null; const n = (d[key][k].bullets || []).findIndex(x => x === after || x === b); return n < 0 ? null : `${sec}:${k}:b:${n}`; };
          const whyLine = better ? [chg?.reason, chg?.supportsRequirement ? `Supports JD: ${chg.supportsRequirement}` : ''].filter(Boolean).join(' \u00b7 ') : '';
          card({ group: key, key: slot, origSlot: slot, label: better ? 'Stronger JD-aligned rewrite' : (alreadyStrong ? 'Already strong \u2713' : 'From your CV'), indent: true,
            body: () => [
              better ? h('div', { class: 'swap-old' }, h('span', { class: 'swap-tag', text: 'Original' }), h('del', { text: b })) : null,
              h('div', { class: better ? 'swap-new' : 'swap-same' }, better ? h('span', { class: 'swap-tag', text: 'Suggested' }) : null, withBlanksText(after)),
              whyLine ? h('p', { class: 'muted small rewrite-why', text: whyLine }) : null,
            ],
            where, add: d => { const k = ensure(d[key], R[key], same, i, make); d[key][k].bullets.push(after); },
            alt: better ? { label: 'Keep my line', run: d => { const k = ensure(d[key], R[key], same, i, make); d[key][k].bullets.push(b); } } : null,
            remove: d => { const s2 = where(d); if (s2) deleteSlot(d, s2); } });
        });
      });
    }
    // project ideas (to build; added only after you built one); never one you already have
    for (const p of m.projectIdeas || []) {
      if (!once(`project:${p.title}`)) continue;
      const at = d => d.projects.findIndex(x => norm(x.name) === norm(p.title));
      card({ group: 'projects', key: `pi:${p.id}`, origSlot: null, label: 'Project idea for JD', sub: 'Build these to strengthen your fit', idea: true,
        body: () => [h('b', { text: p.title }), p.summary ? h('p', { class: 'small', text: p.summary }) : null,
          (p.skills || []).length ? h('div', { class: 'chips' }, p.skills.map(x => h('span', { class: 'chip chip-plain', text: x }))) : null,
          p.why ? h('p', { class: 'muted small', text: p.why }) : null,
          h('button', { class: 'btn btn-glass btn-sm guide-btn', type: 'button', onclick: e => { e.stopPropagation(); openGuide(p); } }, 'How to build')],
        where: d => { const k = at(d); return k < 0 ? null : `proj:${k}:name`; },
        confirm: () => choose('Have you built this?', 'Add a project only after you have built it. We add it with a blank line for you to describe what you really did.', [['built', 'I built it, add it']]),
        add: d => { d.projects.push({ name: p.title, tech: (p.skills || []).join(', '), bullets: [NEW_LINE] }); },
        remove: d => { const k = at(d); if (k >= 0) d.projects.splice(k, 1); } });
    }
    // Education: structured ATS hierarchy from the uploaded CV (zero fabrication; never pre-filled)
    (R.education || []).forEach((o, i) => {
      const fmt = formatEduEntry(o);
      const raw = { degree: cleanNa(o.degree), school: cleanNa(o.school), dates: cleanNa(o.dates), details: cleanNa(o.details) };
      const changedFmt = fmt.degree !== raw.degree || fmt.school !== raw.school || fmt.dates !== raw.dates || fmt.details !== raw.details;
      const rawLine = `${[raw.degree, raw.school].filter(Boolean).join(' \u2014 ')}${raw.dates ? ` \u00b7 ${raw.dates}` : ''}`;
      const whereEdu = d => { const k = (d.education || []).findIndex(x => sameEdu(x, fmt) || sameEdu(x, o)); return k < 0 ? null : `edu:${k}:degree`; };
      const addEduEntry = (d, item) => {
        d.education ||= [];
        const existing = d.education.findIndex(x => sameEdu(x, item) || sameEdu(x, o));
        if (existing >= 0) d.education[existing] = clone(item);
        else ensure(d.education, R.education, sameEdu, i, () => clone(item));
        S.edits.eduAccepted = true;
      };
      const removeEduEntry = d => {
        d.education = (d.education || []).filter(x => !sameEdu(x, fmt) && !sameEdu(x, o));
        if (!d.education.length) S.edits.eduAccepted = false;
      };
      card({
        group: 'education',
        key: `edu:${i}`,
        origSlot: `edu:${i}:degree`,
        label: changedFmt ? 'Formatted for ATS' : 'From your CV',
        sub: 'From your uploaded resume',
        body: () => [
          changedFmt && rawLine ? h('div', { class: 'swap-old' }, h('span', { class: 'swap-tag', text: 'Original' }), h('del', { text: rawLine })) : null,
          h('div', { class: 'edu-sug-preview' },
            h('div', { class: 'edu-sug-row' },
              h('span', { class: 'edu-sug-deg', text: fmt.degree || raw.degree }),
              fmt.dates ? h('span', { class: 'edu-sug-date', text: fmt.dates }) : null),
            fmt.school ? h('div', { class: 'edu-sug-school', text: fmt.school }) : null,
            fmt.details ? h('div', { class: 'edu-sug-meta', text: fmt.details }) : null),
        ],
        where: whereEdu,
        add: d => addEduEntry(d, fmt),
        alt: changedFmt ? { label: 'Keep original', run: d => addEduEntry(d, raw) } : null,
        remove: removeEduEntry,
      });
    });
    for (const [key, sec, group] of [['certifications', 'cert', 'certifications'], ['achievements', 'ach', 'achievements']]) {
      (R[key] || []).forEach((c, i) => {
        if (!once(`${key}:${c}`)) return;
        card({ group, key: `${sec}:${i}`, origSlot: `${sec}:${i}`, label: 'From your CV', sub: group === 'certifications' ? 'You hold' : null,
          body: () => [h('span', { text: c })], where: d => { const k = (d[key] || []).findIndex(x => norm(x) === norm(c)); return k < 0 ? null : `${sec}:${k}`; },
          add: d => { d[key] = [...(d[key] || []), c]; }, remove: d => { d[key] = (d[key] || []).filter(x => norm(x) !== norm(c)); } });
      });
    }
    // certifications to consider: never one you hold, never twice — always direct official provider URL (never Google Search)
    const held = (R.certifications || []).map(norm).join(' | ');
    const certList = recommendedJdCerts();
    for (const c of certList.slice(0, 6)) {
      if (held.includes(norm(c.name)) || !once(`certifications:${c.name}`)) continue;
      const has = d => { const k = (d.certifications || []).findIndex(x => norm(x).includes(norm(c.name))); return k < 0 ? null : `cert:${k}`; };
      const site = resolveCertSite(c);
      card({ group: 'certifications', key: `ci:${c.id}`, origSlot: null, label: c.issuer || 'Official certification', sub: 'Recommended for your target JD', idea: true,
        body: () => [
          h('b', { text: c.name }),
          h('p', { class: 'muted small', text: [c.issuer, c.skill && `For JD skill: ${c.skill}`].filter(Boolean).join(' \u00b7 ') }),
          c.why ? h('p', { class: 'small', text: c.why }) : null,
          certDirectLink(site),
        ],
        where: has, confirm: () => choose(`Add ${c.name}?`, 'Only add a certificate you hold, or one you are really working on now.', [['held', 'I hold it'], ['progress', 'I am working on it']]),
        add: (d, how) => { d.certifications = [...(d.certifications || []), `${c.name}${c.issuer ? ` \u2014 ${c.issuer}` : ''}${how === 'progress' ? ' (in progress)' : ''}`]; },
        remove: d => { d.certifications = (d.certifications || []).filter(x => !norm(x).includes(norm(c.name))); } });
    }
    return out;
  }
  const OFFICIAL_CERT_BANK = [
    { id: 'ms-pl300', match: /\b(power\s*bi|dax|excel|mis|dashboard|business\s*intelligence|data\s*analyst|analytics|reporting)\b/i, name: 'Microsoft Certified: Power BI Data Analyst Associate (PL-300)', issuer: 'Microsoft Learn', skill: 'Power BI, Excel & Analytics', url: 'https://learn.microsoft.com/en-us/credentials/certifications/data-analyst-associate/' },
    { id: 'goog-da', match: /\b(sql|statistics|statistical|spreadsheet|tableau|r\b|data\s*analyst|data\s*analysis|excel|sheets)\b/i, name: 'Google Data Analytics Professional Certificate', issuer: 'Google Career Certificates', skill: 'SQL, Spreadsheets & Data Analysis', url: 'https://grow.google/certificates/data-analytics/' },
    { id: 'ms-az900', match: /\b(azure|cloud|devops|ci\/cd|docker|kubernetes|microservices)\b/i, name: 'Microsoft Certified: Azure Fundamentals (AZ-900)', issuer: 'Microsoft Learn', skill: 'Microsoft Azure & Cloud', url: 'https://learn.microsoft.com/en-us/credentials/certifications/azure-fundamentals/' },
    { id: 'aws-ccp', match: /\b(aws|amazon\s*web\s*services|cloud|s3|ec2|lambda|serverless|devops|fullstack|full\s*stack|backend)\b/i, name: 'AWS Certified Cloud Practitioner', issuer: 'Amazon Web Services (AWS)', skill: 'AWS Cloud & Deployment', url: 'https://aws.amazon.com/certification/certified-cloud-practitioner/' },
    { id: 'goog-ace', match: /\b(gcp|google\s*cloud|bigquery|vertex|kubernetes|cloud)\b/i, name: 'Google Cloud Associate Cloud Engineer', issuer: 'Google Cloud', skill: 'Google Cloud Platform', url: 'https://cloud.google.com/learn/certification/cloud-engineer' },
    { id: 'meta-fe', match: /\b(react|javascript|typescript|frontend|front-end|html|css|next\.?js|ui)\b/i, name: 'Meta Front-End Developer Professional Certificate', issuer: 'Meta', skill: 'React, JavaScript & Modern UI', url: 'https://www.coursera.org/professional-certificates/meta-front-end-developer' },
    { id: 'ibm-fs', match: /\b(node\.?js|express|fullstack|full\s*stack|python|django|flask|fastapi|rest\s*api|mongodb|postgresql)\b/i, name: 'IBM Full Stack Software Developer Professional Certificate', issuer: 'IBM', skill: 'Full Stack APIs, Node.js, Python & Cloud', url: 'https://www.coursera.org/professional-certificates/ibm-full-stack-cloud-developer' },
    { id: 'ms-ai900', match: /\b(ai|ml|machine\s*learning|generative\s*ai|llm|nlp|deep\s*learning|data\s*scien|pytorch|tensorflow)\b/i, name: 'Microsoft Certified: Azure AI Fundamentals (AI-900)', issuer: 'Microsoft Learn', skill: 'AI, Machine Learning & Generative AI', url: 'https://learn.microsoft.com/en-us/credentials/certifications/azure-ai-fundamentals/' },
    { id: 'dlai-mls', match: /\b(machine\s*learning|deep\s*learning|python|scikit|pandas|numpy|data\s*scien|ai)\b/i, name: 'Machine Learning Specialization', issuer: 'DeepLearning.AI & Stanford', skill: 'Machine Learning & Python', url: 'https://www.deeplearning.ai/courses/machine-learning-specialization/' },
    { id: 'snow-core', match: /\b(snowflake|data\s*warehous|etl|elt|dbt|airflow|data\s*engineer|spark)\b/i, name: 'SnowPro Core Certification', issuer: 'Snowflake', skill: 'Cloud Data Warehousing & SQL', url: 'https://learn.snowflake.com/en/certifications/snowpro-core/' },
  ];
  function recommendedJdCerts() {
    const m = meta();
    const out = [];
    const seenNames = new Set();
    const pushCert = c => {
      const key = norm(c?.name || '');
      if (!key || seenNames.has(key)) return;
      seenNames.add(key);
      out.push(c);
    };
    for (const c of (m.certifications || [])) pushCert(c);
    const gapEntries = S.live?.skillGaps || r.skillGaps || [];
    for (const g of gapEntries) {
      for (const course of (g.courses || [])) {
        pushCert({
          id: `cat-${course.id}`,
          name: course.title,
          issuer: course.provider,
          skill: g.skill,
          why: `${course.type} (${course.cost})`,
          source: { title: course.provider, url: course.url, found: true },
        });
      }
    }
    const jdCorpus = [
      r.targetRole || '',
      r.jobExcerpt || '',
      ...((S.live?.keywords || r.keywords || []).map(k => k.keyword)),
      ...((R.skills || []).flatMap(g => g.items || [])),
    ].join(' ');
    for (const item of OFFICIAL_CERT_BANK) {
      if (out.length >= 6) break;
      if (item.match.test(jdCorpus)) {
        pushCert({
          id: item.id,
          name: item.name,
          issuer: item.issuer,
          skill: item.skill,
          why: `Official ${item.issuer} credential aligned with your target role & JD skills.`,
          source: { title: item.issuer, url: item.url, found: true },
        });
      }
    }
    if (!out.length) {
      for (const item of OFFICIAL_CERT_BANK.slice(0, 3)) {
        pushCert({
          id: item.id,
          name: item.name,
          issuer: item.issuer,
          skill: item.skill,
          why: `Official ${item.issuer} credential to strengthen your resume.`,
          source: { title: item.issuer, url: item.url, found: true },
        });
      }
    }
    return out;
  }
  const withBlanksText = t => h('span', {}, ...String(t).split(/(\[[^\]]{0,60}\])/).map(x => (/^\[.*\]$/.test(x) ? h('mark', { class: 'blank', text: x }) : x)));
  const resolveCertSite = c => {
    const u = String(c?.source?.url || '').trim();
    if (u && /^https?:\/\//i.test(u) && !/google\.com\/search/i.test(u)) {
      return { title: c.source?.title && c.source.title !== 'Search for it' ? c.source.title : `${c.issuer || c.name}`, url: u, found: true };
    }
    const hay = `${c?.name || ''} ${c?.issuer || ''} ${c?.skill || ''}`;
    const matched = OFFICIAL_CERT_BANK.find(b => b.match.test(hay));
    if (matched) return { title: matched.issuer, url: matched.url, found: true };
    return null;
  };
  const certDirectLink = site => (site?.url && !/google\.com\/search/i.test(site.url)
    ? h('div', { class: 'btns cert-ext-row' },
      h('a', {
        class: 'btn btn-glass btn-sm cert-official-link',
        href: site.url,
        target: '_blank',
        rel: 'noopener noreferrer',
        onclick: e => e.stopPropagation(),
      }, `Take on ${site.title || 'Official site'} \u2197`))
    : null);
  const sourceLink = s => (s?.url && !/google\.com\/search/i.test(s.url) ? renderAddressRow(s.url) : null);
  function choose(title, text, options) {
    return new Promise(resolve => {
      let picked = null;
      const body = h('div', { class: 'stack' }, h('h2', { text: title }), h('p', { class: 'sub', text }),
        h('div', { class: 'btns' }, options.map(([v, label], i) => h('button', { class: `btn ${i ? 'btn-glass' : 'btn-primary'}`, type: 'button', onclick: () => { picked = v; closeDialog(); } }, label)),
          h('button', { class: 'btn btn-quiet', type: 'button', onclick: () => closeDialog() }, 'Cancel')));
      openDialog(body, { onClose: () => resolve(picked) });
    });
  }
  // categories, in the order of a resume: [group, title, data-part, note]
  const GROUPS = [['details', 'Your details', 'details'],
    ['roles', 'Recommended roles', 'title', 'Based on your experience, skills and projects. Not necessarily your current designation.'],
    ['summary', 'Summary', 'summary'], ['experience', 'Experience', 'experience'], ['skills', 'Skills & Skills for Learning', 'skills'], ['projects', 'Projects', 'projects'],
    ['education', 'Education', 'education'], ['certifications', 'Certifications', 'certifications'], ['achievements', 'Achievements (Optional)', 'achievements']];
  const groupOf = key => GROUPS.find(g => g[0] === key);
  const rejected = () => new Set(S.edits.rejected || []);
  const stateOf = (c, d) => (c.where(d) ? 'accepted' : rejected().has(c.key) ? 'rejected' : 'pending');

  // one action, one undo: each accepted or dismissed card can be undone on its own, without touching the others
  function notify(msg, undoFn) {
    const host = document.getElementById('toasts');
    if (!host) { toast(msg); return; }
    host.querySelectorAll('.has-act').forEach(x => x.remove());   // only the latest action can be undone from a message
    while (host.children.length >= 2) host.firstElementChild.remove();
    const t = h('div', { class: 'toast has-act' }, icon('i-check'), h('span', { text: msg }),
      undoFn ? h('button', { class: 'toast-act', type: 'button', onclick: e => { e.stopPropagation(); t.remove(); undoFn(); } }, 'Undo') : null);
    host.append(t);
    setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 240); }, undoFn ? 6000 : 3000);
  }
  // the words that were added (the new line, not the "Yours" / "Write instead" tags)
  const nameOf = c => { const b = c.body().filter(Boolean); const el = b.find(x => x.classList?.contains('swap-new') || x.classList?.contains('swap-same')) || b[0];
    const t = el?.querySelector?.(':scope > span:last-child')?.textContent || el?.textContent || c.label || 'suggestion'; return short(t.trim(), 48); };
  function hasPendingInGroup(g, d = D()) {
    if (!g) return false;
    if (g === 'roles' && d.title) return false;
    if (g === 'summary' && d.summary) return false;
    if (g === 'details' && d.name) return false;
    return pickAll(cards.filter(c => c.group === g)).some(c => stateOf(c, d) === 'pending');
  }
  function maybeMinimizeRollout() {
    if (roState?.mode !== 'focus') return;
    if (roState.slot || !hasPendingInGroup(roState.group, D())) closeRollout();
  }
  async function acceptCard(c) {
    const d = D();
    if (c.where(d)) return;
    let how = null;
    if (c.confirm) { how = await c.confirm(); if (!how) return; }
    change(() => { c.add(d, how); S.edits.rejected = (S.edits.rejected || []).filter(k => k !== c.key); });
    linkFrom('card', c.origSlot, c);
    const slot = c.where(D());
    maybeMinimizeRollout();
    if (c.group === 'projects' && c.idea && slot) focusSlot(slot.replace(/:name$/, ':b:0'));   // a blank line to describe what you built
    else if (slot && NUMERIC_BLANK_RE.test(textOfSlot(D(), slot))) openBlankMetricModal(slot, 0);
    notify(`Added: ${nameOf(c)}`, () => undoCard(c));
  }
  async function undoCard(c) {
    const d = D();
    if (!c.where(d)) return;
    const n = c.lines?.(d) || 0;
    if (c.head && n) {
      const ok = await confirmDialog({ title: 'Remove this job?', text: `Its ${n} line${n === 1 ? '' : 's'} on your Dream CV ${n === 1 ? 'goes' : 'go'} with it. Your other suggestions stay as they are.`, ok: 'Remove', tone: 'warn' });
      if (!ok) return;
    }
    change(() => c.remove(d));
    linkFrom('card', c.origSlot, c, false);
    notify(`Undone: ${nameOf(c)} is no longer on your Dream CV.`, () => acceptCard(c));
  }
  function rejectCard(c, yes = true) {
    change(() => { const set = rejected(); if (yes) set.add(c.key); else set.delete(c.key); S.edits.rejected = [...set]; }, { sheet: false });
    notify(yes ? `Dismissed: ${nameOf(c)}` : `Restored: ${nameOf(c)}`, () => rejectCard(c, !yes));
  }
  function cardEl(c, d) {
    const st = stateOf(c, d);
    const chip = { pending: ['chip-part', 'Pending'], accepted: ['chip-met', 'Done'], rejected: ['chip-miss', 'Dismissed'] }[st];
    const el = h('article', { class: `sug sug-arrow-card st-${st} ${st === 'accepted' ? 'on' : ''} ${c.indent ? 'is-line' : ''} ${c.secondary ? 'is-secondary' : ''}`.trim(), 'data-key': c.key, 'data-slot': c.origSlot || '' },
      st === 'accepted' ? h('button', { class: 'btn btn-glass undo-btn', type: 'button', 'aria-label': 'Undo', title: 'Undo: take only this off your Dream CV', onclick: e => { e.stopPropagation(); undoCard(c); } }, icon('i-undo')) : null,
      st === 'rejected' ? null : st === 'accepted'
        ? h('span', { class: 'sug-arrow done', role: 'img', 'aria-label': 'Done — on your Dream CV', title: 'Done — on your Dream CV' }, '\u2713')
        : h('button', { class: 'sug-arrow', type: 'button', 'aria-label': 'Add to Dream CV', title: 'Add this to your Dream CV', onclick: e => { e.stopPropagation(); acceptCard(c); } }, '\u2192'),
      h('div', { class: 'sug-body' },
        h('div', { class: 'sug-h' }, h('span', { class: `chip ${c.head ? 'chip-plain' : 'chip-brand'}`, text: c.label }), h('span', { class: `chip ${chip[0]} st-chip`, text: chip[1] })),
        ...c.body().filter(Boolean),
        h('div', { class: 'sug-acts' },
          st === 'pending' && c.alt ? h('button', { class: 'linkish small', type: 'button', onclick: e => { e.stopPropagation(); change(() => c.alt.run(D())); linkFrom('card', c.origSlot, c); maybeMinimizeRollout(); notify('Your own line added.', () => undoCard(c)); } }, c.alt.label) : null,
          st === 'pending' ? h('button', { class: 'linkish small muted-link', type: 'button', onclick: e => { e.stopPropagation(); rejectCard(c, true); } }, 'Dismiss') : null,
          st === 'rejected' ? h('button', { class: 'linkish small', type: 'button', onclick: e => { e.stopPropagation(); rejectCard(c, false); } }, 'Restore') : null)));
    el.addEventListener('click', e => { if (!e.target.closest('button, a, summary')) linkFrom('card', c.origSlot, c); });
    return el;
  }
  // Clean 2-button card for the focused roll-out pop-up; fixed ("Done") cards move down below pending items
  function focusCardEl(c, d) {
    const st = stateOf(c, d);
    const acts = st === 'accepted'
      ? [h('span', { class: 'chip chip-met ro-done-pill' }, icon('i-check'), 'Done'),
         h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: e => { e.stopPropagation(); undoCard(c); } }, 'Undo')]
      : st === 'rejected'
        ? [h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: e => { e.stopPropagation(); rejectCard(c, false); } }, 'Restore')]
        : [h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: e => { e.stopPropagation(); acceptCard(c); } }, c.group === 'roles' ? 'Use role' : 'Use this'),
           c.alt
             ? h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: e => { e.stopPropagation(); change(() => c.alt.run(D())); linkFrom('card', c.origSlot, c); maybeMinimizeRollout(); notify('Your own line kept.', () => undoCard(c)); } }, 'Use mine')
             : h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: e => { e.stopPropagation(); rejectCard(c, true); } }, 'Skip')];
    return h('article', { class: `sug ro-card st-${st} ${st === 'accepted' ? 'on' : ''}`.trim(), 'data-key': c.key, 'data-slot': c.origSlot || '' },
      h('div', { class: 'sug-body' }, ...c.body().filter(Boolean)),
      h('div', { class: 'ro-card-acts' }, ...acts));
  }
  function paintSuggestions() {
    const p = panes.sug;
    if (!meta().issues) { fill(p, h('p', { class: 'muted' }, h('span', { class: 'btn-spin', 'aria-hidden': 'true' }), ' Preparing suggestions for this job\u2026')); return; }
    cards = buildCards();
    const d = D();
    const groups = GROUPS.map(([g, title, part, note]) => {
      const list = cards.filter(c => c.group === g);
      const researching = ['projects', 'certifications'].includes(g) && S.researching;
      if (!list.length && !researching) return null;
      const live = list.filter(c => stateOf(c, d) !== 'rejected'), gone = list.filter(c => stateOf(c, d) === 'rejected');
      const ordered = [...live.filter(c => stateOf(c, d) !== 'accepted'), ...live.filter(c => stateOf(c, d) === 'accepted')];
      const accepted = list.filter(c => stateOf(c, d) === 'accepted').length;
      const refresh = g === 'summary' ? h('button', { class: 'btn btn-quiet btn-sm', type: 'button', title: 'A different summary, based only on your CV', onclick: e => refreshPart('summary', e.currentTarget) }, '\u21bb Refresh') : null;
      const open = pickAll(live).filter(c => stateOf(c, d) === 'pending');
      const allBtn = open.length > 1 ? h('button', { class: 'btn btn-glass btn-sm', type: 'button', title: 'Add every suggestion in this group', onclick: () => addAll(g) }, `Add all (${open.length})`) : null;
      const rows = [];
      let lastSub = null;
      for (const c of ordered) {
        if (c.sub && c.sub !== lastSub) { rows.push(h('p', { class: 'sug-sub', text: c.sub })); lastSub = c.sub; }
        rows.push(cardEl(c, d));
      }
      return h('section', { class: 'sug-group', 'data-group': g, 'data-part': part },
        h('div', { class: 'sug-group-h', onclick: e => { if (!e.target.closest('button')) linkPart(part, 'card'); } }, h('b', { text: title }),
          h('small', { class: 'muted', text: list.length ? `${accepted} of ${list.length} done` : '' }), allBtn, refresh),
        note ? h('p', { class: 'sug-note', text: note }) : null,
        researching ? h('p', { class: 'muted small' }, h('span', { class: 'btn-spin', 'aria-hidden': 'true' }), ' Researching this job and company\u2026') : null,
        ...rows,
        g === 'skills' ? buildSkillsGapBox() : null,
        gone.length ? h('details', { class: 'sug-dismissed' }, h('summary', { text: `Dismissed (${gone.length})` }), ...gone.map(c => cardEl(c, d))) : null);
    });
    const started = cards.some(c => c.where(d));
    fill(p, started ? null : h('p', { class: 'sub intro', text: 'Your Dream CV starts with your name & contact. Add suggestions section by section with \u2192, or use Add all.' }), ...groups);
  }
  // which cards "Add all" uses: never ones that need your confirmation or that you dismissed; one role; the suggested summary
  function pickAll(list) {
    const out = [];
    let role = false;
    const no = rejected();
    for (const c of list) {
      if (c.confirm || c.secondary || no.has(c.key)) continue;
      if (c.group === 'roles') { if (role) continue; role = true; }
      out.push(c);
    }
    return out;
  }
  function addAll(group = null) {
    if (isFree) { openUpgradeDialog('dream'); return; }
    const d = D();
    const list = pickAll(cards.filter(c => !group || c.group === group));
    const todo = list.filter(c => !c.where(d) && !(c.group === 'roles' && d.title) && !(c.group === 'summary' && d.summary));
    if (!todo.length) { toast(group ? 'Everything in this group is already on your Dream CV.' : 'Every suggestion is already on your Dream CV.'); return; }
    change(() => {
      for (const c of todo) if (!c.where(d)) c.add(d);
      if (d.summary) d.summary = fixSummaryGrammar(d.summary);
      for (const sec of ['experience', 'projects']) {
        for (const it of (d[sec] || [])) it.bullets = (it.bullets || []).map(b => stripNumericBlanks(b));
      }
    });
    if (!group) closeRollout();
    else maybeMinimizeRollout();
    const skipped = group ? 0 : cards.filter(c => c.confirm && !c.where(d)).length;
    notify(`${todo.length} suggestion${todo.length === 1 ? '' : 's'} added.${skipped ? ' Certifications and project ideas are not added: add those yourself, only if they are true for you.' : ''}`,
      () => { change(() => { for (const c of todo) if (c.where(D())) c.remove(D()); }); notify(`Undone: ${todo.length} suggestion${todo.length === 1 ? '' : 's'} taken off your Dream CV.`); });
  }
  function undoAll() {
    if (isFree) { openUpgradeDialog('dream'); return; }
    if (!hasDreamContent(D())) { toast('Nothing to undo on your Dream CV.'); return; }
    change(() => { S.edits.dream = seedBase(null); S.edits.eduAccepted = false; });
    notify('All Dream CV changes undone.', undo);
  }
  function openGuide(p) {
    if (!pro) { openUpgradeDialog('projects', !isFree); return; }
    saveNow();
    const url = `${location.pathname}${location.search}#/guide/${encodeURIComponent(S.id)}/${encodeURIComponent(p.id)}`;
    const win = window.open(url, '_blank', 'noopener');
    if (!win) location.hash = `#/guide/${encodeURIComponent(S.id)}/${encodeURIComponent(p.id)}`;
  }

  // ---------------------------------------------------------------- Visual Theme Gallery Modal (includes Original structure)
  function previewDocForTheme() {
    const d = D();
    const hasItems = arr => Array.isArray(arr) && arr.length > 0;
    return {
      name: d.name || R.name || 'Aarav Sharma',
      title: d.title || R.title || r.targetRole || 'Senior Software Engineer',
      contact: hasItems(d.contact) ? d.contact : hasItems(R.contact) ? R.contact : ['aarav.sharma@email.com', '+91 98765 43210', 'Bengaluru, IN'],
      summary: d.summary || R.summary || 'Product-focused software engineer delivering scalable web applications, resilient APIs, and measurable business growth.',
      skills: hasItems(d.skills) ? d.skills.slice(0, 3) : hasItems(R.skills) ? R.skills.slice(0, 3)
        : [{ category: 'Core Stack', items: ['TypeScript', 'React', 'Node.js', 'Python'] }, { category: 'Data & Cloud', items: ['PostgreSQL', 'Docker', 'REST APIs'] }],
      experience: hasItems(d.experience) ? d.experience.slice(0, 2) : hasItems(R.experience) ? R.experience.slice(0, 2)
        : [{ role: 'Software Engineer II', company: 'Northstar Systems', dates: '2022 \u2013 Present', location: 'Bengaluru',
          bullets: ['Reduced API latency by 38% across 1.2M monthly active user sessions.', 'Led UI design system rollout adopted by 4 product engineering squads.'] },
        { role: 'Software Engineer', company: 'Clearline Labs', dates: '2020 \u2013 2022', location: 'Pune',
          bullets: ['Automated Playwright checkout regression suite cutting release bugs by half.'] }],
      projects: hasItems(d.projects) ? d.projects.slice(0, 1) : hasItems(R.projects) ? R.projects.slice(0, 1)
        : [{ name: 'Pulse Analytics', tech: 'React, Python, SQL', dates: '2024',
          bullets: ['Built real-time cohort retention dashboard tracking 50k+ daily events.'] }],
      education: hasItems(d.education) ? d.education.slice(0, 1) : hasItems(R.education) ? R.education.slice(0, 1)
        : [{ degree: 'B.Tech in Computer Science', school: 'National Institute of Technology', dates: '2016 \u2013 2020' }],
      certifications: hasItems(d.certifications) ? d.certifications.slice(0, 2) : hasItems(R.certifications) ? R.certifications.slice(0, 2) : [],
      achievements: hasItems(d.achievements) ? d.achievements.slice(0, 2) : [],
    };
  }
  function openThemes() {
    const preview = previewDocForTheme();
    const gallery = h('div', { class: 'theme-gallery' }, TEMPLATES.map(t => {
      const active = S.edits.template === t.id;
      const locked = isFree || (t.pro && !pro);
      const mini = renderSheet(preview, t.id, new Set(), false, { id: '' });
      mini.classList.add('theme-mini-sheet');
      const card = h('button', { type: 'button', class: `theme-card ${active ? 'active' : ''} ${locked ? 'is-locked' : ''}`.trim(),
        'data-tpl': t.id, 'aria-pressed': String(active),
        'aria-label': `${t.name}${t.original ? ' (Original structure)' : ''}${locked ? ' (Locked)' : ''}${active ? ' (Selected)' : ''}`,
        onclick: () => {
          if (isFree) { closeDialog(); openUpgradeDialog('dream'); return; }
          if (locked) { closeDialog(); openUpgradeDialog('pro_theme', true); return; }
          if (S.edits.template !== t.id) change(() => { S.edits.template = t.id; });
          closeDialog();
          toast(`${t.name} theme applied.`);
        } },
        h('div', { class: 'theme-thumb' }, mini),
        h('div', { class: 'theme-card-foot' },
          h('b', { text: t.name }),
          isFree ? h('span', { class: `plan-ic-badge ${t.pro ? 'is-infinite' : 'is-elevate'}`, title: t.pro ? 'Requires Infinite plan' : 'Requires Elevate or Infinite plan', 'aria-label': t.pro ? 'Requires Infinite plan' : 'Requires Elevate or Infinite plan' }, icon(t.pro ? 'i-infinite' : 'i-elevate', 'ic'))
            : t.original ? h('span', { class: 'chip chip-plain', text: 'Original structure' })
              : active ? h('span', { class: 'chip chip-met', text: 'Active' })
                : locked ? h('span', { class: 'plan-ic-badge is-infinite', title: 'Requires Infinite plan', 'aria-label': 'Requires Infinite plan' }, icon('i-infinite', 'ic')) : null));
      return card;
    }));
    const dlg = openDialog(h('div', { class: 'stack theme-dlg' },
      h('div', { class: 'theme-dlg-head' },
        h('div', {}, h('h2', { text: 'Choose a resume theme' }),
          h('p', { class: 'sub', text: pro ? 'Pick Original to keep your classic resume structure, or switch to any of our 10 designer layouts.' : 'Elevate includes 3 clean layouts (Original, Aurora, Classic). Infinite unlocks all 10 designer templates.' }))),
      gallery), { wide: true, onClose: () => dlg.classList.remove('theme-dlg-wrap') });
    dlg.classList.add('theme-dlg-wrap');
  }

  // ---------------------------------------------------------------- Roll-out Pop-up Editor (above/below clicked line or full section-wise view)
  const GROUP_BY_PART = { details: 'details', title: 'roles', summary: 'summary', skills: 'skills', experience: 'experience',
    projects: 'projects', education: 'education', certifications: 'certifications', achievements: 'achievements' };
  const TITLE_BY_GROUP = { details: 'Your details (Name & Contact)', roles: 'Choose role for your Dream CV', summary: 'Summary',
    skills: 'Skills', experience: 'Experience', projects: 'Projects', education: 'Education', certifications: 'Certifications', achievements: 'Achievements' };

  function closeRollout() {
    roState = null;
    roPanel.classList.remove('is-inline');
    roPanel.style.cssText = '';
    if (roPanel.parentElement !== rollout) rollout.append(roPanel);
    rollout.hidden = true;
    rollout.classList.remove('is-open', 'is-anchored', 'is-all');
  }
  function mountInlineRollout(part, g, anchorEl = null) {
    rollout.hidden = true;
    rollout.classList.remove('is-open', 'is-anchored', 'is-all', 'pos-above', 'pos-below');
    roPanel.style.cssText = '';
    roPanel.classList.add('is-inline');
    if (g === 'details' || g === 'roles') {
      const head = orig.querySelector('.r-head, .r-side');
      if (head) {
        head.after(roPanel);
        const topTarget = g === 'roles' ? (orig.querySelector('[data-slot="title"]') || head) : head;
        scrollElToTop(left, topTarget);
        paintJumpBar();
        return;
      }
    }
    const sec = orig.querySelector(`section.r-sec[data-part="${CSS.escape(part)}"]`);
    if (sec) {
      const itemAnchor = anchorEl && sec.contains(anchorEl) ? anchorEl.closest('.r-item, li') : null;
      const isTallMultiPage = sec.offsetHeight > 340;
      const h2 = sec.querySelector(':scope > h2');
      if (itemAnchor && isTallMultiPage) {
        itemAnchor.after(roPanel);
        scrollElToTop(left, itemAnchor);
      } else if (isTallMultiPage && h2) {
        h2.after(roPanel);
        scrollElToTop(left, sec);
      } else {
        sec.append(roPanel);
        scrollElToTop(left, sec);
      }
      paintJumpBar();
      return;
    }
    orig.prepend(roPanel);
    left.scrollTop = 0;
    paintJumpBar();
  }
  function positionRollout(anchorEl, part, g) {
    if (roState?.mode === 'focus' && wide() && !S.leftHidden) {
      mountInlineRollout(part, g, anchorEl);
      return;
    }
    roPanel.classList.remove('is-inline');
    if (roPanel.parentElement !== rollout) rollout.append(roPanel);
    rollout.hidden = false;
    rollout.classList.add('is-open', 'is-all');
    rollout.classList.remove('is-anchored', 'pos-above', 'pos-below');
    roPanel.style.cssText = '';
    paintJumpBar();
  }
  function cardsForSlot(slot) {
    if (!slot) return [];
    if (slot === 'name' || slot === 'contact') return cards.filter(c => c.group === 'details');
    if (slot === 'title') return cards.filter(c => c.group === 'roles');
    if (slot === 'summary') return cards.filter(c => c.group === 'summary');
    if (slot.startsWith('skill:')) return cards.filter(c => c.group === 'skills');
    const m = /^(exp|proj):(\d+):b:(\d+)$/.exec(slot);
    if (m) {
      const headKey = `${m[1]}:${m[2]}`;
      return cards.filter(c => c.key === headKey || c.key === slot);
    }
    const hm = /^(exp|proj):(\d+):(role|company|dates|location|name|tech)$/.exec(slot);
    if (hm) {
      const prefix = `${hm[1]}:${hm[2]}`;
      return cards.filter(c => c.key === prefix || c.key.startsWith(`${prefix}:b:`));
    }
    const exact = cards.filter(c => c.origSlot === slot);
    if (exact.length) return exact;
    const p = partOf(slot);
    return p ? cards.filter(c => c.group === (GROUP_BY_PART[p] || p)) : [];
  }
  function collectMissingJdSkills() {
    const backendGaps = S.live?.skillGaps || r.skillGaps || [];
    if (backendGaps.length) return backendGaps;
    const seen = new Set(), out = [];
    for (const k of (S.live?.keywords || r.keywords || [])) {
      if (k.label === 'Demonstrated') continue;
      const key = norm(k.keyword);
      if (!key || seen.has(key)) continue;
      seen.add(key);
      out.push({
        skill: k.keyword,
        required: (k.importance || 0) >= 3,
        currentStatus: k.evidenceLevel || (k.label === 'Mentioned only' ? 'Listed only' : 'Absent'),
        currentCredit: k.label === 'Mentioned only' ? 0.35 : 0,
        gain: 3,
        topPriority: out.length < 3,
        noCatalogMatch: true,
        courses: [],
        officialDocs: null,
        practiceProject: `Build a small hands-on project applying ${k.keyword} to a ${r.targetRole || 'target role'} workflow and record one concrete outcome.`,
        honestyNote: "Adding a course or 'currently learning' line gives limited credit. Real projects and work experience carry the main weight in your score.",
      });
    }
    return out;
  }

  function renderAddressRow(urlText) {
    if (!urlText) return null;
    const copyBtn = h('button', {
      class: 'btn btn-glass btn-sm sg-copy-btn', type: 'button',
      onclick: async () => {
        try {
          await navigator.clipboard.writeText(urlText);
          toast('Official address copied — paste into a new tab when ready.');
        } catch {
          toast(urlText);
        }
      },
    }, 'Copy address');
    return h('div', { class: 'sg-addr-row' },
      h('code', { class: 'sg-addr-code', text: urlText }),
      copyBtn);
  }

  function openLearningPath(focusSkill = null) {
    if (isFree) { openUpgradeDialog('keywords'); return; }
    const focusName = typeof focusSkill === 'string' ? focusSkill : null;
    const allGaps = collectMissingJdSkills();
    const ordered = focusName
      ? [...allGaps.filter(g => norm(g.skill) === norm(focusName)), ...allGaps.filter(g => norm(g.skill) !== norm(focusName))]
      : allGaps;
    const res = S.report.skillTests || {};
    const planSkills = new Set((r.learningPlan || []).map(p => norm(p.skill)));
    let showAll = !!focusName || ordered.length <= 3;
    const listHost = h('div', { class: 'lp-list' });
    const moreWrap = h('div', { class: 'sg-more-wrap' });
    const honestyLine = ordered[0]?.honestyNote
      || "Adding a course or 'currently learning' line gives limited credit. Real projects and work experience carry the main weight in your score.";

    function buildGapCard(item, idx) {
      const t = res[item.skill];
      const inPlan = planSkills.has(norm(item.skill));
      const modeHost = h('div', { class: 'sg-mode-host' });
      let activeMode = (focusName && norm(item.skill) === norm(focusName)) ? 'no' : null;

      function renderMode() {
        fill(modeHost);
        if (activeMode === 'yes') {
          const whereInp = h('input', { class: 'input', type: 'text', maxlength: 120, placeholder: 'e.g. Data Intern at Emerging Thoughts — or Customer Analytics Project', 'aria-label': 'Where you used this skill' });
          const whatInp = h('textarea', { class: 'input', rows: 2, maxlength: 260, placeholder: `What did you actually build, query, test, or automate using ${item.skill}?`, 'aria-label': 'What you did with this skill' });
          const outInp = h('input', { class: 'input', type: 'text', maxlength: 140, placeholder: 'Concrete result or scope (optional — leave blank if you have no number)', 'aria-label': 'Outcome or result' });
          const errEl = h('p', { class: 'err small', role: 'alert' });
          const draftHost = h('div', { class: 'sg-draft-host' });
          const draftBtn = h('button', { class: 'btn btn-primary btn-sm', type: 'button' }, !pro ? [icon('i-lock', 'ic'), ' Draft resume bullet (Infinite)'] : 'Draft resume bullet');

          draftBtn.addEventListener('click', async () => {
            errEl.textContent = '';
            if (!pro) { closeDialog(); openUpgradeDialog('skillgap', true); return; }
            busy(draftBtn, true, 'Drafting\u2026');
            try {
              const resp = await post(`/api/reports/${encodeURIComponent(S.id)}/skill-gap`, {
                action: 'draft',
                skill: item.skill,
                where: whereInp.value.trim(),
                what: whatInp.value.trim(),
                outcome: outInp.value.trim(),
              });
              const bulletInp = h('textarea', { class: 'input', rows: 2, maxlength: 360, value: resp.bullet, 'aria-label': 'Review drafted resume bullet' });
              const approveBtn = h('button', { class: 'btn btn-primary btn-sm', type: 'button' }, 'Approve & add to Dream CV');
              approveBtn.addEventListener('click', async () => {
                errEl.textContent = '';
                busy(approveBtn, true, 'Saving\u2026');
                try {
                  const saved = await post(`/api/reports/${encodeURIComponent(S.id)}/skill-gap`, {
                    action: 'approve',
                    mode: 'demonstrated',
                    skill: item.skill,
                    where: whereInp.value.trim(),
                    bullet: bulletInp.value.trim(),
                  });
                  S.edits = { ...S.edits, ...saved.edits };
                  S.live = saved.live;
                  S.saveSeq = (S.saveSeq || 0) + 1;
                  paintOrig();
                  editor?.refresh();
                  paintLive();
                  closeDialog();
                  toast(`Added verified ${item.skill} bullet — Job Match is now ${saved.live.overall}%.`);
                } catch (ex2) {
                  errEl.textContent = ex2.message;
                } finally {
                  if (approveBtn.isConnected) busy(approveBtn, false);
                }
              });
              fill(draftHost,
                h('div', { class: 'sg-draft-preview' },
                  h('div', { class: 'sp-head' },
                    h('b', { text: 'Review drafted bullet (uses only your facts)' }),
                    h('span', { class: 'chip chip-met', text: `${resp.beforeScore}% \u2192 ${resp.previewScore}% (+${resp.gain}%)` })),
                  bulletInp,
                  h('div', { class: 'btns' }, approveBtn)));
            } catch (ex) {
              errEl.textContent = ex.message;
            } finally {
              if (draftBtn.isConnected) busy(draftBtn, false);
            }
          });

          fill(modeHost, h('div', { class: 'sg-panel stack' },
            h('b', { text: `Share one real example where you used ${item.skill}` }),
            h('p', { class: 'muted small', text: 'We never invent experience. Tell us where and how you used it; you review the bullet before anything is added.' }),
            h('label', { class: 'field' }, h('span', { text: 'Role or project name' }), whereInp),
            h('label', { class: 'field' }, h('span', { text: 'What you did' }), whatInp),
            h('label', { class: 'field' }, h('span', { text: 'Outcome / scope (optional)' }), outInp),
            errEl,
            h('div', { class: 'btns' }, draftBtn),
            draftHost));
        } else if (activeMode === 'no') {
          const courses = item.courses || [];
          const docs = item.officialDocs;
          const learnBtn = h('button', { class: 'btn btn-glass btn-sm', type: 'button' }, `Mark “Currently learning ${item.skill}” (listed-only 35% cap)`);
          learnBtn.addEventListener('click', async () => {
            busy(learnBtn, true, 'Saving\u2026');
            try {
              const saved = await post(`/api/reports/${encodeURIComponent(S.id)}/skill-gap`, {
                action: 'approve',
                mode: 'learning',
                skill: item.skill,
              });
              S.edits = { ...S.edits, ...saved.edits };
              S.live = saved.live;
              S.saveSeq = (S.saveSeq || 0) + 1;
              editor?.refresh();
              paintLive();
              toast(`Added “Currently learning ${item.skill}” (capped at Listed-only credit until backed by a real project).`);
            } catch (ex) {
              toast(ex.message, true);
            } finally {
              if (learnBtn.isConnected) busy(learnBtn, false);
            }
          });

          fill(modeHost, h('div', { class: 'sg-panel stack' },
            h('div', { class: 'sg-step' },
              h('b', { text: 'Step 1 & 3 \u2014 Verified fundamentals & optional certification' }),
              courses.length
                ? h('div', { class: 'sg-course-list' }, courses.map(c => h('div', { class: 'sg-course-card' },
                  h('div', { class: 'sp-head' },
                    h('b', { text: c.title }),
                    h('span', { class: 'chip chip-plain', text: `${c.type} \u00b7 ${c.cost}` })),
                  h('p', { class: 'muted small', text: `${c.provider} \u00b7 Last verified: ${c.lastVerified}` }),
                  renderAddressRow(c.url))))
                : h('p', { class: 'muted small', text: 'No verified course in catalog yet \u2014 start with official documentation and a small hands-on project (we never invent course names).' }),
              docs ? h('div', { class: 'sg-course-card' },
                h('div', { class: 'sp-head' },
                  h('b', { text: docs.title }),
                  h('span', { class: 'chip chip-plain', text: `${docs.type || 'Official documentation'} \u00b7 ${docs.cost || 'Free'}` })),
                h('p', { class: 'muted small', text: `${docs.provider}${docs.lastVerified ? ` \u00b7 Last verified: ${docs.lastVerified}` : ''}` }),
                renderAddressRow(docs.url)) : null),
            h('div', { class: 'sg-step' },
              h('b', { text: 'Step 2 \u2014 Weekend practice project (earns full credit once built)' }),
              h('p', { class: 'small', text: item.practiceProject || `Build a focused mini-project applying ${item.skill} to ${r.targetRole || 'this role'} and record what you tested or measured.` })),
            h('div', { class: 'btns' }, learnBtn)));
        }
      }

      const yesBtn = h('button', {
        class: 'btn btn-glass btn-sm', type: 'button',
        onclick: () => { activeMode = activeMode === 'yes' ? null : 'yes'; renderMode(); },
      }, 'Yes, I used it (draft bullet)');
      const noBtn = h('button', {
        class: 'btn btn-primary btn-sm', type: 'button',
        onclick: () => { activeMode = activeMode === 'no' ? null : 'no'; renderMode(); },
      }, 'No, show 3-step learning plan');
      if (activeMode) renderMode();

      return h('article', { class: 'lp-item sg-gap-card' },
        h('div', { class: 'lp-head' },
          h('div', { class: 'lp-title-wrap' },
            h('b', { text: item.skill }),
            h('span', { class: `chip ${item.required ? 'chip-missing' : 'chip-plain'}`, text: item.required ? 'Required by JD' : 'Preferred by JD' }),
            h('span', { class: 'chip chip-partial', text: `Current: ${item.currentStatus || 'Absent'}` }),
            item.gain > 0 ? h('span', { class: 'chip chip-met', text: `Up to +${item.gain}% match` }) : null,
            idx < 3 && !focusName ? h('span', { class: 'chip chip-plain', text: `Top ${idx + 1} impact` }) : null),
          inPlan ? h('button', {
            class: 'btn btn-glass btn-sm', type: 'button',
            onclick: () => { closeDialog(); if (!pro) { openUpgradeDialog('tests', true); return; } skillTest(item.skill); },
          }, t?.passed ? 'Skill test passed \u2713' : !pro ? [icon('i-lock', 'ic'), ' 10-Q Skill Test (Infinite)'] : 'Take 10-Q Skill Test') : null),
        h('div', { class: 'sg-ask-row' },
          h('span', { class: 'small', text: 'Do you already have real experience with this skill?' }),
          h('div', { class: 'btns' }, yesBtn, noBtn)),
        modeHost);
    }

    function paintList() {
      const visible = showAll ? ordered : ordered.slice(0, 3);
      fill(listHost, ...visible.map((it, idx) => buildGapCard(it, idx)));
      fill(moreWrap);
      if (!showAll && ordered.length > 3) {
        moreWrap.append(h('button', {
          class: 'btn btn-glass btn-sm', type: 'button',
          onclick: () => { showAll = true; paintList(); },
        }, `Show ${ordered.length - 3} more skill gap${ordered.length - 3 > 1 ? 's' : ''}`));
      }
    }
    if (ordered.length) paintList();

    const body = h('div', { class: 'stack lp-dlg' },
      h('div', {},
        h('h2', { text: `Skill Gaps & Verified Learning Plan \u2014 ${r.targetRole || 'This Role'}` }),
        h('p', { class: 'sub sg-honesty-banner', text: honestyLine })),
      ordered.length ? listHost : h('p', { class: 'muted', text: 'Your resume already demonstrates every skill requested in this job description.' }),
      moreWrap,
      h('div', { class: 'ro-foot-row' },
        h('span', { class: 'muted small', text: 'All addresses stay plain copyable text — we never redirect you to external sites automatically.' }),
        h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => closeDialog() }, 'Done')));
    const dlg = openDialog(body, { wide: true, onClose: () => dlg.classList.remove('lp-dlg-wrap') });
    dlg.classList.add('lp-dlg-wrap');
  }
  function buildSkillsGapBox() {
    const gaps = collectMissingJdSkills();
    if (!gaps.length) return null;
    const topThree = gaps.slice(0, 3);
    return h('div', { class: 'skills-gap-box' },
      h('div', { class: 'sg-top' },
        h('div', {},
          h('b', { text: `Skill Gaps & Learning (${gaps.length})` }),
          h('p', { class: 'muted small', text: 'Click any gap to add a real project/work example you forgot to mention, or view a verified 3-step learning plan.' })),
        h('button', { class: 'btn btn-primary btn-sm sg-lp-btn', type: 'button', onclick: () => openLearningPath() }, 'Review Top Gaps')),
      h('div', { class: 'chips' },
        ...topThree.map(g => h('button', {
          class: 'chip chip-partial sg-chip-btn', type: 'button',
          onclick: () => openLearningPath(g.skill),
        }, `${g.skill}${g.gain ? ` (+${g.gain}%)` : ''} \u00b7 Learn`)),
        gaps.length > 3 ? h('button', {
          class: 'chip chip-plain sg-chip-btn', type: 'button',
          onclick: () => openLearningPath(),
        }, `+${gaps.length - 3} more`) : null));
  }
  function paintRollout() {
    if (!roState) return;
    cards = meta().issues ? buildCards() : [];
    const d = D();
    if (roState.mode === 'all') {
      roHeadTag.textContent = 'Editor';
      roTitle.textContent = S.midTab === 'tests' ? 'Skill tests' : S.midTab === 'certs' ? 'Certificates' : 'All suggestions (section-wise)';
      roSub.textContent = 'Review each section in order, or add suggestions to your Dream CV.';
      paintMid();
      fill(roBody, side);
      fill(roFoot, h('div', { class: 'ro-foot-row' },
        h('span', { class: 'muted small', text: 'Tip: click any red line in Your CV to edit just that line.' }),
        h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => closeRollout() }, 'Done')));
      positionRollout(null, null, null);
      return;
    }
    // Always open SECTION-WISE inline right under the clicked section so the original section stays visible above it
    const { slot, part, group, anchor } = roState;
    const g = group || GROUP_BY_PART[part] || 'details';
    const secTitle = TITLE_BY_GROUP[g] || 'Suggestions';
    const doneInSec = isPartDone(part || g, d);
    roHeadTag.textContent = doneInSec ? '\u2713 Done' : 'Callout';
    roHeadTag.className = `ro-tag ${doneInSec ? 'is-done' : ''}`.trim();
    roTitle.textContent = secTitle;
    const missingMsg = (g === 'summary' && !R.summary) ? 'Your uploaded resume does not have a summary.'
      : (g === 'skills' && !(R.skills || []).length) ? 'Your uploaded resume does not have a skills section.'
        : (g === 'projects' && !(R.projects || []).length) ? 'Your uploaded resume does not have any projects listed.'
          : (g === 'experience' && !(R.experience || []).length) ? 'Your uploaded resume does not have an experience section.'
            : (g === 'education' && !(R.education || []).length) ? 'Your uploaded resume does not list an education section.'
              : null;
    roSub.textContent = g === 'roles' ? 'Pick the target role to show on your Dream CV:'
      : missingMsg ? missingMsg
        : `All ${NAMES[g] || g} items — pick what to keep on your Dream CV:`;

    if (!meta().issues) {
      fill(roBody, h('p', { class: 'muted' }, h('span', { class: 'btn-spin', 'aria-hidden': 'true' }), ' Preparing suggestions for this section\u2026'));
      fill(roFoot, h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => closeRollout() }, 'Close'));
      positionRollout(anchor, part, g);
      return;
    }
    const list = cards.filter(c => c.group === g);
    const liveCards = list.filter(c => stateOf(c, d) !== 'rejected');
    // Unfixed (pending) items stay at top; fixed ("Done") items automatically move down below them
    const ordered = [...liveCards.filter(c => stateOf(c, d) !== 'accepted'), ...liveCards.filter(c => stateOf(c, d) === 'accepted')];
    const goneCards = list.filter(c => stateOf(c, d) === 'rejected');
    const missingBox = missingMsg ? h('div', { class: 'ro-missing-box' }, h('b', { text: 'Missing in Your CV: ' }), missingMsg) : null;
    const extraBtns = [];
    // Refresh option is available on Summary and Experience (Infinite plan tool)
    if (g === 'summary') extraBtns.push(h('button', { class: `btn btn-glass btn-sm ${!pro ? 'is-locked-btn' : ''}`.trim(), type: 'button', onclick: e => refreshPart('summary', e.currentTarget) }, !pro ? icon('i-lock', 'ic') : null, '\u21bb Refresh'));
    if (g === 'experience') extraBtns.push(h('button', { class: `btn btn-glass btn-sm ${!pro ? 'is-locked-btn' : ''}`.trim(), type: 'button', onclick: e => refreshPart('experience', e.currentTarget) }, !pro ? icon('i-lock', 'ic') : null, '\u21bb Refresh wording'));
    const pendingInSec = pickAll(liveCards).filter(c => stateOf(c, d) === 'pending');
    if (pendingInSec.length > 1) extraBtns.push(h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => addAll(g) }, `Apply all in ${NAMES[g] || g} (${pendingInSec.length})`));
    if (g === 'certifications') extraBtns.push(h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => { closeRollout(); addCertificate(); } }, '+ Add certificate'));
    if (g === 'achievements') extraBtns.push(h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => { closeRollout(); addAchievement(); } }, '+ Add achievement'));
    if (g === 'projects') extraBtns.push(h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => { closeRollout(); openProjects(); } }, 'All project ideas'));
    if (g === 'education') extraBtns.push(h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => { closeRollout(); typeOwn('education'); } }, '+ Add degree'));
    const rows = [];
    const doneRows = [];
    let lastSub = null;
    for (const c of ordered) {
      if (c.sub && c.sub !== lastSub && stateOf(c, d) !== 'accepted') { rows.push(h('p', { class: 'sug-sub', text: c.sub })); lastSub = c.sub; }
      const cardNode = focusCardEl(c, d);
      if (slot && (c.origSlot === slot || c.key === slot)) cardNode.classList.add('is-target');
      if (stateOf(c, d) === 'accepted') doneRows.push(cardNode);
      else rows.push(cardNode);
    }
    if (!rows.length && !doneRows.length && !goneCards.length) {
      rows.push(h('p', { class: 'muted small', text: 'No AI suggestions for this section yet. You can edit directly on Dream CV or add your own.' }));
    }
    const hasPendingRows = rows.length > 0;
    const visibleDone = hasPendingRows ? [] : doneRows.slice(0, 4);
    const extraDone = hasPendingRows ? doneRows : doneRows.slice(4);
    fill(roBody,
      missingBox,
      extraBtns.length ? h('div', { class: 'ro-inline-tools' }, ...extraBtns) : null,
      h('div', { class: 'ro-cards' }, ...rows, ...visibleDone),
      extraDone.length ? h('details', { class: 'sug-dismissed ro-done-fold' },
        h('summary', { text: hasPendingRows ? `\u2713 ${extraDone.length} applied in this section` : `\u2713 ${extraDone.length} more fixed item${extraDone.length === 1 ? '' : 's'} in this section` }),
        h('div', { class: 'ro-cards' }, ...extraDone)) : null,
      g === 'skills' ? buildSkillsGapBox() : null,
      goneCards.length ? h('details', { class: 'sug-dismissed' }, h('summary', { text: `Skipped (${goneCards.length})` }), ...goneCards.map(c => focusCardEl(c, d))) : null);

    // Section-by-section Prev / Next navigation
    const secOrder = GROUPS.map(x => x[0]).filter(grp => cards.some(c => c.group === grp) || grp === g);
    const curSecIdx = secOrder.indexOf(g);
    const stepSection = dir => {
      if (!secOrder.length) return;
      const nextGrp = secOrder[(curSecIdx + dir + secOrder.length) % secOrder.length];
      const nextPart = nextGrp === 'roles' ? 'title' : nextGrp;
      const targetAnchor = orig.querySelector(`[data-part="${CSS.escape(nextPart)}"]`) || orig.querySelector(`[data-slot="title"]`);
      linkPart(nextPart, 'orig');
      openRolloutForPart(nextPart, targetAnchor);
    };
    fill(roFoot,
      h('div', { class: 'ro-foot-row' },
        h('div', { class: 'btns' },
          secOrder.length > 1 ? h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => stepSection(-1) }, '\u2190 Prev section') : null,
          secOrder.length > 1 ? h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => stepSection(1) }, 'Next section \u2192') : null),
        h('div', { class: 'btns' },
          h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => closeRollout() }, 'Done'))));
    positionRollout(anchor, part, g);
  }
  function openRolloutForSlot(slot, anchor = null) {
    if (isFree) { openUpgradeDialog('issue'); return; }
    const part = partOf(slot) || 'details';
    const group = GROUP_BY_PART[part] || 'details';
    roState = { mode: 'focus', slot, part, group, anchor };
    paintRollout();
  }
  function openRolloutForPart(part, anchor = null) {
    if (isFree) { openUpgradeDialog('dream'); return; }
    const group = GROUP_BY_PART[part] || part || 'details';
    roState = { mode: 'focus', slot: null, part, group, anchor };
    paintRollout();
  }
  function openRolloutAll(tab = 'sug') {
    if (isFree) { openUpgradeDialog('dream'); return; }
    S.midTab = tab;
    roState = { mode: 'all', tab };
    paintRollout();
  }
  function jumpGroup(g, anchor = null) {
    const part = g === 'roles' ? 'title' : g;
    openRolloutForPart(part, anchor);
  }

  // ---------------------------------------------------------------- linking: a line in one panel lights up in the others
  function dreamToOrig(slot) {
    const d = D(), p = slot.split(':'), i = Number(p[1]);
    if (['name', 'contact', 'title', 'summary'].includes(slot)) return slot === 'contact' ? 'contact' : slot;
    if (p[0] === 'exp' || p[0] === 'proj') {
      const key = p[0] === 'exp' ? 'experience' : 'projects', same = p[0] === 'exp' ? sameJob : sameProj;
      const o = (R[key] || []).findIndex(x => same(x, d[key]?.[i]));
      if (p[2] === 'b') { const c = cards.find(c2 => c2.indent && c2.where(d) === slot); if (c) return c.origSlot; }
      return o < 0 ? null : `${p[0]}:${o}:${p[0] === 'exp' ? 'role' : 'name'}`;
    }
    if (p[0] === 'edu') { const o = (R.education || []).findIndex(x => sameEdu(x, d.education?.[i])); return o < 0 ? null : `edu:${o}:degree`; }
    if (p[0] === 'skill') return (R.skills || []).length ? 'skill:0' : null;
    if (p[0] === 'cert' || p[0] === 'ach') { const key = p[0] === 'cert' ? 'certifications' : 'achievements'; const o = (R[key] || []).findIndex(x => norm(x) === norm(d[key]?.[i])); return o < 0 ? null : `${p[0]}:${o}`; }
    return null;
  }
  function clearLinks() {
    root.querySelectorAll('.spot-red, .spot-green, .spot-amber, .linked, .part-red, .part-green, .part-amber')
      .forEach(x => x.classList.remove('spot-red', 'spot-green', 'spot-amber', 'linked', 'part-red', 'part-green', 'part-amber'));
  }
  const partEl = (box, part) => box?.querySelector(`[data-part="${part}"]`);
  // a whole section: red in Your CV, amber in the Editor, green in the Dream CV
  function showPart(part, from) {
    const o = partEl(orig, part), g = partEl(sheet, part), e = partEl(panes.sug, part);
    o?.classList.add('part-red'); g?.classList.add('part-green'); e?.classList.add('part-amber');
    return { o, g, e };
  }
  function linkPart(part, from) {
    if (!part) { clearLinks(); return; }
    S.lastLink = null;
    S.activePart = part;
    clearLinks();
    const { o, g, e } = showPart(part, from);
    requestAnimationFrame(() => paintArrows?.());
    if (!wide()) return;
    if (from !== 'orig' && o) scrollWithin(left, o);
    if (from !== 'dream' && g) scrollWithin(canvas, g);
  }
  // one line: red in Your CV, the suggestion card amber (green once it is on the Dream CV), the same line green in the Dream CV
  function linkFrom(from, slot, card = null, scroll = true) {
    S.lastLink = [from, slot, card?.key || null];
    const d = D();
    let origSlot = null, dreamSlot = null;
    if (from === 'orig') {
      origSlot = slot;
      card = cards.find(c => c.origSlot === slot && c.where(d)) || cards.find(c => c.origSlot === slot) || null;
      dreamSlot = card?.where(d) || null;
      const em = /^edu:(\d+):(\w+)$/.exec(slot || '');
      if (em && !dreamSlot) {
        const oi = Number(em[1]);
        const di = (d.education || []).findIndex(x => sameEdu(x, R.education?.[oi]));
        if (di >= 0) dreamSlot = `edu:${di}:${em[2]}`;
      }
    }
    else if (from === 'dream') { dreamSlot = slot; origSlot = dreamToOrig(slot); card = cards.find(c => c.where(d) === slot) || (origSlot && cards.find(c => c.origSlot === origSlot)) || null; }
    else { origSlot = card?.origSlot || slot; dreamSlot = card?.where(d) || null; }
    clearLinks();
    const part = partOf(origSlot) || partOf(dreamSlot) || groupOf(card?.group)?.[2];
    S.activePart = part || null;
    const sec = part ? showPart(part, from) : {};
    const target = (box, s2) => { const el = s2 && box?.querySelector(`[data-slot="${CSS.escape(s2)}"]`); return el ? el.closest('li') || el.closest('.r-row') || el : null; };
    const o = target(orig, origSlot), g = target(sheet, dreamSlot);
    const c = card && roBody.querySelector(`[data-key="${CSS.escape(card.key)}"]`);
    o?.classList.add('spot-red'); g?.classList.add('spot-green'); c?.classList.add('linked');
    if (c && !c.classList.contains('on')) c.classList.add('spot-amber');
    requestAnimationFrame(() => paintArrows?.());
    if (!wide() || !scroll) return;
    if (from !== 'orig' && (o || sec.o)) scrollWithin(left, o || sec.o);
    if (from !== 'dream' && (g || sec.g)) scrollWithin(canvas, g || sec.g);
  }

  // ---------------------------------------------------------------- adding what the user really has
  function ask({ title, text, fields, ok, onOk }) {
    const inputs = fields.map(f => h('input', { class: 'input', type: 'text', maxlength: f.max || 200, placeholder: f.placeholder || '', 'aria-label': f.label }));
    const err = h('p', { class: 'err', role: 'alert' });
    const form = h('form', { class: 'stack' }, h('h2', { text: title }), text ? h('p', { class: 'sub', text }) : null,
      fields.map((f, i) => h('label', { class: 'field' }, h('span', { text: f.label }), inputs[i])), err,
      h('div', { class: 'form-actions' }, h('span', {}), h('button', { class: 'btn btn-primary', type: 'submit' }, ok)));
    form.addEventListener('submit', e => { e.preventDefault(); const msg = onOk(inputs.map(x => x.value.trim())); if (msg) err.textContent = msg; else closeDialog(); });
    openDialog(form);
  }
  function addContact() {
    const inp = h('input', { class: 'input', type: 'text', maxlength: 200, placeholder: 'https://github.com/your-username or linkedin.com/in/your-name', 'aria-label': 'Contact or profile link' });
    const err = h('p', { class: 'err', role: 'alert' });
    const picks = [
      ['GitHub', 'https://github.com/'],
      ['LinkedIn', 'https://linkedin.com/in/'],
      ['Portfolio', 'https://'],
      ['LeetCode', 'https://leetcode.com/u/'],
      ['Kaggle', 'https://kaggle.com/'],
      ['Email', ''],
      ['Phone', '+91 '],
    ];
    const form = h('form', { class: 'stack' },
      h('h2', { text: 'Add link or contact detail' }),
      h('p', { class: 'sub', text: 'Add your GitHub, LinkedIn, Portfolio, LeetCode, Email, or Phone right into your CV header.' }),
      h('div', { class: 'add-sec-grid' }, picks.map(([label, prefix]) =>
        h('button', { class: 'add-sec-chip', type: 'button', onclick: () => { inp.value = prefix; inp.focus(); inp.setSelectionRange(prefix.length, prefix.length); } }, `+ ${label}`))),
      h('label', { class: 'field' }, h('span', { text: 'Contact or URL' }), inp),
      err,
      h('div', { class: 'form-actions' }, h('span', {}), h('button', { class: 'btn btn-primary btn-sm', type: 'submit' }, 'Add to CV header')));
    form.addEventListener('submit', e => {
      e.preventDefault();
      const v = inp.value.trim();
      if (v.length < 3) { err.textContent = 'Enter a valid link, email, or phone number.'; return; }
      change(() => { D().contact = [...(D().contact || []), v]; });
      closeDialog();
      toast('Added to CV header.');
    });
    openDialog(form);
  }
  function addCertificate() {
    ask({ title: 'Add a certificate you hold', text: 'Only add certificates and courses you have really finished. Optionally attach your Drive or verification URL.', ok: 'Add to my Dream CV',
      fields: [
        { label: 'Certificate or course', placeholder: 'e.g. AWS Certified Cloud Practitioner', max: 120 },
        { label: 'Issued by (optional)', placeholder: 'e.g. Amazon Web Services', max: 60 },
        { label: 'Year (optional)', placeholder: 'e.g. 2025', max: 4 },
        { label: 'Certificate / Google Drive link (optional)', placeholder: 'https://drive.google.com/... or credential URL', max: 350 },
      ],
      onOk: ([n, by, y, url]) => {
        if (n.length < 3) return 'Type the name of the certificate.';
        if (y && !/^(19|20)\d{2}$/.test(y)) return 'Type the year as four digits, for example 2025.';
        if (url && !/^https?:\/\/\S+$/i.test(url)) return 'Enter a full link starting with https:// or http:// (or leave blank).';
        const line = [n, by && `\u2014 ${by}`, y && `(${y})`].filter(Boolean).join(' ');
        if ((D().certifications || []).some(c => norm(c) === norm(line))) return 'That certificate is already on your Dream CV.';
        change(() => {
          D().certifications = [...(D().certifications || []), line];
          if (url) { S.edits.certLinks ||= {}; S.edits.certLinks[line] = url; }
        });
        toast('Certificate added to your Dream CV.');
        return '';
      } });
  }
  function editCertLink(certLine) {
    const cur = S.edits.certLinks?.[certLine] || '';
    const inp = h('input', { class: 'input', type: 'url', value: cur, maxlength: 350, placeholder: 'https://drive.google.com/... or verification URL', 'aria-label': 'Certificate link' });
    const err = h('p', { class: 'err', role: 'alert' });
    const form = h('form', { class: 'stack' },
      h('h2', { text: 'Certificate link (optional)' }),
      h('p', { class: 'sub', text: certLine }),
      h('label', { class: 'field' }, h('span', { text: 'Google Drive or credential verification link' }), inp),
      err,
      h('div', { class: 'form-actions' },
        cur ? h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => { change(() => { delete S.edits.certLinks[certLine]; }); closeDialog(); toast('Certificate link removed.'); } }, 'Remove link') : h('span', {}),
        h('button', { class: 'btn btn-primary btn-sm', type: 'submit' }, 'Save link')));
    form.addEventListener('submit', e => {
      e.preventDefault();
      const v = inp.value.trim();
      if (v && !/^https?:\/\/\S+$/i.test(v)) { err.textContent = 'Enter a valid URL starting with https:// or http://.'; return; }
      change(() => { S.edits.certLinks ||= {}; if (v) S.edits.certLinks[certLine] = v; else delete S.edits.certLinks[certLine]; });
      closeDialog();
      toast(v ? 'Certificate link saved.' : 'Certificate link cleared.');
    });
    openDialog(form);
  }
  function editProjectLink(idx) {
    const p = D().projects?.[idx];
    if (!p) return;
    const cur = p.link || '';
    const inp = h('input', { class: 'input', type: 'url', value: cur, maxlength: 350, placeholder: 'https://github.com/user/repo or live app URL', 'aria-label': 'GitHub or live link' });
    const err = h('p', { class: 'err', role: 'alert' });
    const form = h('form', { class: 'stack' },
      h('h2', { text: 'GitHub or Live link (optional)' }),
      h('p', { class: 'sub', text: p.name || 'Project' }),
      h('label', { class: 'field' }, h('span', { text: 'Repository or live deployment URL' }), inp),
      err,
      h('div', { class: 'form-actions' },
        cur ? h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => { change(() => { delete D().projects[idx].link; }); closeDialog(); toast('Project link removed.'); } }, 'Remove link') : h('span', {}),
        h('button', { class: 'btn btn-primary btn-sm', type: 'submit' }, 'Save link')));
    form.addEventListener('submit', e => {
      e.preventDefault();
      const v = inp.value.trim();
      if (v && !/^https?:\/\/\S+$/i.test(v)) { err.textContent = 'Enter a valid URL starting with https:// or http://.'; return; }
      change(() => { if (v) D().projects[idx].link = v; else delete D().projects[idx].link; });
      closeDialog();
      toast(v ? 'Project link saved.' : 'Project link removed.');
    });
    openDialog(form);
  }
  function openBlankMetricModal(slot, blankIdx = 0) {
    const raw = textOfSlot(D(), slot);
    if (!raw) return;
    const matches = [...raw.matchAll(/\[[^\]]{0,40}\]/g)];
    if (!matches.length) return;
    const target = matches[Math.min(blankIdx, matches.length - 1)];
    const token = target[0];
    const start = target.index;
    const end = start + token.length;
    const inp = h('input', { class: 'input', type: 'text', maxlength: 120, placeholder: token === '[X]' ? 'e.g. 32 or 1,500+' : 'Write your real result here', 'aria-label': 'Your real metric' });
    const err = h('p', { class: 'err', role: 'alert' });
    const removePlaceholder = () => {
      // Remove optional clause like ", saving [X]% in costs" if short, else drop [X] token cleanly
      let next = raw.slice(0, start) + raw.slice(end);
      next = next.replace(/,\s*(?:saving|improving|reducing|cutting|increasing)?\s*%?\s*(?:in\s+\w+)?\s*$/i, '')
        .replace(/\s+%/g, '').replace(/\s{2,}/g, ' ').replace(/\s+([,.;])/g, '$1').trim();
      change(() => setSlot(D(), slot, stripNumericBlanks(next) || raw.replace(token, '').trim()));
      closeDialog();
      toast('Metric placeholder removed.');
    };
    const form = h('form', { class: 'stack' },
      h('h2', { text: 'Enter real project / work number' }),
      h('p', { class: 'sub', text: 'Replace [X] with your verified number so your ATS proof is accurate—or remove the placeholder if you prefer.' }),
      h('div', { class: 'swap-same' }, withBlanksText(raw)),
      h('label', { class: 'field' }, h('span', { text: 'Real value for ' + token }), inp),
      err,
      h('div', { class: 'form-actions' },
        h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: removePlaceholder }, 'Remove metric'),
        h('button', { class: 'btn btn-primary btn-sm', type: 'submit' }, 'Save number')));
    form.addEventListener('submit', e => {
      e.preventDefault();
      const val = inp.value.trim();
      if (!val) { err.textContent = 'Enter a number/value or click Remove metric.'; return; }
      const updated = (raw.slice(0, start) + val + raw.slice(end)).replace(/\s{2,}/g, ' ').trim();
      change(() => setSlot(D(), slot, updated));
      closeDialog();
      toast('Metric updated cleanly.');
    });
    openDialog(form);
  }
  function addAchievement() {
    ask({ title: 'Add an achievement', text: 'Something you really did: a prize, a ranking, a result. Use real numbers only.', ok: 'Add', fields: [{ label: 'Achievement', placeholder: 'e.g. Won first prize at the college hackathon (2023)', max: 300 }],
      onOk: ([v]) => { if (v.length < 6) return 'Write the achievement in a few words.'; change(() => { D().achievements = [...(D().achievements || []), v]; }); toast('Achievement added.'); return ''; } });
  }
  function editCustomSection(idx) {
    const cs = D().customSections?.[idx];
    if (!cs) return;
    const titleInp = h('input', { class: 'input', type: 'text', maxlength: 80, value: cs.title || '', 'aria-label': 'Section title' });
    const linkInp = h('input', { class: 'input', type: 'url', maxlength: 350, value: cs.link || '', placeholder: 'https://github.com/... or portfolio/publication URL (optional)', 'aria-label': 'Optional link URL' });
    const itemsBox = h('textarea', { class: 'input', rows: 5, value: (cs.items || []).join('\n'), placeholder: 'One bullet or entry per line', 'aria-label': 'Section entries' });
    const err = h('p', { class: 'err', role: 'alert' });
    const form = h('form', { class: 'stack' },
      h('h2', { text: `Edit “${cs.title || 'Custom section'}”` }),
      h('label', { class: 'field' }, h('span', { text: 'Section title (anything you need)' }), titleInp),
      h('label', { class: 'field' }, h('span', { text: 'Link / URL (optional — GitHub, Portfolio, Drive)' }), linkInp),
      h('label', { class: 'field' }, h('span', { text: 'Entries / bullet points (one per line)' }), itemsBox),
      err,
      h('div', { class: 'form-actions' },
        h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => {
          change(() => { D().customSections.splice(idx, 1); });
          closeDialog();
          toast('Custom section removed.');
        } }, 'Delete section'),
        h('button', { class: 'btn btn-primary btn-sm', type: 'submit' }, 'Save section')));
    form.addEventListener('submit', e => {
      e.preventDefault();
      const t = titleInp.value.trim();
      const u = linkInp.value.trim();
      const items = itemsBox.value.split(/\r?\n/).map(x => x.trim()).filter(Boolean).slice(0, 25);
      if (t.length < 2) { err.textContent = 'Enter a section title.'; return; }
      if (u && !/^https?:\/\/\S+$/i.test(u)) { err.textContent = 'Enter a full link starting with https:// or http:// (or leave blank).'; return; }
      if (!items.length && !u) { err.textContent = 'Add at least one line or a link, or delete this section.'; return; }
      change(() => { D().customSections[idx] = { title: t, items, ...(u ? { link: u } : {}) }; });
      closeDialog();
      toast(`Updated “${t}”.`);
    });
    openDialog(form);
  }
  function openAddSectionModal() {
    const d = D();
    const std = [
      ['summary', 'Summary', () => typeOwn('summary'), !!d.summary],
      ['experience', 'Experience', () => typeOwn('experience'), !!(d.experience || []).length],
      ['skills', 'Skills', () => typeOwn('skills'), !!(d.skills || []).length],
      ['projects', 'Projects', () => typeOwn('projects'), !!(d.projects || []).length],
      ['education', 'Education', () => typeOwn('education'), !!(d.education || []).length],
      ['certifications', 'Certifications', addCertificate, !!(d.certifications || []).length],
      ['achievements', 'Achievements / Awards', addAchievement, !!(d.achievements || []).length],
    ];
    const presets = ['GitHub / Profiles', 'Volunteering', 'Publications', 'Languages', 'Open Source', 'Positions of Responsibility', 'Relevant Coursework'];
    const titleInp = h('input', { class: 'input', type: 'text', maxlength: 80, placeholder: 'Type any section name (e.g. GitHub Profiles, Volunteering, Hobbies, Patents)', 'aria-label': 'Custom section title' });
    const linkInp = h('input', { class: 'input', type: 'url', maxlength: 350, placeholder: 'https://github.com/... or portfolio/publication URL (optional)', 'aria-label': 'Optional link URL' });
    const itemsBox = h('textarea', { class: 'input', rows: 4, placeholder: 'Write one item or bullet per line\ne.g. Open-source contributor to React & FastAPI tooling (120+ stars)', 'aria-label': 'Section content' });
    const err = h('p', { class: 'err', role: 'alert' });
    const form = h('form', { class: 'stack' },
      h('h2', { text: 'Add any section' }),
      h('p', { class: 'sub', text: 'Pick a standard or suggested section below, or type any custom section title & optional GitHub/profile link.' }),
      h('div', { class: 'stack' }, h('b', { text: 'Standard sections' }),
        h('div', { class: 'add-sec-grid' }, std.map(([k, label, fn, exists]) =>
          h('button', { class: 'add-sec-chip', type: 'button', onclick: () => {
            closeDialog();
            if (exists && !['certifications', 'achievements'].includes(k)) jumpGroup(k);
            else fn();
          } }, exists && !['certifications', 'achievements'].includes(k) ? `${label} ✓` : `+ ${label}`)))),
      h('div', { class: 'stack' }, h('b', { text: 'Popular extras or type your own' }),
        h('div', { class: 'add-sec-grid' },
          ...presets.map(p => h('button', { class: 'add-sec-chip', type: 'button', onclick: () => {
            titleInp.value = p;
            if (/github/i.test(p)) { linkInp.focus(); } else { itemsBox.focus(); }
          } }, `+ ${p}`)),
          h('button', { class: 'add-sec-chip', type: 'button', onclick: () => { titleInp.value = ''; titleInp.focus(); } }, '+ Type anything...')),
        h('label', { class: 'field' }, h('span', { text: 'Section title (can be anything)' }), titleInp),
        h('label', { class: 'field' }, h('span', { text: 'Link / URL (optional — e.g. GitHub, Portfolio, Publication)' }), linkInp),
        h('label', { class: 'field' }, h('span', { text: 'Items / bullet points (one per line)' }), itemsBox)),
      err,
      h('div', { class: 'form-actions' }, h('span', {}), h('button', { class: 'btn btn-primary btn-sm', type: 'submit' }, 'Add section to Dream CV')));
    form.addEventListener('submit', e => {
      e.preventDefault();
      const t = titleInp.value.trim();
      const u = linkInp.value.trim();
      const items = itemsBox.value.split(/\r?\n/).map(x => x.trim()).filter(Boolean).slice(0, 25);
      if (t.length < 2) { err.textContent = 'Enter a section title (it can be anything you need).'; return; }
      if (u && !/^https?:\/\/\S+$/i.test(u)) { err.textContent = 'Enter a full link starting with https:// or http:// (or leave blank).'; return; }
      if (!items.length && !u) { err.textContent = 'Add at least one bullet line or a link for this section.'; return; }
      change(() => { D().customSections = [...(D().customSections || []), { title: t, items, ...(u ? { link: u } : {}) }]; });
      const idx = (D().customSections || []).length - 1;
      closeDialog();
      toast(`“${t}” added to your Dream CV.`);
      requestAnimationFrame(() => {
        const secEl = sheet?.querySelector(`section.r-sec[data-part="custom:${idx}"]`);
        if (secEl) { if (wide()) scrollWithin(canvas, secEl); else secEl.scrollIntoView({ block: 'center' }); }
      });
    });
    openDialog(form);
  }

  // ---------------------------------------------------------------- AI: suggestions, research, refresh one part
  async function loadSuggestions(btn, fresh = false) {
    if (S.loading) return;
    S.loading = true;
    if (btn) busy(btn, true, 'Thinking\u2026');
    if (!fresh) paintSuggestions();
    try {
      const seqAtStart = S.saveSeq || 0;
      await saveNow();
      const d = await post(`/api/reports/${encodeURIComponent(S.id)}/dream`, { part: 'all' });
      if (!S) return;
      S.report.dream = { ...(S.report.dream || {}), ...d.dream };
      if (!S.edits.dream || !hasDreamContent(S.edits.dream)) S.edits.dream = seedBase(d.doc);
      if (d.template && !S.dirty) S.edits.template = d.template;
      if ((S.saveSeq || 0) === seqAtStart && !S.dirty) S.live = d.live;
      if (fresh) toast('New suggestions ready. Your Dream CV did not change.');
    } catch (ex) { toast(ex.message, true); }
    finally { if (S) S.loading = false; if (btn?.isConnected) busy(btn, false); }
    paintOrig();
    editor?.refresh();
    paintLive();
    if (!(meta().certifications || []).length) research();
  }
  async function research(btn) {
    if (S.researching) return;
    S.researching = true;
    paintSuggestions();
    try {
      const d = await post(`/api/reports/${encodeURIComponent(S.id)}/dream`, { part: 'research' });
      if (S) S.report.dream = { ...(S.report.dream || {}), ...d.dream };
    } catch (ex) { toast(ex.message, true); }
    finally { if (S) S.researching = false; if (btn?.isConnected) busy(btn, false); }
    editor?.refresh({ sheet: false });
  }
  async function refreshPart(part, btn) {
    if (isFree) { openUpgradeDialog('dream'); return; }
    if (!pro) { openUpgradeDialog(part === 'research' ? 'projects' : 'refresh', true); return; }
    if (part === 'research') { if (btn) busy(btn, true, '\u2026'); return research(btn); }
    if (btn) busy(btn, true, '\u2026');
    try {
      await saveNow();
      const d = await post(`/api/reports/${encodeURIComponent(S.id)}/dream`, { part, dream: D() });
      S.report.dream = { ...(S.report.dream || {}), ...d.dream };
      if (part === 'experience') S.expRefreshed = true;
      toast(part === 'experience' ? 'Fresh wording options ready for Experience.' : 'New 1-2 line summary ready.');
      editor?.refresh({ sheet: true });
    } catch (ex) { toast(ex.message, true); }
    finally { if (btn?.isConnected) busy(btn, false); }
  }

  // ---------------------------------------------------------------- Certificates and Skill tests (as before)
  function paintCerts() {
    const mine = D().certifications || [];
    const heldNorm = mine.map(norm).join(' | ');
    const recs = recommendedJdCerts().filter(c => !heldNorm.includes(norm(c.name))).slice(0, 6);
    fill(panes.certs,
      h('div', { class: 'cert-add-box' },
        h('div', {},
          h('b', { text: 'Your Certificates & Verification Links' }),
          h('p', { class: 'muted small', text: 'Add any certificate you hold and attach its Google Drive / credential verification link.' })),
        h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: addCertificate }, '+ Add a certificate')),
      mine.length ? h('div', { class: 'cert-list' },
        h('b', { text: 'On your Dream CV' }),
        mine.map(c => h('div', { class: 'dis-row' },
          h('span', { text: c }),
          h('div', { class: 'btns' },
            h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => editCertLink(c) }, S.edits.certLinks?.[c] ? 'Edit document link' : '+ Attach Drive / proof link'),
            h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => change(() => { D().certifications = D().certifications.filter(x => x !== c); delete S.edits.certLinks?.[c]; }) }, 'Remove'))))) : null,
      h('div', { class: 'cert-rec-section stack' },
        h('div', {},
          h('b', { text: `Recommended Certifications for ${r.targetRole || 'this JD'}` }),
          h('p', { class: 'muted small', text: 'Official provider programs matched to your resume & Job Description:' })),
        ...(recs.length ? recs.map(c => {
          const site = resolveCertSite(c);
          return h('article', { class: 'sug cert-rec-card' },
            h('div', { class: 'sug-body' },
              h('div', { class: 'sug-h' },
                h('span', { class: 'chip chip-brand', text: c.issuer || 'Official Provider' }),
                c.skill ? h('span', { class: 'chip chip-plain', text: c.skill }) : null),
              h('b', { text: c.name }),
              c.why ? h('p', { class: 'muted small', text: c.why }) : null,
              h('div', { class: 'btns cert-rec-actions' },
                site?.url ? h('a', {
                  class: 'btn btn-primary btn-sm',
                  href: site.url,
                  target: '_blank',
                  rel: 'noopener noreferrer',
                }, `Open on ${site.title || c.issuer || 'Official site'} \u2197`) : null,
                h('button', {
                  class: 'btn btn-glass btn-sm',
                  type: 'button',
                  onclick: async () => {
                    const how = await choose(`Add ${c.name}?`, 'Add once completed or if currently in progress.', [['held', 'Completed — add to CV'], ['progress', 'In progress — add to CV']]);
                    if (!how) return;
                    const line = `${c.name}${c.issuer ? ` \u2014 ${c.issuer}` : ''}${how === 'progress' ? ' (in progress)' : ''}`;
                    change(() => { D().certifications = [...(D().certifications || []), line]; });
                    toast('Added to your Dream CV.');
                  },
                }, '+ Add to CV'))));
        }) : [h('p', { class: 'muted small', text: 'All recommended certifications for this JD are already on your Dream CV.' })])));
  }
  function paintTests() {
    if (!pro) {
      fill(panes.tests,
        h('div', { class: 'kw-lock-card' },
          h('b', { text: '10-Question Skill Tests require Infinite (₹499)' }),
          h('p', { class: 'muted small', text: 'Prove your JD skills through interactive skill assessments and add verified skills to your Dream CV.' }),
          h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => openUpgradeDialog('tests', !isFree) }, icon('i-lock', 'ic'), 'Unlock Skill Tests')));
      return;
    }
    const res = S.report.skillTests || {};
    const on = new Set((D().skills || []).flatMap(g => g.items || []).map(norm));
    const list = (r.learningPlan || []);
    fill(panes.tests, h('p', { class: 'sub', text: 'Think you already know one of these job skills? Take a 10-question test. Get 7 or more right and the skill goes on your Dream CV as one you proved.' }),
      ...(list.length ? list.map(p => {
        const t = res[p.skill], added = on.has(norm(p.skill));
        const go = h('button', { class: `btn ${t?.passed ? 'btn-glass' : 'btn-primary'} btn-sm`, type: 'button', onclick: () => skillTest(p.skill) }, t ? 'Try again' : 'Take the test');
        return h('div', { class: `test-row ${t?.passed ? 'is-pass' : ''}` },
          h('div', {}, h('b', { text: p.skill }), h('small', { class: 'muted', text: t ? `Best try: ${t.right} of ${t.total}${t.passed ? ' \u00b7 passed' : ' \u00b7 not passed yet'}` : `${p.label || 'Not found'} in your resume` })),
          added ? h('span', { class: 'chip chip-met' }, icon('i-check'), 'On your Dream CV') : go);
      }) : [h('p', { class: 'muted', text: 'Your resume already shows every skill this job names.' })]));
  }

  // ---------------------------------------------------------------- Projects dialog and Versions
  function openProjects() {
    if (isFree) { openUpgradeDialog('dream'); return; }
    const ideas = meta().projectIdeas || [];
    const body = h('div', { class: 'stack projects-dlg' }, h('h2', { text: 'Projects that would strengthen your profile' }),
      h('p', { class: 'sub', text: 'Chosen for this job and company, to show skills your CV does not show yet. Open How to build for a detailed plan. Add one to your Dream CV only after you have built it.' }),
      ...(ideas.length ? ideas.map(p => h('article', { class: 'project-card' }, h('h3', { text: p.title }), p.summary ? h('p', { text: p.summary }) : null,
        p.why ? h('p', { class: 'small' }, h('b', { text: 'Why it helps: ' }), p.why) : null,
        (p.skills || []).length ? h('div', { class: 'chips' }, p.skills.map(x => h('span', { class: 'chip chip-plain', text: x }))) : null,
        h('div', { class: 'btns' }, h('button', { class: `btn ${pro ? 'btn-primary' : 'btn-glass'} btn-sm`, type: 'button', onclick: () => { closeDialog(); openGuide(p); } }, !pro ? icon('i-lock', 'ic') : null, pro ? 'How to build' : 'How to build (Infinite)'))))
        : [h('p', { class: 'muted', text: S.researching ? 'Researching this job and company\u2026' : 'No project ideas yet.' })]));
    openDialog(body, { wide: true });
  }
  function saveVersion(name) {
    if (!pro) { openUpgradeDialog('versions', !isFree); return; }
    const v = { id: Math.random().toString(36).slice(2, 12).padEnd(10, '0').replace(/[^a-z0-9]/g, '0'), name: name.slice(0, 60), at: Math.floor(Date.now() / 1000), template: S.edits.template, dream: clone(D()) };
    S.edits.versions = [v, ...(S.edits.versions || [])].slice(0, 12);
    queueSave();
  }
  function openVersions() {
    if (!pro) { openUpgradeDialog('versions', !isFree); return; }
    const body = h('div', { class: 'stack' });
    const draw = () => {
      const name = h('input', { class: 'input', type: 'text', maxlength: 60, placeholder: `${D().title || 'My resume'} \u00b7 ${fmtDate(Date.now() / 1000)}`, 'aria-label': 'Version name' });
      const saveBtn = h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => { saveVersion(name.value.trim() || name.placeholder); toast('Version saved.'); draw(); } }, 'Save this version');
      fill(body, h('h2', { text: 'Versions of this resume' }),
        h('p', { class: 'sub', text: 'Save a copy before you try something new. Up to 12 versions are kept. They are also listed in My Resumes.' }),
        h('div', { class: 'row2' }, name, saveBtn),
        ...((S.edits.versions || []).length ? S.edits.versions.map(v => h('div', { class: 'dis-row' },
          h('div', {}, h('b', { text: v.name }), h('small', { class: 'muted', text: ` \u00b7 ${fmtDate(v.at)} \u00b7 ${TEMPLATES.find(t => t.id === v.template)?.name || v.template}` })),
          h('div', { class: 'btns' }, h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => { change(() => { S.edits.dream = clone(v.dream); S.edits.template = v.template; }); closeDialog(); toast(`\u201c${v.name}\u201d restored. Press Undo to go back.`); } }, 'Restore'),
            h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => { S.edits.versions = S.edits.versions.filter(x => x.id !== v.id); queueSave(); draw(); } }, 'Delete'))))
          : [h('p', { class: 'muted', text: 'No saved versions yet.' })]));
    };
    draw();
    openDialog(body);
  }

  // ---------------------------------------------------------------- painting
  function paintInfo() {
    const blanks = blanksIn(D());
    const fc = meta().factCheck || {};
    const fcBits = [fc.numbers && `${fc.numbers} number${fc.numbers > 1 ? 's' : ''} your resume does not show turned into [X]`, fc.leadership && `${fc.leadership} overstated claim${fc.leadership > 1 ? 's' : ''} toned down`,
      (fc.skillsKeptOut || []).length && `kept out, because your resume does not show them: ${fc.skillsKeptOut.join(', ')}`].filter(Boolean);
    fill(info, blanks ? h('div', { class: 'box warn' }, h('b', { text: `${blanks} blank${blanks > 1 ? 's' : ''} to fill. ` }), 'A yellow [X] or [Describe \u2026] needs a real fact from you. Click it in the Dream CV and type it, or delete it.') : null,
      fcBits.length ? h('div', { class: 'box' }, h('b', { text: 'Fact check of the suggestions: ' }), fcBits.join(' \u00b7 ')) : null);
  }
  function paintMid() {
    const no = rejected(); const open = cards.filter(c => !c.where(D()) && !c.secondary && !c.idea && !no.has(c.key)).length;
    sugCount.hidden = !open;
    sugCount.textContent = String(open || '');
    midTabs.querySelectorAll('.st-tab').forEach(b => {
      const on = b.dataset.mid === S.midTab, n = b.dataset.mid === 'sug' ? open : 0;
      b.classList.toggle('active', on); b.setAttribute('aria-selected', String(on));
      const c = b.querySelector('.cnt'); c.hidden = !n; c.textContent = String(n || '');
    });
    Object.entries(panes).forEach(([k, el]) => { el.hidden = k !== S.midTab; });
    ({ sug: paintSuggestions, certs: paintCerts, tests: paintTests })[S.midTab]();
  }
  function paintTools() {
    undoBtn.disabled = !S.past.length; redoBtn.disabled = !S.future.length;
    undoAllBtn.disabled = !hasDreamContent(D());
    const curTpl = TEMPLATES.find(t => t.id === S.edits.template) || TEMPLATES[0];
    tplSwatch.className = `sw sw-${curTpl.id}`;
    tplLabel.textContent = `Theme: ${curTpl.name}`;
  }

  // phones and small screens: toggle between Your CV and Dream CV (Editor is always a roll-out pop-up)
  const switcher = h('div', { class: 'st-switch', role: 'tablist', 'aria-label': 'Panels' },
    [['orig', 'Your CV'], ['dream', 'Dream CV']].map(([k, label]) =>
      h('button', { type: 'button', role: 'tab', class: 'st-tab', 'data-panel': k, onclick: () => { S.panel = k; paintPanel(); } }, label)));
  // 50-50 Split: Your CV (left) | Dream CV (right), with draggable divider + curved directional SVG connector arrows
  const grip = n => h('div', { class: `col-grip g${n}`, role: 'separator', 'aria-orientation': 'vertical', 'aria-label': 'Drag to change the panel width', title: 'Drag to resize. Double-click to reset to 50-50.', tabindex: '0' });
  const g1 = grip(1);
  const arrowSvg = s('svg', { class: 'map-arrows', 'aria-hidden': 'true' });
  const cols = h('div', { class: 'ed-cols st-cols' }, left, g1, canvas, arrowSvg);
  let hoverPart = null;
  function origAnchorFor(part, done) {
    if (part === 'details') {
      const head = orig.querySelector('.r-head, .r-side');
      if (!head) return null;
      return (done && head.querySelector('.sec-done-chip')) || head.querySelector('h1') || head;
    }
    if (part === 'title') {
      const t = orig.querySelector('[data-slot="title"]');
      const row = t?.parentElement;
      if (done) {
        const chip = row?.querySelector('.sec-done-chip');
        if (chip) return chip;
      }
      return row || t;
    }
    const sec = orig.querySelector(`section.r-sec[data-part="${CSS.escape(part)}"]`);
    if (!sec) return null;
    const h2 = sec.querySelector(':scope > h2');
    if (done) {
      return h2?.querySelector('.sec-done-chip')
        || sec.querySelector(':scope > .orig-missing-line .fix-pop-btn.is-done')
        || sec.querySelector('.sec-done-chip')
        || h2;
    }
    // Always anchor from the far right ("last") edge of the section heading row so the dotted arrow never crosses over resume text
    return h2
      || sec.querySelector(':scope > .orig-missing-line')
      || sec;
  }
  function dreamAnchorFor(part) {
    if (part === 'details') {
      return sheet?.querySelector('.r-head h1, .r-side h1, .r-head, .r-side') || null;
    }
    if (part === 'title') {
      return sheet?.querySelector('[data-slot="title"]')
        || sheet?.querySelector('.role-pick-btn')
        || sheet?.querySelector('[data-part="title"]');
    }
    const sec = sheet?.querySelector(`section.r-sec[data-part="${CSS.escape(part)}"]`);
    return sec?.querySelector(':scope > h2') || sec || null;
  }
  function paintArrows() {
    if (!arrowSvg.isConnected) return;
    if (!wide() || S.leftHidden) { arrowSvg.replaceChildren(); return; }
    const cr = cols.getBoundingClientRect();
    const w = Math.round(cr.width), ht = Math.round(cr.height);
    if (!w || !ht) return;
    arrowSvg.setAttribute('viewBox', `0 0 ${w} ${ht}`);
    const d = D(), lr = left.getBoundingClientRect(), dr = canvas.getBoundingClientRect();
    const jumpBottom = jumpBar ? jumpBar.getBoundingClientRect().bottom + 2 : lr.top + 8;
    const leftMinY = Math.max(lr.top + 8, jumpBottom);
    const active = hoverPart || S.activePart || S.lastLink?.[1]?.split(':')[0] || null;
    const headLen = 7, headHalf = 3.1;
    const parts = ['title', ...effectiveOrder(d)];
    const raw = [];
    for (const part of parts) {
      const done = isPartDone(part, d);
      const isAct = active === part || (active && partOf(active) === part);
      if (!done && !isAct) continue;   // dotted green arrows from every Done badge, plus dotted red arrow for active pending section
      const oEl = origAnchorFor(part, done);
      const gEl = dreamAnchorFor(part);
      if (!oEl || !gEl) continue;
      const or = oEl.getBoundingClientRect(), gr = gEl.getBoundingClientRect();
      const oy = (or.top + or.bottom) / 2, gy = (gr.top + gr.bottom) / 2;
      // Vanish smoothly once scrolled above the sticky bar / top edge or below the viewport bottom
      if (oy < leftMinY + 2 || oy > lr.bottom - 8 || gy < dr.top + 8 || gy > dr.bottom - 8) continue;
      const x1 = Math.max(8, Math.min(lr.right - cr.left + 2, or.right - cr.left + (done ? 6 : 2)));
      const y1 = (or.top + or.bottom) / 2 - cr.top;
      const tipX = Math.max(x1 + 26, Math.max(dr.left - cr.left + 2, gr.left - cr.left - 6));
      const y2 = (gr.top + gr.bottom) / 2 - cr.top;
      // Avoid drawing two arrows stacked virtually on top of each other in the same spot
      const collides = raw.find(prev => Math.abs(prev.y1 - y1) < 16 && Math.abs(prev.y2 - y2) < 16);
      if (collides) {
        if (isAct && !collides.isAct) raw.splice(raw.indexOf(collides), 1);
        else continue;
      }
      raw.push({ part, done, isAct, x1, y1, tipX, y2 });
    }
    // Sort vertically so adjacent curves get distinct horizontal inflection lanes and never trace the same pixels
    raw.sort((a, b) => a.y1 - b.y1);
    const ordered = [...raw.filter(r => !r.isAct), ...raw.filter(r => r.isAct)];
    const kids = [];
    raw.forEach((a, idx) => { a.lane = idx; });
    for (const a of ordered) {
      const { done, isAct, x1, y1, lane } = a;
      let { tipX, y2 } = a;
      // Gently stagger vertical target only if a sibling arrow shares almost the same y2 row
      const sameRowIdx = raw.filter(b => b !== a && Math.abs(b.y2 - y2) < 12 && b.lane < lane).length;
      if (sameRowIdx > 0) y2 += (sameRowIdx % 2 === 1 ? 7 : -7);
      const laneStagger = (lane % 4) * 5;
      tipX = Math.max(x1 + 26, tipX - laneStagger);
      const baseX = tipX - headLen;
      const span = Math.max(24, baseX - x1);
      const t = 0.34 + (lane % 4) * 0.08;
      // Exit horizontally from Done badge and arrive strictly horizontally into the back of the straight arrowhead
      const c1x = x1 + span * t;
      const c2x = baseX - span * (0.82 - t);
      const pathD = `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${c1x.toFixed(1)} ${y1.toFixed(1)}, ${c2x.toFixed(1)} ${y2.toFixed(1)}, ${baseX.toFixed(1)} ${y2.toFixed(1)}`;
      const cls = done ? 'green' : isAct ? 'red' : 'amber';
      const actCls = isAct ? 'is-act' : '';
      const pts = `${baseX.toFixed(1)},${(y2 - headHalf).toFixed(1)} ${tipX.toFixed(1)},${y2.toFixed(1)} ${baseX.toFixed(1)},${(y2 + headHalf).toFixed(1)}`;
      kids.push(s('circle', { cx: x1.toFixed(1), cy: y1.toFixed(1), r: isAct ? '2.4' : '1.9', class: `arr-dot arr-${cls} ${actCls}`.trim() }));
      kids.push(s('path', { d: pathD, class: `arr-path arr-${cls} ${actCls}`.trim() }));
      kids.push(s('polygon', { points: pts, class: `arr-head arr-${cls} ${actCls}`.trim() }));
    }
    arrowSvg.replaceChildren(...kids);
  }
  orig.addEventListener('mouseover', e => {
    const p = e.target.closest?.('[data-part]')?.dataset.part || (e.target.closest?.('[data-slot="title"]') ? 'title' : null);
    if (p !== hoverPart) { hoverPart = p; requestAnimationFrame(paintArrows); }
  });
  orig.addEventListener('mouseleave', () => { if (hoverPart) { hoverPart = null; requestAnimationFrame(paintArrows); } });
  let widths = (() => { try { const w = JSON.parse(localStorage.getItem(COLS)); return Array.isArray(w) && w.length === 2 && w.every(x => x > 0.2) ? w : null; } catch { return null; } })() || [1, 1];
  function applyCols() {
    if (!wide()) { cols.style.gridTemplateColumns = ''; return; }
    const [a, b] = widths;
    cols.style.gridTemplateColumns = S.leftHidden ? 'minmax(0, 1fr)' : `minmax(0, ${a}fr) 12px minmax(0, ${b}fr)`;
    applyZoom();
  }
  const dragGrip = (el, i) => {
    el.addEventListener('pointerdown', e => {
      if (!wide()) return;
      e.preventDefault();
      el.setPointerCapture(e.pointerId);
      el.classList.add('dragging');
      const x0 = e.clientX, w0 = [...widths], total = cols.clientWidth || 1, sum = w0[0] + w0[1];
      const move = ev => {
        const d = ((ev.clientX - x0) / total) * sum;
        const a = Math.max(0.35, w0[i] + d), b = Math.max(0.35, w0[i] + w0[i + 1] - a);
        widths[i] = w0[i] + w0[i + 1] - b; widths[i + 1] = b;
        requestAnimationFrame(() => { applyCols(); paintArrows(); });
      };
      const up = () => { el.classList.remove('dragging'); el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up); localStorage.setItem(COLS, JSON.stringify(widths)); requestAnimationFrame(paintArrows); };
      el.addEventListener('pointermove', move);
      el.addEventListener('pointerup', up);
    });
    el.addEventListener('keydown', e => {
      if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
      e.preventDefault();
      const d = e.key === 'ArrowLeft' ? -0.05 : 0.05;
      if (widths[i] + d < 0.35 || widths[i + 1] - d < 0.35) return;
      widths[i] += d; widths[i + 1] -= d; applyCols(); localStorage.setItem(COLS, JSON.stringify(widths)); requestAnimationFrame(paintArrows);
    });
    el.addEventListener('dblclick', () => { widths = [1, 1]; localStorage.removeItem(COLS); applyCols(); requestAnimationFrame(paintArrows); });
  };
  dragGrip(g1, 0);
  addEventListener('resize', () => { applyCols(); requestAnimationFrame(paintArrows); });
  // keep the dark header clean and put the action toolbar neatly below it so nothing wraps/overlaps
  const topBar = document.querySelector('.rep-shell .sf-bar');
  if (topBar) { topBar.querySelectorAll('.ed-toolbar').forEach(x => x.remove()); topBar.classList.remove('has-tools'); }
  const root = h('div', { class: 'editor studio', id: 'editor-root' }, toolbar, switcher, cols, rollout);
  function paintPanel() {
    if (!['orig', 'dream'].includes(S.panel)) S.panel = 'dream';
    root.dataset.panel = S.panel;
    root.dataset.left = S.leftHidden ? 'hidden' : 'shown';
    switcher.querySelectorAll('.st-tab').forEach(b => { const on = b.dataset.panel === S.panel; b.classList.toggle('active', on); b.setAttribute('aria-selected', String(on)); });
    applyCols();
    requestAnimationFrame(paintArrows);
  }
  let anchorsDirty = true;
  new ResizeObserver(() => root.style.setProperty('--tb-h', `${Math.round(toolbar.offsetHeight)}px`)).observe(toolbar);
  new ResizeObserver(() => { anchorsDirty = true; paintArrows(); }).observe(orig);
  new ResizeObserver(() => { anchorsDirty = true; paintArrows(); }).observe(zoomBox);

  const PANELS = [left, canvas];
  const SYNC_PARTS = ['details', 'title', 'summary', 'skills', 'experience', 'projects', 'education', 'certifications', 'achievements'];
  const anchorCache = new Map();
  let syncEcho = null, lastActivePart = null;
  const isScrollableY = el => el && /(auto|scroll)/.test(getComputedStyle(el).overflowY) && el.scrollHeight > el.clientHeight + 2;
  const scrollTargetOf = pnl => (pnl === canvas && isScrollableY(zoomBox) ? zoomBox : pnl);
  const logicalPanelOf = el => (el === zoomBox ? canvas : el);
  const sectionsOf = pnl => {
    const box = pnl === left ? orig : sheet;
    return box ? [...box.querySelectorAll('[data-part]')].filter(el => !el.closest('.ro-panel')) : [];
  };
  function rebuildAnchorCaches() {
    anchorCache.clear();
    for (const pnl of PANELS) {
      const scroller = scrollTargetOf(pnl);
      const box = pnl === left ? orig : sheet;
      const map = new Map();
      const maxS = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
      const topPad = pnl === left ? ((jumpBar ? Math.max(42, jumpBar.offsetHeight) : 0) + 12) : 14;
      if (box) {
        const pr = scroller.getBoundingClientRect();
        const curTop = scroller.scrollTop;
        for (const part of SYNC_PARTS) {
          const el = part === 'details'
            ? box.querySelector('.r-head, .r-side')
            : part === 'title'
              ? box.querySelector('[data-slot="title"], .role-pick-btn')
              : box.querySelector(`section.r-sec[data-part="${CSS.escape(part)}"]`);
          if (!el || el.closest('.ro-panel') || el.offsetParent === null) continue;
          const y = curTop + (el.getBoundingClientRect().top - pr.top) - topPad;
          map.set(part, Math.max(0, Math.min(maxS, y)));
        }
      }
      anchorCache.set(pnl, { scroller, maxS, map });
    }
    anchorsDirty = false;
  }
  function syncFrom(rawPnl) {
    const pnl = logicalPanelOf(rawPnl);
    if (!syncOn || !wide()) return;
    rebuildAnchorCaches();
    const srcInfo = anchorCache.get(pnl) || { scroller: pnl, maxS: 0, map: new Map() };
    const srcScroller = srcInfo.scroller, srcMax = srcInfo.maxS, srcMap = srcInfo.map;
    const topPos = srcScroller.scrollTop;
    let activePart = null;
    for (const [p, y] of srcMap) if (y <= topPos + 36) activePart = p;
    if (!activePart && srcMap.size) activePart = srcMap.keys().next().value;

    for (const q of PANELS) {
      if (q === pnl || q.offsetParent === null) continue;
      const dstInfo = anchorCache.get(q) || { scroller: q, maxS: 0, map: new Map() };
      const dstScroller = dstInfo.scroller, dstMax = dstInfo.maxS, dstMap = dstInfo.map;
      let target = 0;
      if (srcMax > 0 && dstMax > 0) {
        const pts = [[0, 0]];
        let ps = 0, pd = 0;
        for (const p of SYNC_PARTS) {
          if (!srcMap.has(p) || !dstMap.has(p)) continue;
          const sy = Math.max(ps, srcMap.get(p)), dy = Math.max(pd, dstMap.get(p));
          if (sy > ps || dy > pd) { pts.push([sy, dy]); ps = sy; pd = dy; }
        }
        pts.push([Math.max(ps, srcMax), Math.max(pd, dstMax)]);
        target = dstMax;
        for (let i = 0; i < pts.length - 1; i++) {
          const [s0, d0] = pts[i], [s1, d1] = pts[i + 1];
          if (topPos <= s1 || i === pts.length - 2) {
            const span = s1 - s0;
            const t = span > 0 ? Math.max(0, Math.min(1, (topPos - s0) / span)) : 0;
            target = d0 + t * (d1 - d0);
            break;
          }
        }
      }
      const rounded = Math.round(target);
      if (Math.abs(target - dstScroller.scrollTop) >= 1) {
        syncEcho = { el: dstScroller, target: rounded, until: performance.now() + 90 };
        try { dstScroller.scrollTo({ top: target, behavior: 'instant' }); } catch { dstScroller.scrollTop = target; }
      }
    }
    if (activePart && activePart !== lastActivePart) {
      lastActivePart = activePart;
      for (const q of PANELS) sectionsOf(q).forEach(el => el.classList.toggle('in-view', el.dataset.part === activePart));
      jumpBar.querySelectorAll('.sj-pill[data-jump]').forEach(b => b.classList.toggle('is-active', b.dataset.jump === activePart));
    }
  }
  for (const el of [left, canvas, zoomBox]) {
    for (const ev of ['wheel', 'pointerdown', 'touchstart', 'keydown']) {
      el.addEventListener(ev, () => { if (syncEcho && syncEcho.el === el) syncEcho = null; }, { passive: true });
    }
    el.addEventListener('scroll', () => {
      const now = performance.now();
      if (syncEcho && syncEcho.el === el && now < syncEcho.until && Math.abs(el.scrollTop - syncEcho.target) <= 2) {
        syncEcho = null;
        paintArrows();
        return;
      }
      syncFrom(el);
      paintArrows();
    }, { passive: true });
  }
  const onEsc = e => {
    if (e.key !== 'Escape') return;
    if (!dlMenu.hidden) { closeDlMenu(); return; }
    if (roState && !document.querySelector('dialog[open]')) closeRollout();
  };
  document.addEventListener('keydown', onEsc);

  editor = {
    refresh({ sheet: withSheet = true } = {}) {
      if (!root.isConnected) { editor = null; document.removeEventListener('keydown', onEsc); document.removeEventListener('click', onDocClickDl); return; }
      cards = meta().issues ? buildCards() : [];
      paintOrig();
      if (withSheet) paintSheet();
      paintMid(); paintTools(); paintInfo();
      if (roState) paintRollout();
      if (S.lastLink) { const [f, sl, key] = S.lastLink; linkFrom(f, sl, key ? cards.find(c => c.key === key) : null, false); }
    },
    refreshInfo: () => { if (root.isConnected) { paintLive(); paintInfo(); } },
  };
  cards = (!isFree && meta().issues) ? buildCards() : [];
  paintOrig(); paintSheet(); paintMid(); paintTools(); paintInfo(); paintPanel();
  requestAnimationFrame(() => { paintLive(); setPill(S.saveState); applyZoom(); paintArrows(); });
  if (!isFree) {
    if (!meta().issues) loadSuggestions();
    else if (!(meta().certifications || []).length && !S.researching && pro) research();
  }
  return root;
}

// ---------------------------------------------------------------- skill test, PDF, Word, copy
function skillTest(skill) {
  if (!isProPlan()) { openUpgradeDialog('tests', !isFreePlan()); return; }
  openQuiz({ reportId: S.id, skill, previous: (S.report.skillTests || {})[skill], onDone: d => {
    S.report.skillTests = d.skillTests;
    S.live = d.live;
    S.edits.extraSkills = d.extraSkills;
    if (d.result?.passed) { addSkillToDream(d.skill); toast(`${d.skill} added to your Dream CV skills.`); }
    else editor?.refresh({ sheet: false });
    paintLive();
  } });
}
async function pdf() {
  if (isFreePlan()) { openUpgradeDialog('export'); return; }
  const d = S.edits.dream;
  if (!d) { toast('Your Dream CV is still being written.'); return; }
  const n = blanksIn(d);
  if (n) {
    const ok = await confirmDialog({ title: `${n} blank${n > 1 ? 's' : ''} left to fill`, text: `Your Dream CV still has ${n > 1 ? 'blanks' : 'a blank'} like [X]. Fill ${n > 1 ? 'them' : 'it'} in with real facts before you send it.`, ok: 'Print anyway', cancel: 'Go back and fill', tone: 'warn' });
    if (!ok) return;
  }
  document.activeElement?.blur?.();
  sheet?.querySelectorAll('.spot-green, .part-green, .in-view').forEach(x => x.classList.remove('spot-green', 'part-green', 'in-view'));
  await saveNow();
  const before = document.title;
  document.title = `${(d.name || 'Resume').replace(/[^\w -]+/g, '')} - Resume`;
  window.print();
  setTimeout(() => { document.title = before; }, 600);
}
async function word(btn, allowBlanks = false) {
  if (isFreePlan()) { openUpgradeDialog('export'); return; }
  if (!isProPlan()) { openUpgradeDialog('word', true); return; }
  busy(btn, true, 'Preparing\u2026');
  try {
    await saveNow();
    const res = await api('POST', `/api/reports/${encodeURIComponent(S.id)}/docx`, { template: S.edits.template, allowBlanks }, { raw: true });
    const url = URL.createObjectURL(await res.blob());
    const name = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') || '')?.[1] || 'Resume.docx';
    const a = h('a', { href: url, download: name });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    toast('Word file downloaded.');
  } catch (ex) {
    busy(btn, false);
    if (ex.code === 'blanks') {
      const ok = await confirmDialog({ title: 'Blanks left to fill', text: ex.message, ok: 'Download anyway', cancel: 'Go back and fill', tone: 'warn' });
      if (ok) word(btn, true);
      return;
    }
    toast(ex.message, true);
    return;
  }
  busy(btn, false);
}
async function copy(text, ok) {
  try { await navigator.clipboard.writeText(text); toast(ok); } catch { toast('Could not copy. Select the text and copy it yourself.', true); }
}

// ---------------------------------------------------------------- How to build: a detailed guide for one recommended project
// What it does, the problem it solves, why it helps, the features, the workflow, the parts, the plan and the result.
// Planning and logic only: no code. Written once by the AI for this project and saved with the resume.
export async function renderGuide(main, rid, pid) {
  const back = `#/studio/${encodeURIComponent(rid)}`;
  const wait = h('div', { class: 'page guide-page' }, h('a', { class: 'guide-back', href: back }, '\u2190 Back to CV Studio'),
    h('div', { class: 'guide-wait' }, h('span', { class: 'spinner' }), h('p', { class: 'muted', text: 'Writing a detailed build guide for this project\u2026 about half a minute.' })));
  main.replaceChildren(wait);
  let d, idea, guide;
  try {
    d = await get(`/api/reports/${encodeURIComponent(rid)}`);
    idea = (d.report.dream?.projectIdeas || []).find(p => p.id === pid);
    if (!idea) throw new Error('This project idea is no longer in your suggestions.');
    guide = d.report.dream?.guides?.[pid];
    if (!guide) guide = (await post(`/api/reports/${encodeURIComponent(rid)}/dream`, { part: 'guide', projectId: pid })).value;
    if (S && S.id === rid) S.report.dream = { ...(S.report.dream || {}), guides: { ...(S.report.dream?.guides || {}), [pid]: guide } };
  } catch (ex) {
    main.replaceChildren(h('div', { class: 'page guide-page' }, h('a', { class: 'guide-back', href: back }, '\u2190 Back to CV Studio'),
      h('div', { class: 'empty' }, h('h2', { text: 'We could not open this guide' }), h('p', { text: ex.message }),
        h('button', { class: 'btn btn-primary', type: 'button', onclick: () => renderGuide(main, rid, pid) }, 'Try again'))));
    return;
  }
  const sec = (n, title, ...kids) => h('section', { class: 'guide-sec' }, h('div', { class: 'guide-n', text: String(n).padStart(2, '0') }),
    h('div', { class: 'guide-body' }, h('h2', { text: title }), ...kids));
  const p = text => (text ? h('p', { text }) : null);
  let n = 0;
  const parts = [
    sec(++n, 'What it does', p(guide.what)),
    sec(++n, 'The problem it solves', p(guide.problem)),
    sec(++n, 'Why it is worth building', p(guide.why), guide.users ? h('p', { class: 'muted' }, h('b', { text: 'Who uses it: ' }), guide.users) : null),
    (guide.features || []).length ? sec(++n, 'Features to build', h('ol', { class: 'guide-list' }, guide.features.map(f => h('li', {}, h('b', { text: f.name }), f.detail ? h('span', { text: ` \u2014 ${f.detail}` }) : null)))) : null,
    (guide.workflow || []).length ? sec(++n, 'How the whole thing works', h('ol', { class: 'guide-flow' }, guide.workflow.map(s => h('li', { text: s })))) : null,
    (guide.architecture || []).length ? sec(++n, 'The parts and how they connect', h('dl', { class: 'guide-arch' }, guide.architecture.flatMap(a => [h('dt', { text: a.part }), h('dd', { text: a.role })]))) : null,
    (guide.plan || []).length ? sec(++n, 'Build plan, step by step', ...guide.plan.map((ph, i) => h('div', { class: 'guide-phase' },
      h('h3', {}, h('span', { class: 'phase-n', text: `Phase ${i + 1}` }), ph.phase), ph.goal ? h('p', { class: 'muted', text: ph.goal }) : null,
      (ph.tasks || []).length ? h('ul', {}, ph.tasks.map(t => h('li', { text: t }))) : null))) : null,
    sec(++n, 'The finished result', p(guide.outcome)),
    guide.showcase || guide.resumeLine ? sec(++n, 'Once it is built', p(guide.showcase),
      guide.resumeLine ? h('div', { class: 'guide-resume' }, h('small', { text: 'A line for your resume, after you build it (fill the [X] with your real numbers)' }), h('p', { text: guide.resumeLine })) : null) : null,
  ];
  main.replaceChildren(h('div', { class: 'page guide-page' },
    h('a', { class: 'guide-back', href: back }, '\u2190 Back to CV Studio'),
    h('header', { class: 'guide-head' }, h('p', { class: 'eyebrow', text: 'Project build guide' }), h('h1', { text: idea.title }),
      idea.summary ? h('p', { class: 'lead', text: idea.summary }) : null,
      (idea.skills || []).length ? h('div', { class: 'chips' }, idea.skills.map(x => h('span', { class: 'chip chip-plain', text: x }))) : null,
      h('p', { class: 'muted small', text: 'This guide explains what to build and how to plan it. It does not include code: choose your own tools and write it yourself.' })),
    ...parts.filter(Boolean)));
  main.focus({ preventScroll: true });
}
