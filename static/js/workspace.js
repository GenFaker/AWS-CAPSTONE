/* Customer workspace: folders, the assessment checklist, and saved advisories.
   Routes: #/f/<folder>  ·  #/a/<assessment>  ·  #/r/<report> */
'use strict';

const ANSWERS = [['yes', 'Yes'], ['no', 'No'], ['not_sure', 'Not sure'], ['not_applicable', 'Not applicable']];
const PLAN_STATUS = { planning: 'Planning', in_progress: 'In progress', ready: 'Ready' };
const RISK_STATUS = { gap: ['Control gap', 'badge-red'], unresolved: ['Unresolved', 'badge-amber'], planned: ['Planned', 'badge-green'], not_applicable: ['Not applicable', ''] };
const SEVERITY = { high: 'badge-red', medium: 'badge-amber', low: '' };
const DOC_HOSTS = ['docs.aws.amazon.com', 'www.cisecurity.org', 'www.nist.gov', 'nvlpubs.nist.gov'];

const state = { kb: null, folders: [], assessments: [], active: null, category: 0, steps: [], step: 0, dirty: false, pendingRisk: null };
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
  const [, kind, id] = (location.hash.match(/^#\/(f|a|r|s)\/([\w-]+)$/) || []);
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
    else if (kind === 's') await renderSteps(id);
    else await renderFolders(kind === 'f' ? id : null);
  } catch (error) {
    view().innerHTML = `<div class="card empty"><h3>${error.status === 404 ? 'Not found' : 'Something went wrong'}</h3><p>${esc(error.message)}</p><a class="btn" href="#/">Back to assessments</a></div>`;
  }
  window.scrollTo(0, 0);
  openPendingRisk();
}

/* A task clicked on the step guide page opens its full explanation on the advisory page. */
function openPendingRisk() {
  const target = state.pendingRisk && document.getElementById(state.pendingRisk);
  state.pendingRisk = null;
  if (!target) return;
  const card = target.closest('.service');
  if (card?.classList.contains('minimized')) $(`[data-svc-min="${card.id}"]`)?.click();
  target.open = true;
  target.scrollIntoView({ block: 'center' });
  target.classList.remove('flash');
  void target.offsetWidth;
  target.classList.add('flash');
  target.querySelector('summary')?.focus({ preventScroll: true });
}

/* Route line shown on every workspace page: folder → answer → review → advisory. */
function assessmentRoute(current, { folderId, assessmentId, reportId } = {}, note = '') {
  return routeBar([
    { label: 'Pick a folder', href: folderId ? `#/f/${esc(folderId)}` : '#/' },
    { label: 'Answer the steps', href: assessmentId ? `#/a/${esc(assessmentId)}` : '' },
    { label: 'Review and generate' },
    { label: 'Read the advisory', href: reportId ? `#/r/${esc(reportId)}` : '' },
  ], current, note);
}

