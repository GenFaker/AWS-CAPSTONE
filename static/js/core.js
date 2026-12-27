/* Shared helpers: API calls, escaping, header navigation, toasts, and form dialogs. */
'use strict';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function formatDate(value, withTime = false) {
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) return '';
  return date.toLocaleString(undefined, withTime ? { dateStyle: 'medium', timeStyle: 'short' } : { dateStyle: 'medium' });
}

class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

async function request(path, { method = 'GET', body, raw = false, file, headers = {} } = {}) {
  let response;
  try {
    response = await fetch(path, {
      method,
      credentials: 'same-origin',
      headers: { 'X-Requested-With': 'fetch', ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(file ? { 'Content-Type': file.type || 'application/octet-stream' } : {}), ...headers },
      body: file || (body !== undefined ? JSON.stringify(body) : undefined),
    });
  } catch {
    throw new ApiError('Could not reach the server. Check your connection and try again.', 0);
  }
  if (response.status === 401 && !path.startsWith('/api/auth/') && !path.startsWith('/api/me/password')) {
    location.href = '/login?next=' + encodeURIComponent(location.pathname + location.hash);
    throw new ApiError('Sign in to continue.', 401);
  }
  if (response.status === 428) {
    // The admin dashboard wants the password again (first visit, or idle too long).
    document.dispatchEvent(new CustomEvent('admin-locked'));
  }
  if (!response.ok) {
    let message = 'Something went wrong. Please try again.';
    try { const data = await response.json(); if (typeof data.detail === 'string') message = data.detail; } catch {}
    throw new ApiError(message, response.status);
  }
  return raw ? response : response.json();
}

const api = {
  get: path => request(path),
  post: (path, body = {}) => request(path, { method: 'POST', body }),
  put: (path, body) => request(path, { method: 'PUT', body }),
  patch: (path, body) => request(path, { method: 'PATCH', body }),
  del: (path, body) => request(path, { method: 'DELETE', body }),
  raw: path => request(path, { raw: true }),
  upload: (path, file, headers = {}) => request(path, { method: 'POST', file, headers }),
};

let toastTimer;
function toast(message, isError = false) {
  let el = $('#toast');
  if (!el) {
    el = document.createElement('div');
    el.id = 'toast';
    el.className = 'toast';
    el.setAttribute('role', 'status');
  }
  ($('dialog[open]') || document.body).append(el);   // An open dialog covers anything outside it.
  el.textContent = message;
  el.classList.toggle('error', isError);
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 4000);
}

async function currentUser() {
  try {
    const response = await fetch('/api/session', { credentials: 'same-origin' });
    return response.ok ? (await response.json()).user : null;
  } catch { return null; }
}

/* Navigation rail: a slim column fixed to the left edge (a bottom tab bar on phones), with icon-and-label
   links like a design tool, the live status, and the settings menu at the foot. */
