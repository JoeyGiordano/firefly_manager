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
      allow_warnings: form.allow_warnings.checked, include_unreviewed: form.include_unreviewed.checked };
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