/* Folders and assessment list ------------------------------------------------------ */
async function renderFolders(folderId) {
  await loadWorkspace();
  const folder = state.folders.find(f => f.id === folderId) || state.folders[0];
  const head = assessmentRoute(0) + `<div class="page-head"><div><h1>Assessments</h1><p>Plan each website's AWS setup and keep its advisories in one place.</p></div>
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
    const finished = a.report_count > 0;
    return `<tr><td><a class="title-link" href="#/a/${esc(a.id)}">${esc(a.title)}</a></td>
      <td class="muted">${esc(scopeLabel(a.scope))}</td>
      <td><div class="mini-progress"><progress max="100" value="${p.percent}"></progress><span class="small muted">${p.answered}/${p.total}</span></div></td>
      <td>${finished ? '<span class="badge badge-green">Finished</span>' : `<span class="badge${a.plan_status === 'ready' ? ' badge-blue' : ''}">${esc(PLAN_STATUS[a.plan_status] || a.plan_status)}</span>`}</td>
      <td>${finished ? '<span class="badge badge-blue">Saved</span>' : '<span class="muted">Not yet</span>'}</td>
      <td class="muted small">${esc(formatDate(a.updated_at))}</td></tr>`;
  }).join('');
  view().innerHTML = head + `<div class="workspace">
    <aside class="card"><div class="card-head"><h3>Folders</h3></div><ul class="folder-list">${state.folders.map(f =>
      `<li><a href="#/f/${esc(f.id)}"${f.id === folder.id ? ' aria-current="true"' : ''}><span>${esc(f.name)}</span><span class="n">${f.assessment_count}</span></a></li>`).join('')}</ul></aside>
    <section class="card">
      <div class="card-head"><div><h2>${esc(folder.name)}</h2><p class="muted small">${items.length} assessment${items.length === 1 ? '' : 's'}</p></div>
        <div class="row wrap"><button class="btn btn-sm" id="rename-folder" type="button">Rename</button><button class="btn btn-sm btn-danger" id="delete-folder" type="button">Delete</button>
        <button class="btn btn-primary btn-sm" id="new-assessment" type="button">New assessment</button></div></div>
      ${items.length ? `<div class="table-wrap"><table><thead><tr><th>Name</th><th>Scope</th><th>Progress</th><th>Status</th><th>Advisory</th><th>Updated</th></tr></thead><tbody>${rows}</tbody></table></div>`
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

/* Assessment editor: a step-by-step tree --------------------------------------------
   Each category splits into "What you need" (requirements) and "Security controls".
   A step opens once every step before it is answered; the last step reviews and generates. */
function buildSteps(assessment) {
  const questions = scopeQuestions(assessment.scope);
  const steps = [];
  scopeCategories(assessment.scope).forEach(category => {
    const inCategory = questions.filter(q => q.category === category.id);
    const requirements = inCategory.filter(q => q.kind === 'requirement');
    const controls = inCategory.filter(q => q.kind === 'control');
    if (requirements.length) steps.push({ category, kind: 'requirement', title: 'What you need', lead: 'Tell us what the website has to do. This decides which AWS services the advisory recommends.', questions: requirements });
    if (controls.length) steps.push({ category, kind: 'control', title: 'Security controls', lead: 'Say which protections you plan to put in place for these services.', questions: controls });
  });
  steps.push({ review: true, title: 'Review and generate', questions: [] });
  return steps;
}
const stepDone = step => step.questions.every(q => state.active.answers[q.id]);
const firstOpen = () => { const i = state.steps.findIndex(s => !s.review && !stepDone(s)); return i === -1 ? state.steps.length - 1 : i; };
const reachable = index => index <= firstOpen() || (!state.steps[index].review && stepDone(state.steps[index]));

async function renderEditor(id) {
  if (!state.folders.length) await loadWorkspace();
  const assessment = await api.get(`/api/assessments/${id}`);
  if (assessment.reports?.length) { renderFinished(assessment); return; }
  state.active = assessment;
  state.steps = buildSteps(assessment);
  state.step = firstOpen();
  state.category = Math.max(0, scopeCategories(assessment.scope).findIndex(c => c.id === state.steps[state.step].category?.id));
  const folder = state.folders.find(f => f.id === assessment.folder_id);
  const total = scopeQuestions(assessment.scope).length;
  view().innerHTML = assessmentRoute(1, { folderId: assessment.folder_id }) + `<div class="editor-head">
      <a href="#/f/${esc(assessment.folder_id)}">&larr; ${esc(folder?.name || 'Assessments')}</a>
      <div class="spread"><div class="grow"><label class="sr-only" for="title">Assessment name</label><input id="title" class="title-input" type="text" maxlength="100" value="${esc(assessment.title)}"></div>
        <div class="row wrap"><span id="save-state" class="save-state">All changes saved</span>
        <label class="sr-only" for="plan-status">Status</label><select id="plan-status" class="btn-sm">${Object.entries(PLAN_STATUS).map(([value, label]) =>
          `<option value="${value}"${assessment.plan_status === value ? ' selected' : ''}>${label}</option>`).join('')}</select>
        <button class="btn btn-sm btn-danger" id="delete-assessment" type="button">Delete</button></div></div>
      <p class="muted small">${esc(scopeLabel(assessment.scope))} · ${total} questions in ${state.steps.length - 1} steps · Created ${esc(formatDate(assessment.created_at))}</p>
    </div>
    <div id="editor-alert"></div>
    <div class="wizard">
      <details class="card step-tree" id="step-tree"${window.innerWidth > 900 ? ' open' : ''}>
        <summary><span>Steps</span><strong id="progress-percent"></strong></summary>
        <progress id="progress-bar" max="100" value="0"></progress>
        <ol class="tree" id="tree"></ol>
      </details>
      <section class="card step-card" id="step" aria-live="polite"></section>
    </div>`;

  $('#title').addEventListener('input', event => { assessment.title = event.target.value; markDirty(); });
  $('#plan-status').addEventListener('change', event => { assessment.plan_status = event.target.value; markDirty(); });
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
  $('#tree').addEventListener('click', event => {
    const node = event.target.closest('[data-step]');
    if (node && !node.disabled) goToStep(Number(node.dataset.step));
  });
  $('#step').addEventListener('change', event => {
    if (event.target.type !== 'radio') return;
    assessment.answers[event.target.name] = event.target.value;
    event.target.closest('.question')?.classList.add('answered');
    markDirty();
    updateProgress();
  });
  renderStep();
}

function goToStep(index) {
  const before = state.steps[state.step].category?.id;
  state.step = index;
  const step = state.steps[index];
  if (step.category && step.category.id !== before) state.category = scopeCategories(state.active.scope).findIndex(c => c.id === step.category.id);
  if (step.category && step.category.id !== before) markDirty();
  renderStep();
  const top = $('#step').getBoundingClientRect().top + window.scrollY - 90;
  if (window.scrollY > top) window.scrollTo({ top, behavior: 'smooth' });
  if (window.innerWidth <= 900) $('#step-tree').open = false;
}

function questionHtml(q) {
  const value = state.active.answers[q.id];
  return `<fieldset class="question${value ? ' answered' : ''}"><legend class="sr-only">${esc(q.text)}</legend><p>${esc(q.text)}</p><p class="help">${esc(q.help)}</p>
    <div class="segmented">${ANSWERS.map(([option, label]) =>
      `<label><input type="radio" name="${esc(q.id)}" value="${option}"${value === option ? ' checked' : ''}><span>${label}</span></label>`).join('')}</div></fieldset>`;
}

function renderStep() {
  const step = state.steps[state.step];
  const count = state.steps.length;
  $('#route').outerHTML = assessmentRoute(step.review ? 2 : 1, { folderId: state.active.folder_id }, step.review ? 'Last stop before your advisory' : `Step ${state.step + 1} of ${count}`);
  if (step.review) { renderReview(); updateProgress(); return; }
  const body = step.kind === 'control'
    ? state.kb.dimensions.map(d => [d, step.questions.filter(q => q.dimension === d)]).filter(([, list]) => list.length)
      .map(([dimension, list]) => `<div class="dimension"><span class="dimension-label">${esc(dimension)}</span>${list.map(questionHtml).join('')}</div>`).join('')
    : step.questions.map(questionHtml).join('');
  $('#step').innerHTML = `<header class="step-head">
      <span class="eyebrow">// step ${state.step + 1} of ${count} · ${esc(step.category.name)}</span>
      <h2>${esc(step.title)}</h2><p>${esc(step.lead)}</p>${step.category.subtitle ? `<p class="step-covers">Covers <span>${esc(step.category.subtitle)}</span></p>` : ''}</header>
    <div class="step-body">${body}</div>
    <footer class="step-nav" id="step-nav"></footer>`;
  updateProgress();
}

function renderStepNav() {
  const nav = $('#step-nav');
  if (!nav) return;
  const step = state.steps[state.step];
  const next = state.steps[state.step + 1];
  const left = step.questions.filter(q => !state.active.answers[q.id]).length;
  nav.innerHTML = `<button class="btn" type="button" id="previous"${state.step === 0 ? ' disabled' : ''}>&larr; Back</button>
    <span class="hint">${left ? `${left} question${left === 1 ? '' : 's'} left in this step. Pick "Not sure" if you don't know yet.` : 'Step complete.'}</span>
    <button class="btn btn-primary" type="button" id="next"${left ? ' disabled' : ''}>${next.review ? 'Review and generate' : `Next: ${esc(next.category.name)} · ${esc(next.title)}`} &rarr;</button>`;
  $('#previous').addEventListener('click', () => goToStep(state.step - 1));
  $('#next').addEventListener('click', () => goToStep(state.step + 1));
}

function renderReview() {
  const assessment = state.active;
  const questions = scopeQuestions(assessment.scope);
  const tally = value => questions.filter(q => assessment.answers[q.id] === value).length;
  const complete = questions.every(q => assessment.answers[q.id]);
  $('#step').innerHTML = `<header class="step-head">
      <span class="eyebrow">// step ${state.steps.length} of ${state.steps.length} · final</span>
      <h2>Review and generate</h2><p>Check your answers and add any notes. Generating the advisory finishes this assessment: the answers lock and the advisory is saved for good. For a separate change, start a new assessment.</p></header>
    <div class="step-body">
      <div class="review-tally">${ANSWERS.map(([value, label]) => `<div><strong>${tally(value)}</strong><span>${label}</span></div>`).join('')}</div>
      <ul class="review-list">${scopeCategories(assessment.scope).map(c => {
        const index = state.steps.findIndex(s => s.category?.id === c.id);
        const list = questions.filter(q => q.category === c.id);
        const unsure = list.filter(q => assessment.answers[q.id] === 'not_sure').length;
        return `<li><span class="grow"><strong>${esc(c.name)}</strong><small>${list.length} answered${unsure ? ` · ${unsure} not sure` : ''}</small></span><button class="btn btn-sm" type="button" data-jump="${index}">Edit</button></li>`;
      }).join('')}</ul>
      <div class="field"><label for="notes">Planning notes <span class="hint">Optional</span></label>
        <textarea id="notes" maxlength="20000" placeholder="Decisions, open questions, or links for this website.">${esc(assessment.notes)}</textarea></div>
    </div>
    <footer class="step-nav">
      <button class="btn" type="button" id="previous">&larr; Back</button>
      <span class="hint" id="generate-hint">${complete ? 'Ready to generate.' : 'Some questions are still unanswered.'}</span>
      <button class="btn btn-primary btn-lg" id="generate" type="button"${complete ? '' : ' disabled'}>Generate advisory</button>
    </footer>
    `;
  $('#previous').addEventListener('click', () => goToStep(state.step - 1));
  $('#generate').addEventListener('click', generate);
  $('#notes').addEventListener('input', event => { assessment.notes = event.target.value; markDirty(); });
  $$('[data-jump]').forEach(button => button.addEventListener('click', () => goToStep(Number(button.dataset.jump))));
}

function updateProgress() {
  const assessment = state.active;
  const p = progressOf(assessment);
  $('#progress-percent').textContent = `${p.answered}/${p.total}`;
  $('#progress-bar').value = p.percent;
  const icon = (index, step) => index === state.step ? 'current' : !step.review && stepDone(step) ? 'done' : reachable(index) ? 'open' : 'locked';
  const node = (index, step, label) => `<button type="button" class="tree-step ${icon(index, step)}" data-step="${index}"${reachable(index) ? '' : ' disabled'}${index === state.step ? ' aria-current="step"' : ''}>
    <span class="dot" aria-hidden="true"></span><span class="grow">${esc(label)}</span>${step.review ? '' : `<span class="n">${step.questions.filter(q => assessment.answers[q.id]).length}/${step.questions.length}</span>`}</button>`;
  $('#tree').innerHTML = scopeCategories(assessment.scope).map(c => {
    const indexes = state.steps.map((s, i) => [s, i]).filter(([s]) => s.category?.id === c.id);
    const done = indexes.every(([s]) => stepDone(s));
    const active = indexes.some(([, i]) => i === state.step);
    return `<li class="tree-cat${done ? ' done' : ''}${active ? ' active' : ''}"><span class="tree-label">${esc(c.name)}</span>
      <ol>${indexes.map(([s, i]) => `<li>${node(i, s, s.title)}</li>`).join('')}</ol></li>`;
  }).join('') + `<li class="tree-cat tree-final">${node(state.steps.length - 1, state.steps[state.steps.length - 1], 'Review and generate')}</li>`;
  renderStepNav();
}

/* Finished assessment: read-only, with its advisory one click away. */
function renderFinished(assessment) {
  const report = assessment.reports[0];
  const folder = state.folders.find(f => f.id === assessment.folder_id);
  const questions = scopeQuestions(assessment.scope);
  const label = Object.fromEntries(ANSWERS);
  view().innerHTML = assessmentRoute(3, { folderId: assessment.folder_id, reportId: report.id }, 'Finished') + `<div class="editor-head">
      <a href="#/f/${esc(assessment.folder_id)}">&larr; ${esc(folder?.name || 'Assessments')}</a>
      <div class="spread"><div class="row wrap"><h1>${esc(assessment.title)}</h1><span class="badge badge-green">Finished</span></div>
        <button class="btn btn-sm btn-danger" id="delete-assessment" type="button">Delete</button></div>
      <p class="muted small">${esc(scopeLabel(assessment.scope))} · ${questions.length} questions · Created ${esc(formatDate(assessment.created_at))}</p>
    </div>
    <section class="finished card">
      <div class="finished-mark" aria-hidden="true">&#10003;</div>
      <div class="grow"><h2>Assessment complete</h2>
        <p>The advisory was generated on ${esc(formatDate(report.created_at, true))}. The answers are locked so the advisory always matches them. For a separate change, start a new assessment.</p></div>
      <div class="finished-actions"><a class="btn btn-primary btn-lg" href="#/r/${esc(report.id)}">Open advisory</a>
        <button class="btn btn-lg" type="button" id="start-new">New assessment</button></div>
    </section>
    <h2 class="details-title">Your answers</h2>
    <div class="stack">${scopeCategories(assessment.scope).map(c => {
      const list = questions.filter(q => q.category === c.id);
      return `<details class="card answers"><summary class="card-head"><h3>${esc(c.name)}</h3><span class="hint">${list.length} answers</span></summary>
        <ul class="answer-list">${list.map(q => `<li><span class="grow">${esc(q.text)}</span><span class="answer answer-${esc(assessment.answers[q.id] || 'none')}">${esc(label[assessment.answers[q.id]] || 'No answer')}</span></li>`).join('')}</ul></details>`;
    }).join('')}</div>
    ${assessment.notes ? `<div class="card card-body finished-notes"><h3>Planning notes</h3><p>${esc(assessment.notes)}</p></div>` : ''}`;
  $('#start-new').addEventListener('click', () => newAssessment(assessment.folder_id));
  $('#delete-assessment').addEventListener('click', async () => {
    if (!await confirmDialog('Delete assessment?', `This permanently deletes "${assessment.title}" and its advisory.`)) return;
    try {
      await api.del(`/api/assessments/${assessment.id}?revision=${assessment.revision}`);
      toast('Assessment deleted.');
      location.hash = `#/f/${assessment.folder_id}`;
    } catch (error) { toast(error.message, true); }
  });
}

