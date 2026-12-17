// Account: profile, plan & promo code, password.
import { post, put } from '../api.js';
import { h, icon, toast, fmtDate, busy, strengthMeter } from '../dom.js';
import { app, setMe, logout } from '../session.js';

const PLAN_LABELS = {
  paid: { key: 'paid', name: 'Elevate · ₹149', reports: '3 tailored resumes · ₹50/resume', perks: [
    '3 JD-tailored resume credits',
    'Full issue diagnostics, exact fixes & JD keywords',
    'Interactive Dream CV, Dream ATS score & A4 PDF export',
    '3 clean templates (Original, Aurora, Classic)',
  ] },
  pro: { key: 'pro', name: 'Infinite · ₹499', reports: '15 tailored resumes · ₹33/resume (Best Value)', perks: [
    '15 JD-tailored resume credits (5x Elevate)',
    'Editable Word (.docx) + A4 PDF downloads',
    'All 10 templates including Jake\u2019s, ModernCV, Slate & Serif',
    'Unlimited AI Refresh, 12 Saved Versions, Skill Tests & Project Build Guides',
  ] },
};

export function getSelectedPlanKey() {
  try {
    const k = localStorage.getItem('aligned_selected_plan');
    if (k && PLAN_LABELS[k]) return k;
  } catch { /* ignore storage errors */ }
  return 'pro';
}

export function setSelectedPlanKey(key) {
  try {
    if (PLAN_LABELS[key]) localStorage.setItem('aligned_selected_plan', key);
  } catch { /* ignore storage errors */ }
}

