'use strict';
const $ = (q, root = document) => root.querySelector(q);
const all = (q, root = document) => Array.from(root.querySelectorAll(q));
const upload = $('#upload');
const fileInput = $('input[type=file]', upload);
let busy = false;
let filter = $('[data-demo-history]') ? 'All' : 'Open';
let noticeTimer;
function notify(text) {
  const box = $('#notice');
  box.hidden = false;
  box.textContent = text;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => box.hidden = true, 4500);
}

async function start(file, sample) {
  if (busy) return;
  busy = true;
  const triggers = all('[data-upload],[data-demo]');
  triggers.forEach(b => b.disabled = true);
  try {
    notify('Starting invoice review…');
    if (sample) {
      const res = await fetch('/samples/' + encodeURIComponent(sample));
      if (!res.ok) throw Error('Sample unavailable.');
      file = new File([await res.blob()], sample, {type:'application/pdf'});
    }
    const files = file instanceof File ? [file] : Array.from(file || []);
    if (!files.length || files.length>6 || files.some(f=>!/\.pdf$/i.test(f.name) || f.size > 8000000))
      throw Error('Choose 1 to 6 PDFs up to 8 MB each.');
    const body = new FormData(upload);
    body.delete('files'); files.forEach(f=>body.append('files',f));
    const res = await fetch('/uploads', {method:'POST',body,headers:{Accept:'application/json'}});
    if (!res.ok) throw Error('Upload failed. Check your PDF or refresh the session.');
    const {url} = await res.json();
    location.assign(url);
  } catch (error) {
    notify(error.message);
    fileInput.value = '';
    busy = false;
    triggers.forEach(b => b.disabled = false);
  }
}
fileInput.onchange = () => fileInput.files.length && start(fileInput.files);
const drop = $('#drop');
if (drop) {
  drop.ondragover = e => {e.preventDefault(); drop.classList.add('drag');};
  drop.ondragleave = () => drop.classList.remove('drag');
  drop.ondrop = e => {
    e.preventDefault();
    drop.classList.remove('drag');
    start(e.dataTransfer.files);
  };
  const params = new URLSearchParams(location.search);
  const pills = all('.pill[data-filter]');
  const urlFilter = params.get('filter');
  let savedFilter = '';
  try { savedFilter = sessionStorage.getItem('payproofQueueFilter') || ''; } catch {}
  if (urlFilter && pills.some(b => b.dataset.filter === urlFilter)) filter = urlFilter;
  else if (savedFilter && pills.some(b => b.dataset.filter === savedFilter)) filter = savedFilter;
  $('#query').oninput = applyFilters;
  applyFilters();
  showRecordedApproval();
  // Continuous Dashboard approval: reopen next eligible quick-approval dialog or announce completion.
  if (params.get('next_approve') === '1' || params.get('all_approved') === '1') {
    const clean = new URLSearchParams(location.search);
    const shouldOpen = clean.get('next_approve') === '1';
    const doneAll = clean.get('all_approved') === '1';
    clean.delete('next_approve');
    clean.delete('all_approved');
    const qs = clean.toString();
    window.history.replaceState(null, '', '/' + (qs ? '?' + qs : ''));
    if (shouldOpen) {
      const nextDlg = $('dialog.quick');
      if (nextDlg) nextDlg.showModal();
    } else if (doneAll) {
      notify('All ready invoices approved.');
    }
  }
}
function refreshWaiting() {
  const body=$('#waiting-list tbody');
  if (!body) return;
  const rows=Array.from(body.rows);
  const due=row=>Date.parse(row.dataset.due)||Infinity;
  rows.sort((a,b)=>due(a)-due(b));
  for(const row of rows){
    const overdue=due(row)<=Date.now();
    row.classList.toggle('chase',overdue);
    if(row.dataset.due) $('td:last-child a',row).textContent=overdue?'Follow up now':'Check for reply';
    for(const time of row.querySelectorAll('time')){
      time.textContent=new Date(time.dateTime).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',dateStyle:'medium',timeStyle:'short'})+' IST';
    }
    body.append(row);
  }
}
if ($('#waiting-list')) setInterval(()=>{if(filter==='Waiting') refreshWaiting()},60000);
if(location.hash==='#more' && $('#more')) $('#more').open=true;

function applyFilters() {
  const waiting=filter==='Waiting';
  $('#invoice-list').hidden=waiting;
  $('#waiting-list').hidden=!waiting;
  if(waiting) refreshWaiting();
  const q = $('#query').value.trim().toLowerCase();
  const first = $('.priority-slip');
  const featured = first && filter === 'Open' && !q;
  if (first) first.hidden = !featured;
  let total = 0;
  for (const row of all(waiting?'.waiting-row':'.run')) {
    const matches = filter === 'Open' ? (row.dataset.mine==='1'||row.dataset.status==='Processing')
      : filter === 'History' ? ['Approved','Superseded','Rejected','Duplicate blocked'].includes(row.dataset.status) : filter === 'Waiting' ? true
      : filter === 'All' || filter===row.dataset.bucket;
    row.hidden = !matches || !row.textContent.toLowerCase().includes(q);
    if (!row.hidden) total++;
    if (featured && row.dataset.id === first.dataset.first) row.hidden = true;
  }
  $('#invoice-list').hidden = waiting || total === (featured ? 1 : 0);
  $('#empty').hidden = total > 0;
  $('#list-title').textContent = ({Open:'My inbox',All:'All invoices',Ready:'Ready to approve',Exceptions:'Needs your decision',Waiting:'Waiting on others'})[filter] || filter;
  if (!total && all('.run').length) {
    const cleared=filter==='Open' && !q;
    $('#empty h3').textContent=cleared?'No open invoices':'No matching invoices';
    $('#empty p').textContent=cleared?'Check outstanding supplier replies or view all invoices.':'Change your search or status filter.';
  }
  if(waiting && !total && !q){
    $('#empty h3').textContent='Nothing to chase';
    $('#empty p').textContent='Requests and pending assignments will appear here.';
  }
  $('#erp').hidden=filter!=='Ready for ERP';
  $('#count').hidden = filter === 'Open';
  if (filter === 'Open') {
    const pending = all('.run[data-status="Processing"]').filter(row=>!row.hidden).length;
    const n = total - pending;
    $('#list-title').textContent = n ? n + (n===1?' invoice needs you':' invoices need you')
      : pending ? 'Checking invoices' : q ? 'Search results' : 'Your inbox';
  }
  $('#count').textContent = total;
  all('[data-filter]').forEach(b => b.setAttribute('aria-pressed',String(b.dataset.filter===filter)));
}

