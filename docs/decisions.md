# Zamp PS-1 | Invoice processing decision log

## 27 December · Core scope

**27 Dec (Evening) · Scope freeze & live sandbox reality** — Frozen submission scope ahead of the 28 Dec feature freeze:
- **Database:** SQLite (`review.sqlite`) is the active submission database. PostgreSQL is deferred out of scope for the case study submission (adapter code remains optional).
- **Vision model:** Live extraction is verified on **`gemini-3.5-flash-lite`** (configurable via `GEMINI_MODEL`), paired with local pypdf/pdfplumber and Tesseract OCR for independent verification.
- **Gmail auto-sync & Spam boundary:** Connected `vanzerltd@gmail.com` via `gmail.readonly` OAuth polling (`GMAIL_POLL_SECONDS=15`, minimum 5s). Google Cloud Pub/Sub (`GMAIL_TOPIC`, `PUBSUB_SERVICE_ACCOUNT`) is optional and deferred for local/sandbox runs. History polling tracks both `messageAdded` and `labelAdded` (`INBOX`) so emails rescued via **"Not spam"** auto-sync without clicking manual import, while untouched `SPAM` stays ignored to prevent BEC/phishing injection.
- **Approval policy & authority:** Individual human confirmation remains the active default (`AP_REQUIRE_HUMAN_APPROVAL=1`). Multi-tier manager approval limits (`AP_APPROVAL_LIMIT_INR`) are deferred/not used for the submission focus (single AP reviewer flow; optional demo Tier 0 STP exists only when explicitly opted in via `AP_REQUIRE_HUMAN_APPROVAL=0`).
- **Clarification & ERP handoff:** Asking a supplier, warehouse, or procurement for clarification moves an invoice to `Waiting` **while pending** (separate from formal rejection). Approved ledger entries can be downloaded as a read-only **ERP posting batch (CSV/JSON)** with a SHA-256 audit hash — still zero ERP writes and zero payment execution.
- **Next milestone before 28 Dec freeze:** Redesign the user flow so the live stage-by-stage execution view and cross-sheet procurement checks (Vendors, POs, Receipts, Advances, Ledger) are immediately visible to a non-technical reviewer per Candidate Guide pp. 2–3.

**27 Dec · Core MVP and happy path** — A supplier emails the central AP inbox. The system retrieves attachments and thread context, syncs SQL/Excel purchasing records, extracts and verifies the invoice, matches orders and receipts, reconciles existing advances and presents a decision to AP. Vendor corrections include drafting, reply detection, revision linking and revalidation. Only individual human approval posts balances and history. Manual uploads and imports remain available.

The earlier manual-first sequence was an implementation milestone. Completion requires automated intake through final posting, including exception handling. Drafting is required. AP controls sending. No automated or bulk approvals.

The recorded exception is an overcharge followed by a corrected invoice.

### 26 December · Updated execution decisions

The first working interface uses Jinja, compiled Tailwind, JavaScript polling (with mtime cache-busting) and PDFium previews. Gemini (`gemini-3.5-flash-lite` default, superseding the earlier 26 Dec Gemini 2.5 Flash note) is the active vision reader. SQLite is the frozen submission database (the PostgreSQL adapter remains optional). Docker and Render configurations exist; hosted verification is deferred until after the sandbox user-flow redesign.

Queue-first review is a usability hypothesis. AP sees exceptions first, checks the source, corrects a transcription or leaves an unresolved commercial question pending. Rejection needs a reason. One reviewer confirms each approval. Separate analyst and approver roles have not been agreed.

- Cap consumption by both remaining order quantity and remaining counted receipt quantity. Value outstanding units at the contractual gross unit rate. Store actual gross and signed net purchase price variance separately. Both tolerance limits still apply.
- A normalized vendor and invoice-number match against approved history blocks the claim even if the PDF bytes differ.
- Include verified rejected overcharges once per claim in supplier recurrence and rolling positive variance. Exclude duplicate copies and reading errors. Approval history takes precedence for a subsequently approved claim. Rejection never posts balances.

## Earlier design notes

## 25 December 2026

### Agreed scope

