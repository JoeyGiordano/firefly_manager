(function () {
  const app = document.getElementById('app');
  const bid = app.dataset.batchId;
  const form = document.getElementById('settingsForm');
  let t;
  let labelOverridden = form.dataset.labelOverridden === 'yes';

  async function saveSettings(reload) {
    const body = {
      label: form.label.value, label_overridden: labelOverridden,
      apply_rules: form.apply_rules.checked,
      allow_warnings: form.allow_warnings.checked, include_unreviewed: form.include_unreviewed.checked,
      ignore_import_history: form.ignore_import_history.checked };
    try {
      await api(`/api/batches/${bid}/final-settings`, { method: 'PUT', body });
      if (reload) location.reload();
      return true;
    } catch (e) { toast(e.message, 'error'); return false; }
  }

  form.addEventListener('change', (e) => saveSettings(e.target.type === 'checkbox'));
  form.label.addEventListener('input', () => {
    labelOverridden = true;
    form.dataset.labelOverridden = 'yes';
    clearTimeout(t);
    t = setTimeout(() => saveSettings(false), 600);
  });

  async function changeDismissal(tid, dismiss) {
    let ids = JSON.parse(app.dataset.dismissed || '[]');
    ids = dismiss ? [...new Set([...ids, tid])] : ids.filter(x => x !== tid);
    try {
      await api(`/api/batches/${bid}/final-settings`,
        { method: 'PUT', body: { dismissed_history_ids: ids } });
      location.reload();
    } catch (e) { toast(e.message, 'error'); }
  }
  for (const btn of document.querySelectorAll('[data-dismiss-history]')) {
    btn.addEventListener('click', () => changeDismissal(btn.dataset.dismissHistory, true));
  }
  for (const btn of document.querySelectorAll('[data-restore-history]')) {
    btn.addEventListener('click', () => changeDismissal(btn.dataset.restoreHistory, false));
  }

  document.getElementById('backBtn').addEventListener('click', async () => {
    const d = await api(`/api/batches/${bid}/reopen`, { method: 'POST' }); location.href = d.redirect; });
  const up = document.getElementById('uploadBtn');
  up.addEventListener('click', async () => {
    if (!confirm(`Upload ${app.dataset.groups} transactions (${app.dataset.entries} entries) to Firefly III now?`)) return;
    clearTimeout(t);
    if (!await saveSettings(false)) return;              // persist any typed override first
    up.disabled = true; up.textContent = 'Uploading…';
    try { const d = await api(`/api/batches/${bid}/upload`, { method: 'POST', body: { confirm: true } }); location.href = d.redirect; }
    catch (e) { toast(e.message, 'error'); up.textContent = 'Upload failed — reload this page to see the state'; }
  });
})();