// Persist manual Obsidian Command Rail collapse preference on non-review pages.
const railToggle = $('#rail-toggle');
if (railToggle) {
  const isReview = document.body.dataset.page === 'review';
  if (!isReview) {
    try {
      if (localStorage.getItem('opticalRailCollapsed') === '1') {
        document.body.classList.add('rail-collapsed');
        railToggle.setAttribute('aria-pressed', 'true');
      }
    } catch { /* Storage is optional. */ }
  }
  railToggle.addEventListener('click', () => {
    const collapsed = document.body.classList.toggle('rail-collapsed');
    railToggle.setAttribute('aria-pressed', String(collapsed));
    if (!isReview) {
      try { localStorage.setItem('opticalRailCollapsed', collapsed ? '1' : '0'); } catch {}
    }
    scheduleTether();
  });
}

// Live Cross-Gutter SVG Proof Tether connecting the left #mark reticle to the clicked ledger row.
let activeProofTarget = null;
let tetherRaf = 0;

function clearProofTether() {
  activeProofTarget = null;
  const svg = $('#proof-tether');
  if (svg) svg.hidden = true;
}

function drawProofTether() {
  tetherRaf = 0;
  const svg = $('#proof-tether');
  const mark = $('#mark');
  const frame = $('#review .frame');
  if (!svg || !mark || !frame || mark.hidden || !activeProofTarget || !document.contains(activeProofTarget) || window.innerWidth < 1050) {
    if (svg) svg.hidden = true;
    return;
  }
  const fRect = frame.getBoundingClientRect();
  const mRect = mark.getBoundingClientRect();
  const tRect = activeProofTarget.getBoundingClientRect();
  // Hide tether cleanly if either anchor has scrolled outside the visible viewport or PDF frame.
  if (mRect.bottom < fRect.top || mRect.top > fRect.bottom || tRect.bottom < 0 || tRect.top > window.innerHeight || !tRect.width) {
    svg.hidden = true;
    return;
  }
  const x1 = Math.min(mRect.right, fRect.right);
  const y1 = Math.max(fRect.top + 8, Math.min(fRect.bottom - 8, (mRect.top + mRect.bottom) / 2));
  const x2 = tRect.left;
  const y2 = (tRect.top + tRect.bottom) / 2;
  if (x2 <= x1 + 6) { svg.hidden = true; return; }
  const cx = (x1 + x2) / 2;
  const path = $('path', svg);
  const dots = all('circle', svg);
  path.setAttribute('d', `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${cx.toFixed(1)} ${y1.toFixed(1)}, ${cx.toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`);
  dots[0].setAttribute('cx', x1.toFixed(1)); dots[0].setAttribute('cy', y1.toFixed(1));
  dots[1].setAttribute('cx', x2.toFixed(1)); dots[1].setAttribute('cy', y2.toFixed(1));
  svg.classList.toggle('is-alert', mark.classList.contains('is-alert'));
  svg.hidden = false;
}

function scheduleTether() {
  if (!activeProofTarget || tetherRaf) return;
  tetherRaf = requestAnimationFrame(drawProofTether);
}
window.addEventListener('scroll', scheduleTether, {passive: true});
window.addEventListener('resize', scheduleTether, {passive: true});
document.addEventListener('scroll', e => { if (e.target.classList?.contains('frame')) scheduleTether(); }, true);

