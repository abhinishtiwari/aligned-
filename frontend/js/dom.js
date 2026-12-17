// Small DOM helpers. Text is always set with textContent (never innerHTML), so user text can never become code.
const SVGNS = 'http://www.w3.org/2000/svg';
export const $ = (sel, root = document) => root.querySelector(sel);

function apply(el, attrs) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.setAttribute('class', v);
    else if (k === 'text') el.textContent = v;
    else if (k === 'style' && typeof v === 'object') { // CSSOM is allowed by the CSP; "--name" keys become custom properties
      for (const [p, val] of Object.entries(v)) { if (p.startsWith('--')) el.style.setProperty(p, val); else el.style[p] = val; }
    }
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? '' : v);
  }
}
function add(el, kids) {
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
}
// replaceChildren that skips null / false (the browser's own one would print the word "null")
export function fill(el, ...kids) { el.replaceChildren(); add(el, kids); return el; }
export function h(tag, attrs = {}, ...kids) { const el = document.createElement(tag); apply(el, attrs); add(el, kids); return el; }
export function s(tag, attrs = {}, ...kids) { const el = document.createElementNS(SVGNS, tag); apply(el, attrs); add(el, kids); return el; }
export const icon = (name, cls = 'ic') => s('svg', { class: cls, 'aria-hidden': 'true' }, s('use', { href: `#${name}` }));

export const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

export function toast(msg, bad = false) {
  const host = $('#toasts');
  while (host.children.length >= 2) host.firstElementChild.remove();
  const t = h('div', { class: `toast ${bad ? 'bad' : ''}`, onclick: () => t.remove(), title: 'Click to dismiss' },
    icon(bad ? 'i-alert' : 'i-check'), h('span', { text: msg }));
  host.append(t);
  setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 240); }, bad ? 5500 : 3000);
}