Focus on the accounts payable employee’s work from an invoice PDF to an explained decision. Keep the wider procurement and payment workflows outside the MVP. The case calls for a visible record of each step so AP can verify the outcome.

### Working assumptions

- The latest approved purchase order (PO) records the agreed vendor, quantities and prices accurately. Procurement selects the vendor before issuing the PO. Still verify that the invoice belongs to that vendor and PO.
- Many-to-many matching is core to the happy path. A PO can be billed across several invoices and a single invoice can cover several POs. Track quantities and amounts allocated to each PO line and its receipt evidence. Count each billed amount once.
- Three-way matching is part of the core workflow. The delivery receipt is the buyer’s goods receipt recorded after counting, separate from the supplier’s delivery note. In the initial example, 100 motors are ordered, 100 received and 100 invoiced. Unresolved discrepancies block approval.

### AP pain points identified

1. Open hundreds of emailed PDFs each month.
2. Read scans and varied layouts, including bundled items and tax-inclusive prices.
3. Identify missing or ambiguous fields such as invoice number, date or total.
4. Find the right PO when the reference is missing or implied.
5. Check vendor approval, duplicates, tolerance limits and cumulative billing.
6. Explain the outcome with the evidence behind it.

### Deferred ideas

- Late delivery follow-up. When a PO delivery deadline passes with no recorded receipt, check with receiving before asking the vendor for shipment status and a revised arrival date. A missing receipt alone does not prove non-delivery. Separate from invoice approval and vendor blocking.

- Individual AI-agent approval is a potential extension only. The MVP requires a human to approve each invoice separately.

- Compare supplier quotes with POs to detect price changes. Assessing whether the quote itself was overpriced would require a separate benchmark.

### Intake, matching and decisions

- Connect one central AP Gmail inbox through read-only OAuth. Push notifications and periodic history checks retrieve new PDFs. Use the one-time import for existing messages. Manual uploads remain available.
- Refresh the configured SQL source or Excel workbook every 60 seconds and before central approval. A failed refresh blocks posting.
- Without a printed PO, require exactly one matching order line and receipt using the vendor, buyer, item code, unit and any printed references. Missing or ambiguous matches require review.
- Resolve blocking checks before approval. AP can correct a transcription, request clarification or reject with a reason. Competing claims require acknowledgement and a reason before approval. Confirmed duplicates are blocked.

### Scenario plan

For planning, “happy path” means the full PS-1 workflow. Handling the inconsistencies in the brief is core work. A successful demo can show a messy invoice that the workflow resolves and approves.

1. Read varied PDF layouts and scans. Extract critical fields and identify missing or uncertain values.
2. Check vendor approval and duplicate risk. Match invoice lines to the relevant PO lines using explicit references or supporting evidence. Multiple possible matches alone do not establish that the invoice covers multiple orders.
3. Match products and quantities across the PO, buyer’s goods receipt and invoice. Compare invoice prices, tax presentation and totals against the PO. Reconcile itemised or bundled products at fixed negotiated rates regardless of market fluctuations. Assume correct underlying tax calculations.
4. Check prior invoices, remaining PO balance and applicable tolerances.
5. Show the three records and explain the result. A clean match goes to a human for approval and does not release payment.
6. Show the remaining PO balance before and after approval. Only once the invoice is approved, deduct the approved quantities and amounts from the corresponding PO lines exactly once. Keep the original PO unchanged.

Select 2–4 distinct edge cases later for the required demonstration. Optional extensions remain open. No scenarios have been chosen.

### Earlier discovery questions

Study AP pain points within PS-1 before brainstorming new features, moonshots or extensions.

Questions for AP interviews

- Can AP distinguish a field missing from the invoice from one the software failed to read?
- What evidence links a bundled charge to individual PO lines? Which prices and quantities remain unverifiable?
- How can AP compare the same units and tax basis before applying tolerances?
- How can AP distinguish a resubmitted invoice from a legitimate second instalment and avoid counting either twice?
- When a check cannot be completed, what evidence would let AP resolve it without repeating the entire review?

### Invoice anatomy — discovery notes

