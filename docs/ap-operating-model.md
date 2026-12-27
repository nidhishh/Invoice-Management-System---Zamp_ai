# How AP gets from a supplier invoice to a decision

**Operating model for PS-1 · 27 December 2026 · Proposed for review**

## Design objective

Reduce the human work required to get each emailed invoice to a correct, explained decision and reconcile the resulting balances. The AP executive should never have to enter the same fact twice. A clean invoice needs no transcription, lookup, calculation, routing or manual balance update. The authorised person makes one decision with an explicit confirmation. That is a design target, not a measurement.

**What Zamp asks for.** The ASA Case Study Candidate Guide, pages 2–3 and 6–7, describes a mid-size company receiving hundreds of PDF invoices each month by email. PS-1 calls for real execution, a reasoned decision with visible intermediate steps, and two to four meaningful edge cases. Keep a live run view and a searchable dashboard of outcomes. The five-minute demonstration must show a live success and at least one exception. Delegation, receiving controls and approval posting are our design choices.

### The work we intend to remove

| Stage | System does automatically | When a person acts |
|---|---|---|
| Ingest | Retrieve the PDF and thread, deduplicate delivery and start the review. | Only for failed intake or uncertain revision linkage. |
| Read and verify | Extract independently of purchasing data, locate evidence and identify missing or conflicting fields. | Correct a transcription from the PDF or request better evidence. Never invent missing data. |
| Match and reconcile | Refresh purchasing records, resolve supported splits, check each PO and receipt, compare tax-normalised prices, apply tolerance and history rules, check advances and duplicates. | Resolve a specific blocker or acknowledge contention. No routine rekeying or PO search. |
| Decide and route | State the outcome, explain why, show the financial impact and select the authorised decision-maker. | A qualified person approves once or rejects with a reason. A clean escalation requires no intermediate AP sign-off. |
| Record | Recheck under lock, commit the approved allocations, advances, balances and audit history together and re-evaluate competing claims. | No manual ledger reconciliation. If evidence changed, review the changed facts before deciding again. |

## 1. Customer and authority

**Proposed customer.** A purchasing business with one buying entity, a central AP mailbox, hundreds of supplier PDFs each month and a receiving team that counts goods. Partial deliveries and consolidated invoices are common. The finance team already maintains purchasing records in an ERP or controlled workbook. Company size and headcount are unverified. The important qualification is reliable buyer-side evidence.

**Primary user.** An AP executive owns each claim from arrival until decision. An AP lead handles unassigned work, reassignment, escalations and exceptions to policy. Receiving, procurement and suppliers answer specific questions in their existing systems. They do not need to sign into this product for the case study.

### Preferred authority model — Option C

AP owns resolution. The policy determines who signs. Delegate by the full validated invoice gross in the configured currency before advance deductions. Evaluate the whole invoice once across all PO splits. This basis is a proposal to validate. No amount limit has been supplied.

| Decision condition, checked in order | Route | Human input |
|---|---|---|
| Confirmed approved duplicate | Block and link the original | None to prevent a second posting. AP can investigate a disputed identity. |
| Missing, conflicting or stale evidence, failed control or unresolved match | Hold and name the exact blocker | Resolve only the missing evidence. Seniority cannot bypass a failed check. |
| Valid claim with a competing allocation | Surface conflicts to the authorised reviewer | Require explicit selection, acknowledgement and a reason at decision time. No reservation. |
| All mandatory checks pass, within delegated authority and no policy escalation | Ready for AP approval | AP confirms once. |
| Checks pass but above the limit or subject to a higher approval rule | Route directly to the designated approver with the same evidence | One authorised decision. AP can track it without forwarding or signing a second time. |
| Authority, currency coverage or approver is undefined | Hold for policy resolution | An authorised administrator resolves the gap. Never assume unlimited authority. |

A matching tolerance answers whether the invoice agrees with the purchase. An approval limit answers who may sign. A small invoice with an unresolved overcharge stays blocked. A large clean one routes to its authorised approver. Any material revision invalidates the earlier proposal and reruns matching and authority selection. Submission and routing consume nothing.

The automated outcome is visible before human sign-off. For example, “Matched against PO-C and DC-719. Six units claimed against twelve available. ₹14,160 gross. Awaiting authorised approval.” It must be possible to inspect the checks without manually repeating them.

**Already agreed.** Individual human confirmation, a reason for rejection, no automatic sending, no bulk approvals, no ERP writes and no payment execution. See [decision log](decisions.md) and [product requirements](invoice-review-PRD.md).

## 2. Who owns each fact?

