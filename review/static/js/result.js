(function () {
  const btn = document.getElementById('retryBtn');
  if (!btn) return;
  const bid = document.getElementById('app').dataset.batchId;
  btn.addEventListener('click', async () => {
    if (!confirm('Retry only the transactions that have not been accepted yet?')) return;
    btn.disabled = true;
    try { const d = await api(`/api/batches/${bid}/retry`, { method: 'POST', body: { confirm: true } }); location.href = d.redirect; }
    catch (e) { toast(e.message, 'error'); btn.disabled = false; }
  });
})();
