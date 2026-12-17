// Who is logged in, plus the log in / sign up and Privacy / Terms dialogs.
import { get, post } from './api.js';
import { h, icon, openDialog, closeDialog, toast, busy, strengthMeter } from './dom.js';

export const app = { me: { user: null }, info: {} };
const listeners = new Set();
export const onSession = fn => listeners.add(fn);
const emit = () => listeners.forEach(fn => fn(app.me));

export async function refreshMe() {
  try { app.me = await get('/api/me', { quietAuth: true }); } catch { app.me = { user: null }; }
  emit();
  return app.me;
}
export const setMe = me => { app.me = me; emit(); };
export async function loadInfo() { try { app.info = await get('/api/health'); } catch { app.info = {}; } return app.info; }

export async function logout() {
  try { await post('/api/logout', {}, { quietAuth: true }); } catch { /* the cookie is cleared by the server either way */ }
  app.me = { user: null };
  emit();
  toast('You are logged out.');
  location.hash = '#/';
}

// A password box with its own "Show" toggle.
export function passwordField(label, attrs, { meter = false } = {}) {
  const input = h('input', { class: 'input', type: 'password', 'data-pw': true, ...attrs });
  const eye = h('button', { class: 'pw-eye', type: 'button', 'aria-label': `Show ${label.toLowerCase()}`, 'aria-pressed': 'false', onclick: () => {
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    eye.setAttribute('aria-pressed', String(show));
    eye.textContent = show ? 'Hide' : 'Show';
  } }, 'Show');
  return h('label', { class: 'field' }, h('span', { text: label }), h('div', { class: 'pw-wrap' }, input, eye), meter ? strengthMeter(input) : null);
}

// mode: 'login' | 'signup'. Resolves true when the user is logged in.
export function authDialog(mode = 'login', why = '') {
  return new Promise(resolve => {
    let done = false;
    const err = h('p', { class: 'err', role: 'alert' });
    const seg = h('div', { class: 'seg', role: 'tablist', 'aria-label': 'Log in or create an account' });
    const body = h('div');
    const tabBtn = (m, label) => h('button', { type: 'button', role: 'tab', 'aria-selected': String(m === mode), class: m === mode ? 'active' : '', onclick: () => { mode = m; draw(); } }, label);
    const field = (label, attrs) => h('label', { class: 'field' }, h('span', {}, label), h('input', { class: 'input', ...attrs }));
    const showPw = () => h('label', { class: 'check' }, h('input', { type: 'checkbox', onchange: e => body.querySelectorAll('[data-pw]').forEach(i => { i.type = e.target.checked ? 'text' : 'password'; }) }), 'Show password');

    async function submit(e) {
      e.preventDefault();
      err.textContent = '';
      const f = e.target;
      const btn = f.querySelector('button[type=submit]');
      const v = n => f.elements[n]?.value ?? '';
      if (mode === 'signup' && v('password').length < 8) { err.textContent = 'Password must be at least 8 characters.'; return; }
      busy(btn, true, mode === 'login' ? 'Logging in…' : 'Creating account…');
      try {
        const data = await post(mode === 'login' ? '/api/login' : '/api/signup',
          mode === 'login' ? { email: v('email').trim(), password: v('password') }
                           : { name: v('name').trim(), email: v('email').trim(), role: v('role').trim(), password: v('password') }, { quietAuth: true });
        setMe(data);
        done = true;
        closeDialog('legal-dialog');
        closeDialog();
        toast(mode === 'login' ? `Welcome back, ${data.user.name.split(' ')[0]}.` : `Welcome, ${data.user.name.split(' ')[0]}. Your account is ready.`);
        resolve(true);
      } catch (ex) {
        err.textContent = ex.message;
        busy(btn, false);
      }
    }

    function draw() {
      seg.replaceChildren(tabBtn('login', 'Log in'), tabBtn('signup', 'Create account'));
      const form = mode === 'login'
        ? h('form', { onsubmit: submit, novalidate: true },
            field('Email', { name: 'email', type: 'email', autocomplete: 'username', spellcheck: 'false', required: true, placeholder: 'you@example.com' }),
            field('Password', { name: 'password', type: 'password', 'data-pw': true, autocomplete: 'current-password', required: true }),
            showPw(), h('button', { class: 'btn btn-primary btn-lg btn-block', type: 'submit' }, 'Log in'), err)
        : h('form', { onsubmit: submit, novalidate: true },
            field('Name', { name: 'name', type: 'text', autocomplete: 'name', maxlength: 80, required: true, placeholder: 'Your full name\u2026' }),
            field('Email', { name: 'email', type: 'email', autocomplete: 'email', spellcheck: 'false', required: true, placeholder: 'you@example.com' }),
            field('Role you want (optional)', { name: 'role', type: 'text', maxlength: 120, placeholder: 'e.g. Frontend Engineer\u2026' }),
            passwordField('Password (8 or more characters)', { name: 'password', autocomplete: 'new-password', minlength: 8, required: true }, { meter: true }),
            h('button', { class: 'btn btn-primary btn-lg btn-block', type: 'submit' }, 'Create account'),
            h('p', { class: 'fine' }, `Your reports are saved in your account for ${app.info.retentionDays || 90} days so you can open and edit them again. You can delete them any time. `,
              h('button', { type: 'button', class: 'linkish', onclick: () => legalDialog('privacy') }, 'Privacy'), ' · ',
              h('button', { type: 'button', class: 'linkish', onclick: () => legalDialog('terms') }, 'Terms')), err);
      body.replaceChildren(form);
      form.querySelector('input')?.focus();
    }
    draw();
    openDialog(h('div', {},
      h('span', { class: 'dlg-badge', 'aria-hidden': 'true' }, icon('logo', 'brand-mark')),
      h('h2', { id: 'dialog-title', text: why ? 'Log in to continue' : 'Welcome to Aligned' }),
      h('p', { class: 'sub', text: why || 'Your reports and edits are saved in your account.' }), seg, body),
    { onClose: () => { closeDialog('legal-dialog'); if (!done) resolve(false); } });
  });
}

