/* Admin dashboard: overview plus create, read, update, and delete for every table. */
'use strict';

const STATUS_LABELS = { planning: 'Planning', in_progress: 'In progress', ready: 'Ready' };
const data = { me: null, kb: null, users: [], folders: [], assessments: [], reports: [], datasets: [] };
let currentTab = 'overview';
const panel = () => $('#panel');

const badge = (text, tone = '') => `<span class="badge ${tone}">${esc(text)}</span>`;
const userOptions = () => data.users.map(u => [u.id, `${u.name} (${u.email})`]);
const folderOptions = () => data.folders.map(f => [f.id, `${f.name} · ${f.owner_email || 'Unassigned'}`]);
const MAX_UPLOAD = 4 * 1024 * 1024;
function fileSize(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / 1024 / 1024).toFixed(1) + ' MB';
}
const extension = name => (name.includes('.') ? name.split('.').pop() : 'file').slice(0, 8).toUpperCase();

function scopeLabel(scope) {
  if (!data.kb) return scope.mode;
  if (scope.mode === 'full') return 'Full';
  if (scope.mode === 'single') return data.kb.services.find(s => s.id === scope.service_id)?.name || 'Single service';
  return scope.categories.map(id => data.kb.categories.find(c => c.id === id)?.name || id).join(', ');
}

