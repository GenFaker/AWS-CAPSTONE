/* Browser workspace interactions, independent from the desktop application. */
let folderOperation = null;

function initWebUI() {
  const planOptions = $('website-plan-options');
  const showSelectedPlan = () => {
    for (const option of planOptions.querySelectorAll('input')) {
      $(option.getAttribute('aria-controls')).hidden = !option.checked;
    }
  };
  planOptions.addEventListener('change', showSelectedPlan);
  showSelectedPlan();

  $('refresh-library').onclick = async () => {
    $('refresh-library').disabled = true;
    try { await flushSave(); await loadWorkspace(); clearError(); toast('Workspace refreshed.'); }
    catch (error) { showError(error); }
    finally { $('refresh-library').disabled = false; }
  };
  $('folder-search').addEventListener('input', renderFolders);
  $('folder-sort').addEventListener('change', renderFolders);
  $('library-sort').addEventListener('change', renderLibrary);
  $('folder-list').addEventListener('click', async event => {
    const rename = event.target.closest('[data-rename-folder]');
    const remove = event.target.closest('[data-delete-folder]');
    if (!rename && !remove) return;
    try {
      await flushSave();
      const id = rename?.dataset.renameFolder || remove.dataset.deleteFolder;
      const folder = state.workspace.folders.find(f => f.id === id);
      if (!folder) throw new Error('The folder no longer exists. Refresh the library.');
      folderOperation = { kind: rename ? 'rename' : 'delete', folder: {...folder} };
      $('folder-manage-title').textContent = rename ? 'Rename folder' : 'Delete folder';
      $('folder-new-name').value = folder.name;
      $('folder-rename-fields').hidden = !rename;
      $('folder-manage-description').textContent = rename ? 'Update the name shown throughout your workspace.' : `Permanently delete “${folder.name}” and its ${folder.assessment_count} assessment(s), including answers, notes, and all saved advisories? This cannot be undone.`;
      $('folder-manage-submit').textContent = rename ? 'Save name' : 'Delete folder and all contents';
      $('folder-manage-submit').classList.toggle('button-danger', !rename);
      $('folder-manage-submit').disabled = false;
      $('folder-manage-dialog').showModal();
      if (rename) $('folder-new-name').focus();
    } catch (error) { showError(error); }
  });
  $('folder-manage-form').onsubmit = async event => {
    event.preventDefault();
    if (!folderOperation || $('folder-manage-submit').disabled) return;
    const {kind, folder} = folderOperation;
    const name = $('folder-new-name').value.trim();
    if (kind === 'rename' && !name) { dialogError('folder-manage-dialog', 'Enter a folder name.'); return; }
    $('folder-manage-submit').disabled = true;
    try {
      await jsonApi(`/api/folders/${encodeURIComponent(folder.id)}`, {
        method: kind === 'rename' ? 'PATCH' : 'DELETE',
        body: JSON.stringify(kind === 'rename' ? {name, revision: folder.revision} : {revision: folder.revision})
      });
      $('folder-manage-dialog').close();
      if (kind === 'delete') {
        if (state.folder === folder.id) state.folder = null;
        if (state.active?.folder_id === folder.id) {
          state.active = null; state.dirty = false; state.report = null; state.reportId = null;
          $('resume-assessment').hidden = true;
          $('assessment-record').replaceChildren(); $('report-content').replaceChildren();
          $('report-history').replaceChildren(); $('checklist').replaceChildren();
          $('project-title').value = ''; $('assessment-editor').hidden = true;
          $('assessment-empty').hidden = false;
        }
        setView('library');
      }
      await loadWorkspace();
      toast(kind === 'rename' ? 'Folder renamed.' : 'Folder, assessments, notes, and saved advisories deleted.');
    } catch (error) {
      if ($('folder-manage-dialog').open) dialogError('folder-manage-dialog', error.message + (error.status === 409 ? ' Close this dialog and refresh before retrying.' : ''));
      else showError(error);
    } finally { $('folder-manage-submit').disabled = false; }
  };
}

function renderRecordManagement() {
  const record = state.active;
  const panel = document.createElement('details');
  panel.className = 'record-folder-manager';
  panel.innerHTML = `<summary>Move to another folder</summary><div class="record-folder-controls"><div><label for="record-folder">Assessment folder</label><p class="field-help">Move this record while preserving all advisory history.</p></div><select id="record-folder">${state.workspace.folders.map(folder => `<option value="${esc(folder.id)}" ${record.folder_id === folder.id ? 'selected' : ''}>${esc(folder.name)}</option>`).join('')}</select><button id="move-record" class="button button-secondary">Move record</button></div>`;
  $('assessment-record').querySelector('.record-summary').append(panel);
  $('move-record').onclick = async () => {
    const destination = $('record-folder').value;
    if (!destination || destination === record.folder_id) { toast('Choose a different folder to move this record.'); return; }
    $('move-record').disabled = true;
    try {
      state.active = await jsonApi(`/api/assessments/${encodeURIComponent(record.id)}/folder`, {
        method: 'PATCH', body: JSON.stringify({folder_id: destination, revision: record.revision})
      });
      state.folder = state.active.folder_id;
      await loadWorkspace();
      renderAssessmentReview();
      toast('Assessment moved. Advisory history preserved.');
    } catch (error) { showError(error); }
    finally { if ($('move-record')) $('move-record').disabled = false; }
  };
}