export async function requireLogin(why) {
  if (app.me.user) return true;
  return authDialog('login', why || 'Please log in or create a free account.');
}

const UPDATED = 'Last updated 2 December 2026.';
const LEGAL = {
  privacy: () => [
    h('h2', { id: 'legal-title', text: 'Privacy' }), h('p', { class: 'muted', text: `Plain-language summary. ${UPDATED}` }),
    h('h3', { text: 'What we save' }),
    h('ul', {},
      h('li', {}, h('b', { text: 'Your account: ' }), 'name, email, the role you entered, and a scrambled (hashed) password. We cannot read your password.'),
      h('li', {}, h('b', { text: 'Your reports: ' }), 'the text of your resume as we read it, the analysis, a short part of the job description, and the edits you make.'),
      h('li', {}, h('b', { text: 'Not saved: ' }), 'the file you upload. It is read once and not kept.'),
      h('li', {}, h('b', { text: 'Cost log: ' }), 'token counts and cost per check, with no resume text and no name.')),
    h('h3', { text: 'Where it is kept' }),
    h('p', {}, 'Everything is kept in one database on the server that runs Aligned. Only that server reads it. When Aligned runs on a hosted server, the connection between your browser and the server is encrypted (HTTPS).'),
    h('h3', { text: 'How long' }),
    h('p', {}, `Each report is deleted automatically ${app.info.retentionDays || 90} days after it is created. You can delete any saved report at any time from My reports.`),
    h('h3', { text: 'Who else gets your data' }),
    h('p', {}, 'Your resume text and the job description are sent to Google Gemini to create the report. If you ask for market notes, the job title, company and part of the job description are used for a Google web search. We do not sell data, show ads, or use tracking pixels.'),
    h('h3', { text: 'Your login' }),
    h('p', {}, 'Your login is a random code kept in a secure cookie that page scripts cannot read. The server keeps only a scrambled copy of it. Logging out deletes it at once, so it stops working everywhere. Changing your password logs out your other devices.'),
    h('h3', { text: 'Security' }),
    h('p', {}, 'Passwords are hashed with scrypt. Repeated wrong passwords pause logins for that email for 15 minutes. Aligned does not add its own encryption to the database file, so on a hosted server it is protected by the server\u2019s disk encryption and access rules.'),
    contactLine()],
  terms: () => [
    h('h2', { id: 'legal-title', text: 'Terms' }), h('p', { class: 'muted', text: `The simple rules. ${UPDATED}` }),
    h('h3', { text: 'What Aligned does' }),
    h('p', {}, 'Aligned compares a resume with a job and gives a score, a grade, the requirements with proof from your resume, and suggested edits. The score is an estimate of fit. It is not a hiring decision and does not promise an interview or a job.'),
    h('h3', { text: 'Your part' }),
    h('ul', {}, h('li', {}, 'Only upload a resume you have the right to use.'), h('li', {}, 'Read every edit before you use it, and keep only what is true. Fill in any blank like [X] with a real fact.'),
      h('li', {}, 'Keep your password private.'), h('li', {}, 'Do not try to break, overload or copy the service, or get around its limits.')),
    h('h3', { text: 'Plans' }),
    h('p', {}, 'Aligned does not take payments yet. Pro is unlocked with a promo code during early access. Before any payment starts, the price, what is included and the refund rule will be shown first.'),
    contactLine()],
};
function contactLine() {
  const e = app.info.contactEmail;
  return e ? h('p', { class: 'fine' }, 'Questions: ', h('a', { href: `mailto:${e}`, text: e })) : h('p', { class: 'fine', text: 'A contact email will be added here soon.' });
}
// Its own <dialog>: opening it from Sign up keeps the sign-up form (and its pending result) underneath.
export function legalDialog(which) { openDialog(h('div', { class: 'legal' }, ...LEGAL[which]()), { id: 'legal-dialog' }); }