/* Each table: columns to show, its API path, and the forms to create or edit a row. */
const RESOURCES = {
  users: {
    path: '/api/admin/users', noun: 'user',
    columns: [['Name', u => esc(u.name)], ['Email', u => esc(u.email)],
      ['Role', u => badge(u.role === 'admin' ? 'Admin' : 'Customer', u.role === 'admin' ? 'badge-blue' : '')],
      ['Folders', u => u.folder_count], ['Assessments', u => u.assessment_count], ['Joined', u => esc(formatDate(u.created_at))]],
    createFields: () => [
      { name: 'name', label: 'Name', required: true, max: 80 },
      { name: 'email', label: 'Email', type: 'email', required: true, max: 254 },
      { name: 'password', label: 'Password', type: 'password', required: true, hint: 'At least 8 characters. Share it with the user privately.' },
      { name: 'role', label: 'Role', type: 'select', value: 'customer', options: [['customer', 'Customer'], ['admin', 'Admin']] }],
    editFields: u => [
      { name: 'name', label: 'Name', value: u.name, required: true, max: 80 },
      { name: 'email', label: 'Email', type: 'email', value: u.email, required: true, max: 254 },
      { name: 'role', label: 'Role', type: 'select', value: u.role, options: [['customer', 'Customer'], ['admin', 'Admin']] },
      { name: 'password', label: 'New password', type: 'password', hint: 'Leave blank to keep the current password. Setting one logs the user out everywhere.' }],
    toPayload: values => ({ ...values, password: values.password || null }),
    canDelete: u => u.id !== data.me.id,
    deleteMessage: u => `This permanently deletes ${u.email} with their ${u.folder_count} folder(s), ${u.assessment_count} assessment(s), and every saved advisory.`,
  },
  folders: {
    path: '/api/admin/folders', noun: 'folder',
    columns: [['Name', f => esc(f.name)], ['Owner', f => f.owner_email ? esc(f.owner_email) : badge('Unassigned', 'badge-amber')],
      ['Assessments', f => f.assessment_count], ['Created', f => esc(formatDate(f.created_at))]],
    createFields: () => [
      { name: 'name', label: 'Folder name', required: true, max: 80 },
      { name: 'owner_id', label: 'Owner', type: 'select', value: data.me.id, options: userOptions() }],
    editFields: f => [
      { name: 'name', label: 'Folder name', value: f.name, required: true, max: 80 },
      { name: 'owner_id', label: 'Owner', type: 'select', value: f.owner_id || '', options: [...(f.owner_id ? [] : [['', 'Unassigned']]), ...userOptions()] }],
    toPayload: values => ({ name: values.name, owner_id: values.owner_id || null }),
    canDelete: () => true,
    deleteMessage: f => `This permanently deletes "${f.name}" and its ${f.assessment_count} assessment(s) with every saved advisory.`,
  },
  assessments: {
    path: '/api/admin/assessments', noun: 'assessment',
    columns: [['Title', a => `<a class="title-link" href="/app#/a/${esc(a.id)}">${esc(a.title)}</a>`], ['Folder', a => esc(a.folder_name || '')],
      ['Owner', a => esc(a.owner_email || 'Unassigned')], ['Scope', a => esc(scopeLabel(a.scope))], ['Answers', a => a.answered_count],
      ['Status', a => badge(STATUS_LABELS[a.plan_status] || a.plan_status, a.plan_status === 'ready' ? 'badge-green' : '')],
      ['Advisories', a => a.report_count], ['Updated', a => esc(formatDate(a.updated_at))]],
    createFields: () => [
      { name: 'title', label: 'Title', required: true, max: 100 },
      { name: 'folder_id', label: 'Folder', type: 'select', options: folderOptions() },
      { name: 'mode', label: 'Scope', type: 'select', value: 'full', options: [['full', 'Whole website'], ['partial', 'Selected categories'], ['single', 'One AWS service']] },
      { name: 'categories', label: 'Categories', type: 'checks', options: data.kb.categories.map(c => [c.id, c.name]), show: v => v.mode === 'partial' },
      { name: 'service_id', label: 'AWS service', type: 'select', options: data.kb.services.map(s => [s.id, s.name]), show: v => v.mode === 'single' }],
    createPayload: values => {
      if (!values.folder_id) throw new Error('Create a folder first.');
      if (values.mode === 'partial' && !values.categories.length) throw new Error('Choose at least one category.');
      return { title: values.title, folder_id: values.folder_id,
        scope: { mode: values.mode, categories: values.mode === 'partial' ? values.categories : [], service_id: values.mode === 'single' ? values.service_id : null } };
    },
    editFields: a => [
      { name: 'title', label: 'Title', value: a.title, required: true, max: 100 },
      { name: 'folder_id', label: 'Folder', type: 'select', value: a.folder_id, options: folderOptions() },
      { name: 'plan_status', label: 'Status', type: 'select', value: a.plan_status, options: Object.entries(STATUS_LABELS) },
      { name: 'notes', label: 'Planning notes', type: 'textarea', value: a.notes }],
    editHint: 'To change checklist answers, open the assessment from its title.',
    canDelete: () => true,
    deleteMessage: a => `This permanently deletes "${a.title}" and its ${a.report_count} saved advisory(ies).`,
  },
  reports: {
    path: '/api/admin/reports', noun: 'advisory',
    columns: [['Assessment', r => `<a class="title-link" href="/app#/r/${esc(r.id)}">${esc(r.assessment_title)}</a>`], ['Owner', r => esc(r.owner_email || 'Unassigned')],
      ['Created', r => esc(formatDate(r.created_at, true))], ['Control gaps', r => r.gaps ? badge(r.gaps, 'badge-red') : 0],
      ['Unresolved', r => r.unresolved ? badge(r.unresolved, 'badge-amber') : 0], ['Explanations', r => esc(r.provider_used === 'mock' ? 'Offline' : r.provider_used)]],
    readOnlyNote: 'Advisories are snapshots generated from an assessment, so they cannot be edited. Open one to read it, or delete it.',
    canDelete: () => true,
    deleteMessage: r => `This permanently deletes the advisory for "${r.assessment_title}" from ${formatDate(r.created_at, true)}.`,
  },
  datasets: {
    path: '/api/admin/datasets', noun: 'dataset',
    columns: [
      ['Dataset', d => `<strong>${esc(d.name)}</strong>${d.description ? `<small class="cell-sub">${esc(d.description)}</small>` : ''}`],
      ['Type', d => badge(extension(d.filename))], ['Size', d => `<span class="nowrap">${esc(fileSize(d.size))}</span>`],
      ['Readable text', d => d.text_chars ? `<span class="ok-text">${d.text_chars.toLocaleString()} chars</span><small class="cell-sub">${esc(d.extraction)}</small>`
        : `<span class="muted">Stored for download</span><small class="cell-sub">${d.extraction.startsWith('PDF') ? esc(d.extraction) : 'No readable text'}</small>`],
      ['Knowledge index', d => indexStatus(d)],
      ['Status', d => d.active ? badge('Active', 'badge-green') : badge('Off')],
      ['Uploaded', d => `<span>${esc(formatDate(d.created_at))}</span><small class="cell-sub">${esc(d.uploaded_by || '')}</small>`]],
    intro: () => `<section class="card dropzone" id="dropzone">
        <div class="dropzone-icon" aria-hidden="true">&#8679;</div>
        <div class="grow"><h2>Insert datasets</h2>
          <p class="muted">Drop files here or choose them. Any file type is accepted, up to 4 MB each. Text is read from TXT, Markdown, CSV, JSON, YAML, XML, HTML, Terraform, logs, PDF, Word, Excel and PowerPoint files. Other files are stored for download.</p>
          <p class="hint">Readable files are split into passages and indexed by meaning after upload. Each new advisory retrieves the passages that fit a finding and shows them as its supporting knowledge. When an AI provider is set up, those passages are sent to it to explain the finding. They never change the rule engine's findings.</p>
          <p class="row wrap"><button class="btn btn-sm" type="button" id="index-all">Re-index all datasets</button><span class="hint" id="index-state" role="status"></span></p>
          <div class="field"><label for="ds-description">Description <span class="hint">(optional, applies to this upload)</span></label>
            <input id="ds-description" type="text" maxlength="500" placeholder="e.g. Common S3 and IAM misconfigurations from our 2026 review"></div>
          <ul class="upload-list" id="upload-list"></ul></div>
        <div><input id="ds-files" type="file" multiple class="sr-only"><label class="btn btn-primary" for="ds-files">Choose files</label></div>
      </section>`,
    rowActions: d => `<a class="btn btn-sm" href="/api/admin/datasets/${esc(d.id)}/download" download>Download</a>${d.text_chars ? `<button class="btn btn-sm" type="button" data-preview="${esc(d.id)}">Preview</button><button class="btn btn-sm" type="button" data-index-one="${esc(d.id)}">Re-index</button>` : ''}`,
    onRender: () => { initUpload(); initIndexing(); },
    editFields: d => [
      { name: 'name', label: 'Name', value: d.name, required: true, max: 200 },
      { name: 'description', label: 'Description', type: 'textarea', value: d.description },
      { name: 'active', label: 'Use in advisories', type: 'select', value: d.active ? 'on' : 'off', options: [['on', 'Active: feed new advisories'], ['off', 'Off: keep it stored only']] }],
    toPayload: values => ({ name: values.name, description: values.description, active: values.active === 'on' }),
    canDelete: () => true,
    deleteMessage: d => `This permanently deletes "${d.name}" (${fileSize(d.size)}). Advisories already generated keep the notes they quoted.`,
  },
};

