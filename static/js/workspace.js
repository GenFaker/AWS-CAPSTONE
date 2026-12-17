/* Customer workspace: folders, the assessment checklist, and saved advisories.
   Routes: #/f/<folder>  ·  #/a/<assessment>  ·  #/r/<report> */
'use strict';

const ANSWERS = [['yes', 'Yes'], ['no', 'No'], ['not_sure', 'Not sure'], ['not_applicable', 'Not applicable']];
const PLAN_STATUS = { planning: 'Planning', in_progress: 'In progress', ready: 'Ready' };
const RISK_STATUS = { gap: ['Control gap', 'badge-red'], unresolved: ['Unresolved', 'badge-amber'], planned: ['Planned', 'badge-green'], not_applicable: ['Not applicable', ''] };
const SEVERITY = { high: 'badge-red', medium: 'badge-amber', low: '' };
const DOC_HOSTS = ['docs.aws.amazon.com', 'www.cisecurity.org', 'www.nist.gov', 'nvlpubs.nist.gov'];

const state = { kb: null, folders: [], assessments: [], active: null, category: 0, dirty: false };
let saveTimer;
let saving = Promise.resolve();
let editVersion = 0;
const view = () => $('#view');

/* Knowledge base helpers ------------------------------------------------------ */
function scopeQuestions(scope) {
  const { questions, services } = state.kb;
  if (scope.mode === 'full') return questions;
  if (scope.mode === 'partial') return questions.filter(q => scope.categories.includes(q.category));
  const service = services.find(item => item.id === scope.service_id);
  return service ? questions.filter(q => service.requirement_ids.includes(q.id) || (q.category === service.category && q.kind === 'control')) : [];
}
function scopeCategories(scope) {
  const ids = new Set(scopeQuestions(scope).map(q => q.category));
  return state.kb.categories.filter(category => ids.has(category.id));
}
function scopeLabel(scope) {
  if (scope.mode === 'full') return 'Full assessment';
  if (scope.mode === 'single') return state.kb.services.find(s => s.id === scope.service_id)?.name || 'Single service';
  return 'Partial: ' + scopeCategories(scope).map(c => c.name).join(', ');
}
function progressOf(assessment) {
  const questions = scopeQuestions(assessment.scope);
  const answered = questions.filter(q => assessment.answers?.[q.id]).length;
  return { answered, total: questions.length, percent: questions.length ? Math.round(answered / questions.length * 100) : 0 };
}
function safeLink(value) {
  try { const url = new URL(value); if (url.protocol === 'https:' && DOC_HOSTS.includes(url.hostname)) return esc(url.href); } catch {}
  return '#';
}

/* Data ---------------------------------------------------------------------------- */
async function loadWorkspace() {
  const data = await api.get('/api/workspace');
  state.folders = data.folders.sort((a, b) => a.name.localeCompare(b.name));
  state.assessments = data.assessments;
}

function setSaveState(text, dirty = false) {
  const el = $('#save-state');
  if (el) { el.textContent = text; el.classList.toggle('dirty', dirty); }
}
function markDirty() {
  state.dirty = true;
  editVersion++;
  setSaveState('Unsaved changes', true);
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => save().catch(showSaveError), 800);
}
function save() {
  clearTimeout(saveTimer);
  saving = saving.catch(() => {}).then(async () => {
    const active = state.active;
    if (!active || !state.dirty) return;
    if (!active.title.trim()) throw new Error('Give the assessment a name before saving.');
    const version = editVersion;
    setSaveState('Saving…', true);
    const saved = await api.put(`/api/assessments/${active.id}`, {
      title: active.title.trim(), answers: active.answers, notes: active.notes || '',
      plan_status: active.plan_status, revision: active.revision,
      selected_category: scopeCategories(active.scope)[state.category]?.id || null,
    });
    if (state.active !== active) return;
    Object.assign(active, { revision: saved.revision, updated_at: saved.updated_at, reports: saved.reports });
    if (version === editVersion) { state.dirty = false; setSaveState('All changes saved'); }
  });
  return saving;
}
function showSaveError(error) {
  setSaveState('Not saved', true);
  const box = $('#editor-alert');
  if (!box) { toast(error.message, true); return; }
  box.innerHTML = `<div class="alert alert-error spread"><span>${esc(error.message)}</span>${error.status === 409
    ? '<button class="btn btn-sm" id="reload-saved" type="button">Load saved version</button>' : ''}</div>`;
  $('#reload-saved')?.addEventListener('click', () => { state.dirty = false; route(); });
}

