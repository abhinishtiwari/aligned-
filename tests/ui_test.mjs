// Browser test of the whole single-page app over the Chrome DevTools Protocol (headless Edge, Node 22, no packages).
// Usage (from v1/):  node tests/ui_test.mjs <port> <out-dir>
// Start the server first. With FAKE_AI=1 it is free; with the real key it costs about INR 1 for the one check it runs.
import { spawn } from 'node:child_process';
import { writeFileSync, mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const PORT = process.argv[2] || '4290';
const OUT = process.argv[3] || join(tmpdir(), 'aligned-ui');
mkdirSync(OUT, { recursive: true });
const BASE = `http://127.0.0.1:${PORT}`;
const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const DBG = 9341;
const edge = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${DBG}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), 'al-ui-'))}`,
  '--no-first-run', '--disable-extensions', 'about:blank'], { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const results = [];
let errors = [];
const check = (name, ok, detail = '') => { results.push(!!ok); console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${detail ? `  (${detail})` : ''}`); };
setTimeout(() => { console.log('TIMEOUT'); finish(); }, 600000).unref();

let ws, id = 0, opened;
const pending = new Map();
const open = new Promise(r => { opened = r; });
for (let i = 0; i < 60 && !ws; i++) {
  try { const p = (await (await fetch(`http://127.0.0.1:${DBG}/json/list`)).json()).find(t => t.type === 'page'); if (p) { ws = new WebSocket(p.webSocketDebuggerUrl); ws.onopen = opened; break; } } catch { /* wait */ }
  await sleep(250);
}
await open;
ws.onmessage = ev => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  if (m.method === 'Runtime.exceptionThrown') errors.push('exception: ' + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text).split('\n')[0]);
  if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push('console: ' + m.params.args.map(a => a.value ?? a.description).join(' '));
  if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error') errors.push('log: ' + m.params.entry.text + ' ' + (m.params.entry.url || ''));
  if (m.method === 'Page.javascriptDialogOpening') { nativeDialogs++; send('Page.handleJavaScriptDialog', { accept: true }); }
};
let nativeDialogs = 0;
const send = (method, params = {}) => new Promise(res => { const i = ++id; pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async expr => (await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true })).result?.result?.value;
const nav = async (hash, wait = 900) => { await ev(`location.hash = ${JSON.stringify(hash)}`); await sleep(wait); };
const shot = async (name, full = false) => {
  let clip;
  if (full) { const hgt = await ev('document.documentElement.scrollHeight'); const w = await ev('window.innerWidth'); clip = { x: 0, y: 0, width: w, height: hgt, scale: 1 }; }
  const r = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: full, ...(clip ? { clip } : {}) });
  writeFileSync(join(OUT, name), Buffer.from(r.result.data, 'base64'));
};
const size = (w, hgt, mobile) => send('Emulation.setDeviceMetricsOverride', { width: w, height: hgt, deviceScaleFactor: 1, mobile });
const waitFor = async (expr, ms = 15000) => { const end = Date.now() + ms; while (Date.now() < end) { if (await ev(expr)) return true; await sleep(250); } return false; };
// body hides sideways overflow, so measure how far any visible element (outside scroll boxes) sticks out instead
const overflowX = () => ev(`(() => {
  let right = 0;
  const inScrollBox = el => { for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
    const o = getComputedStyle(p).overflowX; if (o === 'auto' || o === 'scroll' || o === 'hidden') return true; } return false; };
  for (const el of document.querySelectorAll('main *')) {
    if (el instanceof SVGElement && el.tagName !== 'svg') continue;
    const r = el.getBoundingClientRect();
    if (!r.width || inScrollBox(el)) continue;
    if (r.right > right) right = r.right;
  }
  return Math.round(Math.max(0, right - window.innerWidth));
})()`);
// 401 (logged out on purpose), 409 (blanks warning) and the deliberately wrong promo code are expected
const realErrors = () => errors.filter(e => !/401|Unauthorized|409|Conflict/.test(e) && !/400 \(Bad Request\) .*\/api\/promo/.test(e));
function finish() { try { ws.close(); } catch { /* ignore */ } edge.kill(); console.log(`\n${results.filter(Boolean).length}/${results.length} checks passed · screenshots in ${OUT}`); process.exit(results.every(Boolean) ? 0 : 1); }