const GEAR = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10.3 3.6a1.7 1.7 0 0 1 3.4 0l.1.6a1.6 1.6 0 0 0 2.4 1l.5-.3a1.7 1.7 0 0 1 2.4 2.4l-.3.5a1.6 1.6 0 0 0 1 2.4l.6.1a1.7 1.7 0 0 1 0 3.4l-.6.1a1.6 1.6 0 0 0-1 2.4l.3.5a1.7 1.7 0 0 1-2.4 2.4l-.5-.3a1.6 1.6 0 0 0-2.4 1l-.1.6a1.7 1.7 0 0 1-3.4 0l-.1-.6a1.6 1.6 0 0 0-2.4-1l-.5.3a1.7 1.7 0 0 1-2.4-2.4l.3-.5a1.6 1.6 0 0 0-1-2.4l-.6-.1a1.7 1.7 0 0 1 0-3.4l.6-.1a1.6 1.6 0 0 0 1-2.4l-.3-.5a1.7 1.7 0 0 1 2.4-2.4l.5.3a1.6 1.6 0 0 0 2.4-1Z"/><circle cx="12" cy="12" r="3"/></svg>`;
const ICONS = {
  home: '<path d="M3.8 10.8 10.9 4.6a1.7 1.7 0 0 1 2.2 0l7.1 6.2"/><path d="M6 9.3v9.1A1.8 1.8 0 0 0 7.8 20.2h8.4A1.8 1.8 0 0 0 18 18.4V9.3"/><path d="M10 20.2v-4.4a1.2 1.2 0 0 1 1.2-1.2h1.6a1.2 1.2 0 0 1 1.2 1.2v4.4"/>',
  assessments: '<rect x="4.5" y="3.5" width="15" height="17" rx="3.6"/><path d="m8 9.3 1.4 1.4L12 8.1M14.2 9.6h1.9M8 15.3l1.4 1.4 2.6-2.6M14.2 15.6h1.9"/>',
  how: '<circle cx="12" cy="12" r="8.6"/><path d="M10.2 9.2v5.6a.7.7 0 0 0 1 .6l4.5-2.8a.7.7 0 0 0 0-1.2l-4.5-2.8a.7.7 0 0 0-1 .6Z"/>',
  login: '<path d="M14.5 4H17a2.5 2.5 0 0 1 2.5 2.5v11A2.5 2.5 0 0 1 17 20h-2.5M4 12h10.5M11 8.5l3.5 3.5-3.5 3.5"/>',
  start: '<path d="M12 6.5v11M6.5 12h11"/>',
  back: '<path d="M9 7.5 4.5 12 9 16.5M4.5 12h10a5 5 0 0 1 5 5v1"/>',
};
const icon = name => `<svg class="rail-icon" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;

function renderHeader(user) {
  const header = $('#site-header');
  if (!header) return;
  header.classList.add('rail');
  const here = location.pathname;
  const link = (href, label, name, extra = '') => `<a class="rail-link${extra}" href="${href}"${here === href ? ' aria-current="page"' : ''}>${icon(name)}<span>${label}</span></a>`;
  const item = (href, label, hint) => `<a role="menuitem" href="${href}"${here === href ? ' aria-current="page"' : ''}>${label}<small>${hint}</small></a>`;
  const initials = user ? user.name.split(/\s+/).map(part => part[0]).join('').slice(0, 2).toUpperCase() : '';
  const pill = user
    ? link('/', 'Home', 'home') + link('/app', 'Assessments', 'assessments')
    : link('/', 'Home', 'home') + `<a class="rail-link" href="/#how">${icon('how')}<span>How it works</span></a>`;
  const actions = user
    ? `<div class="menu">
        <button type="button" class="icon-btn rail-link${['/account', '/admin'].includes(here) ? ' is-here' : ''}" id="settings-toggle" aria-haspopup="menu" aria-expanded="false" aria-controls="settings-menu" title="Settings">${GEAR}<span>Settings</span></button>
        <div class="menu-panel" id="settings-menu" role="menu" hidden>
          <div class="menu-who"><span class="avatar">${esc(initials)}</span><span><strong>${esc(user.name)}</strong><small>${esc(user.email)}</small></span>${user.role === 'admin' ? '<span class="role-tag">admin</span>' : ''}</div>
          ${item('/account', 'Account settings', 'Name, email and password')}
          ${user.role === 'admin' ? item('/admin', 'Admin dashboard', 'Users, folders and records') : ''}
          <button type="button" role="menuitem" class="menu-logout" id="logout">Log out</button>
        </div></div>`
    : `<a class="nav-login rail-link" href="/login"${here === '/login' ? ' aria-current="page"' : ''}>${icon('login')}<span>Log in</span></a><a class="rail-link rail-cta" href="/signup"${here === '/signup' ? ' aria-current="page"' : ''}>${icon('start')}<span>Get started</span></a>`;
  header.innerHTML = `<div class="topbar-inner">
    <a class="brand" href="/" aria-label="AWS Web Advisory home" title="AWS Web Advisory">${LOGO}<span class="brand-text">AWS Web Advisory<small>secure · plan · launch</small></span></a>
    <nav class="nav-pill${user ? '' : ' guest'}" aria-label="Main">${pill}</nav>
    <div class="nav-actions"><a class="rail-link rail-back" href="#" data-rail-back hidden>${icon('back')}<span>Back</span></a>${actions}</div></div>`;

  // A soft glow flashes behind a rail item when it is pressed (mouse or touch), then fades.
  header.addEventListener('pointerdown', event => {
    const target = event.target.closest('.rail-link');
    if (!target) return;
    target.classList.remove('rail-flash');
    void target.offsetWidth;
    target.classList.add('rail-flash');
  });
  header.addEventListener('animationend', event => event.target.classList?.remove('rail-flash'));

  // The rail's Back button follows the page's own "back" link (advisory to assessment, step guide to
  // advisory, assessment to its folder) and hides when the page has none.
  const back = $('[data-rail-back]', header);
  const syncBack = () => {
    const link = $$('main a[href^="#/"]').find(a => a.textContent.trim().startsWith('\u2190'));
    back.hidden = !link;
    if (!link) return;
    back.href = link.getAttribute('href');
    back.title = link.textContent.replace('\u2190', '').trim();
    back.setAttribute('aria-label', back.title);
  };
  syncBack();
  const main = $('main');
  if (main) new MutationObserver(syncBack).observe(main, { childList: true, subtree: true });
  $('#logout')?.addEventListener('click', async () => {
    try { await api.post('/api/auth/logout'); } finally { location.href = '/'; }
  });
  const toggle = $('#settings-toggle');
  if (!toggle) return;
  const panel = $('#settings-menu');
  const setOpen = open => {
    panel.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    if (open) panel.querySelector('[role="menuitem"]')?.focus();
  };
  toggle.addEventListener('click', () => setOpen(panel.hidden));
  document.addEventListener('click', event => { if (!panel.hidden && !event.target.closest('.menu')) setOpen(false); });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !panel.hidden) { setOpen(false); toggle.focus(); }
  });
}

const LOGO = `<svg class="logo" viewBox="10.5 18.5 46.5 30" aria-hidden="true"><g fill="#f4f7f9"><circle cx="14" cy="22" r="2.6"/><circle cx="16.5" cy="30" r="2.6"/><circle cx="19" cy="38" r="2.6"/><circle cx="22" cy="45" r="2.6"/><circle cx="26" cy="37" r="2.6"/><circle cx="30" cy="29" r="2.6"/><circle cx="34" cy="37" r="2.6"/><circle cx="38" cy="45" r="2.6"/></g><g fill="#ff9900"><circle cx="41.5" cy="38" r="2.6"/><circle cx="44.5" cy="30" r="2.6"/><circle cx="47.5" cy="22" r="2.6"/><circle cx="50.5" cy="30" r="2.6"/><circle cx="53.5" cy="38" r="2.6"/></g></svg>`;

function renderFooter() {
  if ($('#site-footer')) return;
  const footer = document.createElement('footer');
  footer.id = 'site-footer';
  footer.className = 'footer';
  footer.innerHTML = `<div class="container"><span class="footer-brand">${LOGO}AWS Web Advisory</span>
    <span>Advisories describe your stated plan, not a live scan of your AWS account. Independent student project, not affiliated with Amazon Web Services.</span></div>`;
  document.body.append(footer);
}

/* Page chrome: the header tucks away while scrolling down and returns on scroll up,
   a back-to-top button appears on long pages, cards follow the pointer with a soft
   spotlight, and elements marked .reveal slide in as they scroll into view. */
let revealObserver;
function reveal(root = document) {
  revealObserver ||= 'IntersectionObserver' in window ? new IntersectionObserver(entries => entries.forEach(entry => {
    if (entry.isIntersecting) { entry.target.classList.add('in'); revealObserver.unobserve(entry.target); }
  }), { rootMargin: '0px 0px -8% 0px' }) : null;
  $$('.reveal:not(.in)', root).forEach(el => revealObserver ? revealObserver.observe(el) : el.classList.add('in'));
}

function initChrome() {
  const header = $('#site-header');
  const top = document.createElement('button');
  top.type = 'button';
  top.className = 'to-top';
  top.hidden = true;
  top.innerHTML = '<span aria-hidden="true">&uarr;</span><span class="sr-only">Back to top</span>';
  top.addEventListener('click', () => window.scrollTo({ top: 0, behavior: 'smooth' }));
  document.body.append(top);
  let last = window.scrollY;
  const onScroll = () => {
    const y = window.scrollY;
    const menuOpen = $('#settings-toggle')?.getAttribute('aria-expanded') === 'true';
    if (header && Math.abs(y - last) > 4) {
      header.classList.toggle('tucked', !header.classList.contains('rail') && y > last && y > 90 && !menuOpen && !header.contains(document.activeElement));
      last = y;
    }
    header?.classList.toggle('scrolled', y > 8);
    if (y < 10) header?.classList.remove('tucked');
    top.hidden = y < 640;
  };
  window.addEventListener('scroll', onScroll, { passive: true });
  header?.addEventListener('focusin', () => header.classList.remove('tucked'));
  onScroll();
  document.addEventListener('pointermove', event => {
    const card = event.target.closest?.('.card, .gtask, .hop');
    if (!card) return;
    const box = card.getBoundingClientRect();
    card.style.setProperty('--mx', `${event.clientX - box.left}px`);
    card.style.setProperty('--my', `${event.clientY - box.top}px`);
  }, { passive: true });
  reveal();
}

/* "You are here" route: the stations of an assessment, so users always know where they are.
   stations: [{ label, href }]; current: index of the station the user is on. */
function routeBar(stations, current, note = '') {
  return `<nav class="route" id="route" aria-label="Where you are"><ol>${stations.map((station, index) => {
    const state = index < current ? 'done' : index === current ? 'current' : 'todo';
    const inner = `<span class="stop" aria-hidden="true">${index < current ? '&#10003;' : index + 1}</span><span class="station-label">${esc(station.label)}</span>${index === current ? `<span class="here">${esc(note || 'You are here')}</span>` : ''}`;
    return `<li class="station ${state}"${index === current ? ' aria-current="step"' : ''}>${station.href && index !== current ? `<a href="${station.href}">${inner}</a>` : `<span>${inner}</span>`}</li>`;
  }).join('')}</ol></nav>`;
}

async function initHeader() {
  const user = await currentUser();
  renderHeader(user);
  renderFooter();
  initChrome();
  // Pages can mark content for visitors (data-guest) or signed-in users (data-member).
  $$('[data-guest]').forEach(el => { el.hidden = Boolean(user); });
  $$('[data-member]').forEach(el => { el.hidden = !user; });
  return user;
}

/* A modal form built from field definitions. Resolves with the values, or null if cancelled.
   Field: { name, label, type: text|email|password|select|textarea|checks, value, options, required, hint, show(values) }
   A checks option is [value, label], or { group, options } to put a heading over related options. */
function formDialog({ title, fields, submit = 'Save', danger = false, onSubmit }) {
  return new Promise(resolve => {
    const dialog = document.createElement('dialog');
    const control = field => {
      const id = 'f-' + field.name;
      const required = field.required ? ' required' : '';
      if (field.type === 'select') {
        return `<select id="${id}" name="${field.name}"${required}>${field.options.map(([value, label]) =>
          `<option value="${esc(value)}"${String(field.value ?? '') === String(value) ? ' selected' : ''}>${esc(label)}</option>`).join('')}</select>`;
      }
      if (field.type === 'textarea') return `<textarea id="${id}" name="${field.name}" maxlength="${field.max || 20000}">${esc(field.value)}</textarea>`;
      if (field.type === 'checks') {
        const chosen = new Set(field.value || []);
        const boxes = options => options.map(([value, label]) =>
          `<label><input type="checkbox" name="${field.name}" value="${esc(value)}"${chosen.has(value) ? ' checked' : ''}>${esc(label)}</label>`).join('');
        return field.options[0]?.group
          ? `<div class="check-groups">${field.options.map(({ group, options }) =>
            `<div class="checks" role="group" aria-label="${esc(group)}"><span class="check-group">${esc(group)}</span>${boxes(options)}</div>`).join('')}</div>`
          : `<div class="checks">${boxes(field.options)}</div>`;
      }
      const type = field.type || 'text';
      const auto = field.autocomplete || (type === 'password' ? 'new-password' : 'off');
      return `<input id="${id}" name="${field.name}" type="${type}" value="${esc(field.value)}" maxlength="${field.max || 200}" autocomplete="${auto}"${required}>`;
    };
    dialog.innerHTML = `<form novalidate><h2>${esc(title)}</h2>
      <div class="alert alert-error" data-error hidden></div>
      ${fields.map(field => `<div class="field" data-field="${field.name}">
        ${field.type === 'checks' ? `<span class="label">${esc(field.label)}</span>` : `<label for="f-${field.name}">${esc(field.label)}</label>`}
        ${control(field)}${field.hint ? `<span class="hint">${esc(field.hint)}</span>` : ''}</div>`).join('')}
      <div class="dialog-actions"><button type="button" class="btn" data-cancel>Cancel</button>
      <button type="submit" class="btn ${danger ? 'btn-danger' : 'btn-primary'}">${esc(submit)}</button></div></form>`;
    document.body.append(dialog);
    const form = $('form', dialog);
    const values = () => Object.fromEntries(fields.map(field => [field.name, field.type === 'checks'
      ? $$(`input[name="${field.name}"]:checked`, form).map(input => input.value)
      : form.elements[field.name].value]));
    const refresh = () => { const current = values(); fields.forEach(field => { if (field.show) $(`[data-field="${field.name}"]`, form).hidden = !field.show(current); }); };
    const close = result => { dialog.close(); dialog.remove(); resolve(result); };
    form.addEventListener('change', () => { $('[data-error]', form).hidden = true; refresh(); });
    $('[data-cancel]', form).addEventListener('click', () => close(null));
    dialog.addEventListener('cancel', event => { event.preventDefault(); close(null); });
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const current = values();
      const missing = fields.find(field => field.required && !(field.show && !field.show(current)) && !String(current[field.name]).trim());
      const error = $('[data-error]', form);
      const fail = message => { error.textContent = message; error.hidden = false; error.scrollIntoView({ block: 'center' }); };
      if (missing) { fail(`${missing.label} is required.`); return; }
      if (!onSubmit) { close(current); return; }
      const button = $('button[type=submit]', form);
      button.disabled = true;
      try { close(await onSubmit(current)); }
      catch (err) { fail(err.message); button.disabled = false; }
    });
    refresh();
    dialog.showModal();
    form.querySelector('input:not([type=checkbox]), select, textarea')?.focus();
  });
}

/* Assessment coverage: the whole website, or the AWS services the user ticks. Shared by the workspace and the admin page. */
const coverageFields = (kb, label) => [
  { name: 'mode', label, type: 'select', value: 'full', options: [['full', `The whole website (all ${kb.services.length} AWS services)`], ['services', 'Only the AWS services I choose']] },
  { name: 'service_ids', label: 'AWS services', type: 'checks', hint: 'Pick one or more. You only answer questions about these.', show: v => v.mode === 'services',
    options: kb.categories.map(c => ({ group: c.name, options: kb.services.filter(s => s.category === c.id).map(s => [s.id, s.name]) })).filter(g => g.options.length) },
];
function coverageScope({ mode, service_ids: chosen }) {
  if (mode === 'full') return { mode: 'full' };
  if (!chosen.length) throw new Error('Choose at least one AWS service.');
  return chosen.length === 1 ? { mode: 'single', service_id: chosen[0] } : { mode: 'services', service_ids: chosen };
}
const scopeServices = scope => (scope.mode === 'single' ? [scope.service_id] : scope.service_ids || []);

function confirmDialog(title, message, action = 'Delete', tone = 'btn-danger') {
  return new Promise(resolve => {
    const dialog = document.createElement('dialog');
    dialog.innerHTML = `<form method="dialog"><h2>${esc(title)}</h2><p class="muted">${esc(message)}</p>
      <div class="dialog-actions"><button class="btn" value="cancel">Cancel</button><button class="btn ${tone}" value="ok">${esc(action)}</button></div></form>`;
    document.body.append(dialog);
    dialog.addEventListener('close', () => { resolve(dialog.returnValue === 'ok'); dialog.remove(); });
    dialog.showModal();
  });
}

function safeNext(value) {
  return value && value.startsWith('/') && !value.startsWith('//') && !value.startsWith('/\\') ? value : '/app';
}

if (document.body.hasAttribute('data-auto-header')) initHeader();
