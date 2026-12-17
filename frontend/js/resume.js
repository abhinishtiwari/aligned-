// Resume templates + click-to-edit. Slot names match the server (backend/pipeline.py set_slot).
import { h, withBlanks } from './dom.js';

export const TEMPLATES = [
  { id: 'word', name: 'Original', pro: false, original: true },
  { id: 'aurora', name: 'Aurora', pro: false }, { id: 'classic', name: 'Classic', pro: false },
  { id: 'slate', name: 'Slate', pro: true }, { id: 'serif', name: 'Serif', pro: true },
  { id: 'mono', name: 'Mono', pro: true }, { id: 'ocean', name: 'Ocean', pro: true },
  // in the style of popular Overleaf (LaTeX) resumes, rebuilt in HTML so you never touch code
  { id: 'jake', name: 'Jake\u2019s Resume', pro: true, overleaf: true }, { id: 'moderncv', name: 'ModernCV', pro: true, overleaf: true },
  { id: 'awesome', name: 'Awesome-CV', pro: true, overleaf: true },
];

export const slotOf = sg => ({ summary: 'summary', title: 'title', skills: `skill:${sg.itemIndex}`, experience: `exp:${sg.itemIndex}:b:${sg.bulletIndex}`,
  projects: `proj:${sg.itemIndex}:b:${sg.bulletIndex}`, certifications: `cert:${sg.itemIndex}`, achievements: `ach:${sg.itemIndex}` }[sg.section] || '');

export function setSlot(r, slot, text) {
  const p = slot.split(':'), i = Number(p[1]);
  try {
    if (['name', 'title', 'summary'].includes(slot)) r[slot] = text;
    else if (slot === 'contact') r.contact = text.split(/\s*[•|]\s*/).filter(Boolean);
    else if (p[0] === 'skill') r.skills[i].items = text.split(',').map(x => x.trim()).filter(Boolean);
    else if (p[0] === 'cert') r.certifications[i] = text;
    else if (p[0] === 'ach') r.achievements[i] = text;
    else if ((p[0] === 'exp' || p[0] === 'proj') && p[2] === 'b') r[p[0] === 'exp' ? 'experience' : 'projects'][i].bullets[Number(p[3])] = text;
    else if (p[0] === 'exp') r.experience[i][p[2]] = text;
    else if (p[0] === 'proj' && p[2] === 'link') {
      if (text) r.projects[i].link = text;
      else delete r.projects[i].link;
    }
    else if (p[0] === 'proj') r.projects[i][p[2]] = text;
    else if (p[0] === 'edu') r.education[i][p[2]] = text;
    else if (p[0] === 'custom') r.customSections[i].items[Number(p[2])] = text;
    else return false;
    return true;
  } catch { return false; }
}

// Removes one line (a bullet, a certificate, an achievement or a contact entry). Returns true when something was removed.
export function deleteSlot(r, slot) {
  const p = slot.split(':'), i = Number(p[1]);
  try {
    if ((p[0] === 'exp' || p[0] === 'proj') && p[2] === 'b') { r[p[0] === 'exp' ? 'experience' : 'projects'][i].bullets.splice(Number(p[3]), 1); return true; }
    if (p[0] === 'cert') { r.certifications.splice(i, 1); return true; }
    if (p[0] === 'ach') { r.achievements.splice(i, 1); return true; }
    if (p[0] === 'custom') {
      r.customSections[i].items.splice(Number(p[2]), 1);
      if (!r.customSections[i].items.length) r.customSections.splice(i, 1);
      return true;
    }
    if (p[0] === 'edu' && p[2] === 'degree') { r.education.splice(i, 1); return true; }
    if (p[0] === 'edu' && ['school', 'dates', 'details'].includes(p[2])) { r.education[i][p[2]] = ''; return true; }
    if (p[0] === 'skill') { r.skills.splice(i, 1); return true; }
    if (slot === 'summary') { r.summary = ''; return true; }
    if (slot === 'title') { r.title = ''; return true; }
    if (slot === 'contact') { r.contact = []; return true; }
  } catch { /* nothing to remove */ }
  return false;
}
export const textOfSlot = (r, slot) => {
  const p = slot.split(':'), i = Number(p[1]);
  try {
    if (['name', 'title', 'summary'].includes(slot)) return r[slot] || '';
    if (slot === 'contact') return (r.contact || []).join('  \u2022  ');
    if (p[0] === 'skill') return (r.skills[i].items || []).join(', ');
    if (p[0] === 'cert') return r.certifications[i] || '';
    if (p[0] === 'ach') return r.achievements[i] || '';
    if ((p[0] === 'exp' || p[0] === 'proj') && p[2] === 'b') return r[p[0] === 'exp' ? 'experience' : 'projects'][i].bullets[Number(p[3])] || '';
    if (p[0] === 'exp') return r.experience[i][p[2]] || '';
    if (p[0] === 'proj') return r.projects[i][p[2]] || '';
    if (p[0] === 'edu') return r.education[i][p[2]] || '';
    if (p[0] === 'custom') return r.customSections[i].items[Number(p[2])] || '';
  } catch { /* no such line */ }
  return '';
};

