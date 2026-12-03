/* Review workspace: left table, right fast-review pane.
   Enter commits and jumps to Mark reviewed & next; Shift+Enter moves to the next field.
   All text is inserted with textContent (never innerHTML). */
(async function () {
  const bid = document.getElementById('workspace').dataset.batchId;
  const $ = (id) => document.getElementById(id);
  const isMac = /Mac/i.test(navigator.platform);
  const cfg = await api('/api/config');

  let txns = [], meta = {}, notes = [];
  let selectedId = null, view = [];
  let filter = 'all', query = '', sort = { key: null, dir: 1 };
  const pending = {};                       // txnId -> {changes, soft, create}
  let timer = null, chain = Promise.resolve();
  const rowEls = new Map();
  const allowNew = {
    category: localStorage.getItem('fm.allowNewCategory') ?? String(!!cfg.allow_new_category),
    tag: localStorage.getItem('fm.allowNewTag') ?? String(!!cfg.allow_new_tag),
  };

  const cur = () => txns.find(t => t.id === selectedId);
  const replaceTxn = (nt) => { const i = txns.findIndex(t => t.id === nt.id); if (i >= 0) txns[i] = nt; return nt; };
  const hasPending = () => Object.keys(pending).length > 0;
  const bool = (v) => String(v) === 'true';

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
    $('progress').replaceChildren(
      h('span', {}, 'Transaction ', h('b', {}, idx), ' of ', h('b', {}, txns.length)),
      h('span', {}, 'Reviewed: ', h('b', {}, reviewed)),
      h('span', {}, 'Needs review: ', h('b', {}, live.length - reviewed)),
      h('span', { class: warn ? 'warn' : '' }, 'Warnings: ', h('b', {}, warn)),
      h('span', { class: err ? 'bad' : '' }, 'Errors: ', h('b', {}, err)),
      txns.length - live.length ? h('span', {}, 'Excluded: ', h('b', {}, txns.length - live.length)) : null);
  }

  // ── left table ───────────────────────────────────────────────────────────
  function columns() {
    const cols = cfg.columns.map(c => ({ ...c }));
    if (showSrc) {
      const keys = [];
      txns.forEach(t => Object.keys(t.source_row || {}).forEach(k => { if (!keys.includes(k)) keys.push(k); }));
      keys.forEach(k => cols.push({ key: 'src:' + k, label: k, type: 'text', width: 140 }));
    }
    return cols;
  }
  let showSrc = false;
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
    return h('tr', { dataset: { id: t.id }, tabindex: '-1',
      class: [t.id === selectedId ? 'sel' : '', t.reviewed ? 'reviewed' : '', t.excluded ? 'excluded' : ''].join(' ').trim(),
      onclick: () => select(t.id, { focus: true }) }, columns().map(c => cell(t, c)));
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
    const el = $('editor').querySelector(`[data-field="${name}"]`) || $('editor').querySelector('[data-flow]');
    if (el) el.focus();
  }

  // ── saving ───────────────────────────────────────────────────────────────
  function queue(name, value, soft, createFlag) {
    const id = selectedId;
    const p = pending[id] || { changes: {}, soft: true, create: {} };
    p.changes[name] = value; p.soft = p.soft && !!soft;
    if (createFlag) p.create[createFlag] = true;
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
    const body = { changes: p.changes };
    if (p.create.allow_new_categories) body.allow_new_categories = true;
    if (p.create.allow_new_tags) body.allow_new_tags = true;
    try {
      const d = await api(`/api/batches/${bid}/transactions/${id}`, { method: 'PATCH', body });
      const t = replaceTxn(d.transaction);
      if (d.meta) meta = d.meta;
      updateRow(t);
      if (id === selectedId && !pending[id]) {
        if (p.soft) refreshStatus(t);
        else renderEditor({ restoreFocus: true });
      }
      renderProgress();
    } catch (e) {
      toast(e.message, 'error');
      await load(); renderBody(); if (selectedId) renderEditor(); renderProgress();
    }
  }
  async function toggle(name) {
    const t = cur(); if (!t || t.locked) return;
    await flush(); queue(name, !t[name], false); await flush();
  }
  async function setReviewed(v) { const t = cur(); if (!t || t.locked) return; await flush(); queue('reviewed', v, false); await flush(); }

  // ── fast editor ──────────────────────────────────────────────────────────
  const hasErr = (t, f) => t.messages_all.some(m => m.level === 'error' && (m.field === f || (f === 'splits' && (m.field || '').startsWith('splits'))));
  const opts = (items, blank) => [blank !== undefined ? h('option', { value: '' }, blank) : null,
    ...items.map(i => h('option', { value: i.value }, i.label))];
  const acctItems = () => (meta.accounts || []).map(a => ({ value: a.id, label: a.name }));

  function fact(label, value, cls = '') {
    return h('div', { class: 'fact ' + cls }, h('span', { class: 'fact-label' }, label),
      h('div', { class: 'fact-value' }, value ?? ''));
  }
  function field(label, control, name) {
    return h('div', { class: 'fld', dataset: { name } },
      h('label', {}, label, h('span', { class: 'hint' }, cfg.field_hint)), control);
  }
  function allowBox(key, text, initial) {
    return h('label', { class: 'allow', title: 'Allow creating a new value by typing it and pressing Enter' },
      h('input', { type: 'checkbox', checked: bool(initial), onchange: (e) => {
        allowNew[key] = String(e.target.checked); localStorage.setItem('fm.allowNew' + (key === 'category' ? 'Category' : 'Tag'), allowNew[key]);
      } }), text);
  }
  function selectInput(t, name, items, blank) {
    const el = h('select', { disabled: t.locked, dataset: { field: name, flow: name },
      onchange: (e) => { queue(name, e.target.value, false); flush(); } }, opts(items, blank));
    el.value = t[name] || '';
    return el;
  }

  function attachSuggest(input, itemList, onPick) {
    const menu = h('div', { class: 'suggest-list hidden', role: 'listbox' });
    const wrap = h('div', { class: 'suggest-wrap' }, input, menu);
    let choices = [], active = -1;
    const hide = () => { menu.classList.add('hidden'); active = -1; };
    const draw = () => {
      const q = input.value.trim().toLowerCase();
      choices = itemList().filter(x => !q || x.name.toLowerCase().includes(q)).slice(0, 8);
      if (!choices.length) { hide(); return; }
      menu.replaceChildren(...choices.map((item, i) => h('button', {
        type: 'button', class: 'suggestion' + (i === active ? ' active' : ''), role: 'option',
        'aria-selected': i === active ? 'true' : 'false',
        onmousedown: (e) => { e.preventDefault(); pick(i); } }, item.name)));
      menu.classList.remove('hidden');
    };
    const pick = (i) => {
      if (i < 0 || i >= choices.length) return;
      const value = choices[i].name;
      hide();
      onPick(value);
    };
    input.addEventListener('input', () => { active = -1; draw(); });
    input.addEventListener('focus', () => { active = -1; draw(); });
    input.addEventListener('blur', () => setTimeout(hide, 120));
    input.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        if (menu.classList.contains('hidden')) draw();
        if (menu.classList.contains('hidden')) return;
        e.preventDefault();
        active = e.key === 'ArrowDown' ? Math.min(active + 1, choices.length - 1)
          : Math.max(active - 1, 0);
        draw();
      } else if (e.key === 'Escape') hide();
      else if (e.key === 'Enter' && !e.shiftKey && active >= 0 && !menu.classList.contains('hidden')) {
        e.preventDefault();
        pick(active);
      }
    });
    return wrap;
  }

  function categoryEditor(value, onCommit, { disabled = false } = {}) {
    const input = h('input', { type: 'text', placeholder: 'Type or choose a category…',
      disabled, autocomplete: 'off' });
    input.value = value || '';
    const commit = () => {
      const raw = input.value.trim().replace(/\s+/g, ' ');
      const known = (meta.categories || []).find(c => c.name.toLowerCase() === raw.toLowerCase());
      const next = known ? known.name : raw;
      input.value = next;
      const flag = allowNew.category === 'true' && raw && !known ? 'allow_new_categories' : null;
      onCommit(next, flag);
    };
    input._fmCommit = commit;
    input.addEventListener('change', () => {
      if (input.dataset.skipChange) { delete input.dataset.skipChange; return; }
      commit();
    });
    const wrap = attachSuggest(input, () => meta.categories || [], name => {
      input.value = name;
      commit();
    });
    return { el: h('div', { class: 'combo' }, wrap, allowBox('category', 'Allow new', allowNew.category)),
      input, commit };
  }

  function tagsEditor(values, onChange, { disabled = false, ariaLabel = 'Tags' } = {}) {
    let tags = [...(values || [])];
    const box = h('div', { class: 'tags-box' });
    const chips = h('span', { class: 'tags-chips' });
    const input = h('input', { type: 'text', placeholder: 'Add tag…', disabled,
      autocomplete: 'off', 'aria-label': ariaLabel });
    const add = () => {
      const raw = input.value.trim().replace(/\s+/g, ' ').replace(/,$/, '');
      if (!raw) return;
      const known = (meta.tags || []).find(x => x.name.toLowerCase() === raw.toLowerCase());
      const tag = known ? known.name : raw;
      input.value = '';
      if (tags.some(x => x.toLowerCase() === tag.toLowerCase())) { draw(); return; }
      tags = [...tags, tag];
      const flag = allowNew.tag === 'true' && !known ? 'allow_new_tags' : null;
      onChange(tags, flag);
      draw();
    };
    const wrap = attachSuggest(input, () => meta.tags || [], name => {
      input.value = name;
      add();
    });
    // Only rebuild the chips; re-appending the input would drop keyboard focus
    // (and break repeated Backspace-to-remove-tag).
    const draw = () => {
      chips.replaceChildren(...tags.map(tag => h('span', { class: 'tag' }, tag,
        h('button', { type: 'button', 'aria-label': 'Remove tag ' + tag, disabled,
          onclick: () => { tags = tags.filter(x => x !== tag); input.value = ''; onChange(tags, null); draw(); } }, '×'))));
    };
    input._fmAddTag = add;
    input.addEventListener('change', () => {
      if (input.dataset.skipChange) { delete input.dataset.skipChange; return; }
      add();
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Backspace' && !input.value && tags.length
        && !e.altKey && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        tags = tags.slice(0, -1);
        onChange(tags, null);
        draw();
      }
    });
    box.append(chips, wrap, allowBox('tag', 'Allow new', allowNew.tag));
    draw();
    return { el: box, input, add };
  }

  function categoryInput(t) {
    const ed = categoryEditor(t.category, (value, flag) => {
      queue('category', value, false, flag); flush();
    }, { disabled: t.locked });
    ed.input.dataset.field = 'category';
    ed.input.dataset.flow = 'category';
    return ed.el;
  }

  function tagsInput(t) {
    const ed = tagsEditor(t.tags, (next, flag) => {
      t.tags = next;
      queue('tags', next, false, flag); flush();
    }, { disabled: t.locked });
    ed.input.dataset.field = 'tags';
    ed.input.dataset.flow = 'tags';
    return ed.el;
  }
  function messagesBox(t) {
    const box = h('div', { class: 'msgs', dataset: { role: 'msgs' } });
    const order = { error: 0, warning: 1, info: 2 };
    [...t.messages_all].sort((a, b) => order[a.level] - order[b.level])
      .forEach(m => box.append(h('div', { class: 'msg ' + m.level }, m.text)));
    return box;
  }
  function splitEditor(t) {
    const sec = h('div', { class: 'section split-section', id: 'splitSection', dataset: { name: 'splits' } },
      h('h3', {}, 'Splits'));
    t.splits.forEach((s, i) => {
      const upd = (field, val, soft = true, flag) => {
        const c = cur(); c.splits[i][field] = val; queue('splits', c.splits, soft, flag);
      };
      const cat = categoryEditor(s.category, (value, flag) => {
        upd('category', value, false, flag); flush();
      }, { disabled: t.locked });
      cat.input.setAttribute('aria-label', `Split ${i + 1} category`);
      cat.input.dataset.field = `split-${i}-category`;
      cat.input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !e.defaultPrevented) { e.preventDefault(); cat.commit(); }
      });
      const tags = tagsEditor(s.tags, (next, flag) => {
        upd('tags', next, false, flag); flush();
      }, { disabled: t.locked, ariaLabel: `Split ${i + 1} tags` });
      tags.input.dataset.field = `split-${i}-tags`;
      tags.input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !e.defaultPrevented) { e.preventDefault(); tags.add(); }
      });
      sec.append(h('div', { class: 'split-line' },
        h('input', { type: 'text', inputmode: 'decimal', value: s.amount, 'aria-label': `Split ${i + 1} amount`, disabled: t.locked,
          dataset: { field: `split-${i}-amount` }, oninput: (e) => upd('amount', e.target.value) }),
        h('input', { type: 'text', value: s.description, placeholder: 'Description', 'aria-label': `Split ${i + 1} description`, disabled: t.locked,
          dataset: { field: `split-${i}-description` }, oninput: (e) => upd('description', e.target.value) }),
        cat.el,
        tags.el,
        h('button', { class: 'btn', type: 'button', title: 'Remove this line', disabled: t.locked,
          onclick: () => { const c = cur(); c.splits.splice(i, 1); queue('splits', c.splits, false); flush(); } }, '×')));
    });
    sec.append(h('div', { class: 'ed-actions' },
      h('button', { class: 'btn', type: 'button', disabled: t.locked, onclick: () => { queue('splits', [], false); flush(); } }, 'Remove split')));
    return sec;
  }
  function addSplit() {
    const t = cur(); if (!t || t.locked) return;
    const s = t.splits.slice();
    if (!s.length) {
      const base = { amount: '', description: '', category: t.category, tags: t.tags.slice(), notes: '' };
      s.push({ ...base, amount: String(Math.abs(parseFloat(t.amount) || 0).toFixed(2)) }, { ...base, category: '', tags: [] });
    } else if (s.length < cfg.max_split_lines) {
      s.push({ amount: '', description: '', category: '', tags: [], notes: '' });
    }
    t.splits = s; queue('splits', s, false); flush();
  }

  function buildEditor(t) {
    const frag = [];
    frag.push(h('div', { class: 'fast-head' },
      fact('Amount', fmtMoney(t.amount_display), 'amount'),
      fact('Description', t.description),
      fact('Date', t.date)));
    if (t.locked) frag.push(h('div', { class: 'notice warn' }, 'Already submitted to Firefly (or in flight). This transaction is locked.'));
    frag.push(messagesBox(t));

    const grid = h('div', { class: 'fast-grid' },
      field('Category', categoryInput(t), 'category'),
      field('Tags', tagsInput(t), 'tags'),
      field('Transaction type', selectInput(t, 'txn_type', cfg.types.map(x => ({ value: x, label: x[0].toUpperCase() + x.slice(1) })), ''), 'txn_type'));
    if (t.txn_type === 'transfer') {
      grid.append(field('Other account', selectInput(t, 'other_account_id', acctItems(), 'Choose account…'), 'other_account_id'));
      grid.append(h('div', { class: 'dir-line', dataset: { role: 'dir' } },
        h('b', {}, 'From'), t.transfer_from || '?', h('b', {}, '→ To'), t.transfer_to || '?',
        h('button', { class: 'btn', type: 'button', disabled: t.locked, onclick: () => toggle('flip_direction') }, 'Swap direction')));
    }
    frag.push(grid);
    frag.push(h('p', { class: 'hint-line muted' }, cfg.nav_hint));
    const btn = h('button', { class: 'btn primary big', type: 'button', disabled: t.locked,
      dataset: { flow: 'reviewed', field: 'reviewed' }, title: cfg.button_hint,
      onclick: async () => {
        if (btn.disabled) return;
        btn.disabled = true;                       // no double activation while the save is in flight
        await setReviewed(true);
        await move(1, { focus: true });
      } }, 'Mark reviewed & next');
    const splitBtn = h('button', { class: 'btn', type: 'button',
      disabled: t.locked || t.splits.length >= cfg.max_split_lines,
      onclick: addSplit }, t.splits.length ? 'Add split line' : 'Split transaction');
    frag.push(h('div', { class: 'ed-actions' }, btn, splitBtn,
      h('span', { class: 'hint-line muted' }, cfg.button_hint)));
    if (t.splits.length) frag.push(splitEditor(t));
    return frag;
  }

  function renderEditor({ restoreFocus = false } = {}) {
    const t = cur(); const ed = $('editor');
    if (!t) { ed.replaceChildren(h('p', { class: 'muted' }, 'No transactions match.')); return; }
    const active = restoreFocus && document.activeElement && ed.contains(document.activeElement) ? document.activeElement.dataset.field : null;
    ed.replaceChildren(...buildEditor(t));
    refreshStatus(t);
    if (active) focusField(active);
  }
  function refreshStatus(t) {
    const ed = $('editor');
    const box = ed.querySelector('[data-role="msgs"]'); if (box) box.replaceWith(messagesBox(t));
    ed.querySelectorAll('.fld[data-name]').forEach(el => el.classList.toggle('err', hasErr(t, el.dataset.name)));
    [['category', t.category || ''], ['txn_type', t.txn_type || ''], ['other_account_id', t.other_account_id || '']].forEach(([f, v]) => {
      const el = ed.querySelector(`[data-field="${f}"]`);
      if (el && el !== document.activeElement) el.value = v;
    });
  }

  function flowElements() { return [...$('editor').querySelectorAll('[data-flow]')]; }
  function focusReviewed() {
    const btn = $('editor').querySelector('[data-flow="reviewed"]');
    if (btn && !btn.disabled) btn.focus();
  }
  function nextFlow(el) {
    const list = flowElements(), i = list.indexOf(el);
    if (el.dataset.flow === 'reviewed') { el.click(); return; }
    if (i >= 0 && i < list.length - 1) list[i + 1].focus();
    else if (i === list.length - 1) el.click();
  }

  // ── keyboard ─────────────────────────────────────────────────────────────
  function comboMatches(e, combo) {
    const parts = combo.split('+'), key = parts.pop();
    const want = { alt: false, shift: false, ctrl: false, meta: false };
    for (const p of parts) {
      if (p === 'Mod') { if (isMac) want.meta = true; else want.ctrl = true; }
      else if (p === 'Alt') want.alt = true; else if (p === 'Shift') want.shift = true;
      else if (p === 'Ctrl' || p === 'Control') want.ctrl = true;
      else if (p === 'Meta' || p === 'Cmd') want.meta = true;
    }
    return e.altKey === want.alt && e.shiftKey === want.shift && e.ctrlKey === want.ctrl &&
      e.metaKey === want.meta && (e.code === key || e.key === key);
  }
  const actions = {
    next: () => move(1, { focus: false }), previous: () => move(-1, { focus: false }),
    reviewed_next: async () => { await setReviewed(true); await move(1, { focus: true }); },
    toggle_reviewed: () => setReviewed(!(cur() || {}).reviewed),
    toggle_reimbursement: () => toggle('reimbursement'), toggle_exclude: () => toggle('excluded'),
    save: async () => { await flush(); toast('Saved'); },
    focus_table: () => $('tableWrap').focus(), focus_editor: () => focusField(cfg.focus_field),
    toggle_source: () => $('srcCols').click(), focus_search: () => $('search').focus(), help: () => toggleHelp(),
  };
  document.addEventListener('keydown', (e) => {
    const active = document.activeElement;
    if (e.key === 'Enter' && active && $('editor').contains(active) && active.dataset.flow) {
      const handledBySuggest = e.defaultPrevented;   // a suggestion menu already picked/added
      e.preventDefault();
      if (active.dataset.flow === 'reviewed') { active.click(); return; }
      if (!handledBySuggest) {
        if (active.dataset.flow === 'category' && typeof active._fmCommit === 'function') active._fmCommit();
        else if (active.dataset.flow === 'tags' && typeof active._fmAddTag === 'function') active._fmAddTag();
      }
      if (e.shiftKey) nextFlow(active);
      else focusReviewed();
      return;
    }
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
        h('p', { class: 'muted' }, 'In the editor: Enter commits and jumps to Mark reviewed & next; Shift+Enter moves to the next field.'),
        h('button', { class: 'btn', onclick: toggleHelp }, 'Close'));
      $('help').classList.remove('hidden');
    } else $('help').classList.add('hidden');
  }
  $('helpBtn').addEventListener('click', toggleHelp);

  // ── filters / divider ────────────────────────────────────────────────────
  $('filter').replaceChildren(...cfg.filters.map(([v, l]) => h('option', { value: v }, l)));
  $('filter').addEventListener('change', (e) => { filter = e.target.value; renderBody(); });
  $('search').addEventListener('input', (e) => { query = e.target.value.trim().toLowerCase(); renderBody(); });
  $('srcCols').addEventListener('click', () => { showSrc = !showSrc; renderHead(); renderBody(); });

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
    const curPct = parseFloat($('paneLeft').style.width) || cfg.default_left_percent;
    const p = setLeft(curPct + (e.key === 'ArrowLeft' ? -2 : 2)); if (cfg.remember_pane) localStorage.setItem(KEY, p);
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
  if (first) await select(first.id, { focus: true }); else renderEditor();
  renderProgress();
})();