| Question | Authority | Product responsibility |
|---|---|---|
| What did the supplier claim? | Original PDF and subsequent supplier revisions | Preserve bytes, sender, thread, attachment, page and highlighted evidence. Never fill a missing amount from the PO. |
| Who is eligible and what was agreed? | Vendor master and approved PO maintained by procurement | Read the current approved version. Surface competing candidates and missing terms. |
| What arrived? | Buyer receiving record | Match counted units. A delivery note can locate a receipt but cannot prove the buyer counted goods. |
| What was already billed or prepaid? | Opening approvals and advance register plus unique local postings | Show remaining capacity before and after each proposed allocation. Avoid counting a posting again when upstream data catches up. |
| What may proceed? | Configured policy and authorised human | Apply rules deterministically. Freeze the evidence and decision in an audit record. |
| Was it booked or paid? | Finance or treasury in the ERP or bank | Outside this workflow. Never label an approved invoice paid, booked or exported without downstream confirmation. |

Gmail provides documents. SQL or Excel supplies the purchasing snapshot. The application reconciles these sources and records its own approval ledger. During the pilot the ledger is authoritative only for approvals recorded here. If parallel approvals occur elsewhere and cannot be reconciled, hold the affected invoice until finance confirms the balance.

AI may extract, identify evidence, suggest a match, explain differences and draft a question. Rules perform arithmetic, apply thresholds and enforce hard stops. Only a person may accept a competing allocation, attest a reading correction, confirm uncertain linkage, send a request or decide the invoice. No one can use a reason field to bypass a failed mandatory check.

## 3. One claim, one accountable AP owner

An email may have multiple invoices. A claim may have multiple emails, attempts and revisions. AP works on the claim. Each earlier document and decision remains accessible. A replay creates no new task. An uncertain relationship is held for AP confirmation.

Keep three separate facts on each claim.

- **Decision** — pending, approved or rejected for the current revision. A confirmed duplicate is blocked and linked to its original. A superseded revision remains historical.
- **Who acts next** — AP, receiving, procurement, supplier, finance approver or support. AP keeps ownership even when another party owes information.
- **Follow-up** — question, recipient, evidence requested, sent time, next check and escalation owner. A draft alone leaves the action with AP. Confirm dispatch before starting the follow-up clock. A reply triggers rechecking, never approval.

The owner may request clarification while a decision is pending. Reject only when AP has decided that this submitted version is unacceptable. A supplier can replace a rejected revision without erasing it. A clarification that resolves the original question can preserve the current revision. Close each outstanding question independently. Do not clear other blockers when one answer arrives.

### How today's work is selected

Start with one working list. My work, waiting and history are views of the same claims. A separate mailbox view is useful only for unlinked messages or intake failures. Keep attachments and correspondence on the claim. Setup belongs to an administrator. Show a sync problem to AP only when it affects a decision.

1. Surface overdue follow-ups, approaching verified payment deadlines and urgent escalations that AP can act on. If a deadline is missing, show it as unknown. Never invent a due date.
2. Bring returned evidence and corrected invoices back to their owner. Show what changed since the last review.
3. Offer lanes for ready approvals and unresolved exceptions. Within equal urgency, oldest first. A high-value alert informs prioritisation but does not authorise an override.
4. Keep waiting items out of active work until evidence arrives or the next check is due. If no deadline policy exists, have AP choose the next check when logging the request.

If two people open the same claim, show ownership. Require explicit reassignment for handover. Re-read the latest decision and evidence before posting. A stale confirmation returns the changed facts and requires a fresh decision.

## 4. Exception ownership and next actions

| Observed problem | First action for AP | Who supplies evidence? | What returns it to review? |
|---|---|---|---|
| Supplier invoice lands in Gmail Spam | Keep raw Spam uningested to prevent BEC/phishing injection; rescue legitimate mail via **"Not spam"** in Gmail | AP / IT allowlist | Moving the email to `INBOX` triggers a Gmail `labelAdded` event; the 15s auto-sync poller pulls it into review automatically without duplicates. |
| OCR says 80, PDF clearly says 30 | Inspect the exact region and correct the reading with a reason | AP | Save the correction and rerun checks. No supplier complaint. |
| PDF itself is illegible | Ask for a readable copy | Supplier | Link the replacement and independently verify it. |
| Missing PO number | Inspect supported candidates before asking anyone | Procurement if ambiguous | Unique supported order and receipt or corrected reference. Never guess from amount alone. |
| Missing or short goods receipt | Ask receiving to confirm the counted quantity | Warehouse | A refreshed buyer receipt. An email saying delivered is insufficient. |
| Rate exceeds agreement | Verify rate basis and current PO version | Procurement for disputed amendments, supplier for a confirmed billing error | Approved revised PO or corrected invoice. A supplier explanation alone cannot change the contracted rate. |
| Unknown supplier or buyer mismatch | Hold for identity verification | Vendor master owner | Updated authorised identity or correct document. |
| Advance missing or overstated | Reconcile opening and previously applied amounts | Finance or treasury, then supplier if required | Valid register and matching deduction. |
| Same supplier invoice already approved | Inspect original decision | AP | Confirm duplicate and close without consumption. Escalate a disputed identity. |
| Two claims need the same remaining receipt | Compare both claims and references | AP or receiving | Confirm the supported allocation with acknowledgement and reason. Recheck the other claim after posting. |
| Purchasing sync failed | Keep last evidence visible and hold approval | Integration support | Successful fresh snapshot and revalidation. No supplier action. |