async function generate() {
  if (!await confirmDialog('Generate and finish?', 'This saves the advisory and locks the assessment. You will not be able to change the answers or generate it again. For a separate change, start a new assessment.', 'Generate advisory', 'btn-primary')) return;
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

/* Step guide: each step of work drawn as a graph. The step card branches with curved
   lines to the AWS services involved, and each service branches to its tasks. Tasks link
   down to the full explanation in the details. */
const riskAnchor = (service, risk) => `risk-${service.service_id}-${service.risks.indexOf(risk)}`;
const SEVERITY_RANK = { high: 0, medium: 1, low: 2 };

function planStages(report) {
  const branches = status => report.recommendations
    .map(service => ({ service, risks: service.risks.filter(r => r.status === status).sort((a, b) => SEVERITY_RANK[a.severity] - SEVERITY_RANK[b.severity]) }))
    .filter(branch => branch.risks.length);
  return [
    { tone: 'red', title: 'Close the gaps', lead: 'These protections are missing from your plan. Fix them before launch, highest priority first.', branches: branches('gap') },
    { tone: 'amber', title: 'Settle open questions', lead: 'You answered "Not sure" here. Decide each one and note what you chose.', branches: branches('unresolved') },
    { tone: 'teal', title: 'Verify planned controls', lead: 'You said you will do these. Check each one is really switched on in AWS.', branches: branches('planned') },
  ].map(stage => ({ ...stage, tasks: stage.branches.flatMap(b => b.risks) })).filter(stage => stage.tasks.length);
}

/* Dataset knowledge linked to a task: shown on the task itself so it is seen without opening anything. */
const watchFor = (notes, service, risk) => (notes?.[service.service_id] || []).filter(note => note.risk_id === risk.id);

function stepGraph(stage, number, notes) {
  const root = `step-${number}`;
  const svc = service => `${root}-${service.service_id}`;
  return `<div class="guide-step">
    <div class="graph tone-${stage.tone}" data-graph>
      <div class="g-root"><div class="gnode groot" id="${root}"><span class="step-badge">${number}</span><span class="pnode-kicker">Step ${number}</span><strong>${esc(stage.title)}</strong>
        <small>${esc(stage.lead)}</small>
        <span class="sevbar">${stage.tasks.map(t => `<i class="sev-${esc(t.severity)}"></i>`).join('')}</span>
        <span class="root-count">${stage.tasks.length} ${stage.tasks.length === 1 ? 'task' : 'tasks'}</span>
        <button type="button" class="step-all" data-step-all aria-pressed="false"><span class="twisty" aria-hidden="true"></span><span data-label>Show all</span></button></div></div>
      <div class="g-rows">${stage.branches.map(({ service, risks }) => `<div class="g-row">
        <button type="button" class="gnode gsvc" id="${svc(service)}" data-from="${root}" aria-expanded="false" aria-controls="${svc(service)}-tasks"><span class="twisty" aria-hidden="true"></span><strong>${esc(service.name)}</strong><span class="n">${risks.length}</span></button>
        <div class="g-tasks" id="${svc(service)}-tasks" hidden>${risks.map(risk => `<button type="button" class="gnode gtask" data-from="${svc(service)}" data-risk="${riskAnchor(service, risk)}">
          <span class="sev sev-${esc(risk.severity)}"></span><span class="grow"><strong>${esc(risk.title)}</strong><small>${esc(risk.action)}</small>${watchFor(notes, service, risk).slice(0, 1).map(note => `<span class="gwatch">${note.kind === 'finding' ? 'Watch for' : 'Also check'}: ${esc(note.excerpt)}</span>`).join('')}</span><span class="go" aria-hidden="true">&rarr;</span></button>`).join('')}</div>
      </div>`).join('')}</div>
    </div></div>`;
}

function actionPlan(report, id) {
  const stages = planStages(report);
  return `<section class="card plan" id="plan">
    <div class="plan-head"><span class="eyebrow">// how to read it</span>
      <ol class="plan-howto"><li><b>1</b><span>Work through the steps from top to bottom.</span></li><li><b>2</b><span>Open a service to see its tasks, or use <em>Show all</em>.</span></li><li><b>3</b><span>Click a task for its full explanation and the AWS guide.</span></li></ol>
      <div class="plan-legend"><span><i class="sev sev-high"></i>High</span><span><i class="sev sev-medium"></i>Medium</span><span><i class="sev sev-low"></i>Low priority</span></div></div>
    <div class="guide" id="plan-guide">${stages.map((stage, index) => stepGraph(stage, index + 1, report.dataset_notes)).join('')}</div>
    <div class="plan-foot"><p>This advisory is final. For a separate change, start a new assessment.</p><a class="plan-btn" href="#/r/${esc(id)}"><span aria-hidden="true">&larr;</span>Back to the advisory</a></div>
  </section>`;
}

/* The advisory's pointer to its step guide page. */
function stepGuideCard(report, id) {
  const stages = planStages(report);
  const tasks = stages.reduce((sum, stage) => sum + stage.tasks.length, 0);
  return `<section class="card guide-card">
    <div class="guide-card-text"><span class="eyebrow">// your step guide</span><h2>What to do next</h2>
      <p>${stages.length ? `${stages.length} ${stages.length === 1 ? 'step' : 'steps'} and ${tasks} ${tasks === 1 ? 'task' : 'tasks'}, in the order to do them. Each task links back to its full explanation here.`
        : 'No gaps, open questions or planned controls to follow up. Your stated plan is clear.'}</p>
      ${stages.length ? `<ul class="guide-card-steps">${stages.map((stage, index) => `<li class="tone-${stage.tone}"><b>${index + 1}</b>${esc(stage.title)}<span>${stage.tasks.length}</span></li>`).join('')}</ul>` : ''}</div>
    ${stages.length ? `<a class="btn btn-primary btn-lg" href="#/s/${esc(id)}">Open the step guide <span aria-hidden="true">&rarr;</span></a>` : ''}
  </section>`;
}

/* Lines between graph nodes: every [data-from] node gets a curve from its source. */
function drawEdges(graph) {
  graph.querySelector('svg.edges')?.remove();
  graph.dataset.lit = '';
  graph.classList.remove('focusing');
  graph.querySelectorAll('.hl').forEach(el => el.classList.remove('hl'));
  if (getComputedStyle(graph).flexDirection === 'column') return;
  const box = graph.getBoundingClientRect();
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'edges');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('width', box.width);
  svg.setAttribute('height', box.height);
  svg.setAttribute('viewBox', `0 0 ${box.width} ${box.height}`);
  const mid = el => { const r = el.getBoundingClientRect(); return Math.round(r.top + r.height / 2 - box.top) + .5; };
  // Where the trunk leaves the step card. If a service sits roughly level with the card,
  // leave at that service's height so their link is one straight line with no kink.
  const exits = new Map();
  graph.querySelectorAll('.groot').forEach(root => {
    const r = root.getBoundingClientRect();
    const centre = mid(root);
    const level = [...graph.querySelectorAll(`[data-from="${root.id}"]`)].map(mid)
      .sort((p, q) => Math.abs(p - centre) - Math.abs(q - centre))[0];
    exits.set(root.id, level !== undefined && Math.abs(level - centre) <= Math.min(28, r.height / 2 - 10) ? level : centre);
  });
  // Lines already on screen keep still; only lines for newly opened services draw in.
  const seen = graph.drawnEdges || new Set();
  graph.drawnEdges = new Set();
  graph.querySelectorAll('[data-from]').forEach(target => {
    const source = graph.querySelector(`#${CSS.escape(target.dataset.from)}`);
    if (!source || !target.getClientRects().length) return;
    const a = source.getBoundingClientRect();
    const b = target.getBoundingClientRect();
    const x1 = Math.round(a.right - box.left), y1 = exits.get(source.id) ?? mid(source);
    const x2 = Math.round(b.left - box.left), y2 = mid(target);
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    if (source.classList.contains('groot')) {
      // Step to services: one shared trunk with a rounded elbow into each service,
      // so many services read as a tidy bus instead of a bundle of crossing curves.
      const tx = Math.round(x1 + Math.min(28, (x2 - x1) / 2)) + .5;
      const dy = y2 - y1, r = Math.min(12, Math.abs(dy) / 2, (x2 - tx) / 2);
      path.setAttribute('d', Math.abs(dy) < 1 ? `M${x1} ${y1} H${x2}`
        : `M${x1} ${y1} H${tx} V${y2 - Math.sign(dy) * r} Q${tx} ${y2} ${tx + r} ${y2} H${x2}`);
      path.classList.add('trunk');
    } else {
      const bend = Math.max(24, (x2 - x1) / 2);
      path.setAttribute('d', `M${x1} ${y1} C${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`);
    }
    path.setAttribute('pathLength', '1');
    path.classList.add('edge');
    path.dataset.a = target.dataset.from;
    const key = `${target.dataset.from}>${target.id || target.dataset.risk}`;
    graph.drawnEdges.add(key);
    if (seen.has(key)) path.classList.add('drawn');
    path.dataset.b = target.id || '';
    svg.append(path);
    const dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    dot.setAttribute('cx', x2); dot.setAttribute('cy', y2); dot.setAttribute('r', '3.5');
    dot.setAttribute('class', 'edge-dot');
    svg.append(dot);
  });
  graph.prepend(svg);
}