function openDoc(type,target) {
  if (type !== 'invoice') clearProofTether();
  all('[data-doc]').forEach(el=>el.hidden=el.dataset.doc!==type);
  all('.doc-switch button').forEach(el=>el.setAttribute('aria-selected',String(el.dataset.switch===type)));
  const hit=all('[data-record]').find(el=>el.dataset.record===target && !el.closest('[hidden]'));
  all('[data-record]').forEach(el=>el.classList.toggle('selected',el===hit));
  if (hit) hit.scrollIntoView({block:'nearest',behavior:'smooth'});
}
function focusField(row) {
  openDoc('invoice');
  const fields = all('[data-locate][data-box]');
  // Resolve user-facing alias "total" to the canonical "gross" bounding box key.
  const key = row.dataset.locate === 'total' ? 'gross' : row.dataset.locate;
  const source = fields.find(f => f.dataset.locate===key);
  if (!source) return;
  const select = $('#evidence select[name=field]');
  if (select) select.value = key;
  const page = Number(source.dataset.page);
  const same = fields.filter(f => f.dataset.page===source.dataset.page);
  const boxes = (row.dataset.line ? same.filter(f=>f.dataset.locate.startsWith(row.dataset.line+'.')) : [source])
    .map(f=>JSON.parse(f.dataset.box)).filter(Boolean);
  all('.selected').forEach(f=>f.classList.remove('selected'));
  row.classList.add('selected');
  if (page && $('#page')) {
    $('#page').value = String(page);
    const input = $('#evidence input[name=page]');
    if (input) input.value = page;
    showPage(page);
  }
  const mark = $('#mark');
  if (!boxes.length) {mark.hidden=true; clearProofTether(); return notify('No reliable location. Check the source page manually.');}
  const [x,y,a,b] = [0,1,2,3].map(i => (i<2 ? Math.min : Math.max)(...boxes.map(t=>t[i])));
  Object.assign(mark.style,{left:x*100+'%',top:y*100+'%',width:(a-x)*100+'%',height:(b-y)*100+'%'});
  mark.classList.toggle('is-alert', row.dataset.alert === '1');
  mark.hidden=false;
  activeProofTarget = row;
  const center = () => {
    mark.scrollIntoView({block:'nearest',inline:'nearest',behavior:'smooth'});
    scheduleTether();
    setTimeout(scheduleTether, 220);
  };
  if ($('#pdf').complete) center(); else $('#pdf').onload=center;
}
function focusOcrRow(row) {
  openDoc('invoice');
  // Highlight one full OCR/text-layer line directly from its saved union bounding box.
  const page = Number(row.dataset.page);
  const box = row.dataset.box ? JSON.parse(row.dataset.box) : null;
  all('.selected').forEach(f=>f.classList.remove('selected'));
  row.classList.add('selected');
  if (page && $('#page')) {
    $('#page').value = String(page);
    showPage(page);
  }
  const mark = $('#mark');
  if (!mark) return;
  if (!box) {mark.hidden=true; clearProofTether(); return notify('No reliable location. Check the source page manually.');}
  const [x,y,a,b] = box;
  Object.assign(mark.style,{left:x*100+'%',top:y*100+'%',width:(a-x)*100+'%',height:(b-y)*100+'%'});
  mark.classList.remove('is-alert');
  mark.hidden=false;
  activeProofTarget = row;
  const center = () => {
    mark.scrollIntoView({block:'nearest',inline:'nearest',behavior:'smooth'});
    scheduleTether();
    setTimeout(scheduleTether, 220);
  };
  if ($('#pdf').complete) center(); else $('#pdf').onload=center;
}
function showPage(n) {
  const src='/runs/'+$('#review').dataset.id+'/source?page='+n;
  if ($('#pdf').getAttribute('src')!==src) $('#pdf').src=src;
  $('#mark').hidden=true;
  clearProofTether();
}
document.addEventListener('change', e=>{
  if (e.target.id==='page') showPage(e.target.value);
  if (e.target.matches('select[name=field]')) {
    // Handle both the inline Verify Supplier panel dropdown and the Details correction dropdown.
    if (e.target.matches('[data-sv-field]')) {
      const form = e.target.closest('form');
      const opt = e.target.selectedOptions[0];
      const input = form && $('[data-sv-value]', form);
      if (input && opt) input.value = opt.dataset.svInit || '';
      // Fall back to page 1 if an option omits data-sv-page so the hidden page input is always valid.
      form.elements.page.value = (opt && opt.dataset.svPage) || '1';
      form.elements.confirmed.checked = false;
      form.elements.reason.value = '';
      const anchor = $('#sv-printed-anchor');
      if (anchor) anchor.dataset.locate = e.target.value;
      const src = all('[data-locate][data-box]').find(f=>f.dataset.locate===e.target.value);
      if (src) focusField(src);
      return;
    }
    const source = all('[data-locate][data-box]').find(f=>f.dataset.locate===e.target.value);
    if (source) focusField(source);
    // Prefill the current OCR reading and clarify expected syntax for tax basis fields.
    const form = e.target.closest('form');
    const opt = e.target.selectedOptions[0];
    const input = form && $('input[name=value]', form);
    if (input && opt) {
      input.value = opt.dataset.current || '';
      input.placeholder = e.target.value.endsWith('.basis') ? 'excl or incl' : 'Printed value';
    }
  }
});
// Delegated live vendor-register search inside the inline Verify Supplier panel.
document.addEventListener('input', e => {
  if (e.target.matches('[data-sv-value]')) {
    e.target.form.elements.confirmed.checked = false;
    e.target.form.elements.reason.value = '';
  }
  if (!e.target.matches('[data-sv-search]')) return;
  const panel = e.target.closest('#supplier-verify-panel');
  if (!panel) return;
  const q = e.target.value.trim().toLowerCase();
  let shown = 0;
  all('[data-sv-vendor]', panel).forEach(row => {
    const ok = !q || row.dataset.svVendor.includes(q);
    row.hidden = !ok;
    if (ok) shown++;
  });
  const count = $('[data-sv-count]', panel);
  if (count) count.textContent = String(shown);
  scheduleTether();
});
document.addEventListener('click',e=>{
  const b=e.target.closest('button,a,tr,div[data-locate]');
  if (!b) return;
  if (b.matches('.request-toggle')) {
    b.setAttribute('aria-expanded',String(b.getAttribute('aria-expanded')!=='true'));
    return;
  }
  const d=b.dataset;
  // Data Import Stage 1 mode toggle (Excel / CSV Files vs Entire Folder).
  if (d.importMode) {
    all('[data-import-mode]').forEach(t=>t.setAttribute('aria-selected',String(t===b)));
    all('[data-import-panel]').forEach(p=>p.hidden=p.dataset.importPanel!==d.importMode);
    resetImportPreview();
    return;
  }
  // Data Import Stage 2 Obsidian rail tab switcher (Mapped tabs / Quarantined / Ignored).
  if (d.reportTab) {
    all('[data-report-tab]').forEach(t=>t.setAttribute('aria-selected',String(t===b)));
    all('[data-report-panel]').forEach(p=>p.hidden=p.dataset.reportPanel!==d.reportTab);
    return;
  }
  if (b.id==='stage-toggle') {
    const stages=$('#pipeline');
    stages.hidden=!stages.hidden;
    b.setAttribute('aria-expanded',String(!stages.hidden));
    const txt = b.lastChild.textContent || '';
    b.lastChild.textContent = stages.hidden
      ? txt.replace(/Hide( processing)? stages/, 'Show stages')
      : txt.replace(/Show( processing)? stages/, 'Hide stages');
    scheduleTether();
  }
  if (d.switch) return openDoc(d.switch,d.target);
  if (b.matches('[data-upload]')) fileInput.click();
  // Delegated inline Verify Supplier panel toggle: keeps PDF unobstructed & tethers directly to printed GSTIN.
  if (b.matches('[data-supplier-panel]')) {
    const panel = $('#supplier-verify-panel');
    if (!panel) return;
    const open = panel.hidden;
    panel.hidden = !open;
    b.setAttribute('aria-expanded', String(open));
    b.textContent = open ? 'Hide supplier check' : 'Verify supplier';
    if (open) {
      panel.scrollIntoView({block: 'nearest', behavior: 'smooth'});
      const anchor = $('#sv-printed-anchor');
      if (anchor) {
        focusField(anchor);
        setTimeout(scheduleTether, 120);
      }
    } else {
      clearProofTether();
    }
    return;
  }
  if (b.matches('[data-sv-close]')) {
    const panel = $('#supplier-verify-panel');
    const toggle = $('[data-supplier-panel]');
    if (panel) panel.hidden = true;
    if (toggle) {
      toggle.setAttribute('aria-expanded', 'false');
      toggle.textContent = 'Verify supplier';
    }
    clearProofTether();
    return;
  }
  // Clicking "Use this GSTIN" on a registered vendor row pre-fills the inline verified correction form.
  if (b.matches('[data-pick-gstin]')) {
    const panel = $('#supplier-verify-panel');
    const details = $('#sv-correct-details');
    if (details) details.open = true;
    const sel = panel && $('[data-sv-field]', panel);
    const val = panel && $('[data-sv-value]', panel);
    const reason = panel && $('[data-sv-reason]', panel);
    const chk = panel && $('[data-sv-confirm]', panel);
    const field = b.dataset.pickField === 'supplier' ? 'supplier' : 'identity';
    if (sel) {
      sel.value = field;
      sel.dispatchEvent(new Event('change', {bubbles: true}));
    }
    if (val) val.value = (field === 'supplier' ? b.dataset.pickName : b.dataset.pickGstin) || '';
    if (reason) reason.value = b.dataset.pickExact === '1'
      ? 'Confirmed printed value matches approved vendor register'
      : 'Corrected GSTIN typo to match vendor register';
    if (chk) {
      chk.checked = false;
      chk.focus();
    }
    notify('Check the printed value on the PDF before confirming.');
    scheduleTether();
    return;
  }
  // Escalate an unregistered supplier to Procurement with a pre-filled onboarding clarification draft.
  if (b.matches('[data-ask-procurement]')) {
    const more = $('#more');
    const clar = $('#clarification');
    if (more) more.open = true;
    if (clar) clar.open = true;
    const toSel = clar && $('select[name="to"]', clar);
    const draft = $('#vendor-draft');
    if (toSel) toSel.value = 'Procurement';
    if (draft) {
      const sup = b.dataset.svSupplier || 'this supplier';
      const gst = b.dataset.svGstin || 'missing GSTIN';
      const inv = b.dataset.svInv || 'this invoice';
      draft.value = 'Please confirm whether ' + sup + ' (GSTIN: ' + gst + ') should be onboarded in the vendor register and share the approved PO / GRN details for invoice ' + inv + '.';
      draft.scrollIntoView({block: 'center', behavior: 'smooth'});
      draft.focus();
    }
    return;
  }
  // Delegate "Verify readings" on document so it still works after poll() replaces #main post-Processing.
  if (b.matches('[data-verify-fields]')) {
    const more = $('#more');
    const panel = $('#evidence');
    if (more) more.open = true;
    if (panel) {
      panel.open = true;
      panel.querySelector('[data-tab="2"]')?.click();
      const field = panel.querySelector('select[name="field"]');
      if (field) {
        const first = field.querySelector('option[data-verified="False"]');
        if (first) field.value = first.value;
        field.dispatchEvent(new Event('change', {bubbles:true}));
        field.focus();
      }
      panel.scrollIntoView({block:'start'});
    }
    return;
  }
  if (d.demo) start(null,d.demo);
  if (d.filter) {
    filter=d.filter;
    try { sessionStorage.setItem('payproofQueueFilter', filter); } catch {}
    window.history.replaceState(null,'','/?filter='+encodeURIComponent(filter));
    applyFilters();
  }
  if (d.url) location.assign(d.url);
  if (d.tab) {
    all('[data-tab]').forEach(t=>t.setAttribute('aria-selected',String(t===b)));
    all('[data-panel]').forEach(t=>t.hidden=t.dataset.panel!==d.tab);
  }
  const row=b.closest('[data-locate]');
  if (row) focusField(row);
  const ocrRow=b.closest('[data-ocr-locate]');
  if (ocrRow) focusOcrRow(ocrRow);
  if (b.id==='zoom') {
    const zoomed=$('.sheet').classList.toggle('zoomed');
    b.setAttribute('aria-pressed',String(zoomed));
    $('use',b).setAttribute('href','/static/icons.svg#zoom-'+(zoomed?'out':'in'));
    scheduleTether();
  }
  // Compact drawer toggles for State 2 ("Fix OCR Glitch"), email composer, and State 4 ("Request Onboarding").
  if (d.svToggle) {
    const drawer = $('#' + d.svToggle);
    if (!drawer) return;
    const open = drawer.hidden;
    drawer.hidden = !open;
    b.setAttribute('aria-expanded', String(open));
    if (open) {
      drawer.scrollIntoView({block: 'nearest', behavior: 'smooth'});
      const firstInput = $('input[type="text"], textarea, select', drawer);
      if (firstInput) firstInput.focus();
    }
    scheduleTether();
    return;
  }
  // Delegated clipboard copy for editable supplier verification drafts.
  if (d.copyTarget) {
    const el = $(d.copyTarget);
    if (el) {
      const text = 'value' in el ? el.value : el.textContent;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(
          () => notify('Draft copied to clipboard.'),
          () => notify('Select the draft text and press Ctrl+C.')
        );
      } else {
        el.select?.();
        notify('Select the draft text and press Ctrl+C.');
      }
    }
    return;
  }
  if (d.open) {
    const dlg = $('#' + d.open);
    if (dlg) {
      // Pre-fill rejection reason when triggered from a Smart Verdict Card button (States 2/3/4).
      if (d.rejectReason) {
        const area = $('textarea[name="reason"]', dlg);
        if (area) area.value = d.rejectReason;
      }
      dlg.showModal();
    }
    return;
  }
  // Toggle inline Edit mode for one row inside Unified Verification (only edits require a reason).
  if (d.uvEdit) {
    const key = d.uvEdit;
    const editRow = $('[data-uv-edit-row="' + key + '"]');
    const modeInput = $('[data-uv-mode="' + key + '"]');
    const valInput = $('[data-uv-value="' + key + '"]');
    const reasonInput = $('[data-uv-reason="' + key + '"]');
    const chk = $('[data-uv-check="' + key + '"]');
    if (!editRow || !modeInput) return;
    const opening = editRow.hidden;
    editRow.hidden = !opening;
    b.setAttribute('aria-expanded', String(opening));
    b.textContent = opening ? 'Cancel edit' : 'Edit';
    modeInput.value = opening ? 'edit' : 'confirm';
    if (valInput) valInput.required = opening;
    if (reasonInput) reasonInput.required = opening;
    if (opening && chk) {
      chk.checked = true;
      valInput?.focus();
    }
    updateUvSubmit();
    return;
  }
  // Skip directly to the next Ready quick-approval dialog without approving the current invoice.
  if (b.hasAttribute('data-skip-next')) {
    const cur = b.closest('dialog.quick');
    const dialogs = all('dialog.quick');
    const idx = dialogs.indexOf(cur);
    if (cur && dialogs.length > 1) {
      cur.close();
      const next = dialogs[(idx + 1) % dialogs.length];
      if (next) next.showModal();
    }
    return;
  }
  if (b.matches('[data-close]')) b.closest('dialog').close();
  if ((b.id==='confirm'||b.hasAttribute('data-confirm')||b.hasAttribute('data-confirm-next')) && b.form) {
    // Preserve active queue filter across approval redirects (and flag continuous next-invoice flow).
    if (b.form.elements.return_filter) b.form.elements.return_filter.value = filter || '';
    if (b.form.elements.next_action) b.form.elements.next_action.value = b.hasAttribute('data-confirm-next') ? 'next' : '';
    if (!b.form.reportValidity()) return;
    b.disabled=true;
    if (b.form.dataset.run) {
      try {
        sessionStorage.setItem('approvalRequest', b.form.elements.key.value);
      } catch { /* Storage is optional for the visual confirmation. */ }
    }
    HTMLFormElement.prototype.submit.call(b.form);
  }
});

