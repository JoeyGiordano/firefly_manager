/* Batch list: delete a batch (including in-progress imports) from the local app. */
document.querySelectorAll('[data-delete-batch]').forEach((btn) => {
  btn.addEventListener('click', async () => {
    const bid = btn.dataset.deleteBatch;
    const label = btn.dataset.deleteLabel || bid;
    if (!confirm(`Delete import '${label}'? This removes its local files, edits and history. `
      + 'Transactions already sent to Firefly are not deleted there.')) return;
    btn.disabled = true;
    try {
      await api(`/api/batches/${bid}`, { method: 'DELETE' });
      location.reload();
    } catch (e) {
      toast(e.message, 'error');
      btn.disabled = false;
    }
  });
});