/* Hovering a service or task lights up its branch and dims the rest of that step. */
function highlight(graph, node) {
  const svc = node ? (node.classList.contains('gsvc') ? node.id : node.dataset.from) : null;
  // mouseover repeats as the pointer crosses child elements; only a new branch restarts the flow.
  if (svc && svc === graph.dataset.lit) return;
  graph.dataset.lit = svc || '';
  graph.classList.toggle('focusing', Boolean(node));
  graph.querySelectorAll('.hl').forEach(el => el.classList.remove('hl'));
  if (!node) { flow(graph); return; }
  node.classList.add('hl');
  graph.querySelectorAll(`#${CSS.escape(svc)}, [data-from="${svc}"]`).forEach(el => el.classList.add('hl'));
  graph.querySelectorAll('path.edge').forEach(path => {
    if (path.dataset.a === svc || path.dataset.b === svc) path.classList.add('hl');
  });
  // Shared trunk segments overlap, so lift the lit paths above the dimmed ones.
  // Moving a path would restart its CSS draw animation, so retire that animation first;
  // flow() below then runs one timed sequence for the lit branch.
  graph.querySelectorAll('path.edge').forEach(path => path.classList.add('drawn'));
  graph.querySelectorAll('path.edge.hl').forEach(path => path.parentNode.append(path));
  flow(graph);
}

