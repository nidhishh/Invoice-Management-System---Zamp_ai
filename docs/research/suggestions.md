# Zamp PS-1 · Invoice review prototype

**Design proposal · 26 December 2026**  
For discussion before the PRD. These suggestions do not change the decision log. All invoice numbers, quantities and amounts below are fictional.

## The idea in one minute

Open on the AP team's work queue. Select an invoice and see the original bill beside the purchase orders and delivery records. Select a flagged amount and the screen shows exactly which numbers produced it. The reviewer can decide what to do without opening a spreadsheet or asking a chatbot.

**The demo moment:** an invoice total matches to the rupee, yet two products have different prices from the ones negotiated. Clicking the total reveals both differences. This makes the value of line-level verification visible within seconds.

The recurring question on every screen is **“What needs my attention, and what evidence supports that?”**

## 1. Product boundaries

| Already agreed | Proposed here |
|---|---|
| One central Gmail inbox via OAuth and the Gmail API | A manual PDF upload for repeatable demos through the same processing flow |
| Excel or CSV procurement imports | A preview that shows recognised columns, rejected rows and the last successful import |
| Three-way verification and many-to-many allocation | A comparison table linked to the original PDF |
| One human approval per invoice, no bulk approvals | A short confirmation showing the exact effect on each PO |
| Only approval consumes balances | Before and after values in a permanent decision record |

Still open: tolerance values, repeat thresholds, override rights, automatic email sending and what qualifies as a unique inferred PO match. Show unresolved cases for review. Never present a provisional threshold as company policy.

## 2. Navigation and first impression

Use three destinations in a narrow left rail: **Invoices**, **History**, **Data sources**. The invoice detail opens from the queue. Processing and review share that detail screen so the user always knows which invoice is active.

| Screen | First thing the reviewer sees | Primary action |
|---|---|---|
| Invoices | Pending work grouped by the attention it needs | Open one invoice |
| Invoice detail | Result, amount and the strongest evidence or blocker | Review evidence, then decide |
| History | Past decisions with their supporting records | Reopen a decision |
| Data sources | Inbox connection and procurement data freshness | Connect or import |

### Invoices · the dashboard

Place the page title and last successful inbox check at top left. Put **Upload PDF** at top right. Below, show three clickable counts: **Needs review**, **Ready for approval**, **Processing**. These filter the same queue and always reflect saved records. Default to unresolved issues followed by ready invoices. Urgency affects ordering only.

Example queue after three runs, with fictional data:

| Supplier / invoice | Received | Amount | Orders | Status | Reason |
|---|---|---:|---|---|---|
| Coastline Foods · CF-208 | 10:12 | ₹5,000 | 1 | Needs review | Two line prices differ |
| Coastline Foods · CF-209 | 10:18 | ₹2,400 | 2 possible | Needs review | Delivery reference missing |
| Coastline Foods · CF-210 | 10:21 | ₹6,000 | 2 linked | Ready for approval | Three-way checks passed |

The difference between **2 possible** and **2 linked** matters. The former is uncertainty. The latter is a valid consolidated invoice. No selection checkboxes or approve-all control. Let users search by supplier, invoice ID, PO or receipt reference.

### Invoice detail · the main design investment

At desktop width, keep a compact header visible with the vendor, invoice number, amount, status and current revision. Under it, use a roughly 40/60 split.

**Left: original document.** Show the PDF, page controls, zoom and a link to the source email when available. Clicking an extracted value jumps to the corresponding page and highlights the source region when coordinates exist. If only a page reference exists, show the page without inventing a highlight.

**Right: review evidence.** Start with a single sentence explaining the result. Follow with a table of invoice lines. Expand a line to reveal the relevant PO, goods receipt, previous allocations, pack conversion and arithmetic. Keep passed checks collapsible, with unresolved issues expanded first.

**Bottom: decision bar.** Keep the invoice identity and action visible together. For a clean invoice, show **Review approval**. For an unresolved one, show **Inspect mismatch** or **Verify source**. If a reviewer requests a correction, show the draft message and recipient before sending. Email automation remains undecided.

On narrow screens, switch between **Evidence** and **Original PDF** tabs and preserve the selected line. Never squeeze two documents into unreadable columns.

## 3. Live processing

Open the invoice detail immediately after intake. Show a compact vertical list of the actual checks. Each stage displays its state, elapsed time and a useful output when available. A completed stage stays inspectable.

| Stage | Example output |
|---|---|
| Read document | 2 pages · 3 billed lines |
| Verify extraction | One unit price needs visual confirmation |
| Check supplier and history | Approved vendor · no earlier submission found |
| Identify orders | Two invoice lines linked · one unresolved |
| Compare receipts and charges | Two potential deliveries for the unresolved line |
| Prepare decision | Needs review · confirm delivery reference |

These are examples of individual stage messages. If a prerequisite fails, mark dependent checks **Waiting** or **Skipped** and explain why. Preserve completed work on refresh. Avoid theatrical delays, invented progress percentages and unsupported confidence scores.

## 4. Walkthrough of a successful decision

Coastline Foods sends one invoice covering two POs. Both goods receipts match their respective orders. This simplified example uses the same tax basis throughout and no additional charges.

