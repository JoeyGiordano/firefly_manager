/* Settings editor: every uppercase value from settings.py, backed by SQLite. */
(async function () {
  const list = document.getElementById('settingsList');
  const search = document.getElementById('settingSearch');
  const count = document.getElementById('settingCount');
  const historyStats = document.getElementById('historyStats');
  const historySource = document.getElementById('historySource');
  const historyBatch = document.getElementById('historyBatch');
  const historyResult = document.getElementById('historyResult');
  let items = [];

  const preview = (v) => {
    const s = JSON.stringify(v);
    return s && s.length > 180 ? s.slice(0, 177) + '…' : (s || '');
  };

  function fieldFor(item) {
    if (item.kind === 'bool') {
      const box = h('input', { type: 'checkbox', checked: !!item.value });
      return { el: h('label', { class: 's-bool' }, box, 'enabled'), read: () => box.checked };
    }
    if (['list', 'dict', 'tuple'].includes(item.kind)) {
      const box = h('textarea', { spellcheck: 'false' }, JSON.stringify(item.value, null, 2));
      return { el: box, read: () => {
        try { return JSON.parse(box.value); } catch (e) { return box.value; }
      } };
    }
    const type = ['int', 'float'].includes(item.kind) ? 'number'
      : item.kind === 'date' ? 'date' : 'text';
    const attrs = { type, value: item.value == null ? '' : String(item.value) };
    if (type === 'number') attrs.step = item.kind === 'int' ? '1' : 'any';
    const box = h('input', attrs);
    return { el: box, read: () => box.value };
  }

  function settingRow(item) {
    const f = fieldFor(item);
    const meta = h('div', { class: 's-meta' },
      `${item.kind}`,
      item.overridden ? ' · overridden' : ' · default',
      h('div', {}, 'Default: ', preview(item.default)));
    const info = h('div', {}, h('div', { class: 's-name' }, item.name), meta);
    const save = h('button', { class: 'btn', type: 'button' }, 'Save');
    const reset = h('button', { class: 'btn', type: 'button', disabled: !item.overridden }, 'Reset');
    save.addEventListener('click', async () => {
      save.disabled = true;
      try {
        const d = await api(`/api/settings/${encodeURIComponent(item.name)}`,
          { method: 'PUT', body: { value: f.read() } });
        Object.assign(item, { value: d.setting.value, overridden: true });
        toast(`Saved ${item.name}`);
        render();
      } catch (e) { toast(e.message, 'error'); save.disabled = false; }
    });
    reset.addEventListener('click', async () => {
      reset.disabled = true;
      try {
        const d = await api(`/api/settings/${encodeURIComponent(item.name)}`, { method: 'DELETE' });
        Object.assign(item, { value: d.setting.value, overridden: false });
        toast(`Reset ${item.name}`);
        render();
      } catch (e) { toast(e.message, 'error'); reset.disabled = false; }
    });
    const actions = h('div', { class: 's-actions' }, save, reset);
    return h('div', { class: 'setting-row' + (item.overridden ? ' changed' : '') },
      info, f.el, actions);
  }

  function render() {
    const openState = new Map([...list.querySelectorAll('details.settings-group')]
      .map(el => [el.dataset.section, el.open]));
    const q = search.value.trim().toLowerCase();
    const shown = items.filter(i => !q || i.name.toLowerCase().includes(q)
      || (i.section || '').toLowerCase().includes(q));
    const groups = new Map();
    for (const item of shown) {
      const key = `${item.section_num || 99}. ${item.section || 'Other'}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(item);
    }
    count.textContent = `${shown.length} of ${items.length} settings in ${groups.size} section(s)`;
    const nodes = [];
    for (const [key, rows] of groups) {
      const isOpen = q ? true : (openState.has(key) ? openState.get(key) : true);
      const attrs = { class: 'settings-group', dataset: { section: key } };
      if (isOpen) attrs.open = true;          // a false value would still set the attribute
      nodes.push(h('details', attrs,
        h('summary', {}, h('span', {}, key),
          h('span', { class: 'muted' }, `${rows.length} setting${rows.length === 1 ? '' : 's'}`)),
        h('div', { class: 'settings-group-body' }, rows.map(settingRow))));
    }
    list.replaceChildren(...nodes);
  }

  async function loadHistory() {
    const d = await api('/api/history');
    historyStats.replaceChildren(
      h('div', { class: 'stat' }, h('b', {}, String(d.total)), 'history rows'),
      h('div', { class: 'stat' }, h('b', {}, String(d.active)), 'active'),
      h('div', { class: 'stat' }, h('b', {}, String(d.stale)), 'inactive / missing'));
    const current = historySource.value;
    const opts = [h('option', { value: '' }, 'All sources')];
    for (const key of Object.keys(d.sources || {}).sort()) {
      opts.push(h('option', { value: key }, `${key} (${d.sources[key]})`));
    }
    historySource.replaceChildren(...opts);
    historySource.value = current in (d.sources || {}) ? current : '';
  }

  function result(text, kind = '') {
    historyResult.replaceChildren(h('div', { class: 'notice ' + kind }, text));
  }

  document.getElementById('syncHistory').addEventListener('click', async (e) => {
    e.target.disabled = true;
    try {
      const d = await api('/api/history/sync', { method: 'POST' });
      if (!d.checked) {
        result('Nothing to check: no remembered or journaled uploads. Sync only verifies '
          + 'transactions this app uploaded; new uploads will be remembered.', 'warn');
      } else {
        result(`Checked ${d.checked}: ${d.present} still in Firefly, ${d.missing} missing, `
          + `${d.errors} error(s), ${d.skipped} skipped.`,
        d.errors ? 'warn' : 'ok');
      }
      await loadHistory();
    } catch (err) { result(err.message, 'error'); }
    e.target.disabled = false;
  });

  document.getElementById('clearHistory').addEventListener('click', async (e) => {
    const scope = historySource.value ? `source '${historySource.value}'` : 'ALL history';
    const removesImports = !historySource.value
      ? ' Completed imports and their local files will also be removed.'
      : '';
    if (!confirm(`Permanently clear ${scope}${historyBatch.value ? ` in batch ${historyBatch.value}` : ''}?`
      + removesImports)) return;
    e.target.disabled = true;
    try {
      const d = await api('/api/history/clear', { method: 'POST',
        body: { confirm: true, source_key: historySource.value, batch_id: historyBatch.value } });
      result(`Cleared ${d.removed} history row(s)`
        + `${d.batches ? ` and removed ${d.batches} completed import(s)` : ''}.`, 'ok');
      await loadHistory();
    } catch (err) { result(err.message, 'error'); }
    e.target.disabled = false;
  });

  document.getElementById('resetAllSettings').addEventListener('click', async (e) => {
    if (!confirm('Reset every saved setting override to the value in settings.py?')) return;
    e.target.disabled = true;
    try {
      const d = await api('/api/settings/reset', { method: 'POST', body: { confirm: true } });
      toast(`Reset ${d.removed} override(s)`);
      await load();
    } catch (err) { toast(err.message, 'error'); }
    e.target.disabled = false;
  });

  search.addEventListener('input', render);
  document.getElementById('expandSettings').addEventListener('click', () => {
    list.querySelectorAll('details.settings-group').forEach(el => { el.open = true; });
  });
  document.getElementById('collapseSettings').addEventListener('click', () => {
    list.querySelectorAll('details.settings-group').forEach(el => { el.open = false; });
  });

  async function load() {
    items = (await api('/api/settings')).settings;
    render();
    await loadHistory();
  }
  await load();
})();