- Identify the bill by supplier and invoice number. The PO reference identifies the order, which can have multiple bills. Check buyer and supplier separately.
- Compare like units. For example, 10 cartons of 12 bottles at ₹480 per carton correspond to 120 bottles at ₹40 each only if the pack size and product are established.
- Compare the negotiated rate and invoice rate on the same tax and discount basis. Separate current invoice total from any account balance.
- An internally correct invoice can still conflict with the PO. A PO match alone cannot confirm delivery.

### Purchase order anatomy — discovery notes

- Separate order-wide terms, individual ordered lines and the history of invoice quantities assigned to each line. This is an illustrative spreadsheet layout, not a final schema.
- Preserve original ordered quantities and negotiated prices. Derive the unbilled quantity per line from prior billing records, counting each allocation once. Unbilled, undelivered and unpaid are different measures.
- Example PO-1082 authorises 120 one-litre bottles of oil at ₹120 each. If 48 were billed earlier, only 72 remain. A bill for 10 cartons of 12 would exceed that line by 48 bottles (₹5,760 before adjustments).

### Override authority — under discussion

For a ₹10,000 overage, distinguish the measured variance from its possible causes. Show the affected line, prior approvals, available quantity, billed quantity and price. Only attribute excess delivery when independent receiving evidence supports it. A disputed PO needs procurement confirmation. Neither receipt nor an explanation automatically authorises extra spending.

Problem 1 is covered for the happy path by three-way matching. Handling an actual excess delivery is deferred. Remaining scenarios cover small price differences, repeated small differences, corrected invoices, extraction errors, ambiguous PO matches, blocked vendors and urgent requests. No override rights have been granted.

### PS-07 — classify each discrepancy before applying tolerance

Include existing advance payments in invoice reconciliation. Working MVP scope: use an advance register in the Excel/CSV input with advance ID, vendor, PO, paid amount and amount already applied. Check for advances even if the invoice omits them. Compare the invoice deduction with the available amount and show the evidence. Flag unclear allocations, missing records or conflicting amounts for individual review. Never deduct an advance twice. Consume PO quantities and gross authorised value only on approval. Keep new advance requests, payment execution and final payable calculations outside this pass.

| Component | Treatment |
|---|---|
| Agreed component with rounding or minor price variance | Apply the tolerance policy after checking history. |
| Permitted variable charge such as freight at actuals | Clear the check only within the applicable cap and with any required proof. Flag missing evidence or an indeterminate cap for review. |
| Charge with no basis in the PO or agreed terms | Always flag, regardless of amount. |
| Missing or reduced agreed benefit such as a discount | Always flag, regardless of amount. |

Passing a check still requires individual human approval. Flagging identifies an issue for review. Use the configurable defaults below.

### Problems 2 and 3 — configurable demo defaults

For minor differences on authorised components, both limits must pass: at most 2% and at most ₹2,000. Flag 3 or more positive discrepancies in the last 5 vendor invoices or ₹5,000 or more in cumulative positive differences over 30 days. Keep negotiated rates unchanged. Tolerance never increases the remaining PO balance or bypasses individual human approval.

Working test conventions: include the current invoice and prior approved claims from the same vendor, once each. Exclude duplicate copies and superseded revisions. Count each affected invoice once. Undercharges do not offset positive exposure. A history trigger requires review, not automatic rejection.

### PS-08 — duplicate and partial billing policy

Check the supplier and invoice number, document fingerprint, prior approvals, pending claims and linked corrections. Block a confirmed repeat of an approved claim. A changed invoice number alone does not prove a new claim.

For each allocation, check remaining ordered quantity, unbilled quantity on the linked receipt and remaining authorised PO amount. Sum allocations sharing a line or receipt before testing limits. Flag excess billing separately from suspected duplication. Recheck against current approved allocations at approval time. Pending claims do not consume balances.

Similar invoices with sufficient capacity still need review if their identity is uncertain. Distinct, supported partial bills proceed to individual human approval, even when amounts match or they share a receipt. Route linked revisions of rejected claims through correction checks.

### Problem 4B — correction after rejection

For the happy path, assume the correction is linked to one rejected claim. Request a corrected PDF by email. Compare each submission with the approved PO for commercial terms, regardless of what the email says. Reject a mismatch again, even if the PDF is unchanged. Keep tolerance policy separate.

