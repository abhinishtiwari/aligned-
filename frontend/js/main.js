// CV Studio (v1): hash routes. Flow: New resume -> Check what we read -> The job -> CV Studio. Plus My Resumes and Account.
import { setLoggedOutHandler } from './api.js';
import { $, h, icon, initials, toast } from './dom.js';
import { app, loadInfo, refreshMe, onSession, logout, authDialog, legalDialog } from './session.js';
import { renderCheck, renderRun, stopPolling } from './views/check.js';
import { renderReports } from './views/reports.js';
import { renderReport, forgetReport, renderGuide } from './views/report.js';
import { renderAccount, setSelectedPlanKey } from './views/account.js';
import { renderProfile, renderJob } from './views/flow.js';

const main = $('#main');
const PRIVATE = new Set(['check', 'run', 'profile', 'job', 'reports', 'account', 'studio', 'guide']);
const TITLES = {
  home: 'Aligned — Know what your resume actually proves',
  overview: 'Aligned — Know what your resume actually proves',
  check: 'New resume · Aligned',
  run: 'Working… · Aligned',
  profile: 'Check what we read · Aligned',
  job: 'The job you want · Aligned',
  reports: 'My Resumes · Aligned',
  studio: 'CV Studio · Aligned',
  guide: 'Project build guide · Aligned',
  account: 'Account · Aligned',
};

function parse() {
  const parts = (location.hash.replace(/^#\/?/, '') || '').split('/').map(decodeURIComponent);
  const name = parts[0] || 'home';
  if (name === 'pricing') return { name: 'overview', args: [], anchor: 'pricing' };
  // removed parts of the old app: their links open the CV Studio or the start page
  if (name === 'report' && parts[1] && parts[1] !== 'demo') return { name: 'studio', args: [parts[1]] };
  if (['questions', 'roles'].includes(name) && parts[1]) return { name: 'job', args: [parts[1]] };
  if (['how', 'faq', 'demo', 'report', 'questions', 'roles'].includes(name) || (name === 'studio' && (!parts[1] || parts[1] === 'demo'))) return { name: 'home', args: [] };
  return { name, args: parts.slice(1) };
}

let lastName = '';
async function route() {
  const r = parse();
  // an old link (report tab, roles, questions) was mapped to a page that still exists: show its real address
  const real = ['studio', 'profile', 'job'].includes(r.name) ? `#/${r.name}/${encodeURIComponent(r.args[0] || '')}` : null;
  if (real && location.hash !== real) { location.replace(real); return; }
  stopPolling();
  closeMenu();
  if (PRIVATE.has(r.name) && !app.me.user) {
    const ok = await authDialog('login', 'Log in or create a free account to continue.');
    if (!ok) { if (location.hash !== '#/') location.hash = '#/'; else route(); return; }
  }
  document.body.classList.toggle('on-home', r.name === 'home' || r.name === 'overview');
  document.body.classList.toggle('in-app', r.name !== 'home' && r.name !== 'overview');
  document.body.classList.toggle('studio-page', r.name === 'studio');   // the full-screen CV Studio page
  document.title = TITLES[r.name] || TITLES.home;
  paintNav(r.name);
  const known = {
    home: () => renderStart(main),
    overview: () => renderStart(main),
    check: () => renderCheck(main),
    run: () => renderRun(main, r.args[0]),
    profile: () => renderProfile(main, r.args[0]),
    job: () => renderJob(main, r.args[0]),
    reports: () => renderReports(main),
    studio: () => renderReport(main, r.args[0], 'edit', { full: true }),
    guide: () => renderGuide(main, r.args[0], r.args[1]),
    account: () => renderAccount(main),
  };
  if (!known[r.name]) { location.replace('#/'); return; }
  if (r.name === 'home' && app.me.user) { location.replace('#/reports'); return; }   // signed in: start at My Resumes
  const sameReport = r.name === 'studio' && lastName === 'studio';
  await known[r.name]();
  if (r.anchor) requestAnimationFrame(() => document.getElementById(r.anchor)?.scrollIntoView({ behavior: 'smooth' }));
  else if (!sameReport) { window.scrollTo(0, 0); main.focus({ preventScroll: true }); }
  lastName = r.name;
}

function paintNav(current) {
  const u = app.me.user;
  document.querySelector('.topbar .brand')?.setAttribute('href', u ? '#/overview' : '#/');
  $('#menu-btn').hidden = !u;
  const link = (href, label, key) => h('a', { href, class: key === current ? 'active' : null, 'aria-current': key === current ? 'page' : null, text: label });
  $('#nav').replaceChildren(...(u
    ? [link('#/overview', 'Overview', 'overview'), link('#/check', 'New resume', ['profile', 'job', 'run'].includes(current) ? current : 'check'), link('#/reports', 'My Resumes', 'reports')]
    : []));
  $('#nav-right').replaceChildren(...(u
    ? [h('a', { class: 'user-chip', href: '#/account', title: app.me.pro ? 'Account · Infinite plan' : app.me.paid ? 'Account · Elevate plan' : 'Account & Plan' },
        h('span', { class: 'avatar', text: initials(u.name) }),
        h('span', { class: 'nm', text: u.name.split(' ')[0] }),
        app.me.pro
          ? h('span', { class: 'plan-ic-badge is-infinite', title: 'Infinite plan', 'aria-label': 'Infinite plan' }, icon('i-infinite', 'ic'))
          : app.me.paid
            ? h('span', { class: 'plan-ic-badge is-elevate', title: 'Elevate plan', 'aria-label': 'Elevate plan' }, icon('i-elevate', 'ic'))
            : null),
      h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: logout }, 'Log out')]
    : [h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => document.getElementById('pricing')?.scrollIntoView({ behavior: 'smooth' }) }, 'Pricing'),
      h('button', { class: 'btn btn-quiet btn-sm', type: 'button', onclick: () => authDialog('login') }, 'Log in'),
      h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => authDialog('signup').then(ok => { if (ok) location.hash = '#/check'; }) }, 'Start free')]));
}

