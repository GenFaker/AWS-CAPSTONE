/* Explicit record lifecycle: view -> edit -> save. */

function dialogError(id, message) {
  const dialog = $(id);
  let notice = dialog.querySelector('.dialog-error');
  if (!notice) {
    notice = document.createElement('p');
    notice.className = 'error-banner dialog-error';
    notice.setAttribute('role', 'alert');
    dialog.querySelector('form').prepend(notice);
  }
  notice.textContent = message || 'The operation failed. Your input has been retained; please retry.';
  notice.hidden = false;
  notice.scrollIntoView({ block: 'nearest' });
}

function initWorkflowUI() {
  document.querySelectorAll('dialog').forEach(dialog => {
    dialog.addEventListener('close', () => { const error = dialog.querySelector('.dialog-error'); if (error) error.remove(); });
  });
  $('finish-editing').onclick = async () => {
    try { await flushSave(); renderAssessmentReview(); setView('review'); } catch (error) { showError(error); }
  };
  $('assessment-record').addEventListener('click', async event => {
    if (event.target.closest('#begin-edit')) {
      if (!state.active) return;
      renderAssessment();
      setView('assessment');
      $('project-title').focus();
    }
    if (event.target.closest('#delete-assessment')) await deleteAssessment();
  });
}

function renderAssessmentReview() {
  if (!state.active) return;
  const assessment = state.active;
  const report = assessment.latest_report;
  const stale = report && (report.title !== assessment.title || Object.keys({...report.answers, ...assessment.answers}).some(key => report.answers[key] !== assessment.answers[key]));
  $('assessment-record').innerHTML = `<div class="record-heading"><h3>Assessment overview</h3><div class="record-actions">${report ? `<button class="button button-primary" data-report-id="${esc(assessment.latest_report_id)}">Read latest advisory</button>` : ''}<button id="begin-edit" class="button ${report ? 'button-secondary' : 'button-primary'}">Edit assessment</button><button id="delete-assessment" class="icon-button record-delete" aria-label="Delete assessment" title="Delete assessment">${icon('trash')}</button></div></div><section class="panel record-summary"><div class="record-status-line"><span class="status-chip">${report ? 'Advisory saved' : 'Draft · not yet assessed'}</span><p>Last saved ${esc(dateLabel(assessment.updated_at))} · Revision ${assessment.revision}</p></div><p class="record-description">${esc(report?.summary || 'This record has no generated advisory. Use Edit assessment to complete the requirements and generate one.')}</p></section><section class="panel record-answers"><h2>Recorded requirements & controls</h2><p>Saved responses are displayed below. Choose Edit assessment to change them.</p>${activeCategories().map(category => `<details><summary>${esc(category.name)}</summary><dl>${activeQuestions().filter(q => q.category === category.id).map(q => `<div><dt>${esc(q.text || q.summary)}</dt><dd>${esc(ANSWERS.find(([value]) => value === assessment.answers[q.id])?.[1] || 'Not answered')}</dd></div>`).join('')}</dl></details>`).join('')}</section>`;
  renderHistory();
  renderRecordManagement();
  if (stale) {
    const note = document.createElement('p');
    note.className = 'report-notice';
    note.textContent = 'These saved answers or the title changed after the latest advisory. Edit the assessment and generate a new advisory to update its findings.';
    $('assessment-record').querySelector('.record-summary').append(note);
  }
}

async function deleteAssessment() {
  if (!state.active || state.navBusy) return;
  const record = state.active;
  if (!window.confirm(`Delete “${record.title}” and all its saved advisory versions? This cannot be undone.`)) return;
  state.navBusy = true;
  const button = $('delete-assessment');
  button.disabled = true;
  try {
    await jsonApi(`/api/assessments/${encodeURIComponent(record.id)}?revision=${record.revision}`, { method: 'DELETE' });
    state.active = null;
    state.report = null;
    state.reportId = null;
    state.dirty = false;
    $('resume-assessment').hidden = true;
    $('assessment-record').replaceChildren();
    $('report-content').replaceChildren();
    state.workspace.assessments = state.workspace.assessments.filter(item => item.id !== record.id);
    renderLibrary();
    setView(state.folder ? 'folder' : 'library');
    await loadWorkspace();
    toast('Assessment and advisory history deleted.');
  } catch (error) { showError(error); } finally { state.navBusy = false; button.disabled = false; }
}