/* The step line into the hovered service lights up instantly; the service-to-task lines
   on the right then flow out smoothly from the service. */
const FLOW_BRANCH_MS = 420;
function flow(graph) {
  graph.getAnimations({ subtree: true }).forEach(animation => { if (animation.id === 'flow') animation.cancel(); });
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const lit = [...graph.querySelectorAll('path.edge.hl')];
  if (!lit.length) return;
  const trunk = lit.filter(path => path.classList.contains('trunk'));
  const start = (path, delay, duration, easing) => {
    const animation = path.animate([{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }],
      { duration, delay, easing, fill: 'backwards' });
    animation.id = 'flow';
  };
  lit.filter(path => !trunk.includes(path)).forEach(path => start(path, 0, FLOW_BRANCH_MS, 'ease-out'));
}

function initPlan(reportId) {
  const plan = $('#plan');
  if (!plan) return;
  const graphs = $$('[data-graph]', plan);
  // A redraw rebuilds the lines, so re-light whatever the pointer is still resting on.
  const redraw = () => graphs.forEach(graph => {
    drawEdges(graph);
    const hovered = graph.querySelector('.gsvc:hover, .gtask:hover');
    if (hovered) highlight(graph, hovered);
  });
  requestAnimationFrame(redraw);
  new ResizeObserver(redraw).observe($('.guide', plan));

  // Services fold like a tree (Registry Editor style): tasks stay hidden until a service is opened.
  // Each step has its own Show all, so a whole step can be opened without clicking service by service.
  const syncExpandAll = () => $$('.guide-step', plan).forEach(step => {
    const button = $('[data-step-all]', step);
    const all = $$('.gsvc', step).every(node => node.getAttribute('aria-expanded') === 'true');
    button.setAttribute('aria-pressed', String(all));
    $('[data-label]', button).textContent = all ? 'Hide all' : 'Show all';
  });
  const setOpen = (node, open) => {
    node.setAttribute('aria-expanded', String(open));
    document.getElementById(node.getAttribute('aria-controls')).hidden = !open;
    node.closest('.g-row').classList.toggle('open', open);
  };
  plan.addEventListener('click', event => {
    const stepAll = event.target.closest('[data-step-all]');
    if (stepAll) {
      const open = stepAll.getAttribute('aria-pressed') !== 'true';
      $$('.gsvc', stepAll.closest('.guide-step')).forEach(node => setOpen(node, open));
      redraw();
      syncExpandAll();
      return;
    }
    const node = event.target.closest('.gsvc');
    if (!node) return;
    setOpen(node, node.getAttribute('aria-expanded') !== 'true');
    redraw();
    syncExpandAll();
  });
  plan.addEventListener('keydown', event => {
    const node = event.target.closest('.gsvc');
    if (!node || !['ArrowRight', 'ArrowLeft'].includes(event.key)) return;
    event.preventDefault();
    const open = event.key === 'ArrowRight';
    if ((node.getAttribute('aria-expanded') === 'true') !== open) { setOpen(node, open); redraw(); syncExpandAll(); }
    else if (open) document.getElementById(node.getAttribute('aria-controls')).querySelector('.gtask')?.focus();
  });

  graphs.forEach(graph => {
    // Crossing the empty gap between a service and its tasks must not switch the branch off,
    // or it would replay its flow on arrival and feel delayed. Only another node or leaving
    // the step changes what is lit.
    graph.addEventListener('mouseover', event => {
      const node = event.target.closest('.gsvc, .gtask');
      if (node) highlight(graph, node);
    });
    graph.addEventListener('mouseleave', () => highlight(graph, null));
  });
  plan.addEventListener('click', event => {
    const task = event.target.closest('[data-risk]');
    if (!task) return;
    state.pendingRisk = task.dataset.risk;
    location.hash = `#/r/${reportId}`;
  });
  // Step 1 opens with its services unfolded, so there is something to read straight away.
  $('.guide-step [data-step-all]', plan)?.click();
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

  // Knowledge from the admin's datasets reads as part of the advice: tips that match a task sit inside it as
  // "Also check" (known misconfigurations from structured records as "Watch for"); the rest become a
  // short "Good to know" list for the service.
  const notesFor = service => report.dataset_notes?.[service.service_id] || [];
  const riskIds = service => new Set(service.risks.map(r => r.id));
  const svcId = service => `svc-${String(service.service_id).replace(/[^a-z0-9_-]/gi, '')}`;
  const open = service => service.risks.filter(r => r.status === 'gap' || r.status === 'unresolved').length;
  const many = report.recommendations.length > 1;
  // With several services, each one can be minimized to its header so the reader can focus on a priority first.
  const serviceBar = many ? `<span class="svc-bar" id="svc-bar" role="group" aria-label="Show or minimize all services" hidden><button type="button" class="svc-act" data-svc-all="show">Show all</button><button type="button" class="svc-act" data-svc-all="min">Minimize all</button></span>` : '';
  const services = report.recommendations.map(service => `<section class="card service" id="${svcId(service)}">
      <div class="card-head"><div class="grow"><div class="row wrap"><h2>${esc(service.name)}</h2><span class="badge">${esc(category(service.category))}</span>${service.conditional ? '<span class="badge badge-amber">Conditional</span>' : ''}</div>
        <p>${esc(service.reason)}</p><p class="svc-summary">${service.risks.length} tasks${open(service) ? ` · ${open(service)} to fix first` : ''} · minimized</p></div>
        ${many ? `<button type="button" class="svc-min" data-svc-min="${svcId(service)}" aria-controls="${svcId(service)}-body" aria-expanded="true"><span class="chev" aria-hidden="true"></span><span data-label>Minimize</span></button>` : ''}</div>
      <div class="svc-body" id="${svcId(service)}-body">
      ${[...service.risks].sort((a, b) => order[a.status] - order[b.status] || rank[a.severity] - rank[b.severity]).map(risk => {
        const [label, tone] = RISK_STATUS[risk.status] || [risk.status, ''];
        return `<details class="risk" id="${riskAnchor(service, risk)}"><summary><span class="risk-dim">${esc(risk.dimension)}</span><strong class="grow">${esc(risk.title)}</strong>
          <span class="badge ${tone}">${label}</span><span class="badge ${SEVERITY[risk.severity] || ''}">${esc(risk.severity)} priority</span>${(count => count ? `<span class="badge badge-watch">${count} to watch</span>` : '')(watchFor(report.dataset_notes, service, risk).length)}</summary>
          <div class="risk-body"><p>${esc(risk.description)}</p><p><strong>Recommended action:</strong> ${esc(risk.action)}</p>
          ${notesFor(service).filter(note => note.risk_id === risk.id).map(note => `<p><strong>${note.kind === 'finding' ? 'Watch for' : 'Also check'}:</strong> ${esc(note.excerpt)}</p>`).join('')}
          <div class="links"><a href="${safeLink(risk.aws_doc_url)}" target="_blank" rel="noopener noreferrer">AWS documentation &nearr;</a>${risk.frameworks.map(f =>
            `<a href="${safeLink(f.url)}" target="_blank" rel="noopener noreferrer">${esc(f.framework)} ${esc(f.reference)} &nearr;</a>`).join('')}</div></div></details>`;
      }).join('')}
      ${report.ai_explanations?.[service.service_id] ? `<div class="note"><strong>${remote ? 'AI explanation (not reviewed by an expert)' : 'Explanation'}</strong>${esc(report.ai_explanations[service.service_id])}</div>` : ''}
      ${(general => general.length ? `<div class="good-to-know"><strong>Good to know</strong><ul>${general.map(note => `<li>${esc(note.excerpt)}</li>`).join('')}</ul></div>` : '')(notesFor(service).filter(note => !riskIds(service).has(note.risk_id)))}
      </div>
    </section>`).join('');

  view().innerHTML = assessmentRoute(3, { assessmentId }, 'Your advisory') + `<a href="#/a/${esc(assessmentId)}">&larr; Back to assessment</a>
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
      ${report.recommendations.length ? stepGuideCard(report, id) : ''}
      ${concerns.length ? `<details class="card clarify"><summary class="card-head"><span class="grow"><strong>${concerns.length} ${concerns.length === 1 ? 'thing' : 'things'} to clarify</strong><small>Requirements you left open or that contradict each other. Settle them when you can.</small></span><span class="clarify-open" aria-hidden="true">Show</span></summary>
        <ul class="plain-list card-body">${concerns.map(c => `<li>${esc(c)}</li>`).join('')}</ul></details>` : ''}
      ${report.excluded_categories?.length ? `<p class="muted small">Not assessed: ${esc(report.excluded_categories.map(category).join(', '))}.</p>` : ''}
      ${report.recommendations.length ? `<div class="details-head"><h2 class="details-title" id="details" tabindex="-1">Details by service</h2>${many ? '<button type="button" class="svc-menu" data-svc-menu aria-controls="svc-bar" aria-expanded="false" aria-label="Show or minimize services" title="Show or minimize services"><svg class="dots" viewBox="0 0 18 4" width="18" height="4" aria-hidden="true" focusable="false"><circle cx="2" cy="2" r="2"/><circle cx="9" cy="2" r="2"/><circle cx="16" cy="2" r="2"/></svg></button>' : ''}${serviceBar}</div>` : ''}
      ${services || '<div class="card empty"><h3>No AWS service selected</h3><p>Your answers did not call for any of the covered services. That does not mean the plan is secure.</p></div>'}
      <details class="card"><summary class="card-head"><h3>Limitations</h3></summary><div class="card-body"><ul class="plain-list">${report.limitations.map(l => `<li>${esc(l)}</li>`).join('')}</ul></div></details>
      <p class="muted small">${esc(report.provider_notice)} ${esc(report.review_status)}. Knowledge base ${esc(report.knowledge_base_version)}.</p>
    </div>`;
  $$('[data-export]').forEach(button => button.addEventListener('click', () => exportReport(id, button.dataset.export)));
  initServiceBar();
}

