// Browser test of the CV Studio flow in headless Edge, with the real AI (about 6 AI calls).
// New resume -> Check what we read -> The job -> CV Studio: Your CV (red) -> Editor (arrows) -> Dream CV (built step by step).
// Usage (server running):  node tests/ui_cvstudio.mjs [port] [screenshot-dir]
import { spawn } from 'node:child_process';
import { writeFileSync, mkdtempSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const PORT = process.argv[2] || '4200';
const OUT = process.argv[3] || mkdtempSync(join(tmpdir(), 'v1-ui-'));
const BASE = `http://127.0.0.1:${PORT}`;
const RESUME = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'fixtures', 'sample_resume.txt'), 'utf8');
const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const DBG = 9345;
const edge = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${DBG}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), 'v1-edge-'))}`,
  '--no-first-run', '--disable-extensions', 'about:blank'], { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let ws, id = 0;
const pending = new Map(), errors = [], results = [];
let opened; const open = new Promise(r => { opened = r; });
for (let i = 0; i < 80 && !ws; i++) {
  try {
    const p = (await (await fetch(`http://127.0.0.1:${DBG}/json/list`)).json()).find(t => t.type === 'page');
    if (p) { ws = new WebSocket(p.webSocketDebuggerUrl); ws.onopen = opened; break; }
  } catch { /* not up yet */ }
  await sleep(250);
}
setTimeout(() => { console.log('TIMEOUT'); finish(); }, 600000).unref();
await open;
ws.onmessage = ev => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
  if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error' && !/status of 4\d\d/.test(m.params.entry.text)) errors.push(m.params.entry.text);
};
const send = (method, params = {}) => new Promise(res => { const i = ++id; pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async expr => {
  const r = await send('Runtime.evaluate', { expression: `(async () => { ${expr} })()`, awaitPromise: true, returnByValue: true });
  if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || 'evaluate failed');
  return r.result.result.value;
};
const waitFor = async (expr, ms = 15000) => {
  for (const end = Date.now() + ms; Date.now() < end; await sleep(250)) if (await ev(`return !!(${expr})`)) return true;
  throw new Error(`timed out waiting for: ${expr}`);
};
const check = (name, ok, extra = '') => { results.push(ok); console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${extra ? `  (${extra})` : ''}`); };
const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png' }); writeFileSync(join(OUT, `${name}.png`), Buffer.from(r.result.data, 'base64')); };
const helpers = `window.$t = (sel, text) => [...document.querySelectorAll(sel)].find(e => e.textContent.trim().startsWith(text));
  window.$set = (el, v) => { el.value = v; el.dispatchEvent(new Event('input', { bubbles: true })); };
  window.$type = (el, v) => { el.focus(); el.dispatchEvent(new FocusEvent('focusin', { bubbles: true })); el.textContent = v; el.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); el.blur(); };`;
const go = async hash => { await send('Page.navigate', { url: `${BASE}/${hash}` }); await sleep(1200); await ev(helpers); };
const tab = async name => { await ev(`$t('.st-tab', '${name}').click();`); await sleep(500); };
function finish() {
  const failed = results.filter(x => !x).length;
  console.log(errors.length ? `JS errors: ${errors.join(' | ')}` : 'No JS errors');
  console.log(`${results.length - failed}/${results.length} checks passed. Screenshots: ${OUT}`);
  try { ws.close(); } catch { /* closed */ }
  edge.kill(); process.exit(failed || errors.length ? 1 : 0);
}

try {
  await send('Runtime.enable'); await send('Log.enable'); await send('Page.enable');
  await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  await send('Emulation.setDeviceMetricsOverride', { width: 1600, height: 900, deviceScaleFactor: 1, mobile: false });

  await go('#/');
  await waitFor(`$t('h1', 'Make your CV fit')`, 8000).catch(() => {});
  await shot('01-start');
  const email = `v1ui${Date.now()}@example.com`;
  const st = await ev(`const r = await fetch('/api/signup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Riya Test', email: '${email}', password: 'a long ui test password' }) }); return r.status`);
  check('account created', st === 200, `status ${st}`);
  await send('Page.reload'); await sleep(1500); await ev(helpers);
  await waitFor(`$t('h1', 'My Resumes')`);
  check('signed in: My Resumes', true);
  check('nav: New resume and My Resumes', await ev(`return [...document.querySelectorAll('#nav a')].map(a => a.textContent).join('|') === 'New resume|My Resumes'`));

  // 1. upload (paste) and 2. check what we read
  await go('#/check');
  await waitFor(`$t('h1', 'New resume')`);
  await ev(`$set(document.querySelector('textarea'), ${JSON.stringify(RESUME)}); document.querySelector('form').requestSubmit();`);
  await waitFor(`$t('h1', 'Check what we read') || document.querySelector('.run.is-error')`, 120000);
  check('resume read, confirmation screen', await ev(`return !!$t('h1', 'Check what we read')`));
  check('no job form on the confirmation screen', await ev(`return !$t('h2', 'The job you want') && !$t('h2', 'Add the job description')`));
  await ev(`$t('button', 'Confirm and add the job').click();`);

  // 3. the job page
  await waitFor(`$t('h1', 'The job you want')`, 15000);
  check('job page: file, link and text', await ev(`return !!document.querySelector('.job-ways input[type=file]') && !!document.querySelector('.job-ways input[type=url]') && !!document.querySelector('.job-ways textarea')`));
  check('job page: other roles section', await ev(`return !!$t('h2', 'Other roles you could apply for')`));
  await ev(`$set(document.querySelector('.job-ways input[type=url]'), 'http://169.254.169.254/latest/'); $t('button', 'Read the link').click();`);
  await waitFor(`document.querySelector('.err').textContent.length > 5`, 15000);
  check('a private link is refused', await ev(`return /private|public|could not/i.test(document.querySelector('.err').textContent)`), await ev(`return document.querySelector('.err').textContent`));
  await ev(`$t('button', 'Try a sample job').click();`);
  await sleep(300);
  await shot('03-job');
  await ev(`$t('button', 'Create my Dream CV').click();`);

  // 4. the CV Studio: Your CV (red) -> Editor (arrows) -> Dream CV (blank, built step by step)
  await waitFor(`location.hash.startsWith('#/studio/')`, 240000);
  await waitFor(`document.querySelector('.st-edit .sug-arrow') || /could not/i.test(document.querySelector('.st-edit')?.textContent || '')`, 180000);
  await ev(helpers);
  check('suggestions are ready, each with an arrow', await ev(`return document.querySelectorAll('.st-edit .sug-arrow').length >= 5`), await ev(`return String(document.querySelectorAll('.st-edit .sug-arrow').length)`));
  check('the Dream CV starts blank', await ev(`return !document.querySelector('.is-dream [data-slot^="exp:"]') && !document.querySelector('.is-dream [data-slot="summary"]') && document.querySelectorAll('.is-dream .empty-sec').length >= 4`));
  check('no Add bar in the Dream CV', await ev(`return !document.querySelector('.st-dream .add-bar')`));
  check('the Dream CV is editable while blank', await ev(`return document.querySelector('.is-dream [data-slot="name"]').isContentEditable`));
  check('Your CV: weak lines marked red with short comments', await ev(`return document.querySelectorAll('.st-orig .weak .weak-tag').length >= 1`), await ev(`return [...document.querySelectorAll('.st-orig .weak-tag')].slice(0, 3).map(x => x.textContent).join(' | ')`));
  check('Editor has no separate analysis', await ev(`return [...document.querySelectorAll('.st-edit .st-tabs .st-tab')].map(b => b.firstChild.textContent).join('|') === 'Suggestions|Certificates|Skill tests'`));
  check('no Keywords or Impact sections', await ev(`return !/\\bKeywords?\\b|\\bImpact\\b/.test(document.querySelector('#editor-root').innerText)`));
  check('three templates first', await ev(`return document.querySelectorAll('.st-tpls > .tpl-group .tpl').length === 3`));
  await sleep(500);
  await shot('04-studio-blank');

  // build it step by step with the arrows
  const arrow = async key => ev(`document.querySelector('.sug[data-key^="${key}"] .sug-arrow').click();`);
  await arrow('details'); await sleep(400);
  check('arrow: your name and contact go on the Dream CV', await ev(`return document.querySelector('.is-dream [data-slot="name"]').textContent.includes('Aarav') && !!document.querySelector('.is-dream [data-slot="contact"]')`));
  await arrow('title:'); await sleep(400);
  check('arrow: a job title', await ev(`return !!document.querySelector('.is-dream [data-slot="title"]')`));
  await arrow('summary:new'); await sleep(400);
  check('arrow: the suggested summary', await ev(`return document.querySelector('.is-dream [data-slot="summary"]')?.textContent.length > 40`));
  await arrow('skills:'); await sleep(400);
  check('arrow: a skill group', await ev(`return !!document.querySelector('.is-dream [data-slot="skill:0"]')`));
  const lineKey = await ev(`return [...document.querySelectorAll('.sug.is-line')].find(c => c.querySelector('.swap-new'))?.dataset.key || document.querySelector('.sug.is-line')?.dataset.key`);
  await arrow(lineKey); await sleep(500);
  check('arrow: one improved line adds its job and the line', await ev(`return !!document.querySelector('.is-dream [data-slot="exp:0:role"]') && !!document.querySelector('.is-dream [data-slot="exp:0:b:0"]')`));
  check('added lines are green in the Dream CV', await ev(`return !!document.querySelector('.is-dream .spot-green') && !!document.querySelector('.is-dream .chg')`));
  check('the card shows it is on the Dream CV', await ev(`return document.querySelector('.sug[data-key="${lineKey}"]').classList.contains('on')`));
  check('the rest of the resume is still not added', await ev(`return document.querySelectorAll('.is-dream [data-slot^="exp:0:b:"]').length === 1 && !document.querySelector('.is-dream [data-slot^="edu:"]')`));
  await shot('05-studio-built');

  // linking: click in Your CV, then in the Dream CV
  await ev(`document.querySelector('.st-orig [data-slot="${lineKey}"]').click();`); await sleep(400);
  check('click in Your CV: red there, green in the Dream CV, card outlined', await ev(`return !!document.querySelector('.st-orig .spot-red') && !!document.querySelector('.is-dream .spot-green') && !!document.querySelector('.sug.linked')`));
  await ev(`document.querySelector('.is-dream [data-slot="summary"]').focus();`); await sleep(400);
  check('click in the Dream CV: the original summary turns red', await ev(`return document.querySelector('.st-orig .spot-red [data-slot="summary"], .st-orig [data-slot="summary"].spot-red, .st-orig .spot-red')?.textContent.length > 10`));
  await ev(`document.activeElement.blur();`);

  check('a colour key: original, suggested change, Dream CV', await ev(`return !!document.querySelector('.color-key .k-red') && !!document.querySelector('.color-key .k-amber') && !!document.querySelector('.color-key .k-green')`));
  await ev(`document.querySelector('.st-orig section.r-sec[data-part="experience"] h2').click();`); await sleep(400);
  check('click a section in Your CV: the same section in all three panels', await ev(`return !!document.querySelector('.st-orig [data-part="experience"].part-red') && !!document.querySelector('.st-dream [data-part="experience"].part-green') && !!document.querySelector('.st-edit [data-part="experience"].part-amber')`));
  await ev(`document.querySelector('.st-edit .sug-group[data-part="summary"] .sug-group-h b').click();`); await sleep(400);
  check('click a group in the Editor: its section lights up in both resumes', await ev(`return !!document.querySelector('.st-orig [data-part="summary"].part-red') && !!document.querySelector('.st-dream [data-part="summary"].part-green')`));
  const openKey = await ev(`return [...document.querySelectorAll('.sug.is-line:not(.on)')][0]?.dataset.key`);
  await ev(`document.querySelector('.st-orig [data-slot="${openKey}"]').click();`); await sleep(400);
  check('click a line not added yet: red original, amber suggestion', await ev(`return !!document.querySelector('.st-orig .spot-red') && document.querySelector('.sug[data-key="${openKey}"]').classList.contains('spot-amber')`));
  await shot('05b-linked');
  // one card, one undo: undoing the line leaves the summary and skills alone
  await ev(`document.querySelector('.sug[data-key="${lineKey}"] .undo-btn').click();`); await sleep(500);
  check('Undo on one card removes only that line', await ev(`return !document.querySelector('.is-dream [data-slot="exp:0:b:0"]') && !!document.querySelector('.is-dream [data-slot="summary"]') && !!document.querySelector('.is-dream [data-slot="skill:0"]')`));
  check('a message confirms the undo, with its own Undo', await ev(`return /Undone/.test(document.getElementById('toasts').textContent) && !!document.querySelector('#toasts .toast-act')`));
  await ev(`document.querySelector('#toasts .toast-act').click();`); await sleep(500);
  check('Undo in the message brings it back', await ev(`return !!document.querySelector('.is-dream [data-slot="exp:0:b:0"]')`));
  // pending / accepted / dismissed
  const dk = await ev(`return [...document.querySelectorAll('.sug.st-pending')].find(c => c.querySelector('.muted-link'))?.dataset.key`);
  await ev(`$t('.sug[data-key="${dk}"] .sug-acts button', 'Dismiss').click();`); await sleep(500);
  check('Dismiss moves a suggestion to Dismissed', await ev(`return !!document.querySelector('.sug-dismissed .sug[data-key="${dk}"].st-rejected')`));
  check('cards show Pending, Accepted and Dismissed', await ev(`const t = [...document.querySelectorAll('.st-chip')].map(x => x.textContent); return ['Pending', 'Accepted', 'Dismissed'].every(w => t.includes(w))`));
  await ev(`document.querySelector('.sug-dismissed').open = true; $t('.sug[data-key="${dk}"] .sug-acts button', 'Restore').click();`); await sleep(500);
  check('Restore brings it back to pending', await ev(`return document.querySelector('.sug[data-key="${dk}"]').classList.contains('st-pending')`));
  // no duplicates, three roles, refresh only on the summary, the original stays as uploaded
  check('every suggestion appears once', await ev(`const k = [...document.querySelectorAll('.sug-group .sug')].map(c => c.querySelector('.sug-body > b, .sug-body .swap-new, .sug-body .chips')?.textContent.trim()).filter(Boolean); return k.length === new Set(k).size`));
  check('at most 3 recommended roles, no Refresh there', await ev(`const g = document.querySelector('.sug-group[data-group="roles"]'); return g.querySelectorAll('.sug').length <= 3 && !/Refresh/.test(g.querySelector('.sug-group-h').textContent) && /Not necessarily your current designation/.test(g.textContent)`));
  check('Refresh only on the summary', await ev(`return [...document.querySelectorAll('.sug-group-h')].filter(x => /Refresh/.test(x.textContent)).map(x => x.closest('.sug-group').dataset.group).join() === 'summary'`));
  check('the original CV is unchanged', await ev(`return document.querySelector('.st-orig .sheet').textContent.includes('Responsible for building React and TS dashboards') && !document.querySelector('.st-orig').textContent.includes('Built dashboards edited by the UI test')`));

  // edit a line
  await ev(`$type(document.querySelector('.is-dream [data-slot="exp:0:b:0"]'), 'Built dashboards edited by the UI test');`); await sleep(300);
  check('editing a line works', await ev(`return document.querySelector('.is-dream [data-slot="exp:0:b:0"]').textContent === 'Built dashboards edited by the UI test'`));

  // refresh a suggestion
  const s0 = await ev(`return document.querySelector('.sug[data-key="summary:new"] .swap-new').textContent`);
  await ev(`document.querySelector('.sug-group[data-group="summary"] .sug-group-h button').click();`);
  await waitFor(`document.querySelector('.sug[data-key="summary:new"] .swap-new')?.textContent !== ${JSON.stringify(s0)}`, 90000).catch(() => {});
  check('Refresh gives a new summary suggestion', await ev(`return document.querySelector('.sug[data-key="summary:new"] .swap-new').textContent !== ${JSON.stringify(s0)}`));

  // research: certifications and projects with sources
  await waitFor(`document.querySelector('.sug[data-key^="ci:"]') && document.querySelector('.sug[data-key^="pi:"]')`, 150000).catch(() => {});
  check('certifications to consider are listed', await ev(`return document.querySelectorAll('.sug[data-key^="ci:"]').length >= 1`));
  check('project ideas have How to build and no external links', await ev(`const c = [...document.querySelectorAll('.sug[data-key^="pi:"]')]; return c.length >= 1 && c.every(x => !!x.querySelector('.guide-btn') && !x.querySelector('a'))`));
  // how many links are pages the live web search returned depends on the search that day, so this is a note, not a check
  console.log(`NOTE  source links: ${await ev(`return [...document.querySelectorAll('.src-link')].filter(a => a.textContent.startsWith('Source')).length + ' of ' + document.querySelectorAll('.src-link').length + ' are pages the web search found'`)}`);
  await ev(`document.querySelector('.sug[data-key^="ci:"] .sug-arrow').click();`); await sleep(400);
  await ev(`$t('#dialog button', 'I am working on it').click();`); await sleep(500);
  check('a certification to consider is added only as in progress', await ev(`return [...document.querySelectorAll('.is-dream [data-slot^="cert:"]')].some(x => /in progress/.test(x.textContent))`));
  await ev(`document.querySelector('.st-edit').scrollTop = document.querySelector('.st-edit').scrollHeight;`); await sleep(300);
  await shot('06-research');

  // the three panels sit side by side, can be resized by dragging, and the Dream CV panel scrolls
  check('panels are side by side', await ev(`const [o, e, d] = ['.st-orig', '.st-edit', '.st-dream'].map(s => document.querySelector(s).getBoundingClientRect()); return o.right <= e.left + 1 && e.right <= d.left + 1 && Math.abs(o.top - d.top) < 2`));
  const g = await ev(`const r = document.querySelector('.col-grip.g2').getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2, cols: document.querySelector('.st-cols').style.gridTemplateColumns }`);
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: g.x, y: g.y, button: 'left', clickCount: 1 });
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: g.x - 160, y: g.y, button: 'left' });
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: g.x - 160, y: g.y, button: 'left', clickCount: 1 });
  await sleep(400);
  check('panels can be resized by dragging', await ev(`return document.querySelector('.st-cols').style.gridTemplateColumns !== ${JSON.stringify(g.cols)} && !!localStorage.getItem('cvs.cols2')`));
  check('the Dream CV panel scrolls', await ev(`const c = document.querySelector('.st-dream'); c.scrollTop = c.scrollHeight; return c.scrollHeight <= c.clientHeight + 2 || c.scrollTop > 0`));
  await shot('07-horizontal');
  // synchronized scrolling: scroll the original, the other panels follow; the top bars scroll out of view
  await ev(`window.scrollTo(0, 0); document.querySelector('.st-orig').scrollTop = 0; document.querySelector('.st-dream').scrollTop = 0; document.querySelector('.st-edit').scrollTop = 0;`);
  await sleep(300);
  const lp = await ev(`const r = document.querySelector('.st-orig').getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }`);
  for (let i = 0; i < 6; i++) { await send('Input.dispatchMouseEvent', { type: 'mouseWheel', x: lp.x, y: lp.y, deltaX: 0, deltaY: 220 }); await sleep(120); }
  await sleep(600);
  check('scrolling a panel moves the top bars out of view', await ev(`return scrollY > 40 && document.querySelector('.sf-bar').getBoundingClientRect().bottom <= 0`));
  check('scrolling one panel moves the others to the same section', await ev(`const lead = document.querySelector('.st-orig .in-view')?.dataset.part; return !!lead && document.querySelector('.st-edit .sug-group.in-view')?.dataset.part === lead && document.querySelector('.st-edit').scrollTop > 0`));
  await ev(`window.scrollTo(0, 0);`); await sleep(300);
  // Add all: everything in one step, Undo takes it all back; ideas that need confirmation are not added
  const certsBefore = await ev(`return document.querySelectorAll('.is-dream [data-slot^="cert:"]').length`);
  await ev(`$t('.ed-bar button', 'Add all').click();`); await sleep(600);
  check('Add all adds every job, line and education', await ev(`return !!document.querySelector('.is-dream [data-slot^="edu:"]') && document.querySelectorAll('.is-dream [data-slot^="exp:"][data-slot*=":b:"]').length >= 4`));
  check('Add all leaves out ideas that need confirmation', await ev(`return [...document.querySelectorAll('.sug[data-key^="pi:"]')].every(c => !c.classList.contains('on'))`));
  await ev(`document.querySelector('.ed-toolbar [aria-label="Undo"]').click();`); await sleep(500);
  check('one Undo takes Add all back', await ev(`return !document.querySelector('.is-dream [data-slot^="edu:"]') && document.querySelectorAll('.is-dream [data-slot^="cert:"]').length === ${certsBefore}`));
  // How to build: a separate page with the detailed guide (one real AI call)
  await ev(`document.querySelector('.sug[data-key^="pi:"] .guide-btn').click();`);
  await waitFor(`location.hash.startsWith('#/guide/') && (document.querySelector('.guide-sec') || /could not open/.test(document.body.textContent))`, 120000);
  check('How to build opens a detailed guide page', await ev(`const t = document.querySelector('main').textContent; return ['What it does', 'The problem it solves', 'Features to build', 'How the whole thing works', 'Build plan', 'The finished result'].every(w => t.includes(w))`));
  check('the guide has no code', await ev(`return !document.querySelector('main pre, main code')`));
  await shot('09-guide');
  await ev(`$t('a', '\u2190 Back to CV Studio').click();`);
  await waitFor(`document.querySelector('.st-dream .sheet.is-dream')`, 15000);
  await ev(helpers);
  // saved, and kept after a reload
  await waitFor(`document.getElementById('save-pill').textContent.trim() === 'All changes saved'`, 15000);
  const sid = await ev(`return location.hash.split('/')[2]`);
  await go('#/reports');
  await waitFor(`document.querySelector('.res-card')`, 10000).catch(() => {});
  await shot('08-my-resumes');
  await go(`#/studio/${sid}`);
  await waitFor(`document.querySelector('.is-dream [data-slot="exp:0:b:0"]')`, 20000);
  check('reload keeps the Dream CV as built', await ev(`return document.querySelector('.is-dream [data-slot="exp:0:b:0"]').textContent === 'Built dashboards edited by the UI test' && !document.querySelector('.is-dream [data-slot^="edu:"]')`));
} catch (e) {
  check('flow ran to the end', false, e.message);
  try { await shot('zz-failure'); } catch { /* ignore */ }
}
finish();
