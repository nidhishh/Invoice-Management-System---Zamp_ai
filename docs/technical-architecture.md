# Technical architecture for invoice review

**27 Dec · Core MVP and happy path** — A supplier emails the central AP inbox. The system retrieves attachments and thread context, syncs SQL/Excel purchasing records, extracts and verifies the invoice, matches orders and receipts, reconciles existing advances and presents a decision to AP. Vendor corrections include drafting, reply detection, revision linking and revalidation. Only individual human approval posts balances and history. Manual uploads and imports remain available.

**Frozen submission build (27 Dec)** — One FastAPI application and **SQLite (`review.sqlite`)** (PostgreSQL adapter remains optional and deferred). Gemini (`gemini-3.5-flash-lite` default) proposes readings. Deterministic checks select supported order and receipt links. Rules calculate balances. Only explicit human approval commits allocations by default.

## Current local implementation

The application uses one SQLite immediate write transaction (`review.sqlite`) and a JSON ledger, with PDFs stored separately (a PostgreSQL row-locking adapter remains optional via `DATABASE_URL`). Pending reviews are rechecked synchronously inside the transaction. The browser polls `GET /api/runs/{rid}/status` every 500 ms while processing and `/api/queue/status` every 5 s on the queue. Jinja, compiled Tailwind (`app.css` + `worker.css`), vanilla JavaScript (served with `?v=<mtime>` cache-busting via `asset()`), and PDFium render the workspace. `worker.py` handles queue action-verb routing, follow-up/waiting state, optional demo Tier 0 STP + recall (`AP_REQUIRE_HUMAN_APPROVAL=0`), SHA-256 audit hashing, and read-only ERP CSV/JSON batch export. PDFium renders page images, `pypdf` reads the two local layouts, Gemini reads rendered pages when enabled, and `pdfplumber` or Tesseract supplies word evidence.

One process runs a Gmail history consumer (`mail_loop()`, polling every `GMAIL_POLL_SECONDS=15` by default) and an independent procurement refresh loop. Google Cloud Pub/Sub push notifications are optional (`push_configured()` vs `configured()`): local mode polls Gmail `history.list` for both `messageAdded` (new inbox emails) and `labelAdded` (`INBOX`, auto-catching emails rescued via "Not spam") while ignoring raw Spam. The saved cursor advances only after the batch finishes. Each message and its attachment runs are saved together, so replay after a network failure resumes without re-posting. A confirmed correction keeps the original claim ID. See [operations](operations.md).

## Deployment and responsibilities

| Component | Proposed implementation | Responsibility |
|---|---|---|
| Review UI | FastAPI, Jinja, vanilla JS and PDFium | Render inbox, stage timeline, evidence overlays, decisions and history. Poll persisted events while a run is active. |
| Intake | Python email, pypdf, openpyxl and CSV | Accept PDF uploads. Load seeded data or validate spreadsheet imports. |
| Execution | FastAPI BackgroundTasks | Persist run state before starting. Record real stage events. Surface interrupted runs for retry. |
| Document readers | PDFium, pdfplumber, Tesseract and a schema-constrained vision model | Render pages, locate text, independently read numbers and extract structured rows. Gemini is selected. |
| Persistence | SQLite (`review.sqlite`; PostgreSQL optional) | Store PDF bytes and workspace-scoped JSON ledger, checks, audit hashes and decisions atomically. |
| Workflow & export | `worker.py` | Action-verb triage, 3-state waiting follow-ups, SHA-256 audit hashes, optional demo STP/recall, and read-only ERP CSV/JSON batch export. |

Deploy one web process with OCR dependencies. Configure database and model secrets on the server. Hosting remains open. Keep synthetic demo sessions isolated.

## Required integrations and controls

- Gmail OAuth (`gmail.readonly`) feeds the same intake path as manual upload via 15s `historyId` polling (`messageAdded` + `labelAdded` on `INBOX`); Pub/Sub push webhooks are optional when hosted on HTTPS. Persist mailbox, message, thread and attachment identifiers. Deduplicate replayed messages via `mail_seen` and recover expired history cursors cleanly. Raw Spam is never ingested.
- Refresh SQL or connected Excel into validated snapshots. Preserve posted allocations. Recheck pending invoices on changes and block sign-off if evidence is stale.
- Match paid advances by vendor and PO. Lock eligible register entries at approval and apply each approved deduction in the same transaction as allocations and audit history. Keep PO consumption at contracted gross.
- Draft a correction from verified discrepancies. AP controls sending. Detect replies, link unambiguous replacements to the rejected claim and rerun all checks. Hold uncertain links for AP.

## Execution flow