// Original resume + applied suggestions + lines you typed (typed lines win).
export function buildResume(report, edits) {
  const r = structuredClone(report.resume || {});
  const changed = new Set();
  // certificates you typed yourself go first, so the suggestions' line numbers (which point at the original) stay right
  for (const c of edits.addedCerts || []) {
    r.certifications = [...(r.certifications || []), c];
    changed.add(`cert:${r.certifications.length - 1}`);
  }
  for (const sg of report.suggestions || []) {
    if (!edits.applied.includes(sg.id)) continue;
    if (setSlot(r, slotOf(sg), sg.after)) changed.add(slotOf(sg));
  }
  for (const [slot, text] of Object.entries(edits.manual || {})) if (setSlot(r, slot, text)) changed.add(slot);
  if ((edits.extraSkills || []).length) {
    r.skills = [...(r.skills || []), { category: 'Additional Skills', items: [...edits.extraSkills] }];
    changed.add(`skill:${r.skills.length - 1}`);
  }
  return { resume: r, changed };
}

export function plainText(r, sectionOrder = null) {
  const out = [r.name, r.title, (r.contact || []).join(' | '), ''];
  const emitStd = {
    summary: () => { if (r.summary) out.push('SUMMARY', r.summary, ''); },
    skills: () => { if ((r.skills || []).length) { out.push('SKILLS'); r.skills.forEach(g => out.push(`${g.category}: ${(g.items || []).join(', ')}`)); out.push(''); } },
    experience: () => { if ((r.experience || []).length) { out.push('EXPERIENCE'); r.experience.forEach(e => { out.push(`${[e.role, e.company].filter(Boolean).join(' — ')} | ${e.dates || ''}`); (e.bullets || []).forEach(b => out.push(`• ${b}`)); out.push(''); }); } },
    projects: () => { if ((r.projects || []).length) { out.push('PROJECTS'); r.projects.forEach(p => { out.push(`${p.name}${p.tech ? ` | ${p.tech}` : ''}`); if (p.link) out.push(`Link: ${p.link}`); (p.bullets || []).forEach(b => out.push(`• ${b}`)); out.push(''); }); } },
    education: () => {
      if ((r.education || []).length) {
        out.push('EDUCATION');
        r.education.forEach(e => {
          out.push(`${e.degree || ''}${e.dates ? ` | ${e.dates}` : ''}`.trim());
          if (e.school) out.push(e.school);
          if (e.details) out.push(e.details);
        });
        out.push('');
      }
    },
    certifications: () => { if ((r.certifications || []).length) { out.push('CERTIFICATIONS'); r.certifications.forEach(x => out.push(`• ${x}`)); out.push(''); } },
    achievements: () => { if ((r.achievements || []).length) { out.push('ACHIEVEMENTS'); r.achievements.forEach(x => out.push(`• ${x}`)); out.push(''); } },
  };
  const customList = r.customSections || [];
  const emitCustom = idx => {
    const cs = customList[idx];
    if (!cs || (!cs.title && !(cs.items || []).length && !cs.link)) return;
    out.push((cs.title || 'ADDITIONAL SECTION').toUpperCase());
    if (cs.link) out.push(`Link: ${cs.link}`);
    (cs.items || []).forEach(x => out.push(`• ${x}`));
    out.push('');
  };
  const defaultKeys = ['summary', 'skills', 'experience', 'projects', 'education', 'certifications', 'achievements', ...customList.map((_, i) => `custom:${i}`)];
  const order = Array.isArray(sectionOrder) && sectionOrder.length
    ? [...sectionOrder, ...defaultKeys.filter(k => !sectionOrder.includes(k))]
    : defaultKeys;
  const done = new Set();
  for (const k of order) {
    if (done.has(k)) continue;
    done.add(k);
    if (emitStd[k]) emitStd[k]();
    else if (typeof k === 'string' && k.startsWith('custom:')) emitCustom(Number(k.split(':')[1]));
  }
  return out.join('\n').trim();
}
export const blanksIn = r => (plainText(r).match(/\[[^\]]{0,40}\]/g) || []).length;

