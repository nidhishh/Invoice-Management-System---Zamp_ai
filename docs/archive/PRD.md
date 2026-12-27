# Ledger | Zamp PS-1 invoice review
25 December 2026

Meridian Hotels buys motors and controllers from Apex Motors. Accounts payable (AP) must explain what was ordered, accepted and billed before approving each invoice. Approval never initiates payment. This PRD supersedes discovery notes. Sections 1–5 define Tier 1 release requirements, not verified capabilities. Section 6 defines Tier 2.

## 1. Intake and verification

### 1.1 Intake
Upload one PDF per run. Preserve the file, fingerprint, timestamp and run ID. Retry within the same claim. Email metadata is optional context only.

### 1.2 Extraction
Run blind multimodal extraction without PO data. Independently verify digital PDFs using pdfplumber words or tokens with page numbers and bounding boxes for parties, IDs, dates, SKU, units, quantities, currency, prices, tax and totals, even on apparent matches. Link tokens to labels and line items by spatial context without requiring fixed columns or table borders. A repeated amount alone cannot establish a match. Show page crops alongside values. For scans, ambiguous links, missing text or disagreement, require manual confirmation against the rendered source. Hold unreadable fields. AP can correct transcription only. Log old and new values, evidence, reason, actor and time, invalidate prior advice and rerun all checks. Never infer a missing field from the PO.

### 1.3 Revisions
On rejection draft a correction email. Use Upload Revised Version on that rejected claim. Check file fingerprints and buyer/vendor/invoice number (trimmed and case-folded) against every version. Block identical files and cross-claim number reuse. Allow same-number changed PDFs only via linked revision. A changed number alone cannot identify a claim.

Preserve failed attempts without replacing the rejected copy. After successful full validation, atomically mark the rejected version SUPERSEDED and activate one new PENDING copy for fresh approval. Block stale concurrent uploads. Retain every PDF, identifier, reason and decision in append-only history.

### 1.4 Arithmetic and tax
Use decimal INR rounded half-up to paise per line. Verify quantity × rate against printed extensions on their stated basis, sum net lines and authorised charges, then check net + tax = gross. Derive inclusive net prices from printed breakdowns or explicit rates. Hold missing tax basis, ambiguous rates, unexplained charges and arithmetic discrepancies. Never guess rates or audit statutory slabs.

## 2. Matching

### 2.1 Eligibility
A blocked vendor or confirmed duplicate requires REJECT_RECOMMENDED. Unknown identity or suspected duplication requires review. Urgency changes queue priority only.

### 2.2 Allocation
Require exact verified buyer and supplier, open PO, matching SKU or unique catalogue alias, compatible units using documented pack factors, INR, invoice date on or after PO date, sufficient §3 capacity and a buyer-accepted receipt (GRN) tied to the line. A supplier delivery note alone is insufficient.

Without a PO number, one eligible candidate with a unique SKU or delivery link to a receipt earns IMPLIED_MATCH requiring explicit AP confirmation. Zero or multiple candidates or conflicting references trigger NEEDS_REVIEW. Show candidate evidence and exclusions. Dates alone cannot break ties.

Allow partial and consolidated billing. Automatically propose multiple POs only with unique line-level PO/GRN or SKU/delivery links for each allocation. Never infer splits from totals. Require documented human allocation and revalidation for ambiguous splits, otherwise hold for clarification. Assign each unit once, reconcile splits to billed quantities, aggregate repeated lines and prevent receipt reuse.

## 3. Financial controls

### 3.1 Receipt ceiling
Per immutable PO line in base units, sum distinct accepted receipts only.

- currently_billable_qty = min(PO_ordered_qty, cumulative_accepted_GRN_qty) − cumulative_approved_invoiced_qty
- remaining_qty = PO_ordered_qty − cumulative_approved_invoiced_qty
- remaining_authorised_value = remaining_qty × PO_rate
- currently_billable_value_at_PO_rate = currently_billable_qty × PO_rate

Block negative capacity and aggregate claims above currently_billable_qty. Sum line balances for order totals. Track remaining_qty as unbilled, ordered less accepted floored at zero as undelivered, and actual approved less paid as unpaid (unknown without payment data).

For every approved allocation record PO_expected_net = allocated_qty × PO_rate and signed purchase price variance (PPV) = actual_net − PO_expected_net separately. Actual approved spend may exceed nominal PO value only through variances permitted by §3.3. Neither positive nor negative PPV changes the remaining quantity or authorised balance.

### 3.2 Pending exposure
approved_consumed_qty changes only on final approval. pending_exposure_qty sums active pending allocations once per line, excluding unallocated candidates. Warn all competing reviewers if combined claims exceed capacity. Reserve nothing. Individually eligible claims can proceed after warning acknowledgement.

Lock affected lines in stable order. Recheck version, vendor, duplicates, history and balances and commit all allocations, PPV and decision atomically once per claim. Failure, retries, rejection and payment deduct nothing. Immediately recompute shared pending claims and affected vendor history before displaying fresh advice. Insufficient siblings stay PENDING with NEEDS_REVIEW.

