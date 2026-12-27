# Invoice review from PDF to decision

**27 Dec · Core MVP and happy path** — A supplier emails the central AP inbox. The system retrieves attachments and thread context, syncs SQL/Excel purchasing records, extracts and verifies the invoice, matches orders and receipts, reconciles existing advances and presents a decision to AP. Vendor corrections include drafting, reply detection, revision linking and revalidation. Only individual human approval posts balances and history. Manual uploads and imports remain available.

**User** An accounts payable (AP) executive checking hundreds of supplier PDFs against procurement records.  
## Product objective

Help AP spend less time reconciling each invoice by showing whether it is ready for human approval, needs investigation or is a confirmed duplicate. For every billed line, show what the buyer ordered, what arrived and what was already billed. Explain each discrepancy, quantify its impact where possible and link every check to its source so the reviewer can verify the result without repeating the work.

## How we measure success

| Measure | Calculation |
|---|---|
| Automation coverage | Divide applicable pre-approval checks completed without manual input by all applicable checks. Fix the checklist in advance for each test invoice. Count an independently identified discrepancy as completed. Count skipped, failed or manually corrected checks as incomplete. Exclude mandatory human sign-off. |
| AP time saved | Compare total active AP minutes for the same invoice set with and without the product. Divide the minutes saved by the manual baseline and report the percentage and minutes saved per invoice. Include review, corrections and sign-off in both workflows. Record system wait time separately. |
| Model accuracy | Before human correction, compare extracted fields with independently labelled PDF values. Report correct fields divided by expected fields, broken down by field and scan quality. Report proposed line matches separately against labelled PO and receipt allocations. Include missed matches and track unsupported suggestions. |

Use a held-out set containing clean and scanned PDFs, partial bills and invoices with missing evidence. Record sample sizes and show raw counts. For missing fields, check that the model leaves them missing. Separately report how many invoices with real blockers were incorrectly marked ready. A high average field score can hide a consequential error.

These are measurement definitions. Baselines, targets and observed results remain open until testing.

## What counts as done

A new supplier email must create a review against refreshed purchasing records without manual file handling. Verify both a clean invoice and a rejected invoice corrected by email. After refresh, history must show one approval per claim, the exact order, receipt and advance changes, and every earlier revision. Pending and rejected claims leave balances unchanged.

The PS-1 baseline includes messy inputs. Missing evidence must be visible. Proposed demo cases cover different product descriptions, partial billing and an inflated price or unsupported charge.

## Walkthrough and acceptance example

An approved supplier bills invoice INV-42 for 40 motors at ₹1,000 each before 18% tax. The PDF says “drive motor assembly” and prints a tax-inclusive unit rate of ₹1,180. Its two delivery references identify the split. The supplier’s item code matches the approved motor code.

| Evidence | PO-A | PO-B |
|---|---:|---:|
| Ordered units | 100 | 20 |
| Buyer counted on R-A and R-B respectively | 80 | 20 |
| Units previously approved against those receipts | 50 | 0 |
| Open PO value including tax | ₹59,000 | ₹23,600 |
| Proposed units on INV-42 | 30 | 10 |
| Proposed gross allocation | ₹35,400 | ₹11,800 |
| Open PO units after approval | 20 | 10 |
| Received units still unbilled after approval | 0 | 10 |
| Open PO value after approval | ₹23,600 | ₹11,800 |

The invoice shows ₹40,000 before tax, ₹7,200 tax and ₹47,200 gross.

Both orders remain unchanged until approval. A repeated approval cannot deduct twice.

## What AP sees

1. **Setup and intake.** Connect the AP inbox and purchasing source. Show sync health, source version, email thread and attachments. Allow direct upload and manual imports.
2. **Live run.** Show intake, extraction, source verification, supplier and history checks, matching, financial checks and decision preparation. Distinguish running, completed, flagged, skipped and failed steps. A skipped check names the missing prerequisite.
3. **Review.** Lead with the outcome and the reason. Selecting a line reveals highlighted PDF evidence, extracted fields, linked order and receipt rows, approved history, expected and observed values, differences and applicable limits. Show all blockers, including ones unrelated to the first failure. Label inferred links.
4. **Decision and history.** Show proposed changes before approval. One person approves one invoice at a time. Display reviewer, timestamp, reasons, corrections, versions and actual balance changes. The dashboard lists runs by date, vendor, invoice, gross amount and outcome, with links back to the evidence.

## Rules by problem statement