// id: only one sheet on the page is "resume-sheet" (the one that prints). tpl 'word' = the plain Word-like page used to edit.
export function renderSheet(r, tpl, changed, editable, { id = 'resume-sheet', sectionOrder = null } = {}) {
  const E = (slot, text, cls = '') => {
    const kids = withBlanks(String(text ?? ''));
    const c = `${changed.has(slot) ? 'chg ' : ''}${cls}`.trim();
    if (!editable) return h('span', { class: c || null, dataset: { slot } }, kids);
    return h('span', { class: `ed ${c}`.trim(), contenteditable: 'true', spellcheck: 'false', role: 'textbox', 'aria-label': 'Edit this line',
      dataset: { slot }, title: 'Click to edit' }, kids);
  };
  const sec = (title, ...c) => h('section', { class: 'r-sec' }, h('h2', { text: title }), ...c);
  const list = (items, key, isBullet) => (items || []).length
    ? h('ul', {}, items.map((b, j) => h('li', {}, E(isBullet ? `${key}:b:${j}` : `${key}:${j}`, b)))) : null;
  const skill = (g, i, stacked) => (stacked
    ? h('div', { class: 'r-skill' }, h('strong', { text: g.category }), h('div', {}, E(`skill:${i}`, (g.items || []).join(', '))))
    : h('div', { class: 'r-skill' }, h('strong', { text: `${g.category}: ` }), E(`skill:${i}`, (g.items || []).join(', '))));

  const P = {};
  if (r.summary) P.summary = sec('Summary', h('p', {}, E('summary', r.summary)));
  if ((r.skills || []).length) P.skills = sec('Skills', r.skills.map((g, i) => skill(g, i, false)));
  if ((r.experience || []).length) P.experience = sec('Experience', r.experience.map((e, i) => h('div', { class: 'r-item' },
    h('div', { class: 'r-row' }, h('div', {}, E(`exp:${i}:role`, e.role), e.company ? ' — ' : null, e.company ? E(`exp:${i}:company`, e.company) : null),
      h('div', { class: 'r-date' }, E(`exp:${i}:dates`, e.dates || ''))),
    e.location ? h('div', { class: 'r-sub' }, E(`exp:${i}:location`, e.location)) : null, list(e.bullets, `exp:${i}`, true))));
  if ((r.projects || []).length) P.projects = sec('Projects', r.projects.map((p, i) => h('div', { class: 'r-item' },
    h('div', { class: 'r-row' }, h('div', {}, E(`proj:${i}:name`, p.name)), p.tech ? h('div', { class: 'r-date' }, E(`proj:${i}:tech`, p.tech)) : null),
    p.link && /^https?:\/\//i.test(p.link) ? h('div', { class: 'r-proj-link' }, h('a', { href: p.link, target: '_blank', rel: 'noopener noreferrer', text: `${p.link.replace(/^https?:\/\//i, '')} \u2197` })) : null,
    list(p.bullets, `proj:${i}`, true))));
  const structuredEdu = editable || id === 'resume-sheet' || tpl !== 'word';
  if ((r.education || []).length) P.education = sec('Education', r.education.map((e, i) => (structuredEdu
    ? h('div', { class: 'r-item r-edu-item' },
      h('div', { class: 'r-row r-edu-head' },
        h('div', { class: 'r-edu-deg' }, E(`edu:${i}:degree`, e.degree)),
        e.dates ? h('div', { class: 'r-date r-edu-date' }, E(`edu:${i}:dates`, e.dates)) : null),
      e.school ? h('div', { class: 'r-sub r-edu-school' }, E(`edu:${i}:school`, e.school)) : null,
      e.details ? h('div', { class: 'r-edu-meta' }, E(`edu:${i}:details`, e.details)) : null)
    : h('div', { class: 'r-item' },
      h('div', { class: 'r-row' }, h('div', {}, E(`edu:${i}:degree`, e.degree), e.school ? ' — ' : null, e.school ? E(`edu:${i}:school`, e.school) : null),
        e.dates ? h('div', { class: 'r-date' }, E(`edu:${i}:dates`, e.dates)) : null),
      e.details ? h('div', { class: 'r-sub' }, E(`edu:${i}:details`, e.details)) : null))));
  if ((r.certifications || []).length) P.certifications = sec('Certifications', list(r.certifications, 'cert', false));
  if ((r.achievements || []).length) P.achievements = sec('Achievements', list(r.achievements, 'ach', false));
  const customNodes = (r.customSections || []).map((cs, i) => sec(
    cs.title || 'Additional Section',
    cs.link && /^https?:\/\//i.test(cs.link)
      ? h('div', { class: 'r-proj-link' }, h('a', { href: cs.link, target: '_blank', rel: 'noopener noreferrer', text: `${cs.link.replace(/^https?:\/\//i, '')} \u2197` }))
      : null,
    list(cs.items, `custom:${i}`, false),
  ));
  const contact = (r.contact || []).length ? h('div', { class: 'r-contact' }, E('contact', r.contact.join('  •  '))) : null;
  const name = h('h1', {}, E('name', r.name || 'Your Name'));
  const title = r.title ? h('div', { class: 'r-title' }, E('title', r.title)) : null;

  if (tpl === 'slate') {
    return h('article', { class: 'sheet t-slate', id },
      h('aside', { class: 'r-side' }, name, title, contact,
        (r.skills || []).length ? sec('Skills', r.skills.map((g, i) => skill(g, i, true))) : null, P.education, P.certifications),
      h('div', { class: 'r-main' }, P.summary, P.experience, P.projects, P.achievements, ...customNodes));
  }
  // Standard ATS order puts Summary right under Name/Intro, followed by Experience -> Skills -> Projects -> Education -> Certifications -> Achievements.
  // Jake's Resume and ModernCV follow academic/early-career ATS convention (Education right after Summary).
  const hasExp = (r.experience || []).some(e => e && (e.role || (e.bullets || []).length));
  const defaultOrder = (tpl === 'jake' || tpl === 'moderncv' || !hasExp)
    ? ['summary', 'education', 'projects', 'skills', 'experience', 'certifications', 'achievements']
    : ['summary', 'experience', 'skills', 'projects', 'education', 'certifications', 'achievements'];
  const allKeys = [...defaultOrder, ...customNodes.map((_, i) => `custom:${i}`)];
  const orderedKeys = Array.isArray(sectionOrder) && sectionOrder.length
    ? [...sectionOrder.filter(k => allKeys.includes(k)), ...allKeys.filter(k => !sectionOrder.includes(k))]
    : allKeys;
  const bodyNodes = orderedKeys.map(k => (k.startsWith('custom:') ? customNodes[Number(k.split(':')[1])] : P[k]));
  const cls = tpl === 'word' ? 'word' : TEMPLATES.some(t => t.id === tpl) ? tpl : 'aurora';
  return h('article', { class: `sheet t-${cls}`, id },
    h('header', { class: 'r-head' }, name, title, contact), h('div', { class: 'r-body' }, ...bodyNodes));
}