// Keep Unified Verification submit label & disabled state synced with deliberately ticked rows.
function updateUvSubmit() {
  const form = $('#unified-verify');
  const btn = $('[data-uv-submit]');
  if (!form || !btn) return;
  const checked = all('[data-uv-check]', form).filter(el => el.checked).length;
  btn.disabled = checked === 0;
  btn.textContent = checked === 0
    ? 'Select readings to confirm'
    : 'Confirm ' + checked + ' reading' + (checked === 1 ? '' : 's') + ' & recheck';
}
document.addEventListener('change', e => {
  if (e.target.matches('[data-uv-check]')) {
    updateUvSubmit();
    if (e.target.checked) {
      const src = all('[data-locate][data-box]').find(f => f.dataset.locate === e.target.dataset.uvCheck);
      if (src) focusField(src);
    }
  }
});
updateUvSubmit();
document.addEventListener('submit',e=>{
  if (e.target.closest('#approve,dialog.quick')) e.preventDefault();
});
document.addEventListener('keydown',e=>{
  if (e.key==='Enter' && e.target.closest('#approve,dialog.quick') && e.target.tagName!=='TEXTAREA') e.preventDefault();
});

function restoreQueueLink() {
  const back=$('#return-queue');
  if (!back) return;
  if (document.referrer) {
    const from=new URL(document.referrer);
    if (from.origin===location.origin && from.pathname==='/' && from.searchParams.has('filter')) {
      back.href='/'+from.search;
      return;
    }
  }
  try {
    const saved = sessionStorage.getItem('payproofQueueFilter');
    if (saved) back.href='/?filter='+encodeURIComponent(saved);
  } catch {}
}
restoreQueueLink();