| ID | Required behaviour | Acceptance check |
|---|---|---|
| 01 | Monitor Gmail and refresh SQL/Excel records automatically. | A new attachment starts a run. Replayed events create no extra claims. A changed receipt triggers revalidation. |
| 02 | Read scans, text PDFs, varied layouts and multiple pages. Capture supplier, buyer, invoice number, date, currency, references, line descriptions, codes, units, quantities, rates, discounts, charges, tax, advance and totals with source locations. | Repeated headers do not become goods. Missing invoice number, date or total is visible. |
| 03 | Flag extraction errors immediately. Complete all independent checks and identify which checks need missing evidence. Show the PDF and results to AP for individual approval or rejection. | An unreadable quantity leaves the quantity check unresolved. Vendor and duplicate checks still run when their identifiers are reliable. Correcting the reading reruns affected checks before approval. |
| 04 | Verify buyer and current supplier identity and approval status. | Blocked, unknown and conflicting identities require review. Urgency only affects queue order. |
| 05 | Support explicit and inferred orders, partial invoices and consolidated billing. | A unique supported allocation is proposed. Equally plausible orders remain visible and unresolved. Dates alone cannot decide. |
| 06 | Compare each billed item against ordered and buyer-counted goods. Require evidence for bundles and unit conversions. | With 50 of 80 received units already billed, 31 more exceeds receipt capacity even if the order allows 50. |
| 07 | Compare tax on a common basis and check agreed components, variable charges and discounts. | Tax-inclusive and tax-exclusive layouts reconcile. Flag even a ₹1 unsupported charge. |
| 08 | Compare submissions, approved claims and remaining capacity. Apply vendor history rules. | Two legitimate equal partial bills can pass. A matching approved supplier and normalised invoice number blocks approval even when file bytes differ. A possible repeat requires review. |
| 09 | Explain discrepancies, draft a vendor request and detect corrected attachments. | A clearly linked replacement is rechecked even if renumbered. Ambiguous links await AP review. Approval remains explicit. |
| 10 | Require one explicit human approval with a fresh check. | Two reviewers competing for the last 30 units cannot both consume them. No partial updates across orders. |

## Competing pending invoices

If pending claims together exceed the available quantity or value on a shared PO line or receipt, show a warning on every affected invoice. Keep each invoice’s own verification result visible. Arrival order confers no priority. Pending claims reserve nothing.

Show available capacity, total pending claims, the shortfall and links to compare receipt references, invoice numbers, dates and prices. Before approving either invoice, require AP to acknowledge the current competing claims and record a reason. This cannot override an independent blocker. Recheck and deduct in one transaction, then automatically reverify all remaining pending invoices on the affected lines.

**Acceptance example.** A arrives before B. Both request 30 motors with 30 available. Both show 60 requested and a shortfall of 30. AP can approve B first with evidence and a reason. A then shows 30 units exceeding the currently received, unbilled quantity. A later receipt may change eligibility if the PO still allows it.

## Financial policy

- Compare like components on the same tax basis. For agreed components, both absolute variance ≤ ₹2,000 and relative variance ≤ 2% must pass. Keep the negotiated rate unchanged. Value remaining units at the contracted gross rate. Post signed net PPV separately so permitted variance cannot consume additional units.
- Check variable charges against agreed caps and required proof. Always flag unauthorised charges and missing or reduced benefits.
- Flag positive differences on at least 3 of the last 5 vendor invoices or cumulative positive differences of at least ₹5,000 over 30 days. Include the current claim, prior approvals and source-verified rejected overcharges once each. Exclude reading errors. Exclude duplicate and superseded copies. Undercharges never offset positive exposure.
- Check the advance register even if the invoice omits a deduction. Flag missing, excessive or ambiguous applications. Apply a verified deduction once at approval without reducing the gross PO consumption.

## Outcomes and boundaries

| Outcome | What AP can conclude |
|---|---|
| Ready for approval | Required checks passed. A human decision is pending. |
| Needs review | Evidence is incomplete or inconsistent. Show what would resolve it. A technical reading error is distinct from a commercial mismatch. |
| Duplicate blocked | Link to the approved claim. No second approval is available. |
| Processing failed | A technical dependency failed. Retry without creating a second claim. |
| Approved or rejected | Retain a dated human decision. Only approval changes balances. |

**PS-09 working boundary.** Explain blockers, support AP corrections, track pending follow-ups (`Waiting` for Supplier, Receiving, or Procurement without forcing rejection), and revalidate explicitly linked replacements. AP reviews and sends drafts. Track incoming corrections by thread and claim evidence. Approved claims can be exported as read-only ERP CSV/JSON posting batches (with SHA-256 audit hashes). No automated sending, overrides, payments, or live ERP writes.

**Excluded** Bulk approval, initiating advances, payment execution, live ERP writes, procurement negotiation and automatic reconstruction of invoice fields. *(Scope freeze 27 Dec: SQLite is the active submission database; PostgreSQL, Cloud Pub/Sub push, and multi-tier manager limits are deferred.)*

## Release evidence

Demonstrate a fresh run with real stage events and saved history. Verify every acceptance row above, reconcile the worked balances and confirm zero balance changes from failed, pending, rejected or replayed approvals. Record actual stage durations and corrections during testing. These are test targets, not measured results.

The final submission still requires a runnable link and a video of at most five minutes with a live successful run and at least one separately selected exception. No slides.

Sources include the ASA Candidate Guide pp. 2–3 and 7 and the 26 December execution plan. The current decisions log distinguishes working assumptions from confirmed policy.