/* Step guide page: the advisory's steps on a page of their own. */
async function renderSteps(id) {
  const { report, assessment_id: assessmentId } = await api.get(`/api/reports/${id}`);
  const stages = planStages(report);
  const tasks = stages.reduce((sum, stage) => sum + stage.tasks.length, 0);
  view().innerHTML = assessmentRoute(3, { assessmentId, reportId: id }, 'Step guide') + `<a href="#/r/${esc(id)}">&larr; Back to the advisory</a>
    <div class="page-head"><div><h1>What to do next</h1><p>${esc(report.title)} · ${stages.length} ${stages.length === 1 ? 'step' : 'steps'}, ${tasks} ${tasks === 1 ? 'task' : 'tasks'}</p></div>
      <a class="btn" href="#/r/${esc(id)}">View the full advisory</a></div>
    ${stages.length ? actionPlan(report, id) : `<div class="card empty"><h3>Nothing to follow up</h3><p>Your stated plan has no gaps, open questions or planned controls to check.</p><a class="btn" href="#/r/${esc(id)}">Back to the advisory</a></div>`}`;
  initPlan(id);
}

function initServiceBar() {
  // The services bar stays folded behind a menu button next to the heading until it is asked for.
  const menu = $('[data-svc-menu]');
  menu?.addEventListener('click', () => {
    const open = menu.getAttribute('aria-expanded') !== 'true';
    menu.setAttribute('aria-expanded', String(open));
    $('#svc-bar').hidden = !open;
  });
  const setOpen = (id, open) => {
    const card = document.getElementById(id);
    if (!card) return;
    card.classList.toggle('minimized', !open);
    $(`#${id}-body`).hidden = !open;
    const button = $(`[data-svc-min="${id}"]`);
    if (button) { button.setAttribute('aria-expanded', String(open)); $('[data-label]', button).textContent = open ? 'Minimize' : 'Expand'; }
  };
  const isOpen = id => !document.getElementById(id)?.classList.contains('minimized');
  $$('[data-svc-min]').forEach(button => button.addEventListener('click', () => setOpen(button.dataset.svcMin, !isOpen(button.dataset.svcMin))));
  $$('[data-svc-all]').forEach(button => button.addEventListener('click', () =>
    $$('[data-svc-min]').forEach(toggle => setOpen(toggle.dataset.svcMin, button.dataset.svcAll === 'show'))));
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