| PO / receipt | Product | Ordered | Received | Previously approved | Billed now | Agreed rate | Line total |
|---|---|---:|---:|---:|---:|---:|---:|
| PO-41 / GR-81 | Rice | 100 kg | 100 kg | 40 kg | 60 kg | ₹80/kg | ₹4,800 |
| PO-42 / GR-82 | Oil | 24 bottles | 24 bottles | 0 | 1 carton of 12 | ₹100/bottle | ₹1,200 |

The invoice shows one carton at ₹1,200. Expanding the oil line shows the supplier's pack description and the conversion to 12 bottles. The reviewer sees the evidence establishing pack size. If that evidence is absent, the matching total alone cannot establish the quantity.

**Suggested confirmation panel**

> Approve CF-210 for ₹6,000?  
> PO-41 will have ₹0 remaining, down from ₹4,800.  
> PO-42 will have ₹1,200 remaining, down from ₹2,400.  
> This records invoice approval. No payment will be sent.

Offer **Back to review** and **Approve CF-210**. Recheck both balances before saving. If either has changed, display the new figures and ask for a fresh decision. A repeated click must never deduct twice.

After approval, replace the action bar with the actual balances and a link to the decision history. Let the reviewer choose **Next invoice** without making approval the default keyboard action.

## 5. Two candidate edge cases for the demo

### A. The total matches, but the prices changed

| Line | PO | Invoice | Difference |
|---|---:|---:|---:|
| Rice, 50 kg | 50 × ₹80 = ₹4,000 | 50 × ₹86 = ₹4,300 | +₹300 |
| Oil, 10 bottles | 10 × ₹100 = ₹1,000 | 10 × ₹70 = ₹700 | −₹300 |
| **Total** | **₹5,000** | **₹5,000** | **₹0** |

Show **“Total matches. Two unit prices differ.”** Selecting +₹300 reveals the rate, quantity and source. Do not describe ₹300 as a net loss. Both rates require explanation under the fixed-price assumption. If the PDF actually says ₹80, correct the transcription and rerun the checks before contacting the vendor.

### B. Two valid orders compete for one invoice

Two open orders each have 24 received, unbilled bottles at ₹100 each. CF-209 bills 24 bottles without identifying a PO, location or delivery note. Show both candidates together. A nearer delivery date is supporting context. It cannot establish identity.

Show **“Two orders fit. Confirm which delivery this invoice covers.”** Display the missing evidence, such as a delivery note reference. When verified evidence links a receipt to one order, rerun the comparison and show the new link. Until then, keep balances unchanged. Avoid arbitrary splitting or silently selecting the oldest order.

## 6. History and data sources

**History** shows each run, including held and rejected submissions. Opening a decision shows the original PDF, fields used, selected orders, receipt references, policy version if available, reviewer, timestamp and balance changes. Link revisions under one claim only when identity is established. Separate what the reviewer saw then from today's balances.

**Data sources** shows the central inbox and imported workbooks separately. For each import, show the filename, timestamp, recognised record types and any missing columns. Keep an invalid import from silently replacing previously usable data. Display a visible warning if a check relied on older records.

## 7. Visual direction

Aim for a calm finance workspace that remains readable in a screen recording. Give the comparison table more room than the navigation or dashboard counts.

| Element | Suggested treatment |
|---|---|
| Canvas and panels | Cool grey #F5F7FA background, white surfaces, 1 px #D9E0E8 dividers |
| Type | Inter or system sans, 24 px page titles, 15 px body, 14 px table rows, tabular numerals |
| Main text and actions | Near-black #17253A text, dark blue #194DA3 primary action |
| Status | Blue for pending human action, amber for investigation, green for approved, red for rejected. Pair each with a label and icon. |
| Spacing | 8 px base spacing, 24 px between sections, 44–48 px rows, modest corner radius |
| Money | Right-align amounts, use Indian grouping, retain source precision and always show variance signs |
| Interaction | Visible keyboard focus, labelled controls, stable table positions and no colour-only decisions |

Reserve green for a completed approval. **Ready for approval** must remain visually distinct from **Approved**. Show plain-language causes, such as “12 bottles billed, 8 available,” instead of unexplained risk scores.

## 8. What to show in five minutes

| Time | Screen and action |
|---|---|
| 0:00–0:20 | Open the queue. Explain what AP needs to verify and preview the matching-total contradiction. |
| 0:20–1:50 | Submit CF-210 live. Follow the real checks, expand the carton conversion and show the earlier rice invoice. |
| 1:50–2:25 | Approve once. Show both updated balances and the history entry. |
| 2:25–3:55 | Run CF-208 live against separate fixture records. Reveal the offsetting differences and inspect the PDF. |
| 3:55–4:35 | Show why the flagged invoice remains unresolved and what evidence the reviewer needs. |
| 4:35–4:50 | State one measured result if available and one limitation. Keep ten seconds spare. |

Prepare CF-209 for the follow-up interview. Keep the three scenarios on independent order records so an earlier approval cannot invalidate another demonstration.

## 9. Scope guardrails

The first design pass needs the queue, live checks, source comparison, individual decision and history. If time is tight, keep secondary screens simple. Leave autonomous approval, bulk actions, ERP integration, supplier scoring and unrelated analytics outside the prototype.

**Review test:** Can someone unfamiliar with the case explain which invoice they are viewing, which fields caused the decision, what remains uncertain and what approving it will change? If they need a narrated tour to answer, simplify the screen.