/* Router ------------------------------------------------------------------------- */
let lastHash = location.hash;
async function route() {
  const [, kind, id] = (location.hash.match(/^#\/(f|a|r)\/([\w-]+)$/) || []);
  try {
    if (state.dirty) await save();
  } catch (error) {
    history.replaceState(null, '', lastHash);
    showSaveError(error);
    return;
  }
  lastHash = location.hash;
  state.active = null;
  state.dirty = false;
  try {
    if (kind === 'a') await renderEditor(id);
    else if (kind === 'r') await renderReport(id);
    else await renderFolders(kind === 'f' ? id : null);
  } catch (error) {
    view().innerHTML = `<div class="card empty"><h3>${error.status === 404 ? 'Not found' : 'Something went wrong'}</h3><p>${esc(error.message)}</p><a class="btn" href="#/">Back to assessments</a></div>`;
  }
  window.scrollTo(0, 0);
}

/* Folders and assessment list ------------------------------------------------------ */
async function renderFolders(folderId) {
  await loadWorkspace();
  const folder = state.folders.find(f => f.id === folderId) || state.folders[0];
  const head = `<div class="page-head"><div><h1>Assessments</h1><p>Plan each website's AWS setup and keep its advisories in one place.</p></div>
    <button class="btn" id="new-folder" type="button">New folder</button></div>`;
  if (!folder) {
    view().innerHTML = head + `<div class="card empty"><h3>Create your first folder</h3><p>Folders keep related website plans together, for example one per client or project.</p>
      <button class="btn btn-primary" id="first-folder" type="button">Create folder</button></div>`;
    $('#first-folder').addEventListener('click', newFolder);
    $('#new-folder').addEventListener('click', newFolder);
    return;
  }
  const items = state.assessments.filter(a => a.folder_id === folder.id);
  const rows = items.map(a => {
    const p = progressOf(a);
    return `<tr><td><a class="title-link" href="#/a/${esc(a.id)}">${esc(a.title)}</a></td>
      <td class="muted">${esc(scopeLabel(a.scope))}</td>
      <td><div class="mini-progress"><progress max="100" value="${p.percent}"></progress><span class="small muted">${p.answered}/${p.total}</span></div></td>
      <td><span class="badge${a.plan_status === 'ready' ? ' badge-green' : ''}">${esc(PLAN_STATUS[a.plan_status] || a.plan_status)}</span></td>
      <td>${a.report_count ? `<span class="badge badge-blue">${a.report_count}</span>` : '<span class="muted">None</span>'}</td>
      <td class="muted small">${esc(formatDate(a.updated_at))}</td></tr>`;
  }).join('');
  view().innerHTML = head + `<div class="workspace">
    <aside class="card"><div class="card-head"><h3>Folders</h3></div><ul class="folder-list">${state.folders.map(f =>
      `<li><a href="#/f/${esc(f.id)}"${f.id === folder.id ? ' aria-current="true"' : ''}><span>${esc(f.name)}</span><span class="n">${f.assessment_count}</span></a></li>`).join('')}</ul></aside>
    <section class="card">
      <div class="card-head"><div><h2>${esc(folder.name)}</h2><p class="muted small">${items.length} assessment${items.length === 1 ? '' : 's'}</p></div>
        <div class="row wrap"><button class="btn btn-sm" id="rename-folder" type="button">Rename</button><button class="btn btn-sm btn-danger" id="delete-folder" type="button">Delete</button>
        <button class="btn btn-primary btn-sm" id="new-assessment" type="button">New assessment</button></div></div>
      ${items.length ? `<div class="table-wrap"><table><thead><tr><th>Name</th><th>Scope</th><th>Progress</th><th>Status</th><th>Advisories</th><th>Updated</th></tr></thead><tbody>${rows}</tbody></table></div>`
        : '<div class="empty"><h3>No assessments yet</h3><p>Create one to start the checklist for a website.</p></div>'}
    </section></div>`;
  $('#new-folder').addEventListener('click', newFolder);
  $('#new-assessment').addEventListener('click', () => newAssessment(folder.id));
  $('#rename-folder').addEventListener('click', async () => {
    const saved = await formDialog({ title: 'Rename folder', fields: [{ name: 'name', label: 'Folder name', value: folder.name, required: true, max: 80 }],
      onSubmit: values => api.patch(`/api/folders/${folder.id}`, { name: values.name, revision: folder.revision }) });
    if (saved) { toast('Folder renamed.'); route(); }
  });
  $('#delete-folder').addEventListener('click', async () => {
    const message = items.length ? `This permanently deletes "${folder.name}" and its ${items.length} assessment(s) with every saved advisory.` : `This permanently deletes "${folder.name}".`;
    if (!await confirmDialog('Delete folder?', message)) return;
    try { await api.del(`/api/folders/${folder.id}`, { revision: folder.revision }); toast('Folder deleted.'); location.hash = '#/'; route(); }
    catch (error) { toast(error.message, true); }
  });
}

async function newFolder() {
  const folder = await formDialog({ title: 'New folder', submit: 'Create folder', fields: [{ name: 'name', label: 'Folder name', required: true, max: 80, hint: 'For example, a client or project name.' }],
    onSubmit: values => api.post('/api/folders', { name: values.name }) });
  if (folder) location.hash = `#/f/${folder.id}`;
}

async function newAssessment(folderId) {
  const assessment = await formDialog({
    title: 'New assessment', submit: 'Create assessment',
    fields: [
      { name: 'title', label: 'Name', required: true, max: 100, hint: 'For example, "Customer portal launch".' },
      { name: 'folder_id', label: 'Folder', type: 'select', value: folderId, options: state.folders.map(f => [f.id, f.name]) },
      { name: 'mode', label: 'What should it cover?', type: 'select', value: 'full', options: [['full', 'The whole website (all five categories)'], ['partial', 'Selected service categories'], ['single', 'One AWS service']] },
      { name: 'categories', label: 'Categories', type: 'checks', options: state.kb.categories.map(c => [c.id, c.name]), show: v => v.mode === 'partial' },
      { name: 'service_id', label: 'AWS service', type: 'select', options: state.kb.services.map(s => [s.id, s.name]), show: v => v.mode === 'single' },
    ],
    onSubmit: values => {
      if (values.mode === 'partial' && !values.categories.length) throw new Error('Choose at least one category.');
      const scope = { mode: values.mode, categories: values.mode === 'partial' ? values.categories : [], service_id: values.mode === 'single' ? values.service_id : null };
      return api.post('/api/assessments', { title: values.title, folder_id: values.folder_id, scope });
    },
  });
  if (assessment) location.hash = `#/a/${assessment.id}`;
}

/* Assessment editor ------------------------------------------------------------- */
async function renderEditor(id) {
  if (!state.folders.length) await loadWorkspace();
  const assessment = await api.get(`/api/assessments/${id}`);
  state.active = assessment;
  const categories = scopeCategories(assessment.scope);
  state.category = Math.max(0, categories.findIndex(c => c.id === assessment.selected_category));
  const folder = state.folders.find(f => f.id === assessment.folder_id);
  const total = scopeQuestions(assessment.scope).length;
  view().innerHTML = `<div class="editor-head">
      <a href="#/f/${esc(assessment.folder_id)}">&larr; ${esc(folder?.name || 'Assessments')}</a>
      <div class="spread"><div class="grow"><label class="sr-only" for="title">Assessment name</label><input id="title" class="title-input" type="text" maxlength="100" value="${esc(assessment.title)}"></div>
        <div class="row wrap"><span id="save-state" class="save-state">All changes saved</span>
        <label class="sr-only" for="plan-status">Status</label><select id="plan-status" class="btn-sm">${Object.entries(PLAN_STATUS).map(([value, label]) =>
          `<option value="${value}"${assessment.plan_status === value ? ' selected' : ''}>${label}</option>`).join('')}</select>
        <button class="btn btn-sm btn-danger" id="delete-assessment" type="button">Delete</button></div></div>
      <p class="muted small">${esc(scopeLabel(assessment.scope))} · ${total} questions · Created ${esc(formatDate(assessment.created_at))}</p>
    </div>
    <div id="editor-alert"></div>
    <div class="editor">
      <div>
        <div class="tabs" role="tablist" id="category-tabs"></div>
        <div id="questions"></div>
        <div class="spread" id="category-nav"></div>
        <div class="card question-group"><div class="group-title"><h3><label for="notes">Planning notes</label></h3><span>Optional</span></div>
          <div class="card-body"><textarea id="notes" maxlength="20000" placeholder="Decisions, open questions, or links for this website.">${esc(assessment.notes)}</textarea></div></div>
      </div>
      <aside class="rail">
        <div class="card card-body"><div class="spread"><h3>Progress</h3><strong id="progress-percent"></strong></div>
          <progress id="progress-bar" max="100" value="0"></progress>
          <ul class="cat-progress" id="category-progress"></ul>
          <button class="btn btn-primary btn-block" id="generate" type="button">Generate advisory</button>
          <p class="hint" id="generate-hint"></p></div>
        <div class="card card-body"><h3>Saved advisories</h3><ul class="history" id="history"></ul></div>
      </aside>
    </div>`;

  $('#title').addEventListener('input', event => { assessment.title = event.target.value; markDirty(); });
  $('#plan-status').addEventListener('change', event => { assessment.plan_status = event.target.value; markDirty(); });
  $('#notes').addEventListener('input', event => { assessment.notes = event.target.value; markDirty(); });
  $('#generate').addEventListener('click', generate);
  $('#delete-assessment').addEventListener('click', async () => {
    if (!await confirmDialog('Delete assessment?', `This permanently deletes "${assessment.title}" and its saved advisories.`)) return;
    try {
      await saving.catch(() => {});
      await api.del(`/api/assessments/${assessment.id}?revision=${assessment.revision}`);
      state.dirty = false;
      toast('Assessment deleted.');
      location.hash = `#/f/${assessment.folder_id}`;
    } catch (error) { toast(error.message, true); }
  });
  $('#category-tabs').addEventListener('click', event => {
    const tab = event.target.closest('[data-category]');
    if (tab) selectCategory(Number(tab.dataset.category));
  });
  $('#questions').addEventListener('change', event => {
    if (event.target.type !== 'radio') return;
    assessment.answers[event.target.name] = event.target.value;
    markDirty();
    updateProgress();
  });
  renderCategory();
  renderHistory();
}

function selectCategory(index) {
  state.category = index;
  markDirty();
  renderCategory();
  $('#category-tabs').scrollIntoView({ block: 'start', behavior: 'smooth' });
}

function renderCategory() {
  const assessment = state.active;
  const categories = scopeCategories(assessment.scope);
  const category = categories[state.category];
  const questions = scopeQuestions(assessment.scope).filter(q => q.category === category.id);
  $('#category-tabs').innerHTML = categories.map((c, index) =>
    `<button type="button" role="tab" data-category="${index}" aria-selected="${index === state.category}">${esc(c.name)}<span class="count" data-count="${esc(c.id)}"></span></button>`).join('');
  const groups = [['Website requirements', questions.filter(q => q.kind === 'requirement')],
    ...state.kb.dimensions.map(d => [d, questions.filter(q => q.kind === 'control' && q.dimension === d)])].filter(([, list]) => list.length);
  $('#questions').innerHTML = `<p class="muted small">${esc(category.subtitle || '')}</p>` + groups.map(([title, list]) =>
    `<section class="card question-group"><div class="group-title"><h3>${esc(title)}</h3><span data-group>${list.length} questions</span></div>${list.map(q =>
      `<fieldset class="question"><legend class="sr-only">${esc(q.text)}</legend><p>${esc(q.text)}</p><p class="help">${esc(q.help)}</p>
        <div class="segmented">${ANSWERS.map(([value, label]) =>
          `<label><input type="radio" name="${esc(q.id)}" value="${value}"${assessment.answers[q.id] === value ? ' checked' : ''}><span>${label}</span></label>`).join('')}</div></fieldset>`).join('')}</section>`).join('');
  const last = state.category === categories.length - 1;
  $('#category-nav').innerHTML = `<button class="btn" type="button" id="previous"${state.category === 0 ? ' disabled' : ''}>&larr; Previous</button>
    ${last ? '' : `<button class="btn btn-primary" type="button" id="next">Next: ${esc(categories[state.category + 1].name)} &rarr;</button>`}`;
  $('#previous').addEventListener('click', () => selectCategory(state.category - 1));
  $('#next')?.addEventListener('click', () => selectCategory(state.category + 1));
  updateProgress();
}

function updateProgress() {
  const assessment = state.active;
  const p = progressOf(assessment);
  $('#progress-percent').textContent = p.percent + '%';
  $('#progress-bar').value = p.percent;
  $('#category-progress').innerHTML = scopeCategories(assessment.scope).map(c => {
    const list = scopeQuestions(assessment.scope).filter(q => q.category === c.id);
    const done = list.filter(q => assessment.answers[q.id]).length;
    const counter = $(`[data-count="${c.id}"]`);
    if (counter) counter.textContent = `${done}/${list.length}`;
    return `<li class="${done === list.length ? 'done' : ''}"><span>${esc(c.name)}</span><span>${done}/${list.length}</span></li>`;
  }).join('');
  const complete = p.answered === p.total;
  $('#generate').disabled = !complete;
  $('#generate-hint').textContent = complete ? 'Ready. Each advisory is saved as a snapshot.' : `Answer all ${p.total} questions to generate. Choose "Not sure" if you don't know yet.`;
}

function renderHistory() {
  const reports = state.active.reports || [];
  $('#history').innerHTML = reports.length ? reports.map((r, index) =>
    `<li><a href="#/r/${esc(r.id)}">Advisory ${reports.length - index}</a><div class="hint">${esc(formatDate(r.created_at, true))}</div></li>`).join('')
    : '<li class="hint">None yet. Generate one when the checklist is complete.</li>';
}

async function generate() {
  const button = $('#generate');
  button.disabled = true;
  button.textContent = 'Generating…';
  try {
    await save();
    const a = state.active;
    const result = await api.post('/api/evaluate', { title: a.title.trim(), answers: a.answers, scope: a.scope, assessment_id: a.id, revision: a.revision });
    toast('Advisory saved.');
    location.hash = `#/r/${result.handle}`;
  } catch (error) {
    showSaveError(error);
    button.disabled = false;
    button.textContent = 'Generate advisory';
  }
}

/* Advisory report --------------------------------------------------------------- */
async function renderReport(id) {
  const { report, assessment_id: assessmentId } = await api.get(`/api/reports/${id}`);
  const risks = report.recommendations.flatMap(s => s.risks);
  const count = status => risks.filter(r => r.status === status).length;
  const order = { gap: 0, unresolved: 1, planned: 2, not_applicable: 3 };
  const rank = { high: 0, medium: 1, low: 2 };
  const concerns = [...report.unresolved, ...report.contradictions];
  const remote = report.provider_used !== 'mock' && Object.keys(report.ai_explanations || {}).length;
  const category = cid => state.kb.categories.find(c => c.id === cid)?.name || cid;

  const services = report.recommendations.map(service => `<section class="card service">
      <div class="card-head"><div><div class="row wrap"><h2>${esc(service.name)}</h2><span class="badge">${esc(category(service.category))}</span>${service.conditional ? '<span class="badge badge-amber">Conditional</span>' : ''}</div>
        <p>${esc(service.reason)}</p></div></div>
      ${[...service.risks].sort((a, b) => order[a.status] - order[b.status] || rank[a.severity] - rank[b.severity]).map(risk => {
        const [label, tone] = RISK_STATUS[risk.status] || [risk.status, ''];
        return `<details class="risk"><summary><span class="risk-dim">${esc(risk.dimension)}</span><strong class="grow">${esc(risk.title)}</strong>
          <span class="badge ${tone}">${label}</span><span class="badge ${SEVERITY[risk.severity] || ''}">${esc(risk.severity)} priority</span></summary>
          <div class="risk-body"><p>${esc(risk.description)}</p><p><strong>Recommended action:</strong> ${esc(risk.action)}</p>
          <div class="links"><a href="${safeLink(risk.aws_doc_url)}" target="_blank" rel="noopener noreferrer">AWS documentation &nearr;</a>${risk.frameworks.map(f =>
            `<a href="${safeLink(f.url)}" target="_blank" rel="noopener noreferrer">${esc(f.framework)} ${esc(f.reference)} &nearr;</a>`).join('')}</div></div></details>`;
      }).join('')}
      ${report.ai_explanations?.[service.service_id] ? `<div class="note"><strong>${remote ? 'AI explanation (not reviewed by an expert)' : 'Explanation'}</strong>${esc(report.ai_explanations[service.service_id])}</div>` : ''}
    </section>`).join('');

  view().innerHTML = `<a href="#/a/${esc(assessmentId)}">&larr; Back to assessment</a>
    <div class="page-head"><div><h1>${esc(report.title)}</h1><p>Advisory from ${esc(formatDate(report.created_at, true))} · ${esc(scopeLabel(report.scope))}</p></div>
      <div class="row"><button class="btn" type="button" data-export="md">Export Markdown</button><button class="btn" type="button" data-export="txt">Export text</button></div></div>
    <p>${esc(report.summary)}</p>
    <div class="stats">
      <div class="card stat"><strong>${count('gap')}</strong><span>Control gaps</span></div>
      <div class="card stat"><strong>${count('unresolved')}</strong><span>Unresolved</span></div>
      <div class="card stat"><strong>${count('planned')}</strong><span>Planned controls</span></div>
      <div class="card stat"><strong>${count('not_applicable')}</strong><span>Not applicable</span></div>
    </div>
    <div class="stack">
      ${concerns.length ? `<div class="alert alert-warn"><strong>Clarify these requirements</strong><ul class="plain-list">${concerns.map(c => `<li>${esc(c)}</li>`).join('')}</ul></div>` : ''}
      ${report.excluded_categories?.length ? `<p class="muted small">Not assessed: ${esc(report.excluded_categories.map(category).join(', '))}.</p>` : ''}
      ${services || '<div class="card empty"><h3>No AWS service selected</h3><p>Your answers did not call for any of the covered services. That does not mean the plan is secure.</p></div>'}
      <details class="card"><summary class="card-head"><h3>Limitations</h3></summary><div class="card-body"><ul class="plain-list">${report.limitations.map(l => `<li>${esc(l)}</li>`).join('')}</ul></div></details>
      <p class="muted small">${esc(report.provider_notice)} ${esc(report.review_status)}. Knowledge base ${esc(report.knowledge_base_version)}.</p>
    </div>`;
  $$('[data-export]').forEach(button => button.addEventListener('click', () => exportReport(id, button.dataset.export)));
}

async function exportReport(id, format) {
  try {
    const response = await api.raw(`/api/reports/${id}/export?format=${format}`);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = (response.headers.get('content-disposition') || '').match(/filename="([^"]+)"/)?.[1] || `advisory.${format}`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { toast(error.message, true); }
}

/* Start ------------------------------------------------------------------------------ */
(async () => {
  const user = await initHeader();
  if (!user) { location.href = '/login?next=/app'; return; }
  try {
    state.kb = await api.get('/api/knowledge');
  } catch (error) {
    view().innerHTML = `<div class="alert alert-error">${esc(error.message)}</div>`;
    return;
  }
  window.addEventListener('hashchange', route);
  window.addEventListener('beforeunload', event => { if (state.dirty) { save().catch(() => {}); event.preventDefault(); } });
  route();
})();