function indexStatus(d) {
  if (!d.text_chars) return '<span class="muted">Nothing to index</span>';
  if (!d.index?.ready) return '<span class="muted">Not indexed yet</span>';
  return `<span class="ok-text">${d.index.passages.toLocaleString()} ${d.index.passages === 1 ? 'passage' : 'passages'}</span>${d.index.skipped ? `<small class="cell-sub">${d.index.skipped.toLocaleString()} skipped</small>` : ''}`;
}

/* The server indexes for a few seconds per request, so a large dataset takes several. */
async function indexKnowledge(source = '') {
  const label = $('#index-state');
  if (label) label.textContent = 'Indexing…';
  let rebuild = source;
  for (let round = 0; round < 60; round++) {
    const result = await api.post(`/api/admin/knowledge/index${rebuild ? `?source=${encodeURIComponent(rebuild)}` : ''}`);
    rebuild = '';                       // Only the first request asks for a rebuild; the rest continue it.
    if (result.done) return;
    if ($('#index-state')) $('#index-state').textContent = 'Still indexing. Keep this page open.';
  }
  throw new Error('Indexing is taking longer than expected. It continues where it stopped when you try again.');
}

function initIndexing() {
  const run = async (button, source) => {
    button.disabled = true;
    try {
      await indexKnowledge(source);
      await loadAll();
      renderTable('datasets');
      toast('Knowledge index updated. New advisories will use it.');
    } catch (error) {
      if ($('#index-state')) $('#index-state').textContent = '';
      toast(error.message, true);
      button.disabled = false;
    }
  };
  $('#index-all').addEventListener('click', event => run(event.currentTarget, 'all'));
  $('#rows').addEventListener('click', event => {
    const button = event.target.closest('[data-index-one]');
    if (button) run(button, button.dataset.indexOne);
  });
}