```mermaid
flowchart TD
  Mail["Gmail attachment and thread"] --> A["Invoice intake"]
  Manual["PDF upload"] --> A
  Sync["SQL or Excel refresh"] --> F
  A --> B["Persist PDF and run"]
  B --> C["Read invoice and locate evidence"]
  B --> D["Independent numeric read"]
  C --> E["Verify fields and arithmetic"]
  D --> E
  F["Validated procurement snapshot"] --> G["Check identity and prior claims"]
  E --> G
  G --> H["Allocate lines to POs and receipts"]
  H --> I["Check amounts, advances and history"]
  I --> J["Explain results to AP"]
  J --> K["Correct a reading"]
  K --> E
  J --> L["Hold or reject with reason"]
  L --> Draft["AP reviews and sends correction request"]
  Draft --> Mail
  J --> M["Human approval request"]
  M --> N["Lock and recheck"]
  N --> O["Commit once"]
  N --> P["Return changed evidence to AP"]
```

Only ready revisions expose approval. A correction creates a new evidence version and invalidates the prior proposal. Unreadable fields stay unresolved. Flag each extraction error immediately. Evaluate dependencies per field and per line. Run every independent check, mark dependent checks unresolved with the missing input and present all findings together for individual human approval or rejection. Rerun affected checks after correction. A failed reader never produces a clean pass.

## Input contract

Seed demo records or validate Excel sheets or CSV tables as one snapshot. Check keys, currencies, dates and quantities. Keep the prior snapshot if validation fails.

| Table | Required business fields |
|---|---|
| Vendors | vendor_id, legal_name, identity_reference, status |
| PO_Lines | po_id, line_id, vendor_id, buyer_id, item_code, description, unit, ordered_qty, net_rate, tax_rate, gross_limit, currency, approved_version |
| Receipts | receipt_id, receipt_line_id, po_id, line_id, counted_qty, unit, received_on |
| Prior_Approvals | claim_id, vendor_id, invoice_number, approved_at, po_id, line_id, receipt_id, receipt_line_id, qty, gross, positive_variance |
| Advances | advance_id, vendor_id, po_id, paid_amount, amount_applied, currency |
| Terms | po_id, component, agreed_amount or cap, proof_required, optional conversion or bundle definition |

Use seeded or imported opening approvals for partial billing. Preserve posted approvals on reimport. Do not count a claim twice.

## Persisted records

- **Submission** stores the upload request ID, checksum and PDF bytes. Enforce unique request IDs within the workspace.
- **Claim and revision** separate the business invoice from its documents. One active review revision per claim. Store supplier, invoice number, status, revision parent, original readings and AP corrections. Never overwrite the original file.
- **Field evidence** contains revision, field or line ID, raw and normalised values, page, bounding box, reader, confidence and correction actor. Normalise coordinates to page dimensions after rotation.
- **Run, job, event and check** link the revision, snapshot and policy version. Each check records rule ID, result, observed and expected values, delta, source references and a plain-language reason. Persist ordered events for refresh and replay.
- **Allocation** joins invoice line, PO line and receipt line with quantity, net, tax and gross. Keep proposals separate from committed postings.
- **Decision** records actor, time, reason, revision, request key, before and after balances. Enforce one approval per claim and one response per request key. Rejections belong to a revision so a later correction can proceed.

## Verification and matching

1. Read page images without sending PO values to the model. Require typed fields, nulls for unknowns and source locations. Preserve leading zeros. Remove repeated headings using page evidence. Treat PDF content as data with no authority to invoke tools.
2. Independently locate numeric tokens using native PDF text or OCR on rendered scans. Compare by line and location, including quantities, rates, discounts, taxes and totals. Check line extensions and totals separately. Two readers can share an error. Missing or conflicting evidence requires review even if arithmetic passes. AP records the PDF-supported correction and reason, then reruns dependent checks.
3. Resolve supplier against approved records and confirm buyer. Compare checksum, vendor plus normalised invoice number, pending and approved claims and linked revisions. An exact copy of an approved document is blocked. An approved vendor and normalised invoice number match blocks a changed PDF. Pending matches and uncertain identity require review. An explicit link to a rejected claim starts revision handling, never a second approval.
4. Filter candidate PO lines by identity, explicit references, item evidence, units and linked buyer receipts. Use aliases or model suggestions to find candidates. Require supporting evidence for the selected mapping. An explicit conflicting reference is a flag. Dates rank candidates only. Split bundles only with evidenced composition and prices.
5. Build feasible allocations using supported links. Apply explicit splits first. For ambiguous connected groups, search bounded combinations in the smallest supported unit, pruning capacity violations. Stop after two feasible results. A search limit, missing conversion, multiple solutions or no solution requires review. Show candidate evidence and distinguish insufficient capacity from ambiguity. Never invent a split to balance the invoice.
6. Group proposals by PO line and receipt before checking capacity. Each invoice line must be fully allocated once. Require gross allocations to reconcile to the invoice goods and authorised components. Unallocatable charges remain unresolved.

## Rule calculations

Use decimal quantities and integer paise for INR postings. Proposed demo convention uses half-up rounding to paise per line. Retain original amounts and flag unexplained rounding. Compare inclusive and exclusive tax on a common basis using the agreed rate. Never infer a missing billed value from the PO.

