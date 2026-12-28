/* Customer workspace: folders, the assessment checklist, and saved advisories.
   Routes: #/f/<folder>  ·  #/a/<assessment>  ·  #/r/<report> */
'use strict';

const ANSWERS = [['yes', 'Yes'], ['no', 'No'], ['not_sure', 'Not sure'], ['not_applicable', 'Not applicable']];
const PLAN_STATUS = { planning: 'Planning', in_progress: 'In progress', ready: 'Ready' };
const RISK_STATUS = { gap: ['Control gap', 'badge-red'], unresolved: ['Unresolved', 'badge-amber'], planned: ['Planned', 'badge-green'], not_applicable: ['Not applicable', ''] };
const SEVERITY = { high: 'badge-red', medium: 'badge-amber', low: '' };
const DOC_HOSTS = ['docs.aws.amazon.com', 'www.cisecurity.org', 'www.nist.gov', 'nvlpubs.nist.gov'];

const state = { kb: null, folders: [], assessments: [], active: null, category: 0, steps: [], step: 0, dirty: false };
let saveTimer;
let saving = Promise.resolve();
let editVersion = 0;
const view = () => $('#view');

/* Knowledge base helpers ------------------------------------------------------ */
function scopeQuestions(scope) {
  const { questions, services } = state.kb;
  if (scope.mode === 'full') return questions;
  if (scope.mode === 'partial') return questions.filter(q => scope.categories.includes(q.category));
  const chosen = services.filter(item => scopeServices(scope).includes(item.id));
  return questions.filter(q => chosen.some(service => service.requirement_ids.includes(q.id) || (q.category === service.category && q.kind === 'control')));
}
function scopeCategories(scope) {
  const ids = new Set(scopeQuestions(scope).map(q => q.category));
  return state.kb.categories.filter(category => ids.has(category.id));
}
function scopeLabel(scope) {
  if (scope.mode === 'full') return 'Full assessment';
  if (scope.mode === 'single') return state.kb.services.find(s => s.id === scope.service_id)?.name || 'Single service';
  if (scope.mode === 'services') return state.kb.services.filter(s => scope.service_ids.includes(s.id)).map(s => s.name).join(', ');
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
    return `<tr class="row-link"><td><a class="title-link" href="#/a/${esc(a.id)}">${esc(a.title)}</a></td>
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
      ...coverageFields(state.kb, 'What should it cover?'),
    ],
    onSubmit: values => api.post('/api/assessments', { title: values.title, folder_id: values.folder_id, scope: coverageScope(values) }),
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
      <a class="btn btn-sm back-link" href="#/f/${esc(assessment.folder_id)}">&larr; ${esc(folder?.name || 'Assessments')}</a>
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
  const covers = state.kb.services.filter(s => s.category === step.category.id && scopeServices(state.active.scope).includes(s.id)).map(s => s.name).join(', ') || step.category.subtitle;
  $('#step').innerHTML = `<header class="step-head">
      <span class="eyebrow">// step ${state.step + 1} of ${count} · ${esc(step.category.name)}</span>
      <h2>${esc(step.title)}</h2><p>${esc(step.lead)}</p>${covers ? `<p class="step-covers">Covers <span>${esc(covers)}</span></p>` : ''}</header>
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
      <a class="btn btn-sm back-link" href="#/f/${esc(assessment.folder_id)}">&larr; ${esc(folder?.name || 'Assessments')}</a>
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

/* Step guide: the work grouped into steps (gaps, open questions, planned controls), each step
   by AWS service. A service opens its tasks in a pop-up, where they can be ticked off or read in full. */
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

const PRIORITY = { high: ['High priority', ''], medium: ['Medium priority', ''], low: ['Low priority', ''] };
const taskKey = (service, risk) => `${service.service_id}:${risk.id}`;

function stepGuide(report, id) {
  const stages = planStages(report);
  const total = stages.reduce((sum, stage) => sum + stage.tasks.length, 0);
  const nav = `<aside class="card sg-nav" aria-label="Steps">
      <div class="sg-progress"><div class="spread"><strong data-sg-done>0 of ${total} done</strong><span class="muted small" data-sg-pct>0%</span></div>
        <progress max="${total}" value="0" data-sg-bar aria-label="Tasks done"></progress></div>
      <ol class="sg-steps">${stages.map((stage, index) => `<li><button type="button" class="sg-jump tone-${stage.tone}${index ? '' : ' current'}" data-sg-jump="sg-step-${index + 1}" aria-controls="sg-step-${index + 1}" aria-current="${index ? 'false' : 'step'}">
        <span class="sg-num">${index + 1}</span><span class="grow"><strong>${esc(stage.title)}</strong><small data-sg-count="${index + 1}">0 of ${stage.tasks.length} done</small></span></button></li>`).join('')}</ol>
      <p class="sg-tip">Your progress is saved in this browser.</p>
    </aside>`;
  const steps = stages.map((stage, index) => `<section class="sg-step tone-${stage.tone}" id="sg-step-${index + 1}" data-sg-step="${index + 1}"${index ? ' hidden' : ''}>
      <header class="sg-step-head"><span class="sg-num sg-num-lg">${index + 1}</span>
        <div class="grow"><span class="sg-kicker">Step ${index + 1} of ${stages.length}</span><h2>${esc(stage.title)}</h2><p>${esc(stage.lead)}</p>
          <p class="sg-todo">Open a service to see its tasks. When you finish one, click "Mark as done".</p></div>
        <span class="sg-step-count" data-sg-stepcount="${index + 1}">0 of ${stage.tasks.length} done</span></header>
      ${stage.branches.map(({ service, risks }) => `<div class="sg-service" data-sg-service>
        <button type="button" class="sg-open" data-sg-open aria-haspopup="dialog"><span class="grow"><strong>${esc(service.name)}</strong>
          <small><span data-sg-servicecount></span>${(high => high ? ` · ${high} high priority` : '')(risks.filter(risk => risk.severity === 'high').length)}</small></span><span class="sg-arrow" aria-hidden="true">&rarr;</span></button>
        <dialog class="risk-dialog" data-service="${esc(service.name)}" data-stage="${esc(stage.title)}" aria-label="${esc(service.name)}">${dialogHead('<button type="button" class="btn btn-sm" data-sg-back hidden>&larr; All tasks</button>')}
        <div class="risk-slot" data-risk-slot><ul class="sg-tasks">${risks.map(risk => {
          const [label, tone] = PRIORITY[risk.severity] || [risk.severity, ''];
          const key = taskKey(service, risk);
          const watching = watchFor(report.dataset_notes, service, risk).length;
          return `<li class="sg-task" data-sg-task="${esc(key)}">
            <label class="sg-check"><input type="checkbox" id="sg-c-${index}-${esc(service.service_id)}-${risks.indexOf(risk)}" data-sg-check="${esc(key)}"><span class="sr-only">Mark "${esc(risk.title)}" as done</span></label>
            <div class="grow"><span class="sg-pri sg-pri-${esc(risk.severity)}">${esc(label)}</span>
              <strong class="sg-task-name">${esc(risk.title)}</strong>
              <p>${esc(risk.action)}</p>
              <div class="sg-task-actions"><label class="sg-done-toggle" for="sg-c-${index}-${esc(service.service_id)}-${risks.indexOf(risk)}" aria-hidden="true"><svg class="sg-tick" viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg><span class="when-todo">Mark as done</span><span class="when-done">Done</span></label>
              <button type="button" class="sg-more" data-sg-more aria-haspopup="dialog">Full details${watching ? ` · ${watching} to watch` : ''}<span class="sr-only"> for ${esc(risk.title)}</span> <span aria-hidden="true">&rarr;</span></button></div></div>
            <div data-sg-body data-index="${report.recommendations.indexOf(service)}" data-place="${esc(`${service.name} · ${risk.dimension}`)}" hidden>${riskBody(report, service, risk)}</div>
          </li>`;
        }).join('')}</ul></div></dialog></div>`).join('')}
      <footer class="sg-step-foot">${index ? `<button type="button" class="btn" data-sg-jump="sg-step-${index}"><span aria-hidden="true">&larr;</span> Step ${index}</button>` : '<span></span>'}
        ${index < stages.length - 1 ? `<button type="button" class="btn btn-primary" data-sg-jump="sg-step-${index + 2}">Next: ${esc(stages[index + 1].title)} <span aria-hidden="true">&rarr;</span></button>`
          : `<a class="btn" href="#/r/${esc(id)}">Back to the advisory</a>`}</footer>
    </section>`).join('');
  return `<div class="sg" data-findings>${nav}<div class="sg-main">${steps}</div>
    <div hidden>${report.recommendations.map(explainStatus).join('')}</div></div>`;
}

function initStepGuide(reportId, onOpen) {
  const root = $('.sg');
  if (!root) return;
  const storeKey = `steps-done:${reportId}`;
  let done;
  try { done = new Set(JSON.parse(localStorage.getItem(storeKey) || '[]')); } catch { done = new Set(); }
  const sync = () => {
    const boxes = $$('[data-sg-check]', root);
    boxes.forEach(box => { box.checked = done.has(box.dataset.sgCheck); box.closest('.sg-task').classList.toggle('done', box.checked); });
    const count = boxes.filter(box => box.checked).length;
    $('[data-sg-done]', root).textContent = `${count} of ${boxes.length} done`;
    $('[data-sg-pct]', root).textContent = `${boxes.length ? Math.round(count / boxes.length * 100) : 0}%`;
    $('[data-sg-bar]', root).value = count;
    $$('[data-sg-service]', root).forEach(service => {
      const inService = $$('[data-sg-check]', service);
      const finished = inService.filter(box => box.checked).length;
      $('[data-sg-servicecount]', service).textContent = `${finished} of ${inService.length} done`;
      service.classList.toggle('complete', finished === inService.length);
    });
    $$('[data-sg-step]', root).forEach(step => {
      const inStep = $$('[data-sg-check]', step);
      const finished = inStep.filter(box => box.checked).length;
      $(`[data-sg-count="${step.dataset.sgStep}"]`, root).textContent = `${finished} of ${inStep.length} done`;
      $(`[data-sg-stepcount="${step.dataset.sgStep}"]`, root).textContent = `${finished} of ${inStep.length} done`;
      step.classList.toggle('complete', finished === inStep.length);
      $(`[data-sg-jump="${step.id}"]`, root).classList.toggle('complete', finished === inStep.length);
    });
  };
  root.addEventListener('change', event => {
    const box = event.target.closest('[data-sg-check]');
    if (!box) return;
    if (box.checked) done.add(box.dataset.sgCheck); else done.delete(box.dataset.sgCheck);
    try { localStorage.setItem(storeKey, JSON.stringify([...done])); } catch { /* Private mode: ticks last for this visit. */ }
    sync();
  });
  root.addEventListener('click', event => {
    const jump = event.target.closest('[data-sg-jump]');
    if (jump) { show(jump.dataset.sgJump); return; }
    const service = event.target.closest('[data-sg-service]');
    if (!service) return;
    const dialog = $('dialog', service);
    if (event.target.closest('[data-sg-open]')) { listTasks(dialog); $('[data-sg-open]', service).focus(); dialog.showModal(); return; }   // Closing returns the keyboard to the service.
    if (event.target === dialog || event.target.closest('[data-risk-close]')) { dialog.close(); return; }
    if (event.target.closest('[data-sg-back]')) { listTasks(dialog); return; }
    const more = event.target.closest('[data-sg-more]');   // The rest of the task stays plain text.
    if (more) readTask(dialog, more.closest('.sg-task'));
  });
  $$('dialog', root).forEach(dialog => dialog.addEventListener('close', () => { if (!dialog.open && reading?.dialog === dialog) listTasks(dialog); }));   // The event arrives late; another pop-up may be open.
  // A service's pop-up shows its list of tasks, or one task in full.
  let reading = null;
  const listTasks = dialog => {
    const last = reading;
    reading = null;
    last?.putBack();
    fillDialogHead(dialog, { place: dialog.dataset.stage, title: dialog.dataset.service, badges: [] });
    $('.sg-tasks', dialog).hidden = false;
    $('[data-sg-back]', dialog).hidden = true;
    $('[data-risk-slot]', dialog).scrollTop = last?.scroll || 0;
    if (last) $('[data-sg-more]', last.task).focus({ preventScroll: true });
  };
  const readTask = (dialog, task) => {
    const holder = $('[data-sg-body]', task);
    const index = Number(holder.dataset.index);
    const scroll = $('[data-risk-slot]', dialog).scrollTop;
    const putBack = showFinding(dialog, { place: holder.dataset.place, title: $('.sg-task-name', task).textContent,
      badges: [$('.sg-pri', task)], body: $('.risk-body', holder), status: $$('.fx-status', root)[index] });
    reading = { dialog, task, scroll, putBack };
    $('.sg-tasks', dialog).hidden = true;
    $('[data-sg-back]', dialog).hidden = false;
    $('[data-sg-back]', dialog).focus();
    $('[data-risk-slot]', dialog).scrollTop = 0;
    onOpen(index);
  };  // One step at a time: the list on the left (or Next) switches which step is shown.
  const show = stepId => {
    $$('[data-sg-step]', root).forEach(step => { step.hidden = step.id !== stepId; });
    $$('.sg-jump', root).forEach(tab => {
      const on = tab.dataset.sgJump === stepId;
      tab.classList.toggle('current', on);
      tab.setAttribute('aria-current', on ? 'step' : 'false');
    });
    const top = root.getBoundingClientRect().top + window.scrollY - 110;
    if (window.scrollY > top) window.scrollTo({ top, behavior: 'smooth' });
  };
  sync();
}

/* The advisory's pointer to its step guide page. */
function stepGuideCard(report, id) {
  const stages = planStages(report);
  const tasks = stages.reduce((sum, stage) => sum + stage.tasks.length, 0);
  return `<section class="card guide-card">
    <div class="guide-card-text"><span class="eyebrow">// your step guide</span><h2>What to do next</h2>
      <p>${stages.length ? `${stages.length} ${stages.length === 1 ? 'step' : 'steps'} and ${tasks} ${tasks === 1 ? 'task' : 'tasks'}, in the order to do them. Each task opens its full explanation.`
        : 'No gaps, open questions or planned controls to follow up. Your stated plan is clear.'}</p>
      ${stages.length ? `<ul class="guide-card-steps">${stages.map((stage, index) => `<li class="tone-${stage.tone}"><b>${index + 1}</b>${esc(stage.title)}<span>${stage.tasks.length}</span></li>`).join('')}</ul>` : ''}</div>
    ${stages.length ? `<a class="btn btn-primary btn-lg" href="#/s/${esc(id)}">Open the step guide <span aria-hidden="true">&rarr;</span></a>` : ''}
  </section>`;
}

/* Finding explanations ------------------------------------------------------------
   Each finding explains itself from its own evidence. The text starts out assembled from the rules and
   datasets; when an AI provider is set up, opening a service asks the server to write that service's text, and
   a loading bar stands in for it until the answer arrives. If the AI fails, the assembled text is shown. */
const EXPLANATION_PARTS = [['why_it_matters', 'Why this finding matters'], ['assessment_link', 'How your answers relate to this risk'],
  ['consequences', 'Potential consequences']];

function sourceTags(part) {
  const name = source => ({ RULE: 'Assessment rule', ANSWER: 'Your answer' })[source] || source;
  return `<span class="fx-sources"><span class="sr-only">Based on: </span>${part.sources.map(source => `<span class="fx-tag">${esc(name(source))}</span>`).join('')}</span>`;
}

function explanationLabel(item) {
  if (item.generator === 'offline') return '<span class="badge">From the rules and datasets</span>';
  if (item.review) return `<span class="badge badge-green">AI text reviewed by ${esc(item.review.reviewer)}, ${esc(formatDate(item.review.reviewed_at))}</span>`;
  return '<span class="badge badge-amber">AI text, not reviewed by an expert</span>';
}

function findingBody(risk, item, evidence, canReview) {
  const part = ([key, title]) => `<section><h4>${title}</h4><p>${esc(item[key].text)} ${sourceTags(item[key])}</p></section>`;
  return `<div class="fx-head">${explanationLabel(item)}${canReview && item.generator !== 'offline'
      ? `<button type="button" class="btn btn-sm" data-review="${esc(risk.id)}">${item.review ? 'Withdraw review' : 'Mark as reviewed'}</button>` : ''}</div>
    ${item.notice && canReview ? `<p class="fx-limit">${esc(item.notice)} <button type="button" class="fx-link" data-explain-retry>Try again</button></p>` : ''}
    ${EXPLANATION_PARTS.map(part).join('')}
    <section><h4>Recommended action</h4><p class="fx-action">${esc(risk.action)}</p><p>${esc(item.action_guidance.text)} ${sourceTags(item.action_guidance)}</p></section>
    <section><h4>Supporting knowledge</h4>
      ${item.limitation ? `<p class="fx-limit">${esc(item.limitation)}</p>` : ''}
      ${evidence.length ? `<ol class="fx-evidence">${evidence.map(e => `<li><span class="fx-tag">${esc(e.ref)}</span><div><strong>${esc(e.source)}</strong> <span class="fx-place">${esc(e.locator)}</span>
        <p>${esc(e.excerpt)}</p>${safeLink(e.url) !== '#' ? `<a href="${safeLink(e.url)}" target="_blank" rel="noopener noreferrer">Official page for this rule &nearr;</a>` : ''}</div></li>`).join('')}</ol>` : ''}</section>`;
}

const LOADING_STATUS = `<span>Writing this service's explanations. This can take a minute or two.</span>
  <span class="fx-bar" role="progressbar" aria-label="Writing explanations"></span>`;
const LOADING_BODY = '<div class="fx-wait" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i></div>';

const explainStatus = service => `<p class="fx-status" data-explain-status="${esc(service.service_id)}" role="status" hidden></p>`;

/* The full text of one finding, on the advisory and on the step guide. */
function riskBody(report, service, risk) {
  const notes = report.finding_evidence?.[risk.id]?.length ? [] : watchFor(report.dataset_notes, service, risk);
  return `<div class="risk-body">${report.finding_explanations?.[risk.id] ? `<div class="fx" data-finding="${esc(risk.id)}"></div>`
      : `<p>${esc(risk.description)}</p><p><strong>Recommended action:</strong> ${esc(risk.action)}</p>`}
    ${notes.map(note => `<p><strong>${note.kind === 'finding' ? 'Watch for' : 'Also check'}:</strong> ${esc(note.excerpt)}</p>`).join('')}
    <div class="links"><a href="${safeLink(risk.aws_doc_url)}" target="_blank" rel="noopener noreferrer">AWS documentation &nearr;</a>${risk.frameworks.map(f =>
      `<a href="${safeLink(f.url)}" target="_blank" rel="noopener noreferrer">${esc(f.framework)} ${esc(f.reference)} &nearr;</a>`).join('')}</div></div>`;
}

const dialogHead = (back = '') => `<header>${back}<div class="grow"><p data-risk-place></p><h2 data-risk-title></h2><div class="row wrap" data-risk-badges></div></div>
      <button type="button" class="btn btn-sm" data-risk-close>Close</button></header>`;

function fillDialogHead(dialog, { place, title, badges }) {
  $('[data-risk-place]', dialog).textContent = place;
  $('[data-risk-title]', dialog).textContent = title;
  $('[data-risk-badges]', dialog).replaceChildren(...badges.map(badge => badge.cloneNode(true)));
}

/* Move a finding's text into a pop-up. The service's AI progress line comes along, so its errors are seen there too.
   Returns the function that puts both back. */
function showFinding(dialog, { body, status, ...head }) {
  const bodyHome = body.parentElement;
  const statusHome = status.parentElement;
  const next = status.nextSibling;
  fillDialogHead(dialog, head);
  $('[data-risk-slot]', dialog).append(status, body);
  return () => { bodyHome.append(body); statusHome.insertBefore(status, next); };
}

function initExplanations(id, report, { ai_enabled: aiEnabled, can_review: canReview }) {
  const find = riskId => report.recommendations.flatMap(s => s.risks).find(r => r.id === riskId);
  const beingWritten = new Set();          // Findings whose text is on its way.
  const draw = risk => {
    const box = document.querySelector(`[data-finding="${risk.id}"]`);
    if (!box) return;
    const wait = beingWritten.has(risk.id);
    box.toggleAttribute('data-waiting', wait);
    box.innerHTML = wait ? LOADING_BODY : findingBody(risk, report.finding_explanations[risk.id], report.finding_evidence[risk.id] || [], canReview);
  };
  const waiting = service => service.risks.some(r => { const item = report.finding_explanations[r.id]; return item?.generator === 'offline' && !item.notice; });
  const running = new Map();
  const explain = (service, retry = false) => {
    if (!aiEnabled || (!retry && !waiting(service))) return Promise.resolve(true);
    if (running.has(service.service_id)) return running.get(service.service_id);
    const status = $(`[data-explain-status="${service.service_id}"]`);
    status.hidden = false;
    status.innerHTML = LOADING_STATUS;
    const asked = service.risks.filter(r => { const item = report.finding_explanations[r.id]; return item?.generator === 'offline' && (retry || !item.notice); });
    asked.forEach(risk => { beingWritten.add(risk.id); draw(risk); });
    const work = api.post(`/api/reports/${id}/explain`, { service_id: service.service_id, retry }).then(result => {
      Object.assign(report.finding_explanations, result.explanations);
      const notice = $('[data-provider-notice]');
      if (notice) notice.textContent = result.provider_notice;
      status.hidden = true;
      return true;
    }).catch(error => {
      status.hidden = !canReview;          // Customers keep the text below; only admins can act on the reason.
      status.innerHTML = `${esc(error.message)} The text below still applies. <button type="button" class="fx-link" data-explain-again="${esc(service.service_id)}">Try again</button>`;
      return false;
    }).finally(() => {
      running.delete(service.service_id);
      asked.forEach(risk => { beingWritten.delete(risk.id); draw(risk); });
    });
    running.set(service.service_id, work);
    return work;
  };
  report.recommendations.forEach(service => service.risks.forEach(risk => { if (report.finding_explanations?.[risk.id]) draw(risk); }));
  const list = $('[data-findings]');
  if (!list) return () => {};
  list.addEventListener('click', async event => {
    const again = event.target.closest('[data-explain-again]');
    if (again) { explain(report.recommendations.find(s => s.service_id === again.dataset.explainAgain), true); return; }
    const retry = event.target.closest('[data-explain-retry]');
    if (retry) {
      const riskId = retry.closest('[data-finding]').dataset.finding;
      explain(report.recommendations.find(s => s.risks.some(r => r.id === riskId)), true);
      return;
    }
    const review = event.target.closest('[data-review]');
    if (!review) return;
    const riskId = review.dataset.review;
    review.disabled = true;
    try {
      const result = await api.put(`/api/admin/reports/${id}/reviews/${riskId}`, { reviewed: !report.finding_explanations[riskId].review });
      report.finding_explanations[riskId] = result.explanation;
      draw(find(riskId));
      toast(result.explanation.review ? 'Marked as reviewed.' : 'Review withdrawn.');
    } catch (error) {
      toast(error.status === 428 ? 'Open the admin dashboard and confirm your password first, then try again.' : error.message, true);
      review.disabled = false;
    }
  });
  const all = $('[data-explain-all]');     // Checking tools (this button and "Try again") are for admins only.
  if (all && canReview) {
    all.hidden = !aiEnabled || !report.recommendations.some(waiting);
    all.addEventListener('click', async () => {
      all.disabled = true;
      const todo = report.recommendations.filter(waiting);
      for (const [index, service] of todo.entries()) {
        all.textContent = `Writing ${index + 1} of ${todo.length}…`;
        if (!all.isConnected || !await explain(service)) break;    // Stop at the first failure: a limit or a bad key affects the rest too.
      }
      all.disabled = false;
      all.textContent = 'Write all AI explanations';
      all.hidden = !report.recommendations.some(waiting);
      if (!all.hidden && all.isConnected) toast('AI explanations stopped early. Open a service to see why.', true);
    });
  }
  return index => { explain(report.recommendations[index]); };
}

/* Advisory report --------------------------------------------------------------- */
async function renderReport(id) {
  const saved = await api.get(`/api/reports/${id}`);
  const { report, assessment_id: assessmentId } = saved;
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
  const highGaps = service => service.risks.filter(r => r.status === 'gap' && r.severity === 'high').length;
  // Every service starts collapsed to its header; opening one lists its findings on the page.
  const notAssessed = report.scope.mode === 'services' ? state.kb.services.filter(s => !report.scope.service_ids.includes(s.id)).map(s => s.name)
    : (report.excluded_categories || []).map(category);
  const services = report.recommendations.map((service, index) => `<section class="card service minimized" id="${svcId(service)}" data-index="${index}"
      data-name="${esc(service.name)}" data-cat="${esc(category(service.category))}" data-high="${highGaps(service)}" data-open="${open(service)}" data-total="${service.risks.length}">
      <div class="card-head"><div class="grow"><div class="row wrap"><h2>${esc(service.name)}</h2><span class="badge">${esc(category(service.category))}</span>${service.conditional ? '<span class="badge badge-amber">Conditional</span>' : ''}</div>
        <p>${esc(service.reason)}</p><p class="svc-summary">${service.risks.length} ${service.risks.length === 1 ? 'task' : 'tasks'}${open(service) ? ` · ${open(service)} to fix first` : ''}${highGaps(service) ? ` · ${highGaps(service)} high-priority ${highGaps(service) === 1 ? 'gap' : 'gaps'}` : ''}</p></div>
        <button type="button" class="svc-min" data-svc-min="${svcId(service)}" aria-controls="${svcId(service)}-body" aria-expanded="false"><span class="chev" aria-hidden="true"></span><span data-label>Show</span><span class="sr-only"> ${esc(service.name)}</span></button></div>
      <div class="svc-body" id="${svcId(service)}-body" hidden>
      ${explainStatus(service)}
      ${[...service.risks].sort((a, b) => order[a.status] - order[b.status] || rank[a.severity] - rank[b.severity]).map(risk => {
        const [label, tone] = RISK_STATUS[risk.status] || [risk.status, ''];
        return `<details class="risk"><summary aria-haspopup="dialog"><span class="risk-dim">${esc(risk.dimension)}</span><strong class="grow">${esc(risk.title)}</strong>
          <span class="badge ${tone}">${label}</span><span class="badge ${SEVERITY[risk.severity] || ''}">${esc((PRIORITY[risk.severity] || [`${risk.severity} priority`])[0])}</span>${(count => count ? `<span class="badge badge-watch">${count} to watch</span>` : '')(watchFor(report.dataset_notes, service, risk).length)}</summary>
          ${riskBody(report, service, risk)}</details>`;
      }).join('')}
      ${report.ai_explanations?.[service.service_id] ? `<div class="note"><strong>${remote ? 'AI explanation (not reviewed by an expert)' : 'Explanation'}</strong>${esc(report.ai_explanations[service.service_id])}</div>` : ''}
      ${(general => general.length ? `<div class="good-to-know"><strong>Good to know</strong><ul>${general.map(note => `<li>${esc(note.excerpt)}</li>`).join('')}</ul></div>` : '')(notesFor(service).filter(note => !riskIds(service).has(note.risk_id)))}
      </div>
    </section>`).join('');

  view().innerHTML = assessmentRoute(3, { assessmentId }, 'Your advisory') + `<a class="btn btn-sm back-link" href="#/a/${esc(assessmentId)}">&larr; Back to assessment</a>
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
      ${notAssessed.length ? `<p class="muted small">Not assessed: ${esc(notAssessed.join(', '))}.</p>` : ''}
      ${report.recommendations.length ? `<div class="details-head"><h2 class="details-title" id="details" tabindex="-1">Details by service</h2><button type="button" class="btn btn-sm" data-explain-all hidden>Write all AI explanations</button></div><div class="svc-list" data-findings>` : ''}
      ${services ? `${services}<dialog class="risk-dialog" data-risk-dialog aria-label="Finding">${dialogHead()}<div class="risk-slot" data-risk-slot></div></dialog></div>` : '<div class="card empty"><h3>No AWS service selected</h3><p>Your answers did not call for any of the covered services. That does not mean the plan is secure.</p></div>'}
      <p class="muted small"><span data-provider-notice>${esc(report.provider_notice)}</span> ${esc(report.review_status)}. Knowledge base ${esc(report.knowledge_base_version)}.</p>
    </div>`;
  $$('[data-export]').forEach(button => button.addEventListener('click', () => exportReport(id, button.dataset.export)));
  initServiceBar(initExplanations(id, report, saved));
  initFindingDialog();
}

/* Step guide page: the advisory's steps on a page of their own. */
async function renderSteps(id) {
  const saved = await api.get(`/api/reports/${id}`);
  const { report, assessment_id: assessmentId } = saved;
  const stages = planStages(report);
  const tasks = stages.reduce((sum, stage) => sum + stage.tasks.length, 0);
  view().innerHTML = assessmentRoute(3, { assessmentId, reportId: id }, 'Step guide') + `<a class="btn btn-sm back-link" href="#/r/${esc(id)}">&larr; Back to the advisory</a>
    <div class="page-head"><div><h1>What to do next</h1><p>${esc(report.title)} · ${stages.length} ${stages.length === 1 ? 'step' : 'steps'}, ${tasks} ${tasks === 1 ? 'task' : 'tasks'}</p></div>
      <a class="btn" href="#/r/${esc(id)}">View the full advisory</a></div>
    ${stages.length ? stepGuide(report, id) : `<div class="card empty"><h3>Nothing to follow up</h3><p>Your stated plan has no gaps, open questions or planned controls to check.</p><a class="btn" href="#/r/${esc(id)}">Back to the advisory</a></div>`}`;
  initStepGuide(id, initExplanations(id, report, saved));
}

/* Show or hide a service's list of findings on the page. */
function initServiceBar(onOpen) {
  $$('[data-svc-min]').forEach(button => button.addEventListener('click', () => {
    const card = document.getElementById(button.dataset.svcMin);
    const open = card.classList.contains('minimized');
    card.classList.toggle('minimized', !open);
    $('.svc-body', card).hidden = !open;
    button.setAttribute('aria-expanded', String(open));
    $('[data-label]', button).textContent = open ? 'Hide' : 'Show';
    if (open) onOpen(Number(card.dataset.index));
  }));
  // The whole header row toggles its service, like the "things to clarify" panel above; the button stays for keyboards.
  $$('.service > .card-head').forEach(head => head.addEventListener('click', event => {
    if (event.target.closest('a, button, input, select, textarea') || getSelection().toString()) return;
    head.querySelector('[data-svc-min]').click();
  }));
}

/* Choosing a finding opens it in a pop-up, so the list on the page never stretches. */
function initFindingDialog() {
  const dialog = $('[data-risk-dialog]');
  if (!dialog) return;
  let putBack = null;
  const restore = () => { putBack?.(); putBack = null; };
  dialog.addEventListener('close', () => { if (!dialog.open) restore(); });   // The event arrives late; the next finding may be open already.
  dialog.addEventListener('click', event => {
    if (event.target === dialog || event.target.closest('[data-risk-close]')) { dialog.close(); restore(); }
  });
  $$('details.risk > summary').forEach(summary => summary.addEventListener('click', event => {
    event.preventDefault();
    const item = summary.parentElement;
    const card = item.closest('.service');
    restore();
    putBack = showFinding(dialog, { place: `${$('h2', card).textContent} · ${$('.risk-dim', summary).textContent}`, title: $('strong', summary).textContent,
      badges: $$('.badge', summary), body: $('.risk-body', item), status: $('.fx-status', card) });
    summary.focus({ preventScroll: true });   // Closing returns the keyboard to this row.
    dialog.showModal();
    $('[data-risk-slot]', dialog).scrollTop = 0;
  }));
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