If the correction passes the PO, receipt, duplicate and remaining balance checks, automatically replace the active review copy even if its invoice number changed. Only one version per claim can await approval. Replacement does not approve the invoice or reduce the PO balance.

Limits — A PO may support multiple invoices. How to identify an unlinked revision or resolve conflicting valid candidates remains open. Fields absent from the PO cannot be verified from it.

### PS-02 and PS-03 — extraction and verification policy

For a missing billed quantity, show the missing field and any unambiguous arithmetic as a sanity check beside it. Keep the PDF unchanged. Do not automatically fill missing invoice values from the PO or receipt. Route the invoice to individual human review and approval.

Flag extraction errors immediately and complete every independent check. Identify checks blocked by unreliable fields. Show all results and PDF evidence to the human reviewer for an individual approval or rejection decision. A reading error alone does not establish vendor fault.

An extraction error belongs to the system. The original PDF establishes what the supplier billed. The PO establishes what the buyer authorised. A mismatch alone does not identify the cause.

Extract fields and rows with AI without supplying PO values. Retain each field’s page and location. Check quantities multiplied by rates, subtotals, taxes and totals. Use a second extraction method to independently reread critical numbers even when arithmetic passes and the values match the PO.

For missing, unreadable or conflicting values, show the extracted value, reason for the flag, highlighted PDF evidence where available and the expected PO value when known. AP can correct a transcription against the PDF and rerun verification and three-way matching. Keep unresolved readings separate from vendor discrepancies. Every invoice still needs individual human approval.

Test both directions using a ₹1,500 PO rate. A PDF showing ₹1,500 misread as ₹2,000 must not trigger a vendor correction. A PDF showing ₹2,000 misread as ₹1,500 must not silently clear. An unreadable price stays unresolved. None of these tests may consume PO balance before human approval.

### PS-05 and PS-06 — one three-way reconciliation flow

Find candidate orders and buyer receipts, then compare products and quantities line by line. Check remaining authorised and received quantities after prior approvals. Show a uniquely supported allocation for human approval, including inferred links. If evidence conflicts, is missing or supports several allocations, display the issue and available candidates for human review. No balance changes before approval.

### Problem 7 — vendor status

Check the vendor’s current status. Approved vendors proceed. Flag blocked vendors for human review without automatically rejecting the invoice or consuming PO balance. Block categories and historical payment obligations are outside the MVP.

### Problem 8 — urgent requests

Urgency can change review priority only. All checks and individual human sign-off still apply.

### Solution design — first walkthrough

One invoice has one review record, even when its lines span orders. Proposed flow: receive PDF, verify extracted fields, check vendor and prior submissions, link lines to orders and buyer receipts, reconcile remaining quantities and amounts, then display the evidence for one human decision. Holds name the unresolved issue. A corrected submission reruns checks. Approval rechecks balances and records the allocation once. Preserve the decision and before/after balances in history.

### Mandatory human approval

One approval action applies to exactly one invoice. Bulk approval is excluded to limit the impact of a mistaken decision. A consolidated invoice can cover several PO lines, but its approval cannot approve another invoice.

Every invoice requires explicit human sign-off, regardless of value or validation results. A clean match is ready for approval and remains pending until a person approves it. For flagged invoices, show the reviewer each blocker, the supporting evidence and what remains unresolved. The system cannot approve an invoice automatically.

### PO balance policy

Only final invoice acceptance consumes the PO balance. Deduct the approved quantities and amounts once against the corresponding PO lines. Pending and rejected invoices do not reduce the balance. Payment does not deduct it again. Preserve the original order.

Agreed — Warn all pending invoices whose combined claims exceed shared capacity. Preserve each individual result. Show competing references, dates, prices and delivery evidence. Require acknowledgement and a recorded reason to approve either invoice. No arrival priority or automatic reservation. Recheck balances and deduct atomically, then automatically reverify remaining pending invoices on the affected PO lines.

Revisit a human-placed hold only if a future external commitment can precede the balance update.

### Differentiation goal

Treat PS-1 as the baseline. Explore ideas beyond Zamp’s examples that solve a specific AP problem and make the improvement visible in a live run.

Competing invoice warnings are now part of the core approval workflow.