await send('Runtime.enable'); await send('Log.enable'); await send('Page.enable'); await send('DOM.enable');
// record every CSP violation from the very first script on each page load
await send('Page.addScriptToEvaluateOnNewDocument', { source: `window.__csp = []; document.addEventListener('securitypolicyviolation', e => window.__csp.push(e.violatedDirective + ' ' + (e.blockedURI || 'inline')));` });
const cspViolations = [];
const collectCsp = async () => { const v = await ev('JSON.stringify(window.__csp || [])'); for (const x of JSON.parse(v || '[]')) cspViolations.push(x); };
await send('Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: OUT }).catch(() => {});
await size(1440, 900, false);
await send('Page.navigate', { url: `${BASE}/` });
await waitFor(`!!document.querySelector('.hero h1') && document.querySelectorAll('.board .link').length === 4`, 20000);
await sleep(600);

// 1. landing
check('landing renders the hero', await ev(`!!document.querySelector('.hero h1') && document.title.startsWith('Aligned')`));
check('board shows 4 requirement links', (await ev(`document.querySelectorAll('.board .link').length`)) === 4);
check('no "[object …]" text anywhere on the page', !/\[object /.test(await ev(`document.body.innerText`)));
check('small score ring on the board stays small', (await ev(`Math.round(document.querySelector('.mini-ring').getBoundingClientRect().width)`)) <= 90);
check('three plan cards with real prices', (await ev(`[...document.querySelectorAll('.price .amt')].map(x => x.textContent).join(' ')`)) === '₹49 ₹99 ₹299');
check('pricing has no dead (disabled) buttons', await ev(`![...document.querySelectorAll('#pricing button, #pricing a.btn')].some(b => b.disabled) && document.querySelectorAll('#pricing .price .btn').length === 3`));
check('pricing says plainly that payments are not taken yet', /Payments are not open yet/.test(await ev(`document.getElementById('pricing').innerText`)));
check('single page: no other HTML pages linked', await ev(`![...document.querySelectorAll('a[href]')].some(a => /\\.html/.test(a.getAttribute('href')))`));
check('hero has the 3D stage and the depth-field canvas', await ev(`getComputedStyle(document.querySelector('.stage')).perspective === '1200px' && getComputedStyle(document.querySelector('.board')).transformStyle === 'preserve-3d' && document.querySelector('.hero-field').width > 0`));
check('Inter font loaded from this server', await ev(`document.fonts.ready.then(() => [...document.fonts].some(f => f.family.replace(/"/g, '') === 'Inter' && f.status === 'loaded'))`));
await ev(`[...document.querySelectorAll('.board-toggle button')].find(b => /After/.test(b.textContent)).click()`);
await sleep(900);
check('Before / After toggle: score 72 -> 81 and TypeScript turns Met', await ev(`/81/.test(document.querySelector('.bf-copy strong').textContent) && document.querySelectorAll('.board .req-card.is-met').length === 3 && document.querySelector('.mini-ring .num').textContent === '81'`));
await shot('01-home.png');
await ev(`[...document.querySelectorAll('.board-toggle button')].find(b => /Before/.test(b.textContent)).click()`);
check('desktop 1440: no sideways scroll on home', (await overflowX()) <= 1, String(await overflowX()));
await shot('01-home-full.png', true);
await nav('#/pricing', 1200);
check('#/pricing scrolls to pricing on the same page', (await ev(`Math.abs(document.getElementById('pricing').getBoundingClientRect().top) < 140`)));
await shot('01b-pricing.png');
await ev(`document.querySelector('[data-legal=privacy]').click()`);
await sleep(400);
check('Privacy opens in its own dialog and says where the resume goes', await ev(`document.querySelector('#legal-dialog').open && /Google Gemini/.test(document.querySelector('#legal-dialog').innerText)`));
check('Privacy no longer says "only use it on a computer you trust"', !/computer you trust/.test(await ev(`document.querySelector('#legal-dialog').innerText`)));
await ev(`document.querySelector('#legal-dialog').close()`);

// 2. private pages need login
await nav('#/reports', 900);
check('private page asks to log in', await ev(`document.querySelector('#dialog').open && /Log in/.test(document.querySelector('#dialog').innerText)`));
await ev(`document.querySelector('#dialog').close()`);
await sleep(500);
check('closing the login keeps you on the public page', (await ev('location.hash')) === '#/');

// 3. sign up
const email = `ui${Date.now()}@example.com`, PASS = 'ui-pass-12345';
await ev(`[...document.querySelectorAll('#nav-right button')].find(b => /Get started/.test(b.textContent)).click()`);
await sleep(500);
await ev(`(() => { const f = document.querySelector('#dialog form'); f.elements.name.value = 'Riya Verma'; f.elements.email.value = ${JSON.stringify(email)};
  f.elements.role.value = 'Frontend Engineer'; f.elements.password.value = 'short'; f.elements.password.dispatchEvent(new Event('input')); })()`);
check('sign up shows a live password-strength bar', (await ev(`document.querySelector('#dialog .pw-strength').dataset.score`)) === '1');
// Privacy opened from inside Sign up must not replace the sign-up form
await ev(`[...document.querySelectorAll('#dialog .fine .linkish')].find(b => b.textContent === 'Privacy').click()`);
await sleep(400);
check('Privacy from Sign up opens on top, sign-up form still underneath', await ev(`document.querySelector('#legal-dialog').open && document.querySelector('#dialog').open && !!document.querySelector('#dialog form [name=name]')`));
await ev(`document.querySelector('#legal-dialog').close()`);
await sleep(300);
check('closing Privacy returns to the same sign-up form with your typing', (await ev(`document.querySelector('#dialog').open && document.querySelector('#dialog form').elements.name.value`)) === 'Riya Verma');
await ev(`document.querySelector('#dialog form button[type=submit]').click()`);
await sleep(400);
check('short password refused', /8 characters/.test(await ev(`document.querySelector('#dialog .err').textContent`)));
await ev(`(() => { const f = document.querySelector('#dialog form'); f.elements.password.value = ${JSON.stringify(PASS)}; f.querySelector('button[type=submit]').click(); })()`);
check('sign up opens New check', await waitFor(`location.hash === '#/check' && !!document.querySelector('.form-grid')`));
check('nav shows your name', /Riya/.test(await ev(`document.querySelector('.user-chip').textContent`)));
check('session cookie is hidden from scripts', (await ev(`document.cookie`)) === '');
check('the opening page only asks for the resume (no job, role or date form)', await ev(`!!document.querySelector('.drop') && !document.querySelector('input[type=date]') && !document.querySelector('textarea[aria-label="Job description"]') && !document.querySelector('input[aria-label="Job title or role"]')`));

// 3b. dropzone: choose a file, then remove it
{
  const doc = await send('DOM.getDocument', { depth: 1 });
  const q = await send('DOM.querySelector', { nodeId: doc.result.root.nodeId, selector: '.drop-input' });
  const fixture = join(process.cwd(), 'tests', 'fixtures', 'sample_resume.txt').replace(/\\/g, '/');
  await send('DOM.setFileInputFiles', { nodeId: q.result.nodeId, files: [fixture] });
  await sleep(300);
  check('dropzone shows the chosen file and a Remove button', await ev(`document.querySelector('.drop').classList.contains('has') && !document.querySelector('.drop-remove').hidden`));
  await ev(`document.querySelector('.drop-remove').click()`);
  await sleep(300);
  check('Remove file clears it', await ev(`!document.querySelector('.drop').classList.contains('has') && document.querySelector('.drop-remove').hidden && document.querySelector('.drop-input').value === ''`));
}

// 4. run a check with the sample
await ev(`[...document.querySelectorAll('button')].find(b => /Try a sample/.test(b.textContent)).click()`);
await sleep(300);
await shot('02-check.png');
await ev(`document.querySelector('.form-actions button[type=submit]').click()`);
// with the fake AI the resume is read so fast that the progress page may already have moved on to the profile
check('progress view opens (or the profile is already ready)', await waitFor(`location.hash.startsWith('#/run/') || location.hash.startsWith('#/profile/')`, 8000));
await sleep(700);
await shot('03-run.png');
check('profile opens after the resume is read', await waitFor(`location.hash.startsWith('#/profile/') && !!document.querySelector('.item-card')`, 60000));
await sleep(500);
await shot('03b-profile.png');
check('profile shows the resume in editable fields, not confirmed yet', await ev(`document.querySelectorAll('.page input.input').length > 8 && /Not confirmed/.test(document.body.innerText)`));
check('profile says what is sent to the AI', await ev(`/replaced by labels/i.test(document.querySelector('.form-note').textContent)`));
await ev(`(() => { const i = document.querySelector('.page input.input'); i.value = 'Aarav Sharma'; i.dispatchEvent(new Event('input')); })()`);
await ev(`[...document.querySelectorAll('button')].find(b => /Confirm and continue/.test(b.textContent)).click()`);
check('confirming opens the roles page', await waitFor(`location.hash.startsWith('#/roles/') && !!document.querySelector('input[aria-label="Job title or role"]')`, 30000));
check('the roles page has suggestions, the date and your own job form', await waitFor(`document.querySelectorAll('.role-card').length >= 2 && !!document.querySelector('input[type=date]') && !!document.querySelector('textarea[aria-label="Job description"]') && /I don.t know/.test(document.body.innerText)`, 30000));
await shot('03b2-roles.png');
check('a role card says where its hiring note comes from or that it is not available', await ev(`[...document.querySelectorAll('.role-card')].every(c => /Hiring/.test(c.innerText))`));
await ev(`[...document.querySelectorAll('button')].find(b => /Try a sample job/.test(b.textContent)).click()`);
await ev(`[...document.querySelectorAll('button')].find(b => /Use this job or role/.test(b.textContent)).click()`);
check('choosing a job starts the report straight away (no question step)', await waitFor(`location.hash.startsWith('#/run/') || location.hash.startsWith('#/report/')`, 15000));
check('report opens when done', await waitFor(`location.hash.startsWith('#/report/') && !!document.querySelector('.hero-score')`, 240000));
const rid = (await ev('location.hash')).split('/')[2];
await sleep(1200);
await shot('04-overview.png');
const years = await ev(`[...document.querySelector('.view').innerText.matchAll(/(\\d+(?:\\.\\d+)?)\\s*(?:\\+\\s*)?(?:yrs|years)/g)].map(m => m[0]).join(' | ')`);
console.log('   years shown on Overview:', years);
check('grade and score shown', /^[ABCD]$/.test(await ev(`document.querySelector('.hs-grade .g').textContent`)));
check('overview has the gaps bar chart and the readiness line chart', await ev(`!!document.querySelector('.view .bars, .view .src-note') && !!document.querySelector('.view .linechart svg')`));
check('overview says where the numbers come from', await ev(`/calculated by code/i.test(document.querySelector('.view').innerText)`));

// 5. every tab
const tabs = await ev(`[...document.querySelectorAll('.tab')].map(t => t.textContent)`);
for (let i = 0; i < tabs.length; i++) {
  await ev(`document.querySelectorAll('.tab')[${i}].click()`);
  await sleep(500);
  check(`tab "${tabs[i].replace(/\\d+$/, '')}" has content`, await ev(`document.querySelector('.view').innerText.length > 120`));
  if (/Requirements/.test(tabs[i])) await shot('05-requirements.png');
  if (/Learning/.test(tabs[i])) {
    await shot('06-learn.png');
    check('learning path shows no hours anywhere', await ev(`!/\\b\\d+\\s*(h|hours?|hrs?)\\b|est\\. time/i.test(document.querySelector('.view').innerText)`));
    check('learning path is planned by day and shows what you already know', await ev(`/Day 1/.test(document.querySelector('.view').innerText)`));
  }
  if (/Cover/.test(tabs[i])) {
    check('cover letter is an editable box with no [blanks]', await ev(`(() => { const b = document.querySelector('.letter-edit'); return !!b && !b.readOnly && !/\\[[^\\]]{0,40}\\]/.test(b.value); })()`));
    await ev(`(() => { const b = document.querySelector('.letter-edit'); b.value = b.value + '\\n\\nP.S. I can start soon.'; b.dispatchEvent(new Event('input')); })()`);
    check('editing the letter marks it as your version', await waitFor(`/Your edited version/.test(document.querySelector('.letter-meta').textContent)`, 3000));
    await sleep(1600);
    await shot('08-letter.png');
  }
  if (/Interview/.test(tabs[i])) {
    check('interview prep has practice, courses and the live-help opt-in', await ev(`!!document.querySelector('.mock .q-title') && document.querySelectorAll('.link-row .res-link').length >= 3 && /Want a real person to help/.test(document.querySelector('.view').innerText)`));
    await ev(`(() => { const a = document.querySelector('.mock textarea'); a.value = 'I built React dashboards with my team and tested them carefully.'; a.dispatchEvent(new Event('input')); })()`);
    await ev(`[...document.querySelectorAll('.mock button')].find(b => /Get feedback/.test(b.textContent)).click()`);
    check('practice gives feedback with a stronger answer and no invented number', await waitFor(`!!document.querySelector('.mock-fb .better') && !/4711/.test(document.querySelector('.mock-fb').innerText)`, 8000));
    await ev(`document.querySelectorAll('.help-panel input[type=checkbox]')[0].click()`);
    await ev(`[...document.querySelectorAll('.help-panel button')].find(b => /Send my request/.test(b.textContent)).click()`);
    check('the live-help request is sent and can be cancelled', await waitFor(`/Your request for live help/.test(document.querySelector('.help-panel').innerText) && /Cancel request/.test(document.querySelector('.help-panel').innerText)`, 6000));
    await shot('08b-interview.png');
  }
}
await nav(`#/report/${rid}/letter`, 900);
check('your edited cover letter is still there after reload', await ev(`/P\\.S\\. I can start soon\\./.test(document.querySelector('.letter-edit').value)`));
await nav(`#/report/${rid}/overview`, 900);
check('overview explains the score: points bar, grade scale and next steps', await ev(`!!document.querySelector('.pts-bar .pts-seg') && document.querySelectorAll('.grade-scale .gs').length === 4 && !!document.querySelector('.gs.is-now') && document.querySelectorAll('.next-steps .ns-card').length === 3`));
check('each score part says how many points it gave and what it measures', await ev(`[...document.querySelectorAll('.part-row')].every(r => /of \\d+ points/.test(r.innerText) && !!r.querySelector('.part-means'))`));
await shot('04b-score-explained.png');

// 6. CV Studio: Your CV | Editor | Dream CV
await nav(`#/report/${rid}/edit`, 1200);
check('CV Studio shows three panels side by side', await ev(`(() => { const c = ['.st-orig', '.st-edit', '.st-dream'].map(s => document.querySelector(s)); if (!c.every(Boolean)) return false;
  const r = c.map(x => x.getBoundingClientRect()); return r.every(x => x.width > 250) && r[0].right <= r[1].left + 1 && r[1].right <= r[2].left + 1; })()`));
check('Your CV marks weak lines with a reason', await ev(`document.querySelectorAll('#orig-sheet .weak .weak-tag').length >= 1`));
check('the Dream CV is the printable page', await ev(`!!document.querySelector('.st-dream #resume-sheet') && !!document.getElementById('orig-sheet') && !!document.getElementById('word-doc')`));
check('no "Edit" buttons on suggestions', await ev(`![...document.querySelectorAll('.sug button')].some(b => b.textContent.trim() === 'Edit')`));
check('old line struck out whole, new line written in full', await ev(`!!document.querySelector('.swap-old del') && !!document.querySelector('.swap-new')`));
check('each suggestion has Accept and Dismiss', await ev(`[...document.querySelectorAll('.sug')].every(c => { const t = [...c.querySelectorAll('button')].map(b => b.textContent); return t.includes('Accept') && t.includes('Dismiss'); })`));
const s0 = await ev(`+document.querySelector('#live-score strong').textContent`);
await ev(`[...document.querySelectorAll('.sug button')].find(b => b.textContent === 'Accept').click()`);
await sleep(1300);
const s1 = await ev(`+document.querySelector('#live-score strong').textContent`);
check('accept one suggestion: its line turns green in the Dream CV, score from server', await ev(`document.querySelectorAll('#resume-sheet .chg').length >= 1`), `${s0} -> ${s1}`);
const shown = () => ev(`[...document.querySelectorAll('.sug')].filter(c => !c.hidden).length`);
const n0 = await shown();
await ev(`[...document.querySelectorAll('.sug')].find(c => !c.hidden && !c.classList.contains('on')).querySelector('.btn-quiet').click()`);
await sleep(400);
check('Dismiss hides a suggestion and keeps it under Dismissed', (await shown()) === n0 - 1 && await ev(`/Dismissed \\(1\\)/.test(document.querySelector('.dismissed').innerText)`));
await ev(`(() => { document.querySelector('.dismissed details').open = true; [...document.querySelectorAll('.dismissed button')].find(b => /Bring back/.test(b.textContent)).click(); })()`);
await sleep(400);
check('Bring back shows it again', (await shown()) === n0);
// the Word-like page in the middle
await ev(`[...document.querySelectorAll('.st-tabs .st-tab')].find(b => /Edit text/.test(b.textContent)).click()`);
await sleep(300);
const slot = await ev(`(() => { const el = document.querySelectorAll('#word-doc li .ed')[3]; el.focus(); const r = document.createRange(); r.selectNodeContents(el);
  const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r); return el.dataset.slot; })()`);
await send('Input.insertText', { text: 'Wrote Jest and Playwright tests for 40 React screens, catching 25 bugs before release' });
await ev(`document.activeElement.blur()`);
await sleep(1500);
const s2 = await ev(`+document.querySelector('#live-score strong').textContent`);
check('typing on the Word-like page updates the live score', s2 !== s1, `${slot}: ${s1} -> ${s2}`);
check('the line you typed appears in the Dream CV at once', await ev(`/catching 25 bugs/.test(document.getElementById('resume-sheet').innerText)`));
check('save pill says Saved', /^Saved/.test(await ev(`document.getElementById('save-pill').textContent`)));
check('no "null" or "undefined" text in the studio', !/\bnull|undefined\b/.test(await ev(`document.getElementById('editor-root').innerText`)));
await shot('07a-studio-edit-text.png');
// suggestion card -> line in the Dream CV, and Dream CV line -> card
await ev(`[...document.querySelectorAll('.st-tabs .st-tab')].find(b => /Suggestions/.test(b.textContent)).click()`);
await sleep(300);
await ev(`(() => { const c = [...document.querySelectorAll('.sug')].find(x => !x.hidden && document.querySelector('#resume-sheet [data-slot="' + x.dataset.slot + '"]')); window.__slot = c.dataset.slot; c.dispatchEvent(new PointerEvent('pointerenter')); })()`);
await sleep(300);
check('hovering a suggestion lights its line in the Dream CV', await ev(`!!document.querySelector('#resume-sheet .spot') && (document.querySelector('#resume-sheet .spot').matches('[data-slot="' + window.__slot + '"]') || !!document.querySelector('#resume-sheet .spot [data-slot="' + window.__slot + '"]'))`));
await ev(`document.querySelector('#resume-sheet [data-slot="' + window.__slot + '"]').click()`);
await sleep(300);
check('clicking a line in the Dream CV shows its suggestion', await ev(`document.querySelector('.sug.linked')?.dataset.slot === window.__slot`));
check('A4 page-1 guide line is on the Dream CV', await ev(`(() => { const g = document.querySelector('#resume-sheet .a4-guide'); return !!g && getComputedStyle(g).borderTopStyle === 'dashed' && g.getBoundingClientRect().width > 300; })()`));
// undo / redo, and the page is not rebuilt when you accept a suggestion
await ev(`(() => { const s = document.querySelector('.ed-side'); const b = [...document.querySelectorAll('.sug button')].find(x => x.textContent === 'Accept' && !x.closest('.sug').hidden);
  window.scrollTo(0, 0); s.scrollTop += b.getBoundingClientRect().top - s.getBoundingClientRect().top - s.clientHeight / 2; })()`);
await sleep(200);
const before = await ev(`(() => { window.__edRoot = document.getElementById('editor-root'); const s = document.querySelector('.ed-side');
  const b = [...document.querySelectorAll('.sug button')].find(x => x.textContent === 'Accept' && !x.closest('.sug').hidden); window.__btn = b;
  b.closest('.sug').dispatchEvent(new PointerEvent('pointerenter')); return { top: Math.round(b.getBoundingClientRect().top), st: Math.round(s.scrollTop), wy: scrollY }; })()`);
const chgSlots = () => ev(`[...document.querySelectorAll('#resume-sheet .chg')].map(e => e.dataset.slot).join(',')`);
const chg0 = await chgSlots();
await ev(`window.__btn.click()`);
await sleep(300);
const chg1 = await chgSlots();
const after = await ev(`({ top: Math.round(window.__btn.getBoundingClientRect().top), same: document.getElementById('editor-root') === window.__edRoot && window.__btn.isConnected, st: Math.round(document.querySelector('.ed-side').scrollTop), wy: scrollY })`);
check('accepting a suggestion keeps the studio and the card in place (no full redraw)', after.same && Math.abs(after.top - before.top) <= 2,
  `top ${before.top} -> ${after.top}, side scrollTop ${before.st} -> ${after.st}, window ${before.wy} -> ${after.wy}`);
await ev(`document.querySelector('.ed-toolbar [aria-label=Undo]').click()`);
await sleep(300);
const chg2 = await chgSlots();
await ev(`document.querySelector('.ed-toolbar [aria-label=Redo]').click()`);
await sleep(300);
const chg3 = await chgSlots();
check('Undo and Redo work', chg1 !== chg0 && chg2 === chg0 && chg3 === chg1, `[${chg0}] -> [${chg1}] -> undo [${chg2}] -> redo [${chg3}]`);
check('save pill shows Saving or Saved', /Sav|Unsaved/.test(await ev(`document.getElementById('save-pill').textContent`)));
await sleep(1500);
check('save pill settles on Saved ✓', /Saved ✓/.test(await ev(`document.getElementById('save-pill').textContent`)));
// Reset uses the styled confirm, not window.confirm
await ev(`[...document.querySelectorAll('.ed-bar button')].find(b => b.textContent === 'Reset').click()`);
await sleep(400);
check('Reset asks in a styled glass dialog', await ev(`document.querySelector('#confirm-dialog').open && /Undo every edit/.test(document.querySelector('#confirm-dialog').innerText)`));
await shot('07b-confirm.png');
await ev(`document.querySelector('#confirm-dialog [data-confirm=cancel]').click()`);
await sleep(300);
check('Cancel keeps your edits', !(await ev(`document.querySelector('#confirm-dialog').open`)) && (await chgSlots()) === chg3);
check('desktop 1440: studio has no sideways scroll', (await overflowX()) <= 1, String(await overflowX()));
await shot('07-editor.png');
// certificates you really have
await ev(`[...document.querySelectorAll('.st-tabs .st-tab')].find(b => /Certificates/.test(b.textContent)).click()`);
await sleep(300);
await ev(`(() => { const set = (sel, v) => { const i = document.querySelector(sel); i.value = v; i.dispatchEvent(new Event('input')); };
  set('input[aria-label="Certificate name"]', 'Test Certificate in Testing'); set('input[aria-label="Year"]', '2025'); })()`);
await ev(`[...document.querySelectorAll('.st-pane button')].find(b => /Add to my resume/.test(b.textContent)).click()`);
await sleep(600);
check('a certificate you add shows in the Dream CV', await ev(`/Test Certificate in Testing \\(2025\\)/.test(document.getElementById('resume-sheet').innerText)`));
// the 10-question skill test
await ev(`[...document.querySelectorAll('.st-tabs .st-tab')].find(b => /Skill tests/.test(b.textContent)).click()`);
await sleep(300);
check('Skill tests lists the job skills you can prove', await ev(`document.querySelectorAll('.test-row').length >= 1`));
const tested = await ev(`document.querySelector('.test-row b').textContent`);
await ev(`[...document.querySelectorAll('.test-row button')][0].click()`);
await sleep(400);
check('the test starts with an explanation (10 questions, 7 to pass)', await ev(`document.getElementById('dialog').open && /7 or more/.test(document.querySelector('.quiz').innerText)`));
await ev(`[...document.querySelectorAll('.quiz button')].find(b => /Start the test/.test(b.textContent)).click()`);
check('ten questions, one at a time, four choices each', await waitFor(`document.querySelectorAll('.quiz .quiz-opt').length === 4 && /question 1 of 10/.test(document.querySelector('.quiz .q-count').textContent)`, 8000));
await shot('07c-skill-test.png');
for (let k = 0; k < 10; k++) {
  await ev(`[...document.querySelectorAll('.quiz .quiz-opt')].find(b => /^.Right/.test(b.textContent)).click()`);
  await ev(`[...document.querySelectorAll('.quiz .form-actions button')].at(-1).click()`);
  await sleep(k === 9 ? 900 : 120);
}
check('passing the test adds the skill (marked by the server)', await waitFor(`/10 \\/ 10/.test(document.querySelector('.quiz-score')?.textContent || '') && /Passed/.test(document.querySelector('.quiz-score').textContent)`, 6000));
await shot('07d-skill-test-result.png');
await ev(`[...document.querySelectorAll('.quiz button')].find(b => b.textContent === 'Done').click()`);
await sleep(600);
check('the proved skill is on the Dream CV', await ev(`document.getElementById('resume-sheet').innerText.includes(${JSON.stringify(tested)})`), tested);
// templates: Pro lock, a free one, and an Overleaf-style one; the content stays the same
const words = () => ev(`document.getElementById('resume-sheet').innerText.replace(/\\s+/g, ' ').length`);
const w0 = await words();
await ev(`[...document.querySelectorAll('.tpl')].find(b => /Slate/.test(b.textContent)).click()`);
await sleep(400);
check('Pro template locked without Pro', !(await ev(`!!document.querySelector('#resume-sheet.t-slate')`)));
await ev(`[...document.querySelectorAll('.tpl')].find(b => /Classic/.test(b.textContent)).click()`);
await sleep(700);
check('free template switch', await ev(`!!document.querySelector('#resume-sheet.t-classic')`));
for (const [name, cls] of [['ModernCV', 't-moderncv'], ['Awesome-CV', 't-awesome'], ['Jake', 't-jake']]) {
  await ev(`[...document.querySelectorAll('.tpl')].find(b => b.textContent.includes(${JSON.stringify(name)})).click()`);
  await sleep(600);
  check(`Overleaf-style template ${name} works`, await ev(`!!document.querySelector('#resume-sheet.${cls}')`));
}
await shot('07e-jake.png');
// more room for the Dream CV
const dreamW = () => ev(`Math.round(document.querySelector('.st-dream').getBoundingClientRect().width)`);
const dw0 = await dreamW();
await ev(`[...document.querySelectorAll('.st-orig button')].find(b => b.textContent === 'Hide').click()`);
await sleep(400);
const dw1 = await dreamW();
check('hiding Your CV gives the Dream CV more room', dw1 > dw0 + 60 && await ev(`getComputedStyle(document.querySelector('.st-orig')).display === 'none'`), `${dw0}px -> ${dw1}px`);
await ev(`[...document.querySelectorAll('.ed-toolbar button')].find(b => /Show Your CV/.test(b.textContent)).click()`);
await sleep(400);
check('Show Your CV brings it back', await ev(`getComputedStyle(document.querySelector('.st-orig')).display !== 'none'`));
await ev(`[...document.querySelectorAll('.st-dream button')].find(b => /Full size/.test(b.textContent)).click()`);
await sleep(500);
check('Full size opens the Dream CV in a dialog, and only one page keeps the print id', await ev(`document.getElementById('dialog').open && !!document.querySelector('#dialog .sheet.t-jake') && document.querySelectorAll('#resume-sheet').length === 1`));
await shot('07f-full-size.png');
await ev(`document.getElementById('dialog').close()`);
await sleep(300);
check('switching templates keeps the same content', Math.abs((await words()) - w0) <= 2, `${w0} -> ${await words()}`);
await sleep(1200);
// 6b. the new full-screen CV Studio page; the old tab stays as it was
check('the old CV Studio tab links to the new full-screen page', await ev(`!!document.querySelector('.ed-toolbar a.open-full[href^="#/studio/"]')`));
await nav(`#/studio/${rid}`, 1500);
check('new studio page: own dark header, no site header and no report tabs', await ev(`!!document.querySelector('.sf-bar') && getComputedStyle(document.getElementById('topbar')).display === 'none' && !document.querySelector('.rep-shell .tabs')`));
check('new studio page: all three panels and the same edits', await ev(`['.st-orig', '.st-edit', '.st-dream'].every(s => document.querySelector(s)?.getBoundingClientRect().width > 250) && /catching 25 bugs/.test(document.getElementById('resume-sheet').innerText) && !!document.querySelector('#resume-sheet.t-jake')`));
check('new studio page: wider than the report page', await ev(`document.querySelector('.st-cols').getBoundingClientRect().width > 1350`));
check('new studio page: no sideways scroll', (await overflowX()) <= 1, String(await overflowX()));
await shot('07g-new-studio-page.png');
await ev(`document.querySelector('.sf-back').click()`);
await sleep(1200);
check('Back to report opens the old report with its tabs and site header', await ev(`location.hash.endsWith('/overview') && !!document.querySelector('.rep-shell .tabs') && getComputedStyle(document.getElementById('topbar')).display !== 'none' && !document.body.classList.contains('studio-page')`));
await nav(`#/report/${rid}/edit`, 1200);
check('the old CV Studio tab still works as before', await ev(`!!document.querySelector('.rep-shell .tabs') && !!document.querySelector('.st-dream #resume-sheet') && !document.querySelector('.sf-bar')`));

// 7. reopen: edits are saved in the account
await nav('#/reports', 1200);
check('My reports lists it', (await ev(`document.querySelectorAll('.rep').length`)) === 1);
await collectCsp();
await ev(`location.reload()`);
await sleep(2500);
await nav(`#/report/${rid}/edit`, 1500);
check('after reload, your typed line is still there', await ev(`[...document.querySelectorAll('.sheet .ed')].some(e => e.textContent.includes('catching 25 bugs'))`));
check('after reload, template choice kept', await ev(`!!document.querySelector('#resume-sheet.t-jake')`));
check('after reload, the certificate you added is still there', await ev(`/Test Certificate in Testing/.test(document.getElementById('resume-sheet').innerText)`));

// 7b. print: only the flat resume on white A4
await send('Emulation.setEmulatedMedia', { media: 'print' });
await sleep(300);
const pr = await ev(`(() => {
  const sheet = document.getElementById('resume-sheet'), cs = getComputedStyle(sheet);
  const shown = [...document.body.querySelectorAll('*')].filter(el => !sheet.contains(el) && !el.contains(sheet) && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden' && !el.closest('svg.sprite'));
  let anc = [], p = sheet.parentElement; while (p) { const c = getComputedStyle(p); if (c.transform !== 'none' || c.overflow !== 'visible' && p !== document.documentElement && p !== document.body) anc.push(p.className || p.tagName); p = p.parentElement; }
  const transformed = [...sheet.querySelectorAll('*')].filter(e => getComputedStyle(e).transform !== 'none').length;
  return { other: shown.length, tags: shown.slice(0, 4).map(e => e.tagName + '.' + e.className), bg: getComputedStyle(document.body).backgroundColor, sheetBg: cs.backgroundColor, shadow: cs.boxShadow,
    tf: cs.transform, anc, transformed, guide: getComputedStyle(sheet.querySelector('.a4-guide')).display, width: Math.round(sheet.getBoundingClientRect().width) };
})()`);
check('print: nothing but the resume is shown', pr.other === 0, pr.tags.join(', '));
check('print: white page, white sheet, no shadow, no 3D transforms', pr.bg === 'rgb(255, 255, 255)' && pr.sheetBg === 'rgb(255, 255, 255)' && pr.shadow === 'none' && pr.tf === 'none' && pr.transformed === 0 && pr.anc.length === 0,
  `${pr.bg} ${pr.sheetBg} ${pr.shadow} ${pr.tf} ${pr.transformed} ${pr.anc.join('|')}`);
check('print: A4 width and no guide line', Math.abs(pr.width - 794) <= 2 && pr.guide === 'none', `${pr.width}px, guide ${pr.guide}`);
const pdfOut = await send('Page.printToPDF', { paperWidth: 8.27, paperHeight: 11.69, marginTop: 0, marginBottom: 0, marginLeft: 0, marginRight: 0, printBackground: true, preferCSSPageSize: true });
if (pdfOut.result?.data) writeFileSync(join(OUT, 'resume-print.pdf'), Buffer.from(pdfOut.result.data, 'base64'));
check('print: PDF is produced', !!pdfOut.result?.data, pdfOut.result?.data ? `${Math.round(pdfOut.result.data.length * 0.75 / 1024)} KB` : JSON.stringify(pdfOut.error || ''));
await send('Emulation.setEmulatedMedia', { media: '' });
await sleep(300);

// 8. account: promo -> Pro -> Word
await nav('#/account', 900);
check('account: password form has confirm, show and a strength bar', await ev(`(() => { const f = [...document.querySelectorAll('form')].find(x => x.elements.again); if (!f) return false;
  f.elements.password.value = 'Abc#12345xyz'; f.elements.password.dispatchEvent(new Event('input')); f.elements.again.value = 'Abc#12345xyz'; f.elements.again.dispatchEvent(new Event('input'));
  const ok = +f.querySelector('.pw-strength').dataset.score >= 3 && /match/.test(f.querySelector('.pw-match').textContent);
  const box = [...f.querySelectorAll('.check input')][0]; box.click(); const shown = f.elements.password.type === 'text'; box.click(); f.reset(); return ok && shown; })()`));
await ev(`(() => { const f = [...document.querySelectorAll('form')].find(x => x.elements.code); f.elements.code.value = 'nope'; f.querySelector('button').click(); })()`);
await sleep(500);
check('wrong promo refused', /not valid/.test(await ev(`document.body.innerText`)));
const promo = process.env.PROMO || '';
if (promo) {
  await ev(`(() => { const f = [...document.querySelectorAll('form')].find(x => x.elements.code); f.elements.code.value = ${JSON.stringify(promo)}; f.querySelector('button').click(); })()`);
  await sleep(800);
  check('promo turns on Pro', /Active Plan/.test(await ev(`document.body.innerText`)));
  await nav(`#/report/${rid}/edit`, 900);
  const word = await ev(`fetch('/api/reports/${rid}/docx', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ template: 'serif', allowBlanks: true }) })
    .then(async r => r.status + ' ' + (await r.arrayBuffer()).byteLength)`);
  check('Word file comes back for a Pro user', /^200 \d{3,}/.test(word), word);
}

// 9. phone
await size(390, 844, true);
await nav('#/', 900);
check('phone: no sideways scroll on home', (await overflowX()) <= 1, String(await overflowX()));
await ev(`document.querySelector('#menu-btn').click()`);
await sleep(300);
check('phone: menu opens', await ev(`getComputedStyle(document.querySelector('#nav')).display !== 'none'`));
await shot('09-phone-menu.png');
await ev(`document.querySelector('#menu-btn').click()`);
await nav(`#/report/${rid}`, 1200);
check('phone: report fits', (await overflowX()) <= 1, String(await overflowX()));
check('phone: the score card fits the screen', await ev(`(() => { const r = document.querySelector('.hero-score').getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth + 1; })()`),
  await ev(`JSON.stringify(document.querySelector('.hero-score').getBoundingClientRect().right) + ' / ' + innerWidth`));
await shot('10-phone-report.png');
await nav(`#/report/${rid}/requirements`, 1000);
check('phone: requirements are cards and the proof quote is visible', await ev(`(() => { const td = document.querySelector('.req-table tbody tr td.ev'); const tr = td.closest('tr');
  return getComputedStyle(tr).display === 'block' && td.getBoundingClientRect().height > 10 && getComputedStyle(td).display !== 'none'; })()`));
check('phone: requirements fit', (await overflowX()) <= 1, String(await overflowX()));
await shot('10b-phone-requirements.png');
await nav(`#/report/${rid}/edit`, 1200);
check('phone: report tabs are one swipeable row', await ev(`(() => { const t = [...document.querySelectorAll('.rep-shell .tab')]; return t.length > 3 && new Set(t.map(x => Math.round(x.getBoundingClientRect().top))).size === 1; })()`));
check('phone: editor fits', (await overflowX()) <= 1, String(await overflowX()));
await size(1440, 900, false);

// 10. logout really logs out
await nav('#/reports', 900);
await ev(`[...document.querySelectorAll('#nav-right button')].find(b => /Log out/.test(b.textContent)).click()`);
await sleep(1200);
check('logout goes home', (await ev('location.hash')) === '#/');
const status = await ev(`fetch('/api/reports').then(r => r.status)`);
check('after logout the API refuses', status === 401, String(status));
await nav(`#/report/${rid}`, 900);
check('after logout a report link asks to log in', await ev(`document.querySelector('#dialog').open`));
await ev(`(() => { const f = document.querySelector('#dialog form'); f.elements.email.value = ${JSON.stringify(email)}; f.elements.password.value = ${JSON.stringify(PASS)}; f.querySelector('button[type=submit]').click(); })()`);
check('logging in again opens the report you wanted', await waitFor(`!!document.querySelector('.hero-score')`, 8000));

await collectCsp();
const errs = realErrors();
check('no JavaScript errors', errs.length === 0, errs.slice(0, 4).join(' | '));
check('no CSP violations', cspViolations.length === 0 && !errors.some(e => /Content Security Policy/i.test(e)), cspViolations.slice(0, 3).join(' | '));
check('no native confirm/alert popups were used', nativeDialogs === 0, String(nativeDialogs));
finish();
