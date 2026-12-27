const $=q=>document.querySelector(q), main=$('article'), modal=$('dialog')
const icon=n=>`<svg aria-hidden="true"><use href="#${n}"/></svg>`
const money=n=>'₹'+n.toLocaleString('en-IN')
const status={price:['Price variance','amber'],receipt:['Missing receipt','amber'],ready:['Ready for approval','blue'],wait:['Waiting for supplier','slate'],warehouse:['Waiting for receiving','slate'],approved:['Approved','green'],rejected:['Rejected','rose']}
const tag=r=>`<span class="tag ${status[r.s][1]}">${status[r.s][0]}</span>`
const button=(label,action,style='border')=>`<button class="${style}" onclick="${action}">${label}</button>`
const fields=(a,b)=>`<div class="row line"><span class="quiet">${a}</span><strong>${b}</strong></div>`
const escapeText=v=>v.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
let rows,page,filter,r,timer
function reset(){
rows=[{id:'44',s:'price',po:'A',qty:10,rate:1200,grn:'R-A',open:59000,free:30,received:80,billed:50,ordered:100},
{id:'48',s:'receipt',po:'B',qty:5,rate:1000,grn:'R-B',open:23600,free:0,received:0,billed:0,ordered:20},
{id:'45',s:'ready',po:'C',qty:6,rate:2000,grn:'DC-719',open:28320,free:12,received:12,billed:0,ordered:12}]
rows.forEach((x,i)=>Object.assign(x,{vendor:i===2?'Kaveri Controls LLP':'Meridian Drives Pvt Ltd',time:['09:12','09:04','08:51'][i],log:['Supplier PDF received','Read invoice and checked purchasing records'],expected:i===2?2000:1000}))
modal.close();$('#toast').hidden=true;go(0)}
const gross=x=>Math.round(x.qty*x.rate*1.18)
const open=x=>['price','receipt','ready'].includes(x.s)
const wait=x=>['wait','warehouse'].includes(x.s)
function nav(){
$('aside').innerHTML='<div class="logo"><i>Z</i>zamp</div><div class="label">Accounts payable</div>'+['My work','Inbox','Follow-ups','Balances','Settings'].map((n,i)=>button(icon(['list-checks','inbox','clock-3','wallet','layers'][i])+n+'<span>'+[rows.filter(open).length,rows.length,rows.filter(wait).length,'',''][i]+'</span>',`go(${i})`,page===i?'selected':'')).join('')+'<div class="end pad"><b>AP reviewer</b><small>Test workspace</small><small>No live connections</small></div>'}
function go(i,f='All'){
page=i;filter=f;nav();window.scrollTo(0,0)
if(i===3)return balances()
if(i===4)return settings()
let data=rows.filter(x=>i===1|| (i===2?wait(x):open(x)))
if(f==='Exceptions')data=data.filter(x=>x.s==='price'||x.s==='receipt')
if(f==='Ready')data=data.filter(x=>x.s==='ready')
const metrics=[['Exceptions','circle-alert',rows.filter(x=>['receipt','price'].includes(x.s)).length,'Resolve a mismatch'],['Ready','circle-check',rows.filter(x=>x.s==='ready').length,'Confirm the match'],['Follow-ups','clock-3',rows.filter(wait).length,'Track pending replies']]
main.innerHTML=`<h1>${['My work','Inbox','Follow-ups'][i]}</h1><p>${['Resolve exceptions and approve matched invoices.','All supplier emails and earlier revisions stay here.','See who owes you a response and what happens next.'][i]}</p>`+
(i===0?'<div class="metrics">'+metrics.map(([n,ic,v,sub],j)=>button(`<span>${icon(ic)} ${n==='Ready'?'Ready for approval':n}</span><b>${v}</b><small>${sub}</small>`,j===2?'go(2)':`go(0,'${filter===n?'All':n}')`,'metric '+(filter===n?'active':''))).join('')+'</div>':'')+
`<section class="card"><div class="row pad"><h2>${i===0&&filter==='All'?'Open invoices':i===2?'Awaiting response':filter==='All'?'All invoices':filter} · ${data.length}</h2><input type="search" aria-label="Search invoices" placeholder="Search supplier or invoice" oninput="searchRows(this.value)"></div><table><thead><tr><th>Invoice / Supplier</th><th>Gross amount</th><th>Status</th><th>Next action</th><th>Received</th></tr></thead><tbody>${data.map(x=>`<tr data-id="${x.id}" onclick="review('${x.id}')"><td><button>INV-${x.id}</button><small>${x.vendor}</small></td><td><strong>${money(gross(x))}</strong></td><td>${tag(x)}</td><td>${action(x)}</td><td>${x.time}</td></tr>`).join('')}</tbody></table><p class="pad" id="empty" ${data.length?'hidden':''}>${data.length?'No matching invoices':i===2?'No requests are outstanding.':'No invoices here. Check Inbox for previous decisions.'}</p></section>`+
(i===0&&rows.some(x=>x.s==='price')?'<div class="hint"><b>Try the exception first.</b> Open INV-44 to compare the billed rate with PO-A. Every decision stays in this browser.</div>':'')}
function searchRows(q){let n=0;document.querySelectorAll('tbody tr').forEach(x=>{x.hidden=!x.innerText.toLowerCase().includes(q.toLowerCase())&&!x.textContent.toLowerCase().includes(q.toLowerCase());if(!x.hidden)n++});$('#empty').hidden=!!n}
function action(x){return {price:'Check +20% unit rate',receipt:'Request receipt from warehouse',ready:x.id==='44-R1'?'Review corrected price':'Review & approve',wait:'Check supplier reply',warehouse:'Check receipt update',approved:'View posted balances',rejected:x.child?'Open corrected revision':'View decision'}[x.s]}
function review(id){
r=rows.find(x=>x.id===id);nav();window.scrollTo(0,0)
const x=r,clean=x.po==='C',bill=gross(x),msg={price:'The supplier billed ₹1,200 per unit. PO-A allows ₹1,000. The excess is ₹2,000 before GST and ₹2,360 including GST.',receipt:'The supplier claims five motors. Receiving has not confirmed R-B. No quantity can be approved yet.',ready:clean?'Delivery reference DC-719 uniquely links this invoice to PO-C. Verify the inferred order before approving.':x.id==='44-R1'?'The supplier corrected ₹1,200 to ₹1,000 per unit. The new total is ₹2,360 lower. Both revisions share one claim.':'Receiving confirmed five motors. The quantity, price and GST now match.',wait:'The original invoice was rejected. The request is awaiting a supplier reply. No balances have changed.',warehouse:'Receiving has been asked to confirm R-B. No balances have changed.',approved:'The approval and allocation are recorded. No payment was sent.',rejected:x.child?'The supplier replied. The corrected revision has its own review.':'This invoice was rejected. No balances changed.'}
main.innerHTML=`${button('← '+['My work','Inbox','Follow-ups','Balances'][page],'go(page,filter)','quiet')}<div class="row"><div><h1>INV-${x.id} ${tag(x)}</h1><p>${x.vendor} · Email attachment · ${x.time}</p></div><h1>${money(bill)}</h1></div><div class="grid"><section class="card viewer"><div class="row pad"><b>Invoice PDF</b><a href="${img(x)}" target="_blank">Open full size ↗</a></div><div class="sheet"><img alt="Original invoice page" src="${img(x)}"><mark style="top:${clean?45.8:40.5}%"></mark></div></section>
<div><section class="card pad"><h2>${action(x)}</h2><p style="margin-top:10px">${msg[x.s]}</p>${x.child?button('View replacement',`review('44-R1')`):x.id==='44-R1'?button('View original',`review('44')`):''}</section>
<section class="card pad"><h3>${clean?'Drive controller':'Drive motor assembly'} · PO-${x.po}</h3>${fields('Ordered / received / previously billed',x.ordered+' / '+x.received+' / '+x.billed)}${fields('Claimed / available at review',x.qty+' / '+x.free+' units') }${fields('Receipt reference',x.grn)}${fields('Invoice rate / PO rate before GST',money(x.rate)+' / '+money(x.expected))}${fields('GST · 18%',money(bill-x.qty*x.rate))}${fields('Invoice total',money(bill))}</section>
<section class="card pad"><h3>Audit timeline</h3>${x.log.map(t=>`<p class="line">${escapeText(t)}</p>`).join('')}</section><section class="card actions pad">${controls(x)}</section></div></div>`}
function img(x){return (x.id==='45'?'45-unfamiliar':x.id)+'.jpg'}
function controls(x){
let back=button('Back to queue','go(0)','quiet')
if(x.s==='ready')return button('Reject','reject()','red')+button('Review & approve','confirmApproval()','primary')
if(x.s==='price')return button('Reject only','reject()','red')+button('Review correction request','draft()','primary')
if(x.s==='receipt')return back+button('Request receipt','draft()','primary')
if(wait(x))return back+button(x.s==='wait'?'Simulate corrected reply':'Simulate receipt confirmation','reply()','primary')
return button('View balances','go(3)')+button('Next open invoice','next()','primary')}
function next(){page=0;filter='All';const x=rows.find(open);if(x)review(x.id);else go(0)}
function show(title,body,action,label){
modal.innerHTML=`<h2>${title}</h2><div style="margin:18px 0">${body}</div><div class="row">${button('Cancel','modal.close()') }${button(label,action,'primary')}</div>`;modal.showModal();modal.querySelector('button').focus()}
function confirmApproval(){
if(r.s!=='ready')return
show('Approve INV-'+r.id+'?',fields('Gross allocation',money(gross(r)))+fields('PO-'+r.po+' value',money(r.open)+' → '+money(r.open-gross(r)))+fields('Open order units',(r.ordered-r.billed)+' → '+(r.ordered-r.billed-r.qty))+fields(r.grn+' unbilled units',r.free+' → '+(r.free-r.qty))+'<p>Records approval only — no payment sent.</p>','approve()','Confirm approval')}
function approve(){if(r.s!=='ready'||!modal.open)return;modal.close();r.s='approved';r.log.push('AP reviewer approved '+money(gross(r))+' against PO-'+r.po);review(r.id)}
function reject(){show('Reject this invoice?','<label>Reason<textarea id="reason" required></textarea></label>Balances will stay unchanged.','decline()','Confirm rejection')}
function decline(){let field=$('#reason');if(!field.value.trim()){field.focus();return}r.log.push('Rejected by AP · '+field.value.trim());r.s='rejected';modal.close();review(r.id)}
function draft(){const vendor=r.s==='price';show(vendor?'Request a corrected invoice':'Request proof of receipt',`<label>${vendor?'To Meridian Drives · Original email thread':'To Warehouse · Receiving team'}<textarea id="reason">${vendor?'Please revise INV-44. The net unit rate is ₹1,200 versus ₹1,000 agreed on PO-A. Please reply here with the corrected PDF.':'Please confirm how many motors were received against PO-B, reference R-B. INV-48 claims five units.'}</textarea></label><p>Simulation only. No message leaves the browser.</p>`,'requestUpdate()',vendor?'Simulate rejection & request':'Simulate request')}
function requestUpdate(){const v=r.s==='price';if(!$('#reason').value.trim())return;r.log.push((v?'Rejected · Supplier request':'Warehouse request')+' · '+$('#reason').value);r.s=v?'wait':'warehouse';modal.close();go(2)}
function reply(){if(!wait(r))return
if(r.s==='wait'){r.s='rejected';r.child=true;r.log.push('Same sender and thread · INV-44-R1 received');rows.unshift({...r,id:'44-R1',rate:1000,time:'10:08',child:false,s:'ready',log:['Linked to rejected INV-44','Rechecked the corrected PDF against PO-A and R-A']})}
else{r.s='ready';r.free=r.received=5;r.log.push('Receipt R-B confirmed · Five units. Invoice rechecked.')}
go(0)}
function balances(){main.innerHTML='<h1>Balances</h1><p>Approved invoices consume order and receipt balances. Pending claims reserve nothing.</p><section class="card"><table><thead><tr><th>Order</th><th>Open value</th><th>Receipt</th><th>Unbilled units</th><th>Approval</th></tr></thead><tbody>'+rows.filter(x=>!x.child).map(x=>{let ok=x.s==='approved';return `<tr><td>PO-${x.po}</td><td>${money(x.open-(ok?gross(x):0))}</td><td>${x.grn}</td><td>${x.free-(ok?x.qty:0)}</td><td>${ok?button('INV-'+x.id,`review('${x.id}')`):'—'}</td></tr>`}).join('')+'</tbody></table></section>'}
function settings(){main.innerHTML='<h1>Settings</h1><p>Setup is separate from daily review. Connections are simulated here.</p><section class="card pad"><h2>Workspace connections</h2>'+fields('Gmail · Supplier attachments','Demo inbox')+fields('Procurement · Orders and receipts','Demo snapshot')+fields('Invoice extraction','Pre-filled examples')+fields('Approval policy','Individual confirmation')+'</section><section class="card pad"><h2>Try the journey</h2><p>Approve INV-45. Resolve INV-44 by requesting a revision. Ask receiving about INV-48. Check the resulting balances and earlier revisions in Inbox. Reset demo restores everything.</p></section>'}
modal.addEventListener('keydown',e=>{if(e.key==='Enter'&&e.target.tagName!=='TEXTAREA')e.preventDefault()})
reset()