function initUpload() {
  const input = $('#ds-files');
  const zone = $('#dropzone');
  const list = $('#upload-list');
  const send = async files => {
    if (!files.length) return;
    const description = $('#ds-description').value.trim();
    let added = 0;
    for (const file of files) {
      const item = document.createElement('li');
      item.innerHTML = `<span>${esc(file.name)}</span><span class="muted">${esc(fileSize(file.size))}</span><span class="state">Uploading…</span>`;
      list.append(item);
      const state = item.querySelector('.state');
      if (file.size > MAX_UPLOAD) { state.textContent = 'Too large (4 MB max)'; item.classList.add('failed'); continue; }
      try {
        const saved = await api.upload('/api/admin/datasets', file, { 'X-File-Name': encodeURIComponent(file.name), 'X-Description': encodeURIComponent(description) });
        state.textContent = saved.text_chars ? `Added · ${saved.text_chars.toLocaleString()} chars of text` : 'Added · stored only';
        item.classList.add('done');
        added++;
      } catch (error) { state.textContent = error.message; item.classList.add('failed'); }
    }
    if (added) {
      let problem = '';
      try { await indexKnowledge(); } catch (error) { problem = error.message; }
      await loadAll();
      const kept = list.innerHTML;
      renderTable('datasets');
      $('#upload-list').innerHTML = kept;
      const message = added === 1 ? 'Dataset added' : `${added} datasets added`;
      toast(problem ? `${message}, but indexing stopped: ${problem}` : `${message} and indexed.`, Boolean(problem));
    }
  };
  input.addEventListener('change', () => { send([...input.files]); input.value = ''; });
  ['dragenter', 'dragover'].forEach(type => zone.addEventListener(type, event => { event.preventDefault(); zone.classList.add('dragging'); }));
  ['dragleave', 'drop'].forEach(type => zone.addEventListener(type, event => { event.preventDefault(); zone.classList.remove('dragging'); }));
  zone.addEventListener('drop', event => send([...event.dataTransfer.files]));
}

async function previewDataset(id) {
  const info = await api.get(`/api/admin/datasets/${id}/text`);
  const dialog = document.createElement('dialog');
  dialog.className = 'preview-dialog';
  dialog.innerHTML = `<form method="dialog"><h2>${esc(info.dataset.name)}</h2>
    <p class="hint">${esc(info.dataset.extraction)} · ${info.dataset.text_chars.toLocaleString()} characters${info.truncated ? ' · showing the first 20,000' : ''}</p>
    <pre class="dataset-text">${esc(info.text)}</pre>
    <div class="dialog-actions"><button class="btn btn-primary" value="close">Close</button></div></form>`;
  document.body.append(dialog);
  dialog.addEventListener('close', () => dialog.remove());
  dialog.showModal();
}

async function loadAll() {
  const keys = Object.keys(RESOURCES);
  const lists = await Promise.all(keys.map(key => api.get(RESOURCES[key].path)));
  keys.forEach((key, index) => { data[key] = lists[index]; });
  for (const key of Object.keys(RESOURCES)) { const el = $(`[data-count="${key}"]`); if (el) el.textContent = data[key].length; }
}

async function showTab(tab) {
  currentTab = RESOURCES[tab] || tab === 'overview' ? tab : 'overview';
  $$('#admin-tabs [data-tab]').forEach(button => button.setAttribute('aria-selected', String(button.dataset.tab === currentTab)));
  if (location.hash !== '#' + currentTab) history.replaceState(null, '', '#' + currentTab);
  try {
    if (currentTab === 'overview') await renderOverview();
    else renderTable(currentTab);
  } catch (error) { if (!locked) panel().innerHTML = `<div class="alert alert-error">${esc(error.message)}</div>`; }
}