const topbar = $('#topbar');
function closeMenu() { topbar.classList.remove('open'); $('#menu-btn').setAttribute('aria-expanded', 'false'); }
$('#menu-btn').addEventListener('click', () => { const open = topbar.classList.toggle('open'); $('#menu-btn').setAttribute('aria-expanded', String(open)); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && topbar.classList.contains('open')) { closeMenu(); $('#menu-btn').focus(); } });
$('#nav').addEventListener('click', e => { if (e.target.closest('a')) closeMenu(); });

const onScroll = () => topbar.classList.toggle('scrolled', window.scrollY > 8);
window.addEventListener('scroll', onScroll, { passive: true });
onScroll();
document.querySelectorAll('[data-legal]').forEach(b => b.addEventListener('click', () => legalDialog(b.dataset.legal)));

setLoggedOutHandler(() => {
  if (!app.me.user) return;
  app.me = { user: null };
  forgetReport();
  toast('Your session has ended. Please log in again.', true);
  location.hash = '#/';
  route();
});
onSession(me => {
  if (!me.user) forgetReport();
  const r = parse();
  paintNav(r.name);
  if (!me.user && PRIVATE.has(r.name)) { location.hash = '#/'; return; }
  if (me.user && r.name === 'home') location.replace('#/reports');
});