// Typing in the sheet: Enter finishes, Esc undoes, paste is plain text. onCommit(slot, text) after each changed line.
const MAY_BE_EMPTY = /^(exp:\d+:(company|location|dates)|proj:\d+:tech|edu:\d+:(school|details|dates))$/;
export function bindEditing(sheet, onCommit, onRefuse, { mayBeEmpty = MAY_BE_EMPTY } = {}) {
  const lineOf = e => e.target.closest?.('.ed');
  const tidy = t => String(t || '').replace(/\s+/g, ' ').trim();
  sheet.addEventListener('focusin', e => { const el = lineOf(e); if (el) el.dataset.orig = el.textContent; });
  sheet.addEventListener('keydown', e => {
    const el = lineOf(e);
    if (!el) return;
    if (e.key === 'Enter') { e.preventDefault(); el.blur(); }
    if (e.key === 'Escape') { el.textContent = el.dataset.orig || ''; el.blur(); }
  });
  sheet.addEventListener('paste', e => {
    if (!lineOf(e)) return;
    e.preventDefault();
    const text = tidy(e.clipboardData?.getData('text/plain'));
    const sel = getSelection();
    if (!sel?.rangeCount) return;
    const range = sel.getRangeAt(0);
    range.deleteContents();
    range.insertNode(document.createTextNode(text));
    range.collapse(false);
  });
  sheet.addEventListener('focusout', e => {
    const el = lineOf(e);
    if (!el) return;
    const text = tidy(el.textContent);
    if (text === tidy(el.dataset.orig)) return;
    if (!text && !mayBeEmpty.test(el.dataset.slot)) { el.textContent = el.dataset.orig || ''; onRefuse?.('This line cannot be empty.'); return; }
    el.classList.add('mine');
    onCommit(el.dataset.slot, text);
  });
}