async function renderOverview() {
  const info = await api.get('/api/admin/overview');
  const c = info.counts;
  const ai = info.ai;
  const aiText = ai.provider === 'mock'
    ? (ai.missing_key ? `${ai.configured_provider} is selected but its API key is missing, so explanations run offline.` : 'Offline explanations. No data is sent to an AI service.')
    : `${ai.provider === 'claude' ? 'Anthropic Claude' : 'Groq'} · ${ai.model}`;
  panel().innerHTML = `<div class="overview">
      ${[['Users', c.users], ['Admins', c.admins], ['Folders', c.folders], ['Assessments', c.assessments], ['Advisories', c.reports], ['Datasets', c.datasets]]
        .map(([label, value]) => `<div class="card stat"><strong>${value}</strong><span>${label}</span></div>`).join('')}
    </div>
    <div class="card"><div class="card-head"><h2>System</h2></div><div class="table-wrap"><table><tbody>
      <tr><td class="muted">Database</td><td>${esc(info.database)}</td></tr>
      <tr><td class="muted">Knowledge base</td><td>Version ${esc(info.knowledge_base)}</td></tr>
      <tr><td class="muted">AI explanations</td><td><div class="spread"><span>${esc(aiText)}</span><button class="btn btn-sm" id="ai-test" type="button">Test connection</button></div>
        <p class="hint" id="ai-result">Set AI_PROVIDER and its API key in .env to change this.</p></td></tr>
    </tbody></table></div></div>`;
  $('#ai-test').addEventListener('click', async event => {
    event.target.disabled = true;
    $('#ai-result').textContent = 'Testing…';
    try {
      const result = await api.post('/api/admin/ai-test');
      $('#ai-result').textContent = `${result.ok ? 'Working' : 'Failed'}: ${result.message}`;
    } catch (error) { $('#ai-result').textContent = error.message; }
    event.target.disabled = false;
  });
}

function renderTable(key) {
  const resource = RESOURCES[key];
  const query = $('#search')?.dataset.tab === key ? $('#search').value : '';
  panel().innerHTML = (resource.intro ? resource.intro() : '') + `<div class="toolbar"><label class="sr-only" for="search">Search</label><input id="search" data-tab="${key}" type="search" placeholder="Search ${key}" value="${esc(query)}">
      <span class="grow"></span>${resource.createFields ? `<button class="btn btn-primary" id="create" type="button">Add ${resource.noun}</button>` : ''}</div>
    ${resource.readOnlyNote ? `<p class="hint">${esc(resource.readOnlyNote)}</p>` : ''}
    <div class="card"><div class="table-wrap"><table><thead><tr>${resource.columns.map(([label]) => `<th>${label}</th>`).join('')}<th><span class="sr-only">Actions</span></th></tr></thead>
    <tbody id="rows"></tbody></table></div></div>`;
  const draw = () => {
    const text = $('#search').value.trim().toLowerCase();
    const rows = data[key].filter(item => !text || JSON.stringify(item).toLowerCase().includes(text));
    $('#rows').innerHTML = rows.length ? rows.map(item => `<tr>${resource.columns.map(([, cell]) => `<td>${cell(item)}</td>`).join('')}
      <td class="actions">${resource.rowActions ? resource.rowActions(item) : ''}${resource.editFields ? `<button class="btn btn-sm" type="button" data-edit="${esc(item.id)}">Edit</button>` : ''}${resource.canDelete(item)
        ? `<button class="btn btn-sm btn-danger" type="button" data-delete="${esc(item.id)}">Delete</button>` : ''}</td></tr>`).join('')
      : `<tr><td colspan="${resource.columns.length + 1}" class="empty">${text ? 'No matches.' : `No ${key} yet.`}</td></tr>`;
  };
  draw();
  $('#search').addEventListener('input', draw);
  $('#create')?.addEventListener('click', () => createItem(key));
  resource.onRender?.();
  $('#rows').addEventListener('click', event => {
    const edit = event.target.closest('[data-edit]');
    const remove = event.target.closest('[data-delete]');
    const preview = event.target.closest('[data-preview]');
    if (preview) previewDataset(preview.dataset.preview).catch(error => toast(error.message, true));
    if (edit) editItem(key, edit.dataset.edit);
    if (remove) deleteItem(key, remove.dataset.delete);
  });
}

