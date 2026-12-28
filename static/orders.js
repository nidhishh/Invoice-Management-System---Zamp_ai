const searchOrders = document.querySelector('#order-search');
if (searchOrders) {
  const filters = document.querySelectorAll('[data-orders]');
  const items = Array.from(document.querySelectorAll('[data-order]'), row => ({
    row, text: (row.textContent + ' ' + row.dataset.sku).toLowerCase()
  }));
  function updateOrders() {
    const term = searchOrders.value.trim().toLowerCase();
    const filter = document.querySelector('[data-orders][aria-pressed=true]').dataset.orders;
    let visible = 0;
    for (const {row,text} of items) {
      const match = filter === 'all' || (filter === 'check' ? row.dataset.check : row.dataset.openqty) === '1';
      row.hidden = !match || !text.includes(term);
      if (!row.hidden) visible++;
    }
    document.querySelector('#no-orders').hidden = visible > 0;
  }
  filters.forEach(button => button.addEventListener('click', () => {
    filters.forEach(tab => tab.setAttribute('aria-pressed', String(tab === button)));
    updateOrders();
  }));
  searchOrders.addEventListener('input', updateOrders);
}
