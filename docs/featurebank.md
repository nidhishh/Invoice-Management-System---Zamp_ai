# Zamp PS-1 | Feature bank

**27 Dec · Core MVP and happy path** — A supplier emails the central AP inbox. The system retrieves attachments and thread context, syncs SQL/Excel purchasing records, extracts and verifies the invoice, matches orders and receipts, reconciles existing advances and presents a decision to AP. Vendor corrections include drafting, reply detection, revision linking and revalidation. Only individual human approval posts balances and history. Manual uploads and imports remain available.

Start with a clear case where the available evidence supports one answer. If a document leaves a question unresolved, show the missing evidence and pause the affected decision. Keep the remaining checks moving where possible.

**Baseline** describes the simplest intended behaviour. **Demo option** and **Future extension** are ideas for later selection. No feature here is marked built. The decision log governs agreed policy.

## 01 · Invoice intake

- **Baseline** — Upload PDFs and use seeded or imported Excel/CSV procurement records.
- **Demo option** — Upload a duplicate and link it to the original decision.
- **Baseline** — Event-driven Gmail intake and automatic refresh from SQL or connected Excel.
- **Revisit when** AP repeatedly forwards mail or refreshes spreadsheets by hand.

## 02 · Read invoices

- **Baseline** — Read text PDFs and scans across layouts and pages. Keep original labels, invoice references, totals and item rows visible beside the PDF.
- **Demo option** — Click a value to highlight the exact source region when coordinates are available.
- **Future extension** — Re-read uncertain regions at higher resolution with their row and column headings.
- **Revisit when** reviewers keep scrolling through long invoices to locate one value.

## 03 · Verify extraction

- **Baseline** — Mark missing or unreadable fields explicitly. Show arithmetic separately. If a line is ₹1,50,000 at ₹1,500 per unit, display 100 as a sanity check and leave the missing billed quantity blank. Require human review.
- **Demo option** — Trace a disputed figure to its printed source and show which checks change after a verified transcription correction.
- **Future extension** — Compare independent extraction methods on critical fields and identify disagreements. Track whether each value was read, calculated or confirmed.
- **Revisit when** a wrong reading survives arithmetic checks or AP frequently corrects the same field. Never use a PO-derived value as independent confirmation of that PO.

## 04 · Verify identity

- **Baseline** — Check supplier, billed entity and current vendor status. Flag blocked suppliers for human review. A different shipping address alone does not establish a buyer mismatch.
- **Demo option** — Show how a shared invoice number across two suppliers differs from a duplicate within one supplier.
- **Future extension** — Maintain verified supplier aliases and distinguish purchasing, invoice and payment restrictions.
- **Revisit when** AP repeatedly resolves the same name variations or needs the reason for a block.

## 05 · Find the right orders

- **Baseline** — Link billed lines to the relevant purchase orders (POs) and buyer goods receipts (GRNs). Support one PO across invoices and one invoice across POs. Use a unique delivery reference when the PO number is missing. Show competing matches when evidence is insufficient.
- **Demo option** — Contrast two confirmed allocations on a consolidated invoice with two possible orders for one unallocated line.
- **Future extension** — Evaluate several pending invoices together to narrow possible allocations. Show what assumptions the proposed mapping depends on.
- **Revisit when** reviewers routinely compare the same open orders across several invoices. Date proximity alone cannot decide a match.

## 06 · Match goods

- **Baseline** — Compare product, specification and quantity across all three documents. Convert units only with a known conversion. A bundled total can match while individual quantities remain unverifiable.
- **Demo option** — Expand 10 cartons into 120 bottles using a documented 12-bottle pack size and show the receipt alongside it.
- **Future extension** — Reuse verified supplier pack sizes and product aliases. Suggest bundle splits with the evidence for each component.
- **Revisit when** AP repeatedly performs the same conversions or unpacks recurring bundles manually.

## 07 · Reconcile amounts

- **Baseline** — Reconcile existing advances once against the register and flag missing or excessive deductions.

- **Baseline** — Compare fixed negotiated rates on the same tax basis. Reconcile line amounts, discounts, freight and totals. Display differences in rupees and percentages. Demo limits: 2% and ₹2,000.
- **Demo option** — Show that a ₹300 overcharge and ₹300 undercharge cancel at invoice level while both unit prices differ from the PO.
- **Future extension** — Replay historical invoices under alternative percentage and rupee limits and compare review volume with exposure.
- **Revisit when** small differences generate excessive review work or small percentages conceal material amounts.

## 08 · Check history

- **Baseline** — Check duplicate claims, prior approvals, remaining quantities and recurring discrepancies. For an identifiable correction, retain one active claim and recheck it. Keep pending amounts separate from approved consumption. Warn all competing claims. Require acknowledgement and a reason before approval.
- **Demo option** — A requests ₹70,000 and B requests ₹60,000 against ₹1 lakh. Both show a ₹30,000 shortfall. AP verifies B’s receipt and records why B is approved first. A automatically rechecks against ₹40,000 remaining.
- **Future extension** — Surface repeated positive variances by supplier across invoice-count and calendar windows. Keep underbilling visible separately.
- **Revisit when** the reviewer opens several historical invoices to understand a pattern. Configurable demo triggers: 3 of 5 or ₹5,000 over 30 days.

## 09 · Resolve discrepancies

- **Baseline** — Show the affected line, difference, evidence and unresolved question. Separate a transcription error from a supplier discrepancy. Reverify an explicitly linked corrected PDF before returning it for individual approval.
- **Demo option** — Compare rejected and corrected versions side by side, highlighting changes beyond the requested correction.
- **Baseline** — Draft a clarification for AP and detect corrected attachments in replies. Preserve revision history and recheck before approval.
- **Revisit when** AP repeatedly reconstructs the same evidence or writes the same clarification.

## 10 · Approve and record

- **Baseline** — Show live checks, status, history and reasons. One human explicitly approves one invoice. Recheck balances and apply each allocation once. Hold or rejection consumes nothing. Urgency affects queue priority only.
- **Demo option** — Show each PO balance before and after one consolidated approval. Retry the same action and verify no second deduction.
- **Future extension** — Measure reviewer time and surface the checks causing delays. Individual AI approval would require a separate policy decision and validation. Bulk approval remains excluded.
- **Revisit when** the queue grows despite short processing times. Distinguish time spent investigating from time spent signing off.

## Selection checkpoint

After a walkthrough, record where the reviewer had to search, calculate, retype or contact someone. Promote an idea only when it removes observed work or catches a missed error. Retain evidence and the individual approval rule.

| Walkthrough observation | Problem ID | Candidate addition | How to verify improvement | Decision |
|---|---|---|---|---|
| Example: AP opens three PDFs to find a disputed rate | 02 | Source highlighting | Compare time to locate the rate and verify the correct row | Unselected |

Proposed demo cases cover different product descriptions, partial billing and a financial discrepancy. Test all three before choosing the recorded exception.