async function refresh(key, message) {
  await loadAll();
  toast(message);
  renderTable(key);
}

async function createItem(key) {
  const resource = RESOURCES[key];
  const created = await formDialog({ title: `Add ${resource.noun}`, submit: `Add ${resource.noun}`, fields: resource.createFields(),
    onSubmit: values => api.post(resource.path, resource.createPayload ? resource.createPayload(values) : values) });
  if (created) await refresh(key, `${resource.noun[0].toUpperCase() + resource.noun.slice(1)} added.`);
}

async function editItem(key, id) {
  const resource = RESOURCES[key];
  const item = data[key].find(row => row.id === id);
  if (!item) return;
  const fields = resource.editFields(item);
  if (resource.editHint) fields[0].hint = resource.editHint;
  const saved = await formDialog({ title: `Edit ${resource.noun}`, fields,
    onSubmit: values => api.patch(`${resource.path}/${id}`, resource.toPayload ? resource.toPayload(values) : values) });
  if (!saved) return;
  if (key === 'users' && id === data.me.id) { data.me = saved; renderHeader(saved); if (saved.role !== 'admin') { location.href = '/app'; return; } }
  await refresh(key, 'Changes saved.');
}

async function deleteItem(key, id) {
  const resource = RESOURCES[key];
  const item = data[key].find(row => row.id === id);
  if (!item || !await confirmDialog(`Delete ${resource.noun}?`, resource.deleteMessage(item))) return;
  try {
    await api.del(`${resource.path}/${id}`);
    await refresh(key, 'Deleted.');
  } catch (error) { toast(error.message, true); }
}

/* The dashboard stays locked until the admin re-enters their password; the server asks again after 15 idle minutes. */
let locked = false;
function showLock() {
  if (locked) return;
  locked = true;
  $$('dialog[open]').forEach(open => { open.close(); open.remove(); });
  $('#admin-tabs').hidden = true;
  panel().innerHTML = `<form class="card lock-card" id="unlock-form" novalidate>
      <div class="lock-icon" aria-hidden="true"></div>
      <h2>Confirm it\u2019s you</h2>
      <p class="muted">The admin dashboard can change every account and record, so enter your password again to open it.
        You will be asked again after 15 minutes without activity.</p>
      <div class="alert alert-error" id="unlock-error" role="alert" hidden></div>
      <div class="field"><label for="unlock-email">Account</label><input id="unlock-email" type="email" value="${esc(data.me.email)}" autocomplete="username" readonly></div>
      <div class="field"><label for="unlock-password">Password</label><input id="unlock-password" name="password" type="password" autocomplete="current-password" maxlength="200" required></div>
      <button class="btn btn-primary btn-block" type="submit">Unlock dashboard</button>
    </form>`;
  const form = $('#unlock-form');
  $('#unlock-password').focus();
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const password = $('#unlock-password').value;
    const error = $('#unlock-error');
    if (!password) { error.textContent = 'Enter your password.'; error.hidden = false; return; }
    const button = $('button[type=submit]', form);
    button.disabled = true;
    try {
      await api.post('/api/admin-unlock', { password });
      locked = false;
      $('#admin-tabs').hidden = false;
      await openDashboard();
    } catch (err) { error.textContent = err.message; error.hidden = false; button.disabled = false; $('#unlock-password').select(); }
  });
}
document.addEventListener('admin-locked', showLock);

async function openDashboard() {
  try {
    data.kb = data.kb || await api.get('/api/knowledge');
    await loadAll();
  } catch (error) {
    if (!locked) panel().innerHTML = `<div class="alert alert-error">${esc(error.message)}</div>`;
    return;
  }
  showTab(location.hash.slice(1) || 'overview');
}

(async () => {
  data.me = await initHeader();
  if (!data.me) { location.href = '/login?next=/admin'; return; }
  if (data.me.role !== 'admin') { location.href = '/app'; return; }
  $('#admin-tabs').addEventListener('click', event => { const tab = event.target.closest('[data-tab]'); if (tab) showTab(tab.dataset.tab); });
  await openDashboard();
})();
