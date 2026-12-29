# AP automation

**Goal** — AP reviews clean invoices for approval and handles only the problems the app cannot resolve. The model never approves, posts, pays or edits procurement records.

**Offline baseline** — All eight invoices were held. No lines were allocated. All three clean invoices were missed. The live Gemini run produced no verified results.

**Latest isolated replay** — Five cached Gemini readings and three OCR-only cases (03, 05, 08). Ready for approval were 01 at ₹2,75,637 and 06 at ₹34,916. Six holds and zero wrong clearances. All lines matched on 02, but the round-off reads 0:31. Price evidence is still missing for 03. Automatic internal routing assigned 04 to Receiving and 07 and 08 to Procurement. No email or posting.

## P0. Automatically investigate and resolve reading exceptions before AP review

- [ ] Reproduce the deployed TI-103 hold and verify the recovery trace on Render.
- [x] Select bounded local tools from failed checks, retain evidence and rerun verification and matching after each attempt. Stop on unresolved conflicts and preserve human approval.
- [x] Verify that recovery never sends a request, posts a claim or overrides a reviewer correction.

## 1. Recover extraction and independently verify evidence

- [x] Trace 01, 02 and 06 through extraction and review. Targeted OCR recovered both parties on 01 and 02. Cell crops recovered the third item on 01 and the second GST rate on 02. Invoice 06 passed after reconciling signed rounding and the advance.
- [ ] Retry uncertain fields using deskewed scans, targeted crops or embedded PDF text. Cap retries and preserve the original page and conflicting readings.
- [ ] Keep the independent verification requirement. A timeout should trigger an internal retry, never a vendor request.

## 2. Match open orders, receipts, GST and advances

- [ ] Reuse the confirmed workbook from `sheet_agent`. Search by verified vendor, buyer, item and unit. Check remaining quantities after prior claims.
- [ ] Infer a missing PO only if one eligible match remains. Preserve ambiguity and flag short deliveries separately.
- [ ] Compare prices on the same GST basis. Check split tax, round-off and advances before displaying the balance.
- [ ] Test a duplicate, competing claims and a suspended vendor. Block approval and automatic vendor contact for each.

## 3. Investigate exceptions and route unresolved problems

- [ ] Reuse drafts and follow-ups. Combine issues into one editable message per recipient. Respect the automatic sending switch.
- [ ] Allow automatic vendor requests only for missing or unreadable invoice fields, ambiguous PO references or price mismatches. Require a verified vendor and block suspicious text.
- [ ] Send only to `DEMO_VENDOR_EMAIL` through the provider’s HTTPS API. Prevent repeat sends for the same invoice and problem, including after retries.
- [ ] Route shortages to receiving and suspended vendors to procurement. Show who was asked, when, delivery status and the next action in Waiting.

## 4. Refresh procurement, handle replies and recheck

- [ ] Connect the workbook once in read-only mode. Reuse `sheet_agent.ingest` for both the initial import and later refreshes.
- [ ] Preview tab and column mappings, ignored tabs and skipped rows with reasons. Save the first snapshot only after AP confirms the mapping.
- [ ] Detect workbook changes automatically. Reuse the confirmed mapping for ordinary row updates and skip unchanged versions.
- [ ] If the schema changes unexpectedly, show what changed and require confirmation before replacing the mapping.
- [ ] Validate each refresh before installing it. On failure, keep the last valid snapshot, show when it last synced and block approvals until the data is current.
- [ ] Recheck affected open invoices after a successful refresh. Record what changed, preserve previous approvals and avoid duplicate follow-ups.

**Acceptance test** — Hold an invoice for 10 units when only 8 were received. Update the receipt to 10 in the connected workbook. Without another upload, the invoice should move to Ready if all other checks pass. Approval stays with AP.


- [ ] Record the reply or link the corrected invoice to the original. Keep both in one timeline.
- [ ] Rerun all checks against current balances. Show what changed and what remains open. Prevent double allocation and repeated advance deductions.
- [ ] Let AP approve only after all required checks pass. Keep the human approval gate enabled.

## 5. Fix the invoice review workflow after extraction and matching pass

- [ ] Replace generic verdicts such as "Verify reading" with the actual failed check, missing evidence, responsible owner and next action. Distinguish missing procurement data, uncertain extraction and genuine mismatches.
- [ ] Automatically run bounded investigation and evidence recovery before asking AP to intervene. Keep manual retry and transcription correction as fallback controls, not the default workflow.
- [ ] Show the extracted invoice amount and original currency separately from verified totals and payable balance. Never imply an unverified amount is approved or convert currency silently.
- [ ] Present one clear primary action appropriate to the current state; show who must respond, what proof is required and whether a request is drafted, sent or waiting. Respect existing sending safeguards.
- [ ] Make the timeline report actual findings and actions, not generic claims of completed checks. Keep evidence, processing stages and detailed checks accessible through progressive disclosure.
- [ ] Refine the review layout: restrained header, consistent typography, clear financial hierarchy and sticky PDF evidence. Preserve rejection, approval safeguards and audit history.
- [ ] Reuse existing checks and investigation functions; do not invent evidence or hide unresolved blockers. Clearly distinguish offline/OCR-only results from live AI results.

**Acceptance test** — Reproduce the Skyline invoice review screenshot scenario without hardcoding its values. Show the actual extracted amount if available, its verification status, the specific supplier/procurement blocker and the appropriate next action. Test clean, price mismatch, receipt shortage and unreadable invoices too. AP must not manually trigger routine investigation. No invoice may become approvable merely because the UI changed.

## 6. Evaluate, deploy and demonstrate

These are acceptance targets for AP-Test-Dataset. Keep expected answers out of the production logic.

| Invoice | Expected result |
| --- | --- |
| 01 | Ready for ₹2,75,637 after excluding exhausted orders |
| 02 | Ready for ₹73,652 after recovering the faded scan |
| 03 | Hold for ₹8,993.06 overcharge before GST and request correction |
| 04 | Hold for one unit short and ask receiving to confirm |
| 05 | Hold for handwriting review and identify the unverified fields |
| 06 | Ready with ₹34,916 payable after applying ₹15,000 once against ₹49,916 |
| 07 | Hold and ask which of PO-701 and PO-702 applies |
| 08 | Hold for suspended vendor and escalate internally |

- [ ] Run offline tests first. Resolve the telemetry concern and confirm billing approval before another live run. Use an isolated database and simulated email delivery.
- [ ] Report wrong clears first. Target zero wrong clears, 3/3 clean invoices ready and 5/5 holds with the correct reason. Record manual interventions and failures separately.
- [ ] Demonstrate invoice 03 from initial hold through one request, corrected invoice, re-check and human approval.

- [ ] Verify deployment and demo with human approval enabled.