async function poll() {
  const view=$('#review');
  if (!view || !['Processing','Ready','Needs review','Duplicate blocked'].includes(view.dataset.status)) return;
  const running=view.dataset.status==='Processing';
  try {
    const res=await fetch('/api/runs/'+view.dataset.id+'/status',{cache:'no-store'});
    if (!res.ok) throw Error();
    const data=await res.json();
    if (running && data.status==='Processing') {
      data.stages.forEach((t,i)=>{
        const el=all('.stages li')[i];
        if (!el) return;
        el.className=t.status;
        $('small',el).textContent=t.summary;
        $('time',el).textContent=t.duration_ms+' ms';
        if (t.status==='running') $('#progress').textContent=t.name+' in progress…';
      });
    } else if (running || data.stamp!==view.dataset.stamp) {
      if ($('dialog[open]') || $('form:focus-within',view)) {
        notify('Evidence changed. Reopen the review before deciding.');
      } else {
        const result=await fetch(location.href,{cache:'no-store'});
        if (!result.ok) throw Error();
        const updated=new DOMParser().parseFromString(await result.text(),'text/html');
        $('#main').replaceChildren(...$('#main',updated).childNodes);
        restoreQueueLink();
        autoLocateSupplier();
      }
    }
  } catch {
    if ($('#progress')) $('#progress').textContent='Reconnecting to the review…';
  }
  setTimeout(poll,running ? 500 : 4000);
}
poll();
window.addEventListener('pageshow',event=>{if(event.persisted) location.reload();});

document.addEventListener('click',async e=>{
  if(!e.target.closest('#copy-draft')) return;
  const draft=$('#vendor-draft');
  try {await navigator.clipboard.writeText(draft.value);notify('Draft copied. Review before sending.');}
  catch {draft.select();notify('Use Ctrl+C to copy the selected draft.');}
});

