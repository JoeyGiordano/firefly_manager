(async function () {
  const bid = document.getElementById('app').dataset.batchId;
  const rows = document.getElementById('fileRows');
  const panel = document.getElementById('filesPanel');
  const errors = document.getElementById('errors');
  const prepare = document.getElementById('prepare');
  const hint = document.getElementById('prepareHint');
  const ignoreHistory = document.getElementById('ignoreHistory');
  let sources = [], files = [];

  async function loadSetting() {
    try {
      const d = await api(`/api/batches/${bid}/final-settings`);
      ignoreHistory.checked = !!d.settings.ignore_import_history;
    } catch (e) { toast(e.message, 'error'); }
  }
  ignoreHistory.addEventListener('change', async () => {
    try {
      await api(`/api/batches/${bid}/final-settings`,
        { method: 'PUT', body: { ignore_import_history: ignoreHistory.checked } });
      toast(ignoreHistory.checked ? 'Local history will be ignored for this batch.' : 'Local history will be checked.');
    } catch (e) { toast(e.message, 'error'); ignoreHistory.checked = !ignoreHistory.checked; }
  });

  function render() {
    rows.replaceChildren();
    panel.classList.toggle('hidden', files.length === 0);
    for (const f of files) {
      const select = h('select', { 'aria-label': 'Import source for ' + f.name,
        onchange: async (e) => {
          try { await api(`/api/batches/${bid}/files/${f.id}/source`, { method: 'PUT', body: { source_key: e.target.value } });
                f.source_key = e.target.value || null; }
          catch (err) { toast(err.message, 'error'); e.target.value = f.source_key || ''; }
          update();
        } },
        h('option', { value: '' }, 'Choose a source…'),
        sources.map(s => h('option', { value: s.key, selected: s.key === f.source_key },
          s.label + (s.verified_sample ? '' : ' ⚠'))));
      const detected = f.detected_sources.length
        ? h('div', { class: 'muted' }, 'Looks like: ' + f.detected_sources.map(k => (sources.find(s => s.key === k) || {}).label || k).join(' or '))
        : h('div', { class: 'pill error' }, 'Headers match none of the enabled sources');
      rows.append(h('tr', {},
        h('td', {}, f.name, h('div', { class: 'muted' }, (f.size / 1024).toFixed(1) + ' KB'), detected),
        h('td', {}, select),
        h('td', {}, h('button', { class: 'btn', onclick: async () => {
          await api(`/api/batches/${bid}/files/${f.id}`, { method: 'DELETE' }); await load(); } }, 'Remove'))));
    }
    update();
  }
  function update() {
    const ready = files.length > 0 && files.every(f => f.source_key);
    prepare.disabled = !ready;
    hint.textContent = !files.length ? 'Add at least one file.' : ready ? '' : 'Choose a source for every file.';
  }
  async function load() {
    const d = await api(`/api/batches/${bid}/files`);
    files = d.files; sources = d.sources; render();
  }
  async function add(fileList) {
    errors.replaceChildren();
    const fd = new FormData();
    for (const f of fileList) fd.append('files', f);
    try {
      const d = await api(`/api/batches/${bid}/files`, { method: 'POST', form: fd });
      for (const r of d.results) {
        if (!r.ok) errors.append(h('div', { class: 'notice error' }, `${r.name}: ${r.error}`));
        for (const w of (r.warnings || [])) errors.append(h('div', { class: 'notice warn' }, `${r.name}: ${w}`));
      }
      files = d.files; render();
    } catch (e) { errors.append(h('div', { class: 'notice error' }, e.message)); }
  }
  document.getElementById('picker').addEventListener('change', (e) => { add(e.target.files); e.target.value = ''; });
  const drop = document.getElementById('drop');
  drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (e) => { e.preventDefault(); drop.classList.remove('over'); add(e.dataTransfer.files); });
  prepare.addEventListener('click', async () => {
    prepare.disabled = true; hint.textContent = 'Reading files and loading Firefly data…';
    try { const d = await api(`/api/batches/${bid}/prepare`, { method: 'POST' }); location.href = d.redirect; }
    catch (e) { errors.replaceChildren(h('div', { class: 'notice error' }, e.message)); hint.textContent = ''; update(); }
  });
  await load();
  await loadSetting();
})();