// Editorial front page for Aligned (Phase 1: Warm Cream, Charcoal & Terracotta)
function renderStart(main) {
  const signedIn = !!app.me.user;
  const openCheck = () => (signedIn ? (location.hash = '#/check') : authDialog('signup').then(ok => { if (ok) location.hash = '#/check'; }));

  const pickPlan = key => {
    if (key) setSelectedPlanKey(key);
    if (app.me.user) { app.focusPromo = true; location.hash = '#/account'; }
    else authDialog('signup').then(ok => { if (ok) { app.focusPromo = true; location.hash = '#/account'; } });
  };

  const heroSec = h('section', { class: 'ed-hero-sec' },
    h('div', { class: 'ed-hero' },
      h('div', { class: 'ed-hero-copy' },
        h('h1', { class: 'ed-h1', text: 'See why your resume isn\u2019t matching the job.' }),
        h('p', { class: 'ed-lead', text: 'Upload your resume and paste the job description. See which requirements match, fix weak lines side by side, and export clean PDF or Word \u2014 we don\u2019t make things up.' }),
        h('div', { class: 'ed-hero-actions' },
          h('button', { class: 'btn ed-btn-primary ed-btn-lg', type: 'button', onclick: openCheck }, 'Check my resume', icon('i-arrow')),
          h('a', { class: 'ed-text-link', href: '#pricing', onclick: e => { e.preventDefault(); document.getElementById('pricing')?.scrollIntoView({ behavior: 'smooth' }); } }, 'See pricing')),
        h('ul', { class: 'ed-hero-pills' },
          h('li', {}, icon('i-audit', 'ic'), h('span', { text: 'Deterministic Python ATS' })),
          h('li', {}, icon('i-quote', 'ic'), h('span', { text: 'Exact resume quote proof' })),
          h('li', {}, icon('i-file', 'ic'), h('span', { text: 'A4 PDF & editable .docx' })))),
      h('div', { class: 'ed-hero-visual' },
        h('div', { class: 'ed-sheet-back', 'aria-hidden': 'true' }),
        h('div', { class: 'ed-proof-card' },
          h('div', { class: 'ed-pc-head' },
            h('div', { class: 'ed-pc-meta' },
              h('span', { class: 'ed-pc-role', text: 'Senior Marketing Manager' }),
              h('small', { class: 'ed-pc-sub', text: 'Verified fixes applied from your CV' })),
            h('div', { class: 'ed-pc-score' },
              h('span', { class: 'ed-sc-old tnum', text: '60%' }),
              h('span', { class: 'ed-sc-arr', 'aria-hidden': 'true', text: '\u2192' }),
              h('strong', { class: 'ed-sc-new tnum', text: '91%+' }))),
          h('div', { class: 'ed-res-preview', 'aria-label': 'Sample resume line before and after verification' },
            h('div', { class: 'ed-res-block is-before' },
              h('span', { class: 'ed-res-tag', text: 'Your CV \u00b7 Flagged line' }),
              h('p', { class: 'ed-res-line' },
                h('mark', { class: 'ed-res-issue', text: 'Responsible for managing' }),
                ' Google and Meta ad ',
                h('mark', { class: 'ed-res-issue', text: 'campagins' }),
                ' across 4 regions, qualified leads increased by 45%.')),
            h('div', { class: 'ed-res-step' },
              icon('i-arrow', 'ic'),
              h('span', { text: 'Verified wording fix \u00b7 same resume facts' })),
            h('div', { class: 'ed-res-block is-after' },
              h('span', { class: 'ed-res-tag', text: 'Dream CV \u00b7 Fixed version' }),
              h('p', { class: 'ed-res-line' },
                h('span', { class: 'ed-res-fix', text: 'Scaled' }),
                ' Google and Meta ad ',
                h('span', { class: 'ed-res-fix', text: 'campaigns' }),
                ' across 4 regions, ',
                h('span', { class: 'ed-res-fix', text: 'increasing' }),
                ' qualified leads by 45%.')))))));

  const steps = [
    { num: '01', src: './img/step-upload.png', alt: 'Upload PDF, Word resume or paste text', title: 'Upload resume & job post', desc: 'Drop your PDF or Word resume and paste the job description you want to target.' },
    { num: '02', src: './img/step-fix.png', alt: 'Red flagged line on Your CV with inline fix suggestion', title: 'Fix weak lines side by side', desc: 'Click any flagged line on Your CV to view its exact issue and apply a verified edit.' },
    { num: '03', src: './img/step-download.png', alt: 'Download A4 PDF or Word file menu in CV Studio', title: 'Download clean PDF or Word', desc: 'Pick an ATS-safe layout and export print-ready A4 PDF or editable .docx.' },
  ];

  const howSec = h('section', { class: 'ed-sec ed-how-sec', 'aria-labelledby': 'lf-heading' },
    h('div', { class: 'ed-in' },
      h('div', { class: 'ed-sec-head' },
        h('h2', { id: 'lf-heading', class: 'ed-h2', text: 'How it works' }),
        h('p', { class: 'ed-sec-sub', text: 'Check what matches, inspect every fix on your original resume, and export.' })),
      h('div', { class: 'ed-steps-grid' }, steps.map(st =>
        h('article', { class: 'ed-step-card' },
          h('div', { class: 'ed-step-media' },
            h('img', { class: 'ed-step-img', src: st.src, alt: st.alt, loading: 'lazy' })),
          h('div', { class: 'ed-step-body' },
            h('span', { class: 'ed-step-num tnum', text: st.num }),
            h('h3', { text: st.title }),
            h('p', { text: st.desc })))))));

  const QUESTS = [
    {
      before: () => [h('mark', { class: 'ed-res-issue', text: 'Responsible for managing' }), ' Google and Meta ad ', h('mark', { class: 'ed-res-issue', text: 'campagins' }), ' across 4 regions, qualified leads increased by 45%.'],
      after: () => [h('span', { class: 'ed-res-fix', text: 'Scaled' }), ' Google and Meta ad ', h('span', { class: 'ed-res-fix', text: 'campaigns' }), ' across 4 regions, ', h('span', { class: 'ed-res-fix', text: 'increasing' }), ' qualified leads by 45%.'],
    },
    {
      before: () => [h('mark', { class: 'ed-res-issue', text: 'Worked on' }), ' weekly GA4 and HubSpot funnel reports, ', h('mark', { class: 'ed-res-issue', text: 'helping reduce' }), ' acquisition cost by 18%.'],
      after: () => [h('span', { class: 'ed-res-fix', text: 'Automated' }), ' weekly ', h('span', { class: 'ed-res-fix', text: 'Google Analytics 4' }), ' and HubSpot funnel reports, ', h('span', { class: 'ed-res-fix', text: 'reducing' }), ' acquisition cost by 18%.'],
    },
    {
      before: () => [h('mark', { class: 'ed-res-issue', text: 'Was involved in' }), ' email flows and A/B tests for 120K subscribers, open rates ', h('mark', { class: 'ed-res-issue', text: 'went' }), ' from 19% to 28%.'],
      after: () => [h('span', { class: 'ed-res-fix', text: 'Directed' }), ' email flows and A/B tests for 120K subscribers, ', h('span', { class: 'ed-res-fix', text: 'lifting' }), ' open rates from 19% to 28%.'],
    },
  ];
  let fixed = [true, false, false];
  const demoCard = h('div', { class: 'ed-demo-card', 'aria-label': 'Interactive before and after resume fix demo' });
  const paintDemo = () => {
    const fixedCount = fixed.filter(Boolean).length;
    const dreamScore = 64 + fixedCount * 7;
    const delta = dreamScore - 64;
    const grade = ['C', 'B', 'B+', 'A'][fixedCount];
    const firstPendingIdx = fixed.findIndex(v => !v);
    demoCard.dataset.fixes = String(fixedCount);

    const top = h('div', { class: 'ed-demo-top' },
      h('div', { class: 'ed-demo-head-row' },
        h('div', { class: 'ed-demo-score' },
          h('span', { class: 'ed-demo-old tnum', text: '64%' }),
          h('span', { class: 'ed-demo-lbl', text: 'Your CV' }),
          h('span', { class: 'ed-demo-arr', 'aria-hidden': 'true', text: '\u2192' }),
          h('strong', { class: 'ed-demo-new tnum', text: `${dreamScore}%` }),
          h('span', { class: 'ed-demo-lbl', text: 'Dream CV' }),
          delta > 0 ? h('span', { class: 'ed-demo-lift tnum', text: `+${delta}% ATS lift` }) : null),
        h('div', { class: 'ed-demo-ctrls' },
          h('span', { class: 'ed-demo-meta tnum', text: `Grade ${grade} \u00b7 ${fixedCount} of 3 fixes applied` }),
          h('button', {
            class: 'btn ed-btn-quiet ed-btn-sm',
            type: 'button',
            onclick: () => {
              if (fixedCount < 3) {
                const nextIdx = fixed.findIndex(v => !v);
                if (nextIdx >= 0) fixed[nextIdx] = true;
              } else {
                fixed = [false, false, false];
              }
              paintDemo();
            },
          }, fixedCount < 3 ? 'Apply next fix' : 'Reset demo'))),
      h('div', { class: 'ed-demo-bar', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(dreamScore), 'aria-label': 'Demo Dream CV ATS score' },
        h('i', { class: 'ed-demo-fill' })));

    const list = h('div', { class: 'ed-quest-list' }, QUESTS.map((q, idx) => {
      const isOn = fixed[idx];
      const isAccentBtn = !isOn && idx === firstPendingIdx;
      return h('div', { class: `ed-quest-row ${isOn ? 'is-fixed' : ''}`.trim() },
        h('div', { class: 'ed-quest-cols' },
          h('div', { class: 'ed-quest-col' },
            h('span', { class: 'ed-quest-col-lbl', text: 'Your CV' }),
            h('div', { class: 'ed-res-cell' }, h('p', { class: 'ed-res-line' }, ...q.before()))),
          h('div', { class: 'ed-quest-col' },
            h('span', { class: 'ed-quest-col-lbl', text: 'Dream CV' }),
            h('div', { class: 'ed-quest-fix-wrap' },
              h('div', { class: `ed-res-cell ${isOn ? 'is-fixed' : 'is-pending'}` },
                isOn
                  ? h('p', { class: 'ed-res-line' }, ...q.after())
                  : h('p', { class: 'ed-res-line ed-res-placeholder', text: 'Click Fix to rewrite using your resume facts.' })),
              h('button', {
                type: 'button',
                class: `btn ${isAccentBtn ? 'ed-btn-primary' : 'ed-btn-quiet'} ed-btn-sm ed-q-btn ${isOn ? 'is-fixed' : ''}`.trim(),
                'aria-pressed': String(isOn),
                onclick: () => { fixed[idx] = !fixed[idx]; paintDemo(); },
              }, isOn ? '\u2713 Fixed' : 'Fix (+7%)')))));
    }));

    const doneBar = fixedCount === 3
      ? h('div', { class: 'ed-demo-done' },
          h('span', { class: 'ed-demo-done-txt', text: 'All 3 fixes applied \u2014 85% ATS (Grade A).' }),
          h('button', { class: 'btn ed-btn-primary', type: 'button', onclick: openCheck }, 'Check my resume', icon('i-arrow')))
      : null;

    demoCard.replaceChildren(top, list, ...(doneBar ? [doneBar] : []));
  };
  paintDemo();

  const demoSec = h('section', { class: 'ed-sec ed-demo-sec', 'aria-labelledby': 'demo-heading' },
    h('div', { class: 'ed-in' },
      h('div', { class: 'ed-sec-head is-center' },
        h('h2', { id: 'demo-heading', class: 'ed-h2', text: 'Watch weak wording turn into clear proof' }),
        h('p', { class: 'ed-sec-sub', text: 'Try applying real fixes below. Every edit uses facts already on the resume \u2014 never invented metrics.' })),
      demoCard));

  const plans = [
    {
      key: null, name: 'Start', price: '\u20b90', per: 'Free \u00b7 1 resume check', popular: false, cta: 'Start free',
      features: [
        '1 resume check against 1 job post',
        'Current CV ATS score (%)',
        'Flagged issue markers on Your CV',
        'Side-by-side studio preview',
      ],
    },
    {
      key: 'paid', name: 'Elevate', price: '\u20b9149', per: '\u20b950 per CV \u00b7 3 resumes', popular: true, cta: 'Choose Elevate',
      features: [
        '3 tailored resumes included',
        'Full issue explanations & JD keyword matches',
        'Side-by-side Dream CV editor & live ATS %',
        'One-click section & bullet fixes',
        'Clean A4 PDF download in 3 themes',
      ],
    },
    {
      key: 'pro', name: 'Infinite', price: '\u20b9499', per: '\u20b933 per CV \u00b7 15 resumes', popular: false, cta: 'Choose Infinite',
      features: [
        '15 tailored resumes included',
        'Editable Word (.docx) + A4 PDF download',
        'All 10 designer & academic resume themes',
        'Unlimited AI wording refresh & 12 saved versions',
        '10-question JD skill tests & project build guides',
      ],
    },
  ];

  const pricingGroups = [
    {
      title: 'Checking',
      rows: [
        ['Resume checks included', '1 check', '3 resumes', '15 resumes'],
        ['Current CV ATS score (%)', true, true, true],
        ['Red issue markers on Your CV', true, true, true],
        ['Full issue explanations & JD keyword matches', false, true, true],
      ],
    },
    {
      title: 'Editing',
      rows: [
        ['Side-by-side Dream CV editor & live ATS %', false, true, true],
        ['One-click section & bullet fixes', false, true, true],
        ['Unlimited AI wording refresh', false, false, true],
      ],
    },
    {
      title: 'Export',
      rows: [
        ['Clean A4 PDF download', false, true, true],
        ['Editable Word (.docx) download', false, false, true],
        ['Resume themes & templates', false, '3 themes', 'All 10 themes'],
      ],
    },
    {
      title: 'Extras',
      rows: [
        ['Saved resume versions (up to 12)', false, false, true],
        ['10-question JD skill tests', false, false, true],
        ['Project build guides & interview prep', false, false, true],
      ],
    },
  ];

  const cmpCell = val => {
    if (val === true) return h('td', {}, h('span', { class: 'ed-cell-yes', 'aria-label': 'Included', text: '\u2713' }));
    if (val === false) return h('td', {}, h('span', { class: 'ed-cell-dash', 'aria-label': 'Not included', text: '\u2014' }));
    return h('td', {}, h('span', { class: 'ed-cell-val', text: val }));
  };

  const compareTable = h('table', { class: 'ed-cmp-table' },
    h('thead', {}, h('tr', {},
      h('th', { scope: 'col', text: 'Feature' }),
      h('th', { scope: 'col', text: 'Start' }),
      h('th', { scope: 'col', class: 'is-pop-col', text: 'Elevate' }),
      h('th', { scope: 'col', text: 'Infinite' }))),
    h('tbody', {}, pricingGroups.flatMap(grp => [
      h('tr', { class: 'ed-cmp-grp' },
        h('th', { scope: 'colgroup', colspan: '4', text: grp.title })),
      ...grp.rows.map(r => h('tr', {},
        h('th', { scope: 'row', text: r[0] }),
        cmpCell(r[1]), cmpCell(r[2]), cmpCell(r[3]))),
    ])));

  const compareWrap = h('div', { id: 'ed-full-compare', class: 'ed-compare-wrap', hidden: true },
    h('div', { class: 'ed-compare-scroll' }, compareTable));
  const toggleLbl = h('span', { text: 'See all features' });
  const toggleBtn = h('button', {
    class: 'ed-toggle-btn',
    type: 'button',
    'aria-expanded': 'false',
    'aria-controls': 'ed-full-compare',
    onclick: () => {
      const opening = compareWrap.hidden;
      compareWrap.hidden = !opening;
      toggleBtn.setAttribute('aria-expanded', String(opening));
      toggleBtn.classList.toggle('is-open', opening);
      toggleLbl.textContent = opening ? 'Hide all features' : 'See all features';
    },
  }, toggleLbl, icon('i-chevron', 'ic'));

  const pricingSec = h('section', { class: 'ed-sec ed-pricing-sec', id: 'pricing', 'aria-labelledby': 'lp-heading' },
    h('div', { class: 'ed-in' },
      h('div', { class: 'ed-sec-head is-center' },
        h('h2', { id: 'lp-heading', class: 'ed-h2', text: 'Pricing' }),
        h('p', { class: 'ed-sec-sub', text: 'One-time resume packs. Activate instantly on Account with your code.' })),
      h('div', { class: 'ed-price-grid' }, plans.map(pl =>
        h('article', { class: `ed-price-card ${pl.popular ? 'is-popular' : ''}`.trim() },
          pl.popular ? h('span', { class: 'ed-pop-tag', text: 'Most popular' }) : null,
          h('div', { class: 'ed-price-top' },
            h('h3', { class: 'ed-price-name', text: pl.name }),
            h('div', { class: 'ed-price-amt tnum', text: pl.price }),
            h('p', { class: 'ed-price-per tnum', text: pl.per })),
          h('ul', { class: 'ed-price-list' }, pl.features.map(f =>
            h('li', {}, icon('i-check', 'ic'), h('span', { text: f })))),
          h('button', {
            type: 'button',
            class: `btn ${pl.popular ? 'ed-btn-primary' : 'ed-btn-quiet'} ed-btn-block`,
            onclick: () => (pl.key ? pickPlan(pl.key) : openCheck()),
          }, pl.cta)))),
      h('div', { class: 'ed-all-toggle-wrap' }, toggleBtn),
      compareWrap));

  const finalCtaSec = h('section', { class: 'ed-final-cta', 'aria-label': 'Get started' },
    h('div', { class: 'ed-final-in' },
      h('h2', { class: 'ed-final-h2', text: 'Check your resume in 2 minutes.' }),
      h('button', { class: 'btn ed-btn-primary ed-btn-xl', type: 'button', onclick: openCheck }, 'Check my resume', icon('i-arrow'))));

  main.replaceChildren(h('div', { class: 'landing-ed' }, heroSec, howSec, demoSec, pricingSec, finalCtaSec));
}

async function boot() {
  await Promise.all([loadInfo(), refreshMe()]);
  const c = $('#contact-link');
  if (app.info.contactEmail) { c.href = `mailto:${app.info.contactEmail}`; c.hidden = false; }
  window.addEventListener('hashchange', route);
  await route();
  if (!app.info.ready && location.port === '4200') toast('The AI key is not set on this server yet. Checks will not work until it is added.', true);
}
boot();