async function monitorQueue(){
  const version=$('#queue-version');
  if (!version) return;
  if (busy || $('dialog[open]')) return setTimeout(monitorQueue,document.querySelector('.run[data-status=Processing]')?500:5000);
  try {
    const res=await fetch('/api/queue/status',{cache:'no-store'});
    if (!res.ok) throw Error();
    if ((await res.json()).version!==version.dataset.version) {
      const next=await fetch('/',{cache:'no-store'});
      const root=new DOMParser().parseFromString(await next.text(),'text/html');
      if (!$('#queue-version',root)) return;
      const newHistory=$('#history',root);
      const current=$('#history');
      $('.scroll',current).replaceWith($('.scroll',newHistory));
      $('#empty').replaceWith($('#empty',newHistory));
      $('.metrics').replaceWith($('.metrics',root));
      // Keep the Broadsheet Exposure Bar synced when background runs finish.
      if ($('.exposure-bar-wrap') && $('.exposure-bar-wrap',root))
        $('.exposure-bar-wrap').replaceWith($('.exposure-bar-wrap',root));
      $('header').replaceWith($('header',root));
      $('#main > .alert')?.remove();
      if ($('#main > .alert',root)) $('#main').prepend($('#main > .alert',root));
      version.dataset.version=$('#queue-version',root).dataset.version;
      applyFilters();
    }
  } catch {notify('Could not refresh the inbox. Retrying…');}
  setTimeout(monitorQueue,document.querySelector('.run[data-status=Processing]')?500:5000);
}
if ($('#queue-version')) setTimeout(monitorQueue,document.querySelector('.run[data-status=Processing]')?500:5000);

// Only animate when the server returned an approved row for this submission.
function showRecordedApproval() {
  let key;
  try {
    key = sessionStorage.getItem('approvalRequest');
    sessionStorage.removeItem('approvalRequest');
  } catch { return; }
  if (!key) return;
  const row = all('.run[data-status="Approved"]').find(r=>r.dataset.post===key);
  if (!row) return;
  const ref = $('td small', row).textContent;
  notify(ref + ' approved. No payment sent.');
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const target = $('.metrics [data-filter="Ready for ERP"]');
  const badge = document.createElement('span');
  badge.className = 'approval-slip';
  badge.textContent = ref + '  ' + $('td.num',row).textContent;
  document.body.append(badge);
  const rect = target.getBoundingClientRect();
  const x = rect.left + (rect.width - badge.offsetWidth)/2;
  const y = rect.top + rect.height/2;
  badge.animate([{transform:'translate(40vw,55vh)'}, {
    transform:'translate('+x+'px,'+y+'px) scale(.72)',opacity:0
  }],{duration:720,easing:'ease-out'}).onfinish=()=>badge.remove();
  target.animate([{background:'#D8F1E5'}, {background:'#FCFBF7'}],{duration:850,delay:420});
}

// =============================================================================
// DATA IMPORT: 2-STEP AUTO-VALIDATE PREVIEW -> EXPLICIT CONFIRM & IMPORT
// Fully delegated on document so replacing #main after import #1 never breaks import #2.
// =============================================================================
const IMPORT_TABLE_LABELS = {
  Vendors: 'Suppliers',
  PO_Lines: 'Purchase Orders',
  Receipts: 'Goods Receipts',
  Prior_Approvals: 'Prior Approvals',
  Terms: 'Contract Terms',
  Advances: 'Advances',
};
const IMPORT_ENGINE_LABELS = {
  'Canonical Importer (exact schema)': 'Exact template match',
  'Deterministic Sheet Mapper': 'Automatic column match',
  'Gemini Schema Agent': 'AI column match',
  'Gemini Schema Agent (self-corrected)': 'AI column match (verified)',
};
const IMPORT_JUNK_NAMES = new Set(['desktop.ini', '.ds_store', 'thumbs.db']);
let stagedImport = null;

function importEls() {
  return {
    status: $('#import-status'),
    error: $('#import-error'),
    preview: $('#import-preview'),
  };
}

function resetImportPreview(clearInputs = false) {
  stagedImport = null;
  const { status, error, preview } = importEls();
  if (status) { status.hidden = true; status.textContent = ''; }
  if (error) { error.hidden = true; error.replaceChildren(); }
  if (preview) { preview.hidden = true; preview.replaceChildren(); }
  if (clearInputs) all('[data-import-input]').forEach(inp => { inp.value = ''; });
}

function showImportError(message) {
  const { status, error, preview } = importEls();
  if (status) { status.hidden = true; status.textContent = ''; }
  if (preview) { preview.hidden = true; preview.replaceChildren(); }
  if (!error) return notify(message);
  error.replaceChildren();
  const title = document.createElement('strong');
  title.textContent = 'Could not validate selected files';
  const body = document.createElement('div');
  body.textContent = message;
  const link = document.createElement('a');
  link.href = '/samples/procurement.xlsx';
  link.textContent = 'Download sample Excel workbook';
  error.append(title, body, link);
  error.hidden = false;
}

// Recursively traverse dropped folders via webkitGetAsEntry(), draining 100-item readEntries batches.
async function walkFileEntry(entry, prefix = '') {
  if (!entry) return [];
  if (entry.isFile) {
    return new Promise(resolve => {
      entry.file(
        file => resolve([{ file, path: prefix ? prefix + '/' + file.name : file.name }]),
        () => resolve([])
      );
    });
  }
  if (entry.isDirectory) {
    const reader = entry.createReader();
    const children = [];
    while (true) {
      const batch = await new Promise(resolve => reader.readEntries(resolve, () => resolve([])));
      if (!batch || !batch.length) break;
      children.push(...batch);
    }
    const nextPrefix = prefix ? prefix + '/' + entry.name : entry.name;
    const nested = await Promise.all(children.map(ch => walkFileEntry(ch, nextPrefix)));
    return nested.flat();
  }
  return [];
}

async function collectDroppedFiles(dataTransfer) {
  const items = Array.from(dataTransfer?.items || []);
  const entries = items.map(it => it.webkitGetAsEntry?.()).filter(Boolean);
  if (entries.length) {
    const walked = await Promise.all(entries.map(en => walkFileEntry(en, '')));
    return walked.flat();
  }
  return Array.from(dataTransfer?.files || []).map(file => ({
    file,
    path: file.webkitRelativePath || file.name,
  }));
}