export const fmtDate = secs => new Date(secs * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
export const initials = name => String(name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join('');
export function debounce(fn, ms) {
  let t = 0, waiting = false;
  const d = (...a) => { clearTimeout(t); waiting = true; t = setTimeout(() => { waiting = false; fn(...a); }, ms); };
  d.flush = (...a) => { if (!waiting) return; clearTimeout(t); waiting = false; fn(...a); }; // only runs when a call is waiting
  d.cancel = () => { clearTimeout(t); waiting = false; };
  return d;
}
export const norm = t => String(t || '').toLowerCase()
  .replace(/(?<![a-z0-9])\.net\b/g, ' .net ')
  .replace(/\basp\.net\b/g, ' asp.net ')
  .replace(/[^a-z0-9#+./&]+/g, ' ')
  .split(/\s+/)
  .flatMap(w => (w === '.net' || w === 'asp.net' || /^(ci\/cd|a\/b|pl\/sql|ui\/ux|p&l|fp&a|r&d)$/.test(w))
    ? [w]
    : w.replace(/^[^a-z0-9]+|[^a-z0-9#+]+$/g, '').split(/[./&]+/).filter(Boolean))
  .join(' ')
  .trim();
export const clamp = v => Math.max(0, Math.min(100, Number(v) || 0));
export const meterClass = v => (v >= 75 ? 'm-hi' : v >= 45 ? 'm-mid' : v >= 25 ? 'm-lo' : 'm-bad');

// Text with [blanks] marked so the user sees what to fill in.
export function withBlanks(text) {
  const frag = document.createDocumentFragment();
  String(text ?? '').split(/(\[[^\]]{0,40}\])/).forEach(part => {
    if (!part) return;
    frag.append(/^\[[^\]]*\]$/.test(part) ? h('span', { class: 'blank', contenteditable: 'false', role: 'button', title: 'Click to replace with your real metric', text: part }) : document.createTextNode(part));
  });
  return frag;
}

// Buttons that wait for the server show a spinner and cannot be pressed twice.
export function busy(btn, on, label) {
  if (!btn) return;
  if (on) {
    btn._kids = [...btn.childNodes];
    btn.disabled = true;
    btn.setAttribute('aria-busy', 'true');
    btn.replaceChildren(h('span', { class: 'btn-spin', 'aria-hidden': 'true' }), label || btn.textContent.trim());
  } else {
    btn.disabled = false;
    btn.removeAttribute('aria-busy');
    if (btn._kids) btn.replaceChildren(...btn._kids);
  }
}

// Modal dialogs. Synchronous cleanup prevents async <dialog> close events from wiping a newly opened dialog.
const dlgTokens = new Map();
export function openDialog(content, { wide = false, onClose, id = 'dialog' } = {}) {
  const dlg = document.getElementById(id);
  const myToken = (dlgTokens.get(id) || 0) + 1;
  dlgTokens.set(id, myToken);
  if (dlg.open) {
    const prevFn = dlg._onCloseFn;
    dlg._onCloseFn = null;
    dlg.onclose = null;
    dlg.close();
    prevFn?.();
  }
  if (id === 'dialog') dlg.classList.toggle('wide', wide);
  const close = h('button', { class: 'dlg-x', type: 'button', 'aria-label': 'Close', onclick: () => closeDialog(id) }, icon('i-x'));
  dlg.replaceChildren(h('div', { class: 'dlg' }, close, content));
  dlg._onCloseFn = onClose || null;
  dlg.onclose = () => {
    if (dlgTokens.get(id) !== myToken || dlg.open) return;
    dlg.replaceChildren();
    const fn = dlg._onCloseFn;
    dlg._onCloseFn = null;
    fn?.();
  };
  dlg.onclick = e => { if (e.target === dlg) closeDialog(id); };
  dlg.showModal();
  (dlg.querySelector('input:not([type=checkbox]), textarea') || dlg.querySelector('.dlg-x'))?.focus();
  return dlg;
}
export function closeDialog(id = 'dialog') {
  const d = document.getElementById(id);
  if (!d) return;
  dlgTokens.set(id, (dlgTokens.get(id) || 0) + 1);
  const fn = d._onCloseFn;
  d._onCloseFn = null;
  d.onclose = null;
  d.replaceChildren();
  if (d.open) d.close();
  fn?.();
}

// Styled replacement for window.confirm(). Resolves true only when the user presses the main button.
export function confirmDialog({ title, text = '', ok = 'OK', cancel = 'Cancel', tone = 'brand' }) {
  return new Promise(resolve => {
    const dlg = document.getElementById('confirm-dialog');
    let answer = false;
    const finish = yes => { answer = yes; dlg.close(); };
    const okBtn = h('button', { class: `btn ${tone === 'danger' ? 'btn-danger' : 'btn-primary'}`, type: 'button', 'data-confirm': 'ok', onclick: () => finish(true) }, ok);
    const noBtn = h('button', { class: 'btn btn-ghost', type: 'button', 'data-confirm': 'cancel', onclick: () => finish(false) }, cancel);
    const lines = String(text).split('\n').filter(Boolean);
    dlg.replaceChildren(h('div', { class: `dlg confirm tone-${tone}` },
      h('span', { class: 'confirm-ic', 'aria-hidden': 'true' }, icon(tone === 'danger' ? 'i-trash' : tone === 'warn' ? 'i-alert' : 'i-spark', 'ic-lg')),
      h('h2', { id: 'confirm-title', text: title }),
      h('div', { id: 'confirm-text', class: 'confirm-text' }, lines.map(l => h('p', { text: l }))),
      h('div', { class: 'confirm-btns' }, noBtn, okBtn)));
    dlg.onclose = () => { dlg.replaceChildren(); resolve(answer); };
    dlg.onclick = e => { if (e.target === dlg) finish(false); };
    dlg.showModal();
    (tone === 'danger' ? noBtn : okBtn).focus(); // risky actions start on "Cancel"
  });
}

// Password strength: length counts most, then mixing kinds of characters. Only a hint; the server rule is 8+ characters.
export function strength(pw) {
  const p = String(pw || '');
  if (!p) return { score: 0, label: '' };
  let pts = Math.min(4, Math.floor(p.length / 4));
  pts += [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter(r => r.test(p)).length - 1;
  if (/^(.)\1+$/.test(p) || /^(password|12345678|qwerty)/i.test(p)) pts = 0;
  if (p.length < 8) pts = Math.min(pts, 1);
  const score = Math.max(1, Math.min(4, Math.round(pts / 1.75)));
  return { score, label: ['', 'Weak', 'Okay', 'Good', 'Strong'][score] };
}
export function strengthMeter(input) {
  const label = h('span', { class: 'pw-label' });
  const bar = h('div', { class: 'pw-meter', 'aria-hidden': 'true' }, h('i'), h('i'), h('i'), h('i'));
  const box = h('div', { class: 'pw-strength', 'data-score': '0' }, bar, label);
  const paint = () => {
    const r = strength(input.value);
    box.dataset.score = String(r.score);
    label.textContent = r.label ? `Strength: ${r.label}` : '';
  };
  input.addEventListener('input', paint);
  paint();
  return box;
}

// Scroll an element into view inside one scroll box only (the page itself does not move).
export function scrollWithin(box, el, behavior = 'smooth') {
  if (!box || !el) return;
  const b = box.getBoundingClientRect(), r = el.getBoundingClientRect();
  if (r.top >= b.top + 24 && r.bottom <= b.bottom - 24) return;
  const top = box.scrollTop + (r.top - b.top) - (b.height / 2 - r.height / 2);
  box.scrollTo({ top: Math.max(0, top), behavior: reducedMotion() ? 'auto' : behavior });
}