| Rule | Calculation or gate |
|---|---|
| Ordered capacity | Ordered quantity less approved quantity for the PO line |
| Received capacity | Counted quantity less approved quantity for that receipt line |
| Gross capacity | Remaining ordered quantity × negotiated gross rate. Track signed net PPV separately. |
| Agreed variance | Absolute difference ≤ ₹2,000 and ≤ 2% of expected component. A nonzero amount against zero requires review. Keep capacity checks independent. |
| Vendor recurrence | Count current claim plus up to four latest distinct eligible claims (approved or verified rejected overcharges). Flag ≥3 with positive differences. Separately sum positive differences over a rolling 30 days including current, flag ≥₹5,000. Use server review time and prior approval or eligible rejection timestamps as a proposed convention. |

Apply caps and proof requirements separately. An unsupported charge or reduced agreed benefit always flags. Sum positive differences once per component without double counting tax or invoice totals. A history alert is a review finding. No override authority is assumed.

## Application operations

| Operation | Effect |
|---|---|
| POST /imports, /uploads | Validate procurement records or persist a PDF and return its run ID. |
| GET /runs and /runs/{id} | Return scoped history, current stage, checks and evidence. Poll events after the last sequence number. |
| POST /claims/{id}/corrections | Require revision ID, field, corrected reading, source and reason. Invalidate stale decisions and rerun. |
| POST /claims/{id}/revisions | Accept an explicitly linked replacement for a rejected claim. Preserve previous documents. Only a passing revision becomes the new approval candidate. |
| POST /claims/{id}/approve or /reject | Require session-bound reviewer, expected revision, run version and request key. Require reason for rejection. No bulk endpoint. |
| POST /claims/{id}/clarify, /draft, /dispatch, /resume | Manage 3-state pending follow-ups (`Waiting` for Supplier, Receiving, or Procurement) without forcing formal rejection. |
| POST /morning, /reset, /role, /policy, /claims/{id}/recall | Demo workspace batch intake (6 PDFs), session reset, role switch, opt-in policy toggle, and reversible STP recall. |
| GET /erp/csv, /erp/json | Export current approved ledger entries as read-only ERP posting batches (with formula-injection escaping and SHA-256 audit hashes). |

## Competing claims

Aggregate current pending allocations once per active claim revision by PO line and by receipt. Compare aggregate units and PO value with their respective remaining capacities. Refresh warnings for all affected claims when allocations change or claims enter or leave the pending set. Keep warnings separate from individual rule results. Never reserve capacity or sort approval eligibility by arrival.

The approval request must acknowledge the displayed competitors and include a nonblank reason when contention exists. Store the affected claim IDs, revisions, proposed shares, capacity, actor and reason with the decision. Serialize allocation changes and approvals on the same affected line locks. Recompute the competition under lock. If the displayed set or amounts changed, return refreshed evidence for review. Acknowledgement cannot bypass other checks.

## Approval transaction

1. Begin a transaction. Return the saved response for an identical request replay. Lock the vendor, claim, affected PO lines and receipts in a stable order. Check current status, revision and active snapshot.
2. Reread supplier status, competing approvals, history and balances under lock. Recompute the decision against the reviewed proposal. If evidence changed, record a new review result without posting anything. Require fresh sign-off.
3. Insert the unique approval, allocations, balance snapshots and audit event together. Commit all or roll back all. A second request with a different key still cannot approve the same claim twice. Include durable recheck jobs for every other pending claim on the affected PO lines in this transaction. After commit, rerun checks and refresh warnings automatically.
4. On lost response reload the saved decision. Retry interrupted processing from persisted inputs. Never retry an approval as a background task.

For a signed-out demo, isolate synthetic data by session and record a demo reviewer. Check workspace access and CSRF tokens on writes. Restrict file sizes and types. Never log document text or secrets.

## Verification before release

| Test | Expected observation |
|---|---|
| INV-42 from the PRD | ₹35,400 + ₹11,800 = ₹47,200 committed. PO-A and PO-B retain ₹23,600 and ₹11,800. |
| One digital and one scanned version in separate clean datasets | Same verified fields or an explicit unresolved reading with source evidence. |
| Correct arithmetic but wrong source | Reading conflict survives a matching PO. Human correction triggers a fresh run and preserves the earlier value. |
| Threshold boundaries | ₹2,000 on ₹1,00,000 passes the component test. ₹2,001 fails. ₹1,500 on ₹50,000 fails. Third positive claim or ₹5,000 cumulative triggers review. |
| Two pending invoices each need the last 30 units | Both show a warning. Missing acknowledgement or reason prevents approval. B can win despite arriving later. Concurrent approvals commit at most once against those units. A is automatically rechecked against zero. |
| Failure between two PO postings | Rollback leaves both POs, and approval history unchanged. |
| Rejected revision followed by a valid renumbered PDF | One active review copy, no posting until sign-off. |
| Refresh, retry and restart | Saved stages and decisions survive. No repeated consumption. |

See the [timeline](timeline.md) for current verification results and remaining end-to-end checks.