// Strip Office temp locks (~$*), OS junk (desktop.ini, .DS_Store, Thumbs.db), dotfiles, and non-spreadsheets.
function filterImportFiles(entries) {
  const valid = [];
  const junkNames = [];
  const seen = new Set();
  for (const item of entries) {
    const rawPath = item.path || item.file.webkitRelativePath || item.file.name;
    const base = rawPath.split('/').pop().split('\\').pop();
    const low = base.toLowerCase();
    if (base.startsWith('~$') || base.startsWith('.') || IMPORT_JUNK_NAMES.has(low) ||
        !(low.endsWith('.xlsx') || low.endsWith('.csv'))) {
      junkNames.push(base);
      continue;
    }
    // Keep paths unique if duplicate filenames sit inside nested subdirectories.
    let uploadName = rawPath;
    if (seen.has(uploadName)) uploadName = `${seen.size + 1}_${base}`;
    seen.add(uploadName);
    valid.push({ file: item.file, path: uploadName });
  }
  return { valid, junkNames };
}

// Render dry-run preview strictly via DOM APIs (textContent) to prevent XSS from untrusted Excel headers.
function renderImportPreview(payload, junkNames) {
  const { status, error, preview } = importEls();
  if (status) { status.hidden = true; status.textContent = ''; }
  if (error) { error.hidden = true; error.replaceChildren(); }
  if (!preview) return;
  preview.replaceChildren();

  const rep = payload.report || {};
  const repl = payload.replacing || {};

  const head = document.createElement('div');
  head.className = 'import-preview-head';
  const headLeft = document.createElement('div');
  const strong = document.createElement('strong');
  strong.textContent = `Ready to import ${(rep.mapped || []).length} sheet(s)`;
  const sub = document.createElement('p');
  sub.textContent = IMPORT_ENGINE_LABELS[rep.engine] || rep.engine || 'Validated';
  headLeft.append(strong, sub);
  head.append(headLeft);

  const replaceBanner = document.createElement('div');
  replaceBanner.className = 'import-preview-replace';
  const repStrong = document.createElement('b');
  repStrong.textContent = `Will replace "${repl.dataset || 'current dataset'}"`;
  const repSpan = document.createElement('span');
  repSpan.textContent = ` (${repl.suppliers || 0} suppliers · ${repl.po_lines || 0} purchase orders · ${repl.receipts || 0} goods receipts). Existing invoice approvals carry forward.`;
  replaceBanner.append(repStrong, repSpan);

  const list = document.createElement('div');
  list.className = 'import-preview-tables';
  for (const m of (rep.mapped || [])) {
    const row = document.createElement('div');
    row.className = 'import-preview-row';
    const top = document.createElement('div');
    top.className = 'import-preview-row-top';
    const nameEl = document.createElement('b');
    const friendlyTarget = IMPORT_TABLE_LABELS[m.target] || m.target;
    nameEl.textContent = `${m.tab} → ${friendlyTarget}`;
    const countEl = document.createElement('span');
    countEl.textContent = `${m.rows} row(s)`;
    top.append(nameEl, countEl);
    row.append(top);

    if (m.column_pairs && m.column_pairs.length) {
      const chips = document.createElement('div');
      chips.className = 'import-preview-chips';
      for (const pair of m.column_pairs) {
        const chip = document.createElement('span');
        chip.textContent = `"${pair.raw}" → ${pair.target.replace(/_/g, ' ')}`;
        chips.append(chip);
      }
      row.append(chips);
    }
    list.append(row);
  }

  const meta = document.createElement('div');
  meta.className = 'import-preview-meta';
  const parts = [];
  if (rep.skipped_count) parts.push(`${rep.skipped_count} cancelled/summary row(s) will be skipped`);
  if (rep.ignored_count) parts.push(`${rep.ignored_count} unrelated sheet(s) ignored`);
  if (junkNames.length) parts.push(`${junkNames.length} temp/system file(s) skipped (${junkNames.slice(0, 3).join(', ')})`);
  meta.textContent = parts.length ? parts.join(' · ') : 'All rows passed balance and schema validation.';

  const actions = document.createElement('div');
  actions.className = 'import-preview-actions';
  const confirmBtn = document.createElement('button');
  confirmBtn.type = 'button';
  confirmBtn.className = 'btn-confirm-import';
  confirmBtn.setAttribute('data-import-confirm', '');
  confirmBtn.textContent = 'Confirm & Import';
  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'btn-cancel-import';
  cancelBtn.setAttribute('data-import-cancel', '');
  cancelBtn.textContent = 'Cancel';
  actions.append(confirmBtn, cancelBtn);

  preview.append(head, replaceBanner, list, meta, actions);
  preview.hidden = false;
  confirmBtn.focus();
}