### 3.3 Tolerance
Assumed Meridian policy requires absolute net rate deviation ≤2% on each allocation AND sum of absolute allocation PPVs ≤₹2,000 per invoice. Zero rates require exact equality. Never net opposite signs or expand §3.1 capacity. Hold breaches for correction.

Use up to five prior distinct claims for this buyer/vendor ordered by first submission time then claim ID. Use available history even if empty. Count each claim once if any source-verified version had positive variance, including rejected attempts. Exclude transcription errors, duplicates and current claim. Show count and summed peak positive exposure per claim. Two or more prior positive claims revoke tolerance for a new positive variance. Require correction and mark NEEDS_REVIEW.

## 4. Decisions and interface

### 4.1 State and authority
Advice in precedence order is REJECT_RECOMMENDED for §2.1 blockers, NEEDS_REVIEW for any other failed check or missing confirmation, otherwise READY_FOR_APPROVAL. Show every reason.

Start PENDING. Only an individual human may approve a current ready invoice after fresh checks or reject a pending invoice with a reason. Holds stay PENDING. REJECTED may become SUPERSEDED only via §1.3. APPROVED and SUPERSEDED are terminal. No overrides, autonomous decisions or bulk approvals.

### 4.2 Screen acceptance tests
- Stream actual start, completion and failure events for intake → blind extraction → verification → vendor/duplicate → PO/GRN → tolerance → explained recommendation. Identify failed stages and offer retry.
- After reload, search history by vendor, invoice or PO, filter by both status layers and reopen outputs, reasons and historical balance snapshots distinct from current values.
- Show PDF evidence beside order lines, accepted receipts, allocations, blockers, competing exposure and current versus projected balances. Show actual net and PPV separately from PO-rate balances. Show committed balances after approval. Offer single-invoice Approve and Reject only. Explain disabled approval.

## 5. Release

### 5.1 Risk mapping
P24 late, short or multiple receipts use §3.1. P25 arithmetic errors use §1.4. P26 unordered charges require an authorised line or hold. P27 missing or foreign currency requires a hold until INR is evidenced. P28 bank verification is Tier 2 (§6). Never update remittance details.

### 5.2 Submission gates
Use Meridian Hotels and Apex Motors across submission materials and fixtures. Zamp-Explorer.html is deprecated and excluded from demos. Receipt checks are mandatory and pending claims reserve nothing.

Candidate reported notifying the coordinator. Verify sent subject “ASA Case Study - Nidhish Javvadi - PS-1” before claiming exact compliance. Exclude work/library_file_transfer.py from repository, deployment and submission manifests. Omit external figures unless manually checked against original publications. Verify signed-out app and recording access.

### 5.3 Release tests
Reset fully received orders between tests. PO-101 has ten ₹1,000 motors, four approved. PO-102 has eight ₹500 controllers. Assume zero tax.

| Test | Required result |
|---|---|
| INV-101 bills six motors and three controllers | Approval moves ₹6,000 and ₹4,000 to ₹0 and ₹2,500. Retry changes nothing. |
| INV-102 bills seven motors | Hold one excess motor. |
| INV-103 offsets +₹300 and −₹300 | Hold both rate breaches despite unchanged total. |
| INV-104 competes with INV-101 for six motors | Warn both. Concurrent approvals yield one commit and one pending hold. |
| 100 ordered, 60 received and approved, 40 billed early | Zero billable until further acceptance. |
| ₹1,500 misread as ₹2,000 and reverse with consistent totals | Both require evidence review even on apparent PO match. |
| Two identical orders then one unique receipt link | Hold then require implied match confirmation. |
| Two rejected overcharges then six remaining motors at ₹1,010 each (+1%) | Hold for history. With empty history and all other checks passed, allow individual approval. Record ₹6,000 expected, +₹60 PPV, ₹6,060 actual and zero remaining. |
| Empty history, three motors at ₹1,010 then three at ₹1,000 | First approval records +₹30 PPV and leaves ₹3,000 authorised. The clean final invoice can consume all three remaining units. |

Day 3 regression task for test_ledger.py, test_approval (previously line 18) — immediately after approving INV-101, locate INV-104 by run ID and assert PENDING with NEEDS_REVIEW (Hold in the prototype) before any retry or second approval attempt. Verify no additional consumption on retry.

Test an unfamiliar borderless layout with repeated amounts across different items and verify each source crop identifies the correct item. Test a scan. Measure unsafe clearances, reviewer edits and decision time. Rehearse a continuous video under five minutes showing successful consolidation and competing claims.

## 6. Tier 2
Defer mailbox integration and sending to avoid demo authentication dependencies. Defer ERP writeback, payments and autonomous approval until controls are validated. Compare P28 remittance instructions with a verified bank master before future payment integration. Defer FX and statutory checks until authoritative data is available. Sync P24–P28 to the discovery register during documentation cleanup. Bulk approval is excluded by policy.
