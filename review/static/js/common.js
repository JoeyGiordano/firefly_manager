/* Shared helpers. Never uses innerHTML: all text goes through textContent. */
const CSRF = document.querySelector('meta[name="csrf-token"]').content;

class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

async function api(url, { method = 'GET', body, form } = {}) {
  const opts = { method, headers: { 'X-CSRF-Token': CSRF, 'Accept': 'application/json' } };
  if (form) opts.body = form;
  else if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  let resp;
  try { resp = await fetch(url, opts); }
  catch (e) { throw new ApiError('Cannot reach the local app. Is main.py still running?', 0); }
  let data = null;
  try { data = await resp.json(); } catch (e) { /* non-JSON */ }
  if (!resp.ok) throw new ApiError((data && data.error) || `Request failed (${resp.status})`, resp.status);
  return data;
}

/* h('div', {class:'x', onclick:fn, dataset:{a:1}}, 'text', childNode) */
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (['value', 'checked', 'disabled', 'selected', 'readOnly'].includes(k)) el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

function toast(msg, kind = '', ms = 3500) {
  const t = h('div', { class: 'toast ' + kind }, msg);
  document.getElementById('toasts').append(t);
  setTimeout(() => t.remove(), kind === 'error' ? ms * 2 : ms);
}

function fmtMoney(s) {
  if (s === null || s === undefined || s === '') return '';
  const neg = String(s).startsWith('-');
  const [i, d] = String(s).replace('-', '').split('.');
  return (neg ? '-' : '') + i.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (d !== undefined ? '.' + d : '');
}
