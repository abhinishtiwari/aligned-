// My Resumes: every resume you made, grouped by the resume you uploaded. View one, open it to edit, or open a saved version.
import { get, del } from '../api.js';
import { h, icon, toast, fmtDate, confirmDialog, openDialog } from '../dom.js';
import { app } from '../session.js';
import { renderSheet } from '../resume.js';
import { forgetReport } from './report.js';

export async function renderReports(main) {
  main.replaceChildren(h('div', { class: 'boot' }, h('span', { class: 'spinner' })));
  let data;
  try { data = await get('/api/reports'); } catch (ex) { main.replaceChildren(h('div', { class: 'page' }, h('p', { class: 'err', text: ex.message }))); return; }
  let items = data.reports || [];
  const list = h('div', { class: 'stack' });

  const hasDreamBody = doc => !!(doc && (doc.title || doc.summary || ['skills', 'experience', 'projects', 'certifications', 'achievements', 'customSections'].some(k => (doc[k] || []).length)));
  const capAts = n => Math.max(0, Math.min(100, Math.round(Number(n) || 0)));

  const view = async r => {
    try {
      const d = await get(`/api/reports/${encodeURIComponent(r.id)}`);
      const readyDream = hasDreamBody(d.edits?.dream);
      const doc = readyDream ? d.edits.dream : d.report.resume;
      const sheet = renderSheet(doc, d.edits?.template || 'aurora', new Set(), false, { id: 'preview-sheet', sectionOrder: d.edits?.sectionOrder || null });
      openDialog(h('div', {}, h('h2', { text: r.title || r.role || 'Resume' }),
        h('p', { class: 'sub', text: readyDream ? 'Your Dream CV as it is now.' : 'Showing your uploaded CV — open CV Studio to apply improvements.' }),
        h('div', { class: 'preview-wrap' }, sheet),
        h('div', { class: 'form-actions' }, h('span', {}), h('a', { class: 'btn btn-primary', href: `#/studio/${encodeURIComponent(r.id)}` }, 'Open and edit', icon('i-arrow')))), { wide: true });
    } catch (ex) { toast(ex.message, true); }
  };
  const openVersion = (r, v) => { sessionStorage.setItem('cvs.openVersion', `${r.id}:${v.id}`); forgetReport(); location.hash = `#/studio/${encodeURIComponent(r.id)}`; };

  const row = r => h('article', { class: 'res-card card3d' },
    h('div', { class: 'res-main' },
      h('div', {}, h('strong', { text: r.title || r.role || 'My resume' }),
        h('small', { class: 'muted', text: [r.role && r.role !== r.title ? `for ${r.role}` : '', r.company, `edited ${fmtDate(r.updatedAt)}`, `kept until ${fmtDate(r.expiresAt)}`].filter(Boolean).join(' \u00b7 ') })),
      r.score != null ? h('span', { class: 'res-score tnum', title: 'ATS Score against target Job Description' }, h('b', { text: `${capAts(r.score)}%` }), h('small', { text: 'ATS Score' })) : null),
    (r.versions || []).length ? h('details', { class: 'res-versions' }, h('summary', { text: `${r.versions.length} saved version${r.versions.length === 1 ? '' : 's'}` }),
      r.versions.map(v => h('div', { class: 'dis-row' }, h('span', {}, h('b', { text: v.name }), h('small', { class: 'muted', text: ` \u00b7 ${fmtDate(v.at)}` })),
        h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => openVersion(r, v) }, 'Open this version')))) : null,
    h('div', { class: 'btns' },
      h('button', { class: 'btn btn-glass btn-sm', type: 'button', onclick: () => view(r) }, icon('i-scan'), 'View'),
      h('a', { class: 'btn btn-primary btn-sm', href: `#/studio/${encodeURIComponent(r.id)}` }, icon('i-pen'), r.hasDream ? 'Open and edit' : 'Open CV Studio'),
      r.profileId ? h('a', { class: 'btn btn-quiet btn-sm', href: `#/job/${encodeURIComponent(r.profileId)}` }, 'Make one for another role') : null,
      h('button', { class: 'btn btn-ghost btn-sm btn-icon', type: 'button', 'aria-label': `Delete ${r.title || r.role || 'this resume'}`, title: 'Delete', onclick: async () => {
        const ok = await confirmDialog({ title: 'Delete this resume?', text: `${r.title || r.role || 'This resume'}${r.company ? ` for ${r.company}` : ''}, its edits and its saved versions will be deleted.\nThis cannot be undone.`, ok: 'Delete', tone: 'danger' });
        if (!ok) return;
        try { await del(`/api/reports/${encodeURIComponent(r.id)}`); forgetReport(); items = items.filter(x => x.id !== r.id); draw(); toast('Resume deleted.'); }
        catch (ex) { toast(ex.message, true); }
      } }, icon('i-trash'))));

  function draw() {
    if (!items.length) {
      list.replaceChildren(h('div', { class: 'empty card3d' }, h('span', { class: 'empty-ic' }, icon('i-file', 'ic-lg')), h('h2', { text: 'No resumes yet' }),
        h('p', { text: 'Upload your resume and add the job you want. Your new resume will be saved here.' }),
        h('a', { class: 'btn btn-primary', href: '#/check' }, 'Make my first resume', icon('i-arrow'))));
      return;
    }
    // one folder per uploaded resume (the same upload can have resumes for several jobs)
    const groups = new Map();
    for (const r of items) {
      const k = r.profileId || r.id;
      if (!groups.has(k)) groups.set(k, { name: r.name, source: r.source, rows: [] });
      groups.get(k).rows.push(r);
    }
    list.replaceChildren(...[...groups.values()].map(g => h('section', { class: 'res-folder' },
      h('div', { class: 'res-folder-h' }, icon('i-file'), h('b', { text: g.name || 'Your resume' }),
        h('small', { class: 'muted', text: `${g.rows.length} resume${g.rows.length === 1 ? '' : 's'}${g.source ? ` \u00b7 uploaded as ${g.source}` : ''}` })),
      g.rows.map(row))));
  }
  draw();
  const left = app.me.checksLeft;
  const planSlug = app.me.plan || (app.me.pro ? 'pro' : app.me.paid ? 'paid' : 'free');
  main.replaceChildren(h('div', { class: 'page' },
    h('div', { class: 'page-head' },
      h('div', {}, h('h1', { text: 'My Resumes' }), h('p', { text: `Every resume you made, with its saved versions. Kept for ${data.retentionDays} days, then deleted.` })),
      h('div', { class: 'nav-right' },
        left == null ? null : left === 0
          ? h('a', { class: 'quota none', href: '#/account', onclick: () => { app.focusPromo = true; } }, icon('i-lock'), h('b', { class: 'tnum', text: '0' }), ' credits left \u00b7 Upgrade')
          : h('span', { class: 'quota' }, h('b', { class: 'tnum', text: String(left) }), planSlug === 'free' ? ' free check left' : ` credit${left === 1 ? '' : 's'} left`),
        left === 0
          ? h('a', { class: 'btn btn-primary', href: '#/account', onclick: () => { app.focusPromo = true; } }, icon('i-lock'), 'Upgrade Plan')
          : h('a', { class: 'btn btn-primary', href: '#/check' }, 'New resume'))),
    list));
}