export function renderAccount(main) {
  const u = app.me.user;
  const activePlan = app.me.plan || (app.me.pro ? 'pro' : app.me.paid ? 'paid' : 'free');
  const activeName = app.me.planName || (activePlan === 'pro' ? 'Infinite' : activePlan === 'paid' ? 'Elevate' : 'Start');
  const left = app.me.checksLeft;
  const limit = app.me.checkLimit;
  const selKey = getSelectedPlanKey();
  const selMeta = PLAN_LABELS[selKey] || PLAN_LABELS.pro;
  const field = (label, attrs) => h('label', { class: 'field' }, h('span', { text: label }), h('input', { class: 'input', ...attrs }));
  const form = (onsubmit, ...kids) => h('form', { onsubmit, novalidate: true }, ...kids);
  const errLine = () => h('p', { class: 'err', role: 'alert' });
  const submitBtn = e => e.target.querySelector('button[type=submit]');

  const pErr = errLine();
  const profile = form(async e => {
    e.preventDefault(); pErr.textContent = '';
    const btn = submitBtn(e);
    busy(btn, true, 'Saving…');
    try { setMe(await put('/api/me', { name: e.target.elements.name.value, role: e.target.elements.role.value })); toast('Profile saved.'); }
    catch (ex) { pErr.textContent = ex.message; }
    busy(btn, false);
  }, field('Name', { name: 'name', value: u.name, maxlength: 80, autocomplete: 'name' }), field('Email', { value: u.email, disabled: true, spellcheck: 'false' }),
  field('Role you want', { name: 'role', value: u.role || '', maxlength: 120, placeholder: 'e.g. Frontend Engineer\u2026' }),
  h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save'), pErr);

  const prErr = errLine();
  const creditSummary = left == null ? 'Unlimited resume credits (Owner)' : `${left} of ${limit ?? 1} resume credit${limit === 1 ? '' : 's'} remaining`;
  const planSwitch = h('div', { class: 'seg plan-switch', role: 'tablist', 'aria-label': 'Choose pack to activate' },
    ['paid', 'pro'].map(k => h('button', {
      type: 'button', role: 'tab', 'aria-selected': String(selKey === k), class: selKey === k ? 'active' : '',
      onclick: () => { setSelectedPlanKey(k); renderAccount(main); },
    }, k === 'pro' ? 'Infinite · ₹499 (15 resumes · Best)' : 'Elevate · ₹149 (3 resumes)')));

  const perkList = (app.me.pro ? PLAN_LABELS.pro.perks : selMeta.perks).map(t => {
    const proOnly = app.me.pro || selKey === 'pro';
    const unlocked = app.me.pro || (app.me.paid && selKey === 'paid' && !proOnly);
    return h('li', { class: unlocked ? 'on' : '' },
      icon(unlocked ? 'i-check' : 'i-lock'),
      h('span', { text: t }));
  });
  const proPerks = h('ul', { class: 'pro-perks' }, perkList);

  const promoForm = form(async e => {
    e.preventDefault(); prErr.textContent = '';
    const btn = submitBtn(e);
    busy(btn, true, 'Checking…');
    try {
      const res = await post('/api/promo', { code: e.target.elements.code.value.trim(), plan: selKey });
      setMe(res);
      toast(`${res.planName || selMeta.name} activated!`);
      renderAccount(main);
      return;
    } catch (ex) { prErr.textContent = ex.message; }
    busy(btn, false);
  },
  h('p', { class: 'muted pro-note', text: `Selected tier: ${selMeta.name} (${selMeta.reports}). Enter your activation code below:` }),
  field('Activation / Promo code', { name: 'code', maxlength: 60, autocomplete: 'off', spellcheck: 'false', placeholder: 'Enter your code\u2026', id: 'promo-code' }),
  h('button', { class: 'btn btn-primary', type: 'submit' }, icon('i-ticket'), `Activate ${selKey === 'pro' ? 'Infinite · ₹499' : 'Elevate · ₹149'}`), prErr);

  const activeBox = h('div', { class: 'pro-box' },
    h('div', {},
      h('div', { class: 'pro-active-head' },
        h('span', { class: `plan-active-pill ${activePlan === 'free' ? 'is-free' : ''}`.trim() }, icon(activePlan === 'free' ? 'i-lock' : 'i-check'), `${activeName} Plan`),
        h('strong', { text: creditSummary })),
      h('p', { class: 'muted', text: activePlan === 'pro'
        ? (app.me.proUntil ? `Infinite active until ${fmtDate(app.me.proUntil)} · Word (.docx), all 10 templates, and unlimited AI refresh unlocked.` : 'Infinite access · All 10 templates and unlimited AI refresh unlocked.')
        : activePlan === 'paid'
          ? 'Elevate active · PDF export & 3 themes unlocked. Upgrade to Infinite (₹499) for Word (.docx), all 10 themes, Unlimited AI Refresh & 15 credits.'
          : 'Start (Free) allows 1 lifetime ATS preview per account with locked Dream CV & fixes. Activate Elevate or Infinite below.' })),
    h('div', { class: 'btns' },
      h('a', { class: 'btn btn-glass btn-sm', href: '#/pricing' }, 'Compare all plans'),
      h('a', { class: 'btn btn-primary btn-sm', href: '#/check' }, 'New check', icon('i-arrow'))));

  const pro = h('div', { class: 'pro-active-wrap' },
    activeBox,
    !app.me.pro ? planSwitch : null,
    proPerks,
    !app.me.pro ? promoForm : null);

  // password change: show/hide, confirm, live strength
  const pwErr = errLine();
  const cur = h('input', { class: 'input', name: 'current', type: 'password', autocomplete: 'current-password' });
  const nw = h('input', { class: 'input', name: 'password', type: 'password', autocomplete: 'new-password', minlength: 8 });
  const again = h('input', { class: 'input', name: 'again', type: 'password', autocomplete: 'new-password' });
  const matchNote = h('small', { class: 'pw-match', 'aria-live': 'polite' });
  const paintMatch = () => {
    const ok = again.value && again.value === nw.value;
    matchNote.textContent = !again.value ? '' : ok ? '✓ Passwords match' : 'Does not match yet';
    matchNote.className = `pw-match ${!again.value ? '' : ok ? 'ok' : 'no'}`;
  };
  nw.addEventListener('input', paintMatch); again.addEventListener('input', paintMatch);
  const show = h('label', { class: 'check' }, h('input', { type: 'checkbox', onchange: e => [cur, nw, again].forEach(i => { i.type = e.target.checked ? 'text' : 'password'; }) }), 'Show passwords');
  const pw = form(async e => {
    e.preventDefault(); pwErr.textContent = '';
    if (!cur.value) { pwErr.textContent = 'Please enter your current password.'; return; }
    if (nw.value.length < 8) { pwErr.textContent = 'New password must be at least 8 characters.'; return; }
    if (nw.value !== again.value) { pwErr.textContent = 'The two new passwords are not the same.'; again.focus(); return; }
    const btn = submitBtn(e);
    busy(btn, true, 'Changing…');
    try {
      await post('/api/me/password', { current: cur.value, password: nw.value });
      e.target.reset(); paintMatch(); nw.dispatchEvent(new Event('input'));
      toast('Password changed. Other devices are logged out.');
    } catch (ex) { pwErr.textContent = ex.message; }
    busy(btn, false);
  }, h('label', { class: 'field' }, h('span', { text: 'Current password' }), cur),
  h('label', { class: 'field' }, h('span', { text: 'New password (8 or more characters)' }), nw, strengthMeter(nw)),
  h('label', { class: 'field' }, h('span', { text: 'Confirm new password' }), again, matchNote),
  show, h('button', { class: 'btn btn-ghost', type: 'submit' }, 'Change password'), pwErr);

  main.replaceChildren(h('div', { class: 'page page-narrow' },
    h('div', { class: 'page-head' }, h('div', {}, h('h1', { text: 'Account' }), h('p', { text: `${u.email} · member since ${fmtDate(u.createdAt)}` })),
      h('button', { class: 'btn btn-glass', type: 'button', onclick: logout }, 'Log out')),
    h('div', { class: 'account-grid' },
      h('section', { class: `panel account-plan-span ${app.me.pro ? 'pro-on' : ''}`, id: 'pro' }, h('h3', { text: 'Plan & Access' }), h('p', { class: 'sub', text: 'Your active report pack, Word (.docx) export, and resume templates.' }), pro),
      h('section', { class: 'panel' }, h('h3', { text: 'Profile' }), h('p', { class: 'sub', text: 'Your role fills in the job title on new checks.' }), profile),
      h('section', { class: 'panel' }, h('h3', { text: 'Password' }), h('p', { class: 'sub', text: 'Changing it logs out your other devices.' }), pw))));

  if (app.focusPromo) { // came from "Redeem code" on Pricing
    app.focusPromo = false;
    requestAnimationFrame(() => { const p = document.getElementById('pro'); p?.scrollIntoView({ block: 'center' }); p?.classList.add('spot-panel'); document.getElementById('promo-code')?.focus({ preventScroll: true }); });
  }
}