A system outage is an operational issue. Group affected invoices behind one incident instead of assigning AP a separate supplier request for every invoice.

## 5. What the reviewer experiences

### Start of day

Open the list to see the next action, owner, due date or age, supplier, invoice amount and amount at risk. A missing receipt and a wrong price can both block approval but require different people. Give the row a verb such as Ask receiving, Verify rate or Review corrected invoice.

### Make a decision

Lead with the claim, the disagreement in business terms and the relevant source lines. Make all other findings available. For a clean match show the proposed allocations, prior consumption, advance deduction and net payable. For an exception show the disputed field next to its evidence. Keep full processing history available on demand.

**Example A — clean.** Six units at ₹2,000 plus 18% tax yield ₹14,160. Explain how DC-719 identifies PO-C. Approval reduces the open value from ₹28,320 to ₹14,160 and the receipt from 12 to 6 units. The reviewer confirms once.

**Example B — supplier.** Ten units billed at ₹1,200 versus ₹1,000 agreed. Show ₹2,000 excess before GST and ₹2,360 including GST. If the buyer confirms the contract is unchanged, AP can request a correction. Only after sending does the task move to waiting. A reply for ₹11,800 returns with the old and new rates side by side. Verify the same supplier, goods, claim, receipt and new totals before sign-off. Only the final approval consumes ten units.

**Example C — warehouse.** Five units invoiced with no buyer receipt. Ask receiving for the count. A count of three leaves two units unresolved. Keep the invoice blocked. A count of five allows the remaining checks to proceed. No automatic partial approval.

### Finish and move on

On confirmation, refresh the source, verify the reviewer still has authority, lock the ledger and recompute. Show any stale evidence before accepting a new decision. Save the decision, allocations, advance applications, history and balances together. Show the recorded amount, affected orders and next open claim. Finance can inspect the approved record for downstream work. The product's responsibility ends at this auditable handoff.

## 6. Validate before redesigning

**Primary measure.** Active AP minutes per resolved claim. Also count manual entries, searches, forwards, corrections and human decisions separately. Track approver effort and total elapsed time so shifting work to a manager cannot masquerade as time saved. Measure clean, exception and escalated cases separately.

Give a first-time AP reviewer the three examples without the walkthrough or hints. Ask them to work through the inbox, then explain their decisions. Observe where they hesitate. Do not tell them which buttons to use.

| Task | Evidence of understanding |
|---|---|
| Process a clean invoice | Explains the order link and balance impact, approves once and knows payment has not been sent. |
| Handle an excess rate | Quantifies the difference, checks for an amendment, distinguishes a clarification from a rejection and finds the response later. |
| Resolve missing receipt | Contacts receiving, keeps control of the claim and refuses unsupported approval. |
| Resume a corrected claim | Identifies the change and earlier revision without creating a second approval. |

Measure active AP minutes per resolved claim across all touches, including corrections, follow-up and confirmation. Compare equivalent invoice sets with the current manual process. Separate supplier wait, internal wait and system time. Track first action without prompting, misrouted requests, overdue handoffs, false-ready decisions and duplicate postings. A faster flow that permits an unsupported approval fails the exercise.

### Decisions still requiring customer validation

1. For Option C, which invoice value basis, currency, delegated limit and escalation rules does the customer authorise?
2. Is a correction request allowed while pending, and when must finance formally reject a revision?
3. Which system supplies reliable payment deadlines, approval limits and the owner for each purchase?
4. Who covers reassignment and escalation when an owner is absent?

### Implementation status (27 Dec sync)

| Capability | Status in `C:\Users\colos\Zamp-AP` |
|---|---|
| 3-state claim separation (`pending` clarification & `Waiting` lane without rejecting) | **Implemented** (`worker.py`, `app.py`, `response.html`, verified in `test_decisions.py`) |
| Action-verb queue (`Ask receiving`, `Verify rate`, `Compare claims`, `Confirm invoice`) | **Implemented** (`worker.py`, `templates/queue.html`) |
| Inline OCR transcription correction with reason & recheck | **Implemented** (`/claims/{rid}/corrections` in `app.py`, `templates/review.html`) |
| Read-only ERP posting batch export (CSV/JSON with SHA-256 audit hash; no ERP write/payment) | **Implemented** (`/erp/{fmt}` in `app.py`, `worker.py`) |
| Live Gmail `gmail.readonly` 15s auto-sync polling + `"Not spam"` (`labelAdded`) auto-pickup | **Implemented & verified live** (`mailbox_sync.py`, `app.py`) |
| Individual human approval default (`AP_REQUIRE_HUMAN_APPROVAL=1`) | **Active default** (optional demo-only Tier 0 STP behind `AP_REQUIRE_HUMAN_APPROVAL=0`) |
| Multi-tier manager limit (`AP_APPROVAL_LIMIT_INR`) & named enterprise SSO | **Deferred for submission scope** (code supports optional manager credential, not used in active single-AP submission flow) |

The clickable prototype in `docs/journey/` remains illustrative only; the live application is the authoritative build.
