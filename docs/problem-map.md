# Zamp PS-1 | Problem map

**27 Dec · Core MVP and happy path** — A supplier emails the central AP inbox. The system retrieves attachments and thread context, syncs SQL/Excel purchasing records, extracts and verifies the invoice, matches orders and receipts, reconciles existing advances and presents a decision to AP. Vendor corrections include drafting, reply detection, revision linking and revalidation. Only individual human approval posts balances and history. Manual uploads and imports remain available.

Tick a row when its design is agreed. Build and testing progress live in the timeline.

## Design checklist

- [x] **01 · Intake** — Monitor Gmail (`gmail.readonly` 15s auto-sync polling with `"Not spam"` `labelAdded` pickup; raw Spam ignored) and sync SQL/Excel records. Keep manual input available.
- [x] **02 · Read invoices** — Extract fields and rows across scans, layouts and pages without PO values. Retain each field’s PDF location for highlighting.
- [x] **03 · Verify extraction** — Check arithmetic and independently reread critical numbers. Highlight uncertainty for AP to inspect and correct against the PDF. Rerun checks and three-way matching. Never infer missing values from the PO or receipt.
- [x] **04 · Verify identity** — Check supplier, buyer and vendor status. Flag blocked suppliers for review.
- [x] **05 · Find the right orders** — One flow with 06. Propose supported partial and consolidated allocations. Show competing matches or conflicts for human review.
- [x] **06 · Match goods** — Compare invoice, PO and buyer receipt line by line. Check remaining quantities and flag unsupported unit conversions or bundles.
- [x] **07 · Reconcile amounts** — Compare on the same tax basis. Apply tolerance to agreed components, check caps and required proof for variable charges, and always flag unauthorised charges or reduced benefits.  Demo limits: 2% and ₹2,000. Reconcile prior advances exactly once. Payment execution stays outside scope.
- [x] **08 · Check history** — Block confirmed duplicate approvals. Check PO quantity, receipt quantity and PO value separately. Flag excess billing and uncertain repeats. Allow supported partial bills and recheck linked corrections. Flag 3 of 5 or ₹5,000 over 30 days. Warn all competing claims without reserving balances. Require acknowledgement and a reason, then recheck the others after approval.
- [x] **09 · Resolve discrepancies** — Draft corrections for AP, detect replies, link replacements and revalidate. No automatic sending.
- [x] **10 · Approve and record** — One human decision per invoice. Show the evidence, update balances once after approval and retain history.

See the [timeline](timeline.md) for remaining release checks.
