/* Review workspace: left table, right editor, draggable divider, keyboard-first.
   Edits autosave per field (debounced) via PATCH; the server re-validates and replies
   with the updated transaction. All text is inserted with textContent (never innerHTML). */
(async function () {
  const bid = document.getElementById('workspace').dataset.batchId;
  const $ = (id) => document.getElementById(id);
  const isMac = /Mac/i.test(navigator.platform);
  const cfg = await api('/api/config');

  let txns = [], meta = {}, notes = [];
  let selectedId = null, view = [];
  let filter = 'all', query = '', sort = { key: null, dir: 1 }, showSrc = false;
  const pending = {};            // txnId -> {changes, soft}
  let timer = null, chain = Promise.resolve();
  const rowEls = new Map();

  const cur = () => txns.find(t => t.id === selectedId);
  const replaceTxn = (nt) => { const i = txns.findIndex(t => t.id === nt.id); if (i >= 0) txns[i] = nt; return nt; };
  const hasPending = () => Object.keys(pending).length > 0;

  // ── loading ──────────────────────────────────────────────────────────────
  async function load() {
    const d = await api(`/api/batches/${bid}/transactions`);
    txns = d.transactions; meta = d.meta; notes = d.notes;
    $('notes').replaceChildren(...notes.slice(0, 6).map(n => h('div', { class: 'notice info' }, n)),
      notes.length > 6 ? h('div', { class: 'notice info' }, `…and ${notes.length - 6} more notes (shown on the finalize page).`) : null);
  }

  // ── progress ─────────────────────────────────────────────────────────────
  function renderProgress() {
    const live = txns.filter(t => !t.excluded);
    const reviewed = live.filter(t => t.reviewed).length;
    const warn = live.filter(t => t.levels.warning > 0).length;
    const err = live.filter(t => t.levels.error > 0).length;
    const idx = txns.findIndex(t => t.id === selectedId) + 1;
    const p = $('progress');
    p.replaceChildren(
      h('span', {}, 'Transaction ', h('b', {}, idx), ' of ', h('b', {}, txns.length)),
      h('span', {}, 'Reviewed: ', h('b', {}, reviewed)),
      h('span', {}, 'Needs review: ', h('b', {}, live.length - reviewed)),
      h('span', { class: warn ? 'warn' : '' }, 'Warnings: ', h('b', {}, warn)),
      h('span', { class: err ? 'bad' : '' }, 'Errors: ', h('b', {}, err)),
      txns.length - live.length ? h('span', {}, 'Excluded: ', h('b', {}, txns.length - live.length)) : null);
  }

  // ── table ────────────────────────────────────────────────────────────────
  function columns() {
    const cols = cfg.columns.map(c => ({ ...c }));
    if (showSrc) {
      const keys = [];
      txns.forEach(t => Object.keys(t.source_row).forEach(k => { if (!keys.includes(k)) keys.push(k); }));
      keys.forEach(k => cols.push({ key: 'src:' + k, label: k, type: 'text', width: 140 }));
    }
    return cols;
  }
  function icons(t, which) {
    const I = cfg.icons, out = [];
    const add = (cls, title) => out.push(h('span', { class: 'ico ' + cls, title }, I[cls] || ''));
    if (which === 'status') {
      if (t.excluded) add('excluded', 'Excluded from upload');
      else if (t.levels.error) add('error', 'Has blocking errors');
      else if (t.levels.warning) add('warning', 'Has warnings');
      else if (t.reviewed) add('reviewed', 'Reviewed');
      if (t.locked) add('locked', 'Submitted — locked');
    } else {
      if (t.duplicate) add('duplicate', 'Possible duplicate');
      if (t.transfer_match) add('transfer_match', 'Possible transfer match');
      if (t.splits.length) add('split', 'Split');
      if (t.reimbursement) add('reimbursement', 'Reimbursement');
    }
    return out;
  }
  function cell(t, c) {
    const td = h('td', { title: '' });
    if (c.type === 'status') td.append(...icons(t, 'status'));
    else if (c.type === 'flags') td.append(...icons(t, 'flags'));
    else {
      let v = c.key.startsWith('src:') ? (t.source_row[c.key.slice(4)] ?? '') : t[c.key];
      if (c.type === 'money') { td.className = 'money ' + (String(t.amount).startsWith('-') ? 'neg' : 'pos'); v = fmtMoney(t.amount_display); }
      td.textContent = v ?? '';
      td.title = String(v ?? '');
    }
    return td;
  }
  function renderHead() {
    const cols = columns();
    $('cols').replaceChildren(...cols.map(c => h('col', {})));
    [...$('cols').children].forEach((el, i) => { el.style.width = cols[i].width + 'px'; });
    $('txns').style.width = cols.reduce((a, c) => a + c.width, 0) + 'px';
    $('thead').replaceChildren(...cols.map(c => h('th', {
      class: (sort.key === c.key ? 'sorted ' + (sort.dir < 0 ? 'desc' : '') : ''),
      onclick: () => { if (c.type === 'status' || c.type === 'flags') return;
        sort = sort.key === c.key ? { key: c.key, dir: -sort.dir } : { key: c.key, dir: 1 }; renderHead(); renderBody(); } }, c.label)));
  }
  function matches(t) {
    const f = filter;
    if (f === 'unreviewed' && (t.reviewed || t.excluded)) return false;
    if (f === 'warnings' && !(t.levels.warning && !t.excluded)) return false;
    if (f === 'errors' && !(t.levels.error && !t.excluded)) return false;
    if (f === 'duplicates' && !t.duplicate) return false;
    if (f === 'splits' && !t.splits.length) return false;
    if (f === 'reimbursement' && !t.reimbursement) return false;
    if (f === 'excluded' && !t.excluded) return false;
    if (query) {
      const hay = [t.description, t.merchant, t.amount_display, t.category, t.account, t.counterparty, t.notes].join(' ').toLowerCase();
      if (!hay.includes(query)) return false;
    }
    return true;
  }
  function sortVal(t, key) {
    const v = key.startsWith('src:') ? t.source_row[key.slice(4)] : key === 'amount' ? parseFloat(t.amount) : t[key];
    return v ?? '';
  }
  function renderRow(t) {
    const cols = columns();
    const tr = h('tr', { dataset: { id: t.id }, tabindex: '-1',
      class: [t.id === selectedId ? 'sel' : '', t.reviewed ? 'reviewed' : '', t.excluded ? 'excluded' : ''].join(' ').trim(),
      onclick: () => select(t.id, { focus: true }) }, cols.map(c => cell(t, c)));
    return tr;
  }
  function renderBody() {
    view = txns.filter(matches);
    if (sort.key) view.sort((a, b) => {
      const x = sortVal(a, sort.key), y = sortVal(b, sort.key);
      return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true })) * sort.dir;
    });
    rowEls.clear();
    const frag = document.createDocumentFragment();
    for (const t of view) { const tr = renderRow(t); rowEls.set(t.id, tr); frag.append(tr); }
    $('tbody').replaceChildren(frag);
  }
  function updateRow(t) {
    const old = rowEls.get(t.id);
    if (!old) return;
    const fresh = renderRow(t);
    old.replaceWith(fresh); rowEls.set(t.id, fresh);
  }

  // ── selection / navigation ───────────────────────────────────────────────
  async function select(id, { focus = false, fieldToFocus } = {}) {
    if (id === selectedId && !focus) return;
    await flush();
    const prev = rowEls.get(selectedId); if (prev) prev.classList.remove('sel');
    selectedId = id;
    const row = rowEls.get(id);
    if (row) { row.classList.add('sel'); row.scrollIntoView({ block: 'nearest' }); }
    renderEditor(); renderProgress();
    if (focus) focusField(fieldToFocus || cfg.focus_field);
  }
  function move(delta, opts = {}) {
    const i = view.findIndex(t => t.id === selectedId);
    const j = i < 0 ? 0 : i + delta;
    if (j < 0 || j >= view.length) { toast(j < 0 ? 'Start of list' : 'End of list'); return Promise.resolve(); }
    return select(view[j].id, opts);
  }
  function focusField(name) {
    const el = $('editor').querySelector(`[data-field="${name}"]`) || $('editor').querySelector('input,select,textarea');
    if (el) el.focus();
  }

  // ── saving ───────────────────────────────────────────────────────────────
  function queue(name, value, soft) {
    const id = selectedId;
    const p = pending[id] || { changes: {}, soft: true };
    p.changes[name] = value; p.soft = p.soft && !!soft;
    pending[id] = p;
    clearTimeout(timer);
    timer = setTimeout(flush, cfg.debounce_ms);
  }
  function flush() {
    clearTimeout(timer);
    for (const [id, p] of Object.entries(pending)) {
      delete pending[id];
      chain = chain.then(() => send(id, p));
    }
    return chain;
  }
  async function send(id, p) {
    try {
      const d = await api(`/api/batches/${bid}/transactions/${id}`, { method: 'PATCH', body: { changes: p.changes } });
      const t = replaceTxn(d.transaction);
      updateRow(t);
      if (id === selectedId && !hasPendingFor(id)) { p.soft ? refreshStatus(t) : renderEditor({ restoreFocus: true }); }
      renderProgress();
      if (filter !== 'all') { /* keep row visible until the next filter change */ }
    } catch (e) {
      toast(e.message, 'error');
      await load(); renderBody(); if (selectedId) renderEditor(); renderProgress();
    }
  }
  const hasPendingFor = (id) => !!pending[id];
  async function toggle(name) {
    const t = cur(); if (!t || t.locked) return;
    await flush(); queue(name, !t[name], false); await flush();
  }
  async function setReviewed(v) { const t = cur(); if (!t || t.locked) return; await flush(); queue('reviewed', v, false); await flush(); }

  // ── editor ───────────────────────────────────────────────────────────────
  const TEXTLIKE = new Set(['description', 'notes', 'counterparty', 'date', 'posted_date', 'amount',
    'time', 'currency', 'external_id', 'merchant', 'source_type', 'source_category',
    'source_subcategory', 'source_key', 'filename', 'row_number', 'seq', 'imported_at', 'fingerprint',
    ...(cfg.editor_json_fields || [])]);
  const JSON_FIELDS = new Set(cfg.editor_json_fields || []);
  const getField = (t, name) => name.includes('.')
    ? name.split('.').reduce((o, k) => o == null ? undefined : o[k], t) : t[name];
  const opts = (items, blank) => [blank !== undefined ? h('option', { value: '' }, blank) : null,
    ...items.map(i => h('option', { value: i.value }, i.label))];
  const origin = (t, f) => t.field_origin[f] === 'suggested' && !t.reviewed;
  const hasErr = (t, f) => t.messages_all.some(m => m.level === 'error' && (m.field === f || (f === 'splits' && (m.field || '').startsWith('splits'))));

  function fld(t, name, label, control, extra = {}) {
    return h('div', { class: ['fld', origin(t, name) ? 'suggested' : '', hasErr(t, name) ? 'err' : '', extra.full ? 'full' : ''].join(' '), dataset: { name } },
      h('label', {}, label, origin(t, name) ? h('span', { class: 'chip-s' }, 'suggested') : null), control);
  }
  function textInput(t, name, type = 'text', soft = true) {
    const value = name === 'amount' ? t.amount_display : (getField(t, name) ?? '');
    const el = h('input', { type: type === 'amount' ? 'text' : type, value, disabled: t.locked, dataset: { field: name },
      inputmode: type === 'amount' ? 'decimal' : null, autocomplete: 'off',
      oninput: (e) => queue(name, e.target.value, true), onchange: (e) => { queue(name, e.target.value, true); flush(); } });
    return el;
  }
  function jsonInput(t, name) {
    const el = h('textarea', { class: 'json', rows: 4, spellcheck: 'false', disabled: t.locked,
      dataset: { field: name },
      onchange: (e) => {
        try { const v = JSON.parse(e.target.value); queue(name, v, false); flush(); }
        catch (err) { toast(`${name} must be valid JSON.`, 'error'); e.target.value = JSON.stringify(getField(t, name) ?? {}, null, 2); }
      } });
    el.value = JSON.stringify(getField(t, name) ?? {}, null, 2);
    return el;
  }

  function selectInput(t, name, items, blank) {
    const el = h('select', { disabled: t.locked, dataset: { field: name },
      onchange: (e) => { queue(name, e.target.value, false); flush(); } }, opts(items, blank));
    el.value = t[name] || '';
    return el;
  }
  const acctItems = () => meta.accounts.map(a => ({ value: a.id, label: a.name }));
  const nameItems = (arr) => arr.map(a => ({ value: a.name, label: a.name }));

  function tagsControl(t, getTags, setTags, field) {
    const box = h('div', { class: 'tags-box' });
    const input = h('input', { type: 'text', list: 'tagList', placeholder: 'Add tag…', disabled: t.locked, dataset: field ? { field } : {} });
    const draw = () => {
      box.replaceChildren(...getTags().map(tag => h('span', { class: 'tag' }, tag,
        h('button', { type: 'button', 'aria-label': 'Remove tag ' + tag, disabled: t.locked, onclick: () => { setTags(getTags().filter(x => x !== tag)); draw(); } }, '×'))), input);
    };
    const add = () => { const v = input.value.trim().replace(/,$/, ''); input.value = ''; if (v && !getTags().includes(v)) { setTags([...getTags(), v]); draw(); input.focus(); } };
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); add(); }
      else if (e.key === 'Backspace' && !input.value && getTags().length) { setTags(getTags().slice(0, -1)); draw(); input.focus(); }
    });
    input.addEventListener('change', add);
    draw();
    return box;
  }

  function splitEditor(t) {
    const sec = h('details', { class: 'section', dataset: { name: 'splits' } },
      h('summary', {}, (cfg.editor_labels || {}).splits || 'Split lines'));
    if (!t.splits.length) {
      sec.append(h('p', { class: 'muted' }, 'Not split. Splitting divides this one bank transaction across several categories.'),
        h('button', { class: 'btn', type: 'button', disabled: t.locked, dataset: { field: 'add_split' }, onclick: addSplit }, 'Split this transaction'));
      return sec;
    }
    const total = Math.abs(parseFloat(t.amount) || 0);
    t.splits.forEach((s, i) => {
      const upd = (field, val, soft = true) => { const c = cur(); c.splits[i][field] = val; queue('splits', c.splits, soft); };
      sec.append(h('div', { class: 'split-line' },
        h('input', { type: 'text', inputmode: 'decimal', value: s.amount, 'aria-label': `Split ${i + 1} amount`, disabled: t.locked,
          dataset: { field: 'split_amount_' + i }, oninput: (e) => upd('amount', e.target.value) }),
        h('input', { type: 'text', value: s.description, placeholder: 'Description (defaults to main)', 'aria-label': `Split ${i + 1} description`, disabled: t.locked,
          oninput: (e) => upd('description', e.target.value) }),
        (() => { const el = h('select', { 'aria-label': `Split ${i + 1} category`, disabled: t.locked, onchange: (e) => { upd('category', e.target.value, false); flush(); } },
            opts(nameItems(meta.categories), 'Category…')); el.value = s.category; return el; })(),
        h('input', { type: 'text', value: s.tags.join(', '), list: 'tagList', placeholder: 'Tags (comma separated)', 'aria-label': `Split ${i + 1} tags`, disabled: t.locked,
          oninput: (e) => upd('tags', e.target.value.split(',').map(x => x.trim()).filter(Boolean)) }),
        h('button', { class: 'btn', type: 'button', title: 'Remove this line', disabled: t.locked,
          onclick: () => { const c = cur(); c.splits.splice(i, 1); queue('splits', c.splits, false); flush(); } }, '×'),
        h('div', { class: 'sub' },
          t.txn_type === 'expense' ? (() => { const el = h('select', { 'aria-label': `Split ${i + 1} budget`, disabled: t.locked, onchange: (e) => { upd('budget', e.target.value, false); flush(); } },
            opts(nameItems(meta.budgets), 'Budget…')); el.value = s.budget; return el; })() : h('span', {}),
          h('input', { type: 'text', value: s.notes, placeholder: 'Notes', 'aria-label': `Split ${i + 1} notes`, disabled: t.locked, oninput: (e) => upd('notes', e.target.value) }))));
    });
    sec.append(h('div', { class: 'ed-actions' },
      h('button', { class: 'btn', type: 'button', disabled: t.locked || t.splits.length >= cfg.max_split_lines, onclick: addSplit }, 'Add line'),
      h('button', { class: 'btn', type: 'button', disabled: t.locked, onclick: () => { const c = cur(); queue('splits', [], false); flush(); } }, 'Remove split'),
      h('span', { class: 'split-state', dataset: { role: 'splitstate' } })));
    return sec;
  }
  function addSplit() {
    const t = cur(); if (!t || t.locked) return;
    const s = t.splits.slice();
    if (!s.length) {
      const base = { amount: '', description: '', category: t.category, budget: t.budget, bill: t.bill, tags: t.tags.slice(), notes: '' };
      s.push({ ...base, amount: String(Math.abs(parseFloat(t.amount) || 0).toFixed(2)) }, { ...base, category: '', tags: [], budget: '' });
    } else if (s.length < cfg.max_split_lines) {
      s.push({ amount: '', description: '', category: '', budget: '', bill: '', tags: [], notes: '' });
    }
    t.splits = s; queue('splits', s, false); flush().then(() => focusField('split_amount_' + (s.length - 1)));
  }

  function messagesBox(t) {
    const box = h('div', { class: 'msgs', dataset: { role: 'msgs' } });
    const order = { error: 0, warning: 1, info: 2 };
    [...t.messages_all].sort((a, b) => order[a.level] - order[b.level]).forEach(m => box.append(h('div', { class: 'msg ' + m.level }, m.text)));
    return box;
  }
  function sourcePanel(t) {
    const grid = h('div', { class: 'form-grid' });
    Object.entries(t.source_row || {}).forEach(([k]) =>
      grid.append(fld(t, 'source_row.' + k, k, textInput(t, 'source_row.' + k))));
    Object.entries(t.source_extra || {}).forEach(([k]) =>
      grid.append(fld(t, 'source_extra.' + k, 'app: ' + k, textInput(t, 'source_extra.' + k))));
    return h('details', { class: 'section', id: 'srcDetails', dataset: { name: 'source' } },
      h('summary', {}, 'Original source data (editable)'), grid);
  }

  function detailsPanel(name, summary, kids) {
    return h('details', { class: 'section', dataset: { name } }, h('summary', {}, summary), ...kids.filter(Boolean));
  }

  function buildEditor(t) {
    const frag = [];
    const primary = new Set(cfg.editor_fields || []);
    const labels = cfg.editor_labels || {};
    const labelFor = (name) => labels[name] || name;
    const primaryGrid = h('div', { class: 'form-grid' });
    const fireflyGrid = h('div', { class: 'form-grid' });
    const sourceGrid = h('div', { class: 'form-grid' });
    const importerJson = h('div', { class: 'form-grid' });
    const place = (name, control, full = false, bucket = fireflyGrid) =>
      (primary.has(name) ? primaryGrid : bucket).append(fld(t, name, labelFor(name), control, { full }));

    frag.push(h('div', { class: 'ed-head' }, h('h2', {}, t.generated ? 'Generated transfer' : 'Transaction')));
    if (t.locked) frag.push(h('div', { class: 'notice warn' }, 'Already submitted to Firefly (or in flight). This transaction is locked.'));
    frag.push(messagesBox(t));

    place('txn_type', selectInput(t, 'txn_type', cfg.types.map(x => ({ value: x, label: x[0].toUpperCase() + x.slice(1) })), ''));
    place('amount', textInput(t, 'amount', 'amount'));
    place('date', textInput(t, 'date', 'date'));
    place('description', textInput(t, 'description'), true);
    place('category', selectInput(t, 'category', nameItems(meta.categories), 'None'));

    place('posted_date', textInput(t, 'posted_date', 'date'));
    place('time', textInput(t, 'time'));
    place('account_id', selectInput(t, 'account_id', acctItems(), 'Choose account…'));
    place('counterparty', textInput(t, 'counterparty'));
    place('other_account_id', selectInput(t, 'other_account_id', acctItems(), 'None'));
    place('external_id', textInput(t, 'external_id'));
    place('currency', textInput(t, 'currency'));
    place('budget', selectInput(t, 'budget', nameItems(meta.budgets), 'None'));
    place('bill', selectInput(t, 'bill', nameItems(meta.bills), 'None'));
    let tagState = t.tags.slice();
    place('tags', tagsControl(t, () => tagState, (v) => { tagState = v; queue('tags', v, true); flush(); }, 'tags'), true);
    place('notes', (() => { const el = h('textarea', { disabled: t.locked, dataset: { field: 'notes' }, oninput: (e) => queue('notes', e.target.value, true), onchange: flush }); el.value = t.notes || ''; return el; })(), true);

    ['merchant', 'source_type', 'source_category', 'source_subcategory', 'source_key', 'filename',
      'imported_at', 'fingerprint'].forEach(name => place(name, textInput(t, name), false, sourceGrid));
    ['row_number', 'seq'].forEach(name => place(name, textInput(t, name, 'number'), false, sourceGrid));
    (cfg.editor_json_fields || []).forEach(name =>
      importerJson.append(fld(t, name, labelFor(name), jsonInput(t, name), { full: true })));

    const check = (name) => h('label', {}, h('input', { type: 'checkbox', checked: !!t[name], disabled: t.locked,
      dataset: { field: name }, onchange: (e) => { queue(name, e.target.checked, false); flush(); } }), labelFor(name));
    const primaryChecks = h('div', { class: 'section checks' });
    const moreChecks = h('div', { class: 'section checks' });
    const importerChecks = h('div', { class: 'section checks' }, check('generated'));
    ['reviewed', 'reimbursement', 'excluded'].forEach(name =>
      (primary.has(name) ? primaryChecks : moreChecks).append(check(name)));

    frag.push(primaryGrid);
    if (primaryChecks.childElementCount) frag.push(primaryChecks);

    const direction = t.txn_type === 'transfer' ? h('div', { class: 'dir-line', dataset: { role: 'dir' } },
      h('b', {}, 'From'), t.transfer_from || '?', h('b', {}, '→ To'), t.transfer_to || '?',
      h('button', { class: 'btn', type: 'button', disabled: t.locked, onclick: () => toggle('flip_direction') }, 'Swap direction')) : null;
    frag.push(detailsPanel('firefly', 'More Firefly fields', [
      fireflyGrid.childElementCount ? fireflyGrid : null,
      moreChecks.childElementCount ? moreChecks : null,
      direction]));
    frag.push(detailsPanel('bank', 'Bank and import fields', [sourceGrid.childElementCount ? sourceGrid : null]));
    frag.push(detailsPanel('importer', 'Importer details (editable JSON)', [importerJson, importerChecks]));
    frag.push(splitEditor(t));
    frag.push(sourcePanel(t));
    frag.push(h('datalist', { id: 'tagList' }, meta.tags.map(x => h('option', { value: x.name }))));
    frag.push(h('div', { class: 'ed-actions' },
      h('button', { class: 'btn', type: 'button', onclick: () => move(-1, { focus: true }) }, 'Previous'),
      h('button', { class: 'btn primary', type: 'button', disabled: t.locked, onclick: async () => { await setReviewed(true); move(1, { focus: true }); } }, 'Mark reviewed & next'),
      h('button', { class: 'btn', type: 'button', onclick: () => move(1, { focus: true }) }, 'Next')));
    return frag;
  }

  function renderEditor({ restoreFocus = false } = {}) {
    const t = cur(); const ed = $('editor');
    if (!t) { ed.replaceChildren(h('p', { class: 'muted' }, 'No transactions match.')); return; }
    const active = restoreFocus && document.activeElement && ed.contains(document.activeElement) ? document.activeElement.dataset.field : null;
    const wasOpen = {};
    ed.querySelectorAll('details[data-name]').forEach(d => { wasOpen[d.dataset.name] = d.open; });
    ed.replaceChildren(...buildEditor(t));
    ed.querySelectorAll('details[data-name]').forEach(d => { if (wasOpen[d.dataset.name]) d.open = true; });
    refreshStatus(t);
    if (active) { const el = ed.querySelector(`[data-field="${active}"]`); if (el) el.focus(); }
  }
  /* Update messages/state without touching the inputs the person is typing in. */
  function refreshStatus(t) {
    const ed = $('editor');
    const box = ed.querySelector('[data-role="msgs"]'); if (box) box.replaceWith(messagesBox(t));
    ed.querySelectorAll('.fld[data-name]').forEach(el => {
      const n = el.dataset.name;
      el.classList.toggle('err', hasErr(t, n));
      el.classList.toggle('suggested', origin(t, n));
    });
    const sp = ed.querySelector('[data-role="splitstate"]');
    if (sp && t.split_summary) {
      const ok = t.split_summary.balanced;
      sp.className = 'split-state ' + (ok ? 'ok' : 'bad');
      sp.textContent = ok ? 'Balanced' : `Remaining: ${t.split_summary.remaining}`;
    }
    ed.querySelectorAll('[data-field]').forEach(el => {
      if (el === document.activeElement) return;
      const f = el.dataset.field;
      if (el.type === 'checkbox') el.checked = !!t[f];
      else if (f === 'amount') el.value = t.amount_display;
      else if (JSON_FIELDS.has(f)) el.value = JSON.stringify(getField(t, f) ?? {}, null, 2);
      else if (TEXTLIKE.has(f) || el.tagName === 'SELECT') { if (f in t) el.value = t[f] ?? ''; }
    });
  }

  // ── keyboard ─────────────────────────────────────────────────────────────
  function comboMatches(e, combo) {
    const parts = combo.split('+'), key = parts.pop();
    const want = { alt: false, shift: false, ctrl: false, meta: false };
    for (const p of parts) {
      if (p === 'Mod') { if (isMac) want.meta = true; else want.ctrl = true; }
      else if (p === 'Alt') want.alt = true; else if (p === 'Shift') want.shift = true;
      else if (p === 'Ctrl' || p === 'Control') want.ctrl = true; else if (p === 'Meta' || p === 'Cmd') want.meta = true;
    }
    return e.altKey === want.alt && e.shiftKey === want.shift && e.ctrlKey === want.ctrl && e.metaKey === want.meta && (e.code === key || e.key === key);
  }
  const actions = {
    next: () => move(1, { focus: false }), previous: () => move(-1, { focus: false }),
    reviewed_next: async () => { await setReviewed(true); await move(1, { focus: true }); },
    toggle_reviewed: () => setReviewed(!(cur() || {}).reviewed),
    toggle_reimbursement: () => toggle('reimbursement'), toggle_exclude: () => toggle('excluded'),
    add_split: addSplit,
    save: async () => { await flush(); toast('Saved'); },
    focus_table: () => $('tableWrap').focus(), focus_editor: () => focusField(cfg.focus_field),
    toggle_source: () => { const d = $('srcDetails'); if (d) { d.open = !d.open; if (d.open) d.scrollIntoView({ block: 'nearest' }); } },
    focus_search: () => $('search').focus(), help: () => toggleHelp(),
  };
  document.addEventListener('keydown', (e) => {
    const inField = ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName);
    if (e.key === 'Escape' && !$('help').classList.contains('hidden')) { toggleHelp(); return; }
    for (const [name, s] of Object.entries(cfg.shortcuts)) {
      const modified = /Alt|Mod|Ctrl|Control|Meta|Cmd/.test(s.combo);
      if (inField && !modified) continue;
      if (actions[name] && comboMatches(e, s.combo)) { e.preventDefault(); actions[name](); return; }
    }
  });
  $('tableWrap').addEventListener('keydown', (e) => {
    if (e.target !== $('tableWrap')) return;
    if (e.key === 'ArrowDown') { e.preventDefault(); move(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    else if (e.key === 'Home') { e.preventDefault(); if (view[0]) select(view[0].id); }
    else if (e.key === 'End') { e.preventDefault(); if (view.length) select(view[view.length - 1].id); }
    else if (e.key === 'Enter') { e.preventDefault(); focusField(cfg.focus_field); }
  });

  function prettyCombo(c) {
    return c.split('+').map(p => ({ Mod: isMac ? '⌘' : 'Ctrl', Alt: isMac ? '⌥' : 'Alt', Shift: '⇧', Control: 'Ctrl', Meta: '⌘' }[p] || p.replace(/^Key/, '').replace('Arrow', '').replace('Slash', '/'))).join(' ');
  }
  function toggleHelp() {
    const box = $('helpBox');
    if ($('help').classList.contains('hidden')) {
      box.replaceChildren(h('h2', {}, 'Keyboard shortcuts'),
        h('table', { class: 'plain' }, h('tbody', {}, Object.values(cfg.shortcuts).map(s => h('tr', {}, h('td', {}, h('kbd', {}, prettyCombo(s.combo))), h('td', {}, s.label))))),
        h('p', { class: 'muted' }, 'In the table, ↑ ↓ move between rows and Enter jumps to the editor. Press Esc to close.'),
        h('button', { class: 'btn', onclick: toggleHelp }, 'Close'));
      $('help').classList.remove('hidden');
    } else $('help').classList.add('hidden');
  }
  $('helpBtn').addEventListener('click', toggleHelp);

  // ── filters / search / source columns ────────────────────────────────────
  $('filter').replaceChildren(...cfg.filters.map(([v, l]) => h('option', { value: v }, l)));
  $('filter').addEventListener('change', (e) => { filter = e.target.value; renderBody(); });
  $('search').addEventListener('input', (e) => { query = e.target.value.trim().toLowerCase(); renderBody(); });
  $('srcCols').addEventListener('click', () => { showSrc = !showSrc; renderHead(); renderBody(); });

  // ── divider ──────────────────────────────────────────────────────────────
  const ws = $('workspace'), KEY = 'fm.leftPane';
  function setLeft(pct) {
    const w = ws.getBoundingClientRect().width;
    const min = (cfg.min_pane_px / w) * 100;
    pct = Math.max(min, Math.min(100 - min, pct));
    ws.style.setProperty('--left-pane', pct + '%'); ws.style.setProperty('--min-pane', cfg.min_pane_px + 'px');
    $('paneLeft').style.width = pct + '%';
    return pct;
  }
  let saved = cfg.remember_pane ? parseFloat(localStorage.getItem(KEY)) : NaN;
  setLeft(Number.isFinite(saved) ? saved : cfg.default_left_percent);
  const dv = $('divider');
  dv.addEventListener('mousedown', (e) => {
    e.preventDefault(); dv.classList.add('drag');
    const move = (ev) => { const r = ws.getBoundingClientRect(); const p = setLeft(((ev.clientX - r.left) / r.width) * 100); if (cfg.remember_pane) localStorage.setItem(KEY, p); };
    const up = () => { dv.classList.remove('drag'); document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); };
    document.addEventListener('mousemove', move); document.addEventListener('mouseup', up);
  });
  dv.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    const cur = parseFloat($('paneLeft').style.width) || cfg.default_left_percent;
    const p = setLeft(cur + (e.key === 'ArrowLeft' ? -2 : 2)); if (cfg.remember_pane) localStorage.setItem(KEY, p);
  });

  // ── complete ─────────────────────────────────────────────────────────────
  $('completeBtn').addEventListener('click', async () => {
    try { await flush(); const d = await api(`/api/batches/${bid}/complete`, { method: 'POST' }); location.href = d.redirect; }
    catch (e) { toast(e.message, 'error'); }
  });
  window.addEventListener('beforeunload', (e) => { if (hasPending()) { e.preventDefault(); e.returnValue = ''; } });

  // ── start ────────────────────────────────────────────────────────────────
  try { await load(); } catch (e) { $('editor').replaceChildren(h('div', { class: 'notice error' }, e.message)); return; }
  renderHead(); renderBody();
  const wanted = new URLSearchParams(location.search).get('t');
  const first = txns.find(t => t.id === wanted) || txns.find(t => !t.excluded && !t.reviewed) || txns[0];
  if (first) await select(first.id, { focus: false }); else renderEditor();
  renderProgress();
})();