async function previewImportFiles(form, rawEntries) {
  if (!form || !rawEntries.length) return;
  const { valid, junkNames } = filterImportFiles(rawEntries);
  if (!valid.length) {
    resetImportPreview(true);
    return showImportError('No Excel (.xlsx) or CSV (.csv) spreadsheets were found in your selection.');
  }
  if (valid.length > 20) {
    resetImportPreview(true);
    return showImportError(`Found ${valid.length} spreadsheets; please select up to 20 files at once.`);
  }
  const totalBytes = valid.reduce((sum, x) => sum + (x.file.size || 0), 0);
  if (totalBytes > 11500000) {
    resetImportPreview(true);
    return showImportError('Selected spreadsheets exceed the 12 MB upload limit.');
  }

  const { status, error, preview } = importEls();
  if (error) { error.hidden = true; error.replaceChildren(); }
  if (preview) { preview.hidden = true; preview.replaceChildren(); }
  if (status) {
    status.textContent = `Validating ${valid.length} spreadsheet(s)...`;
    status.hidden = false;
  }

  const csrf = $('input[name="csrf"]', form)?.value || '';
  const fd = new FormData();
  fd.append('csrf', csrf);
  fd.append('key', 'preview-' + Date.now());
  for (const item of valid) fd.append('files', item.file, item.path);

  try {
    const res = await fetch('/imports/preview', {
      method: 'POST',
      body: fd,
      headers: { Accept: 'application/json' },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      resetImportPreview(true);
      return showImportError(data.detail || 'Validation failed. Please check the spreadsheet columns.');
    }
    stagedImport = { form, files: valid, junkNames };
    renderImportPreview(data, junkNames);
  } catch {
    resetImportPreview(true);
    showImportError('Could not reach the server to validate your files. Please try again.');
  }
}

async function confirmStagedImport(btn) {
  if (!stagedImport || !stagedImport.files.length) return;
  const activeForm = $('[data-import-form]') || stagedImport.form;
  const csrf = $('input[name="csrf"]', activeForm)?.value || '';
  const reqKey = (window.crypto?.randomUUID ? window.crypto.randomUUID() : String(Date.now()) + '-' + Math.random().toString(16).slice(2));

  btn.disabled = true;
  btn.textContent = 'Importing...';
  const fd = new FormData();
  fd.append('csrf', csrf);
  fd.append('key', reqKey);
  for (const item of stagedImport.files) fd.append('files', item.file, item.path);

  let commitData;
  try {
    const res = await fetch('/imports', {
      method: 'POST',
      body: fd,
      headers: { Accept: 'application/json' },
    });
    commitData = await res.json().catch(() => ({}));
    if (!res.ok) {
      btn.disabled = false;
      btn.textContent = 'Confirm & Import';
      return showImportError(commitData.detail || 'Import could not be saved.');
    }
  } catch {
    btn.disabled = false;
    btn.textContent = 'Confirm & Import';
    return showImportError('Network error before import completed. Your existing data was not changed.');
  }

  // POST /imports succeeded! Keep UI refresh in a separate try/catch so a refresh hiccup never claims the import failed.
  stagedImport = null;
  const msg = `Imported ${commitData.mapped || 0} sheet(s)` + (commitData.skipped ? ` · ${commitData.skipped} row(s) skipped` : '');
  try {
    const pageRes = await fetch('/imports', { cache: 'no-store' });
    if (!pageRes.ok) throw new Error('Refresh failed');
    const updated = new DOMParser().parseFromString(await pageRes.text(), 'text/html');
    const nextMain = $('#main', updated);
    if (!nextMain) throw new Error('Missing main');
    $('#main').replaceChildren(...nextMain.childNodes);
    // Sync the global top header bar as well so the active dataset name and version update immediately.
    if ($('header') && $('header', updated)) $('header').replaceWith($('header', updated));
    notify(msg);
    $('#last-import-report')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch {
    notify(msg + '. Reloading to display the updated report...');
    location.assign('/imports');
  }
}

// Delegated Data Import interactions: click/keyboard browse, file/folder picker change, drag/drop, Confirm & Cancel.
document.addEventListener('click', e => {
  const confirmBtn = e.target.closest('[data-import-confirm]');
  if (confirmBtn) return confirmStagedImport(confirmBtn);
  if (e.target.closest('[data-import-cancel]')) {
    resetImportPreview(true);
    notify('Import cancelled. Existing records were not changed.');
    return;
  }
  const zone = e.target.closest('[data-import-dropzone]');
  if (zone && !e.target.matches('input[type="file"]')) {
    const input = $('[data-import-input]', zone);
    if (input) input.click();
  }
});

document.addEventListener('keydown', e => {
  const zone = e.target.closest('[data-import-dropzone]');
  if (!zone) return;
  if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault();
    const input = $('[data-import-input]', zone);
    if (input) input.click();
  }
});

document.addEventListener('change', e => {
  if (!e.target.matches('[data-import-input]')) return;
  const form = e.target.closest('[data-import-form]');
  const picked = Array.from(e.target.files || []).map(file => ({
    file,
    path: file.webkitRelativePath || file.name,
  }));
  if (picked.length) previewImportFiles(form, picked);
});

document.addEventListener('dragover', e => {
  const zone = e.target.closest('[data-import-dropzone]');
  if (!zone) return;
  e.preventDefault();
  zone.classList.add('drag');
});

document.addEventListener('dragleave', e => {
  const zone = e.target.closest('[data-import-dropzone]');
  if (!zone || zone.contains(e.relatedTarget)) return;
  zone.classList.remove('drag');
});

document.addEventListener('drop', async e => {
  const zone = e.target.closest('[data-import-dropzone]');
  if (!zone) return;
  e.preventDefault();
  zone.classList.remove('drag');
  const form = zone.closest('[data-import-form]');
  const entries = await collectDroppedFiles(e.dataTransfer);
  if (entries.length) previewImportFiles(form, entries);
});

const connectionAlert = $('#connection-alert');
if (document.body.dataset.page === 'queue') {
  const alertKey = 'dismissedConnectionWarning';
  try {
    if (!connectionAlert) sessionStorage.removeItem(alertKey);
    else if (sessionStorage.getItem(alertKey) === connectionAlert.textContent) connectionAlert.remove();
  } catch { /* Storage is optional. */ }
  connectionAlert?.querySelector('button').addEventListener('click', () => {
    connectionAlert.remove();
    try { sessionStorage.setItem(alertKey, connectionAlert.textContent); } catch {}
  });
}

// Automatically highlight the printed supplier GSTIN/name on the left PDF Light-Table in State 1
// so the human can verify it visually in a single glance without clicking anything first.
function autoLocateSupplier() {
  const card = $('[data-auto-locate]');
  if (!card) return;
  const preferred = card.dataset.autoLocate || 'identity';
  const fallback = preferred === 'identity' ? 'supplier' : 'identity';
  const fields = all('[data-locate][data-box]');
  const target = fields.find(f => f.dataset.locate === preferred && f.dataset.box && f.dataset.box !== 'null')
    || fields.find(f => f.dataset.locate === fallback && f.dataset.box && f.dataset.box !== 'null');
  if (target) {
    setTimeout(() => focusField(target), 80);
  }
}
autoLocateSupplier();
