# Zamp PS-1 | Invoice processing timeline

**24–30 December 2026** · Feature freeze **28 Dec** · Submit **30 Dec**

Reserve 31 Dec for contingencies ahead of 1 Jan. Confirm the exact cutoff with the coordinator. Check off each task after verifying the result.

## 24 Dec · Day 1 — Scope

- [x] Select PS-1 and map the accounts payable workflow from invoice PDF to decision.
- [x] Identify pain points and document the purchase order (PO) balance rule.
- [x] Communicate PS-1 selection to the hiring coordinator.

## 25 Dec · Day 2 — Product and solution design

- [x] Review the AP workflow, evidence requirements and individual approval policy.

## Core delivery and verification

**27 Dec · Core MVP and happy path** — A supplier emails the central AP inbox. The system retrieves attachments and thread context, syncs SQL/Excel purchasing records, extracts and verifies the invoice, matches orders and receipts, reconciles existing advances and presents a decision to AP. Vendor corrections include drafting, reply detection, revision linking and revalidation. Only individual human approval posts balances and history. Manual uploads and imports remain available.

### Verified locally & live sandbox on 27 Dec

**54 unit tests** (`tests/test_flow.py`, `tests/test_integrations.py`, `tests/test_decisions.py`), **6 release checks** (`scripts/release_checks.py`), and **95/95 synthetic evaluation checks** (`scripts/evaluate.py`) passed on SQLite. The older local walkthrough (`local_artifacts/Zamp-AP-local.webm`, kept outside Git) predates the updated queue and live integrations.

- [x] Match 95 preselected checks on seven synthetic PDFs with the local reader. Test interrupted inbox sync and a simulated model timeout. Roll back advances and allocations together.
- [x] Repair mixed-page omissions, currency grounding and comparison highlights. Check Tesseract on a scan.
- [x] Exercise synthetic email delivery, replay, draft, pending clarification (`Waiting`), rejection, linked correction and ambiguous reply handling. Test OAuth, optional Pub/Sub-free polling, and `"Not spam"` (`labelAdded`) auto-sync.
- [x] Refresh local SQL and Excel data. Change receipt quantities, recheck pending claims and prevent approval after a failed refresh.
- [x] Check missing and repeated advance deductions, competing claims, human approval, posting, ERP CSV/JSON export and rollback on SQLite.
- [x] Verify live `Gemini 3.5 Flash-Lite` end-to-end in Chrome on all 6 Morning AP Inbox PDFs plus a real emailed PDF (`invoice_ssum.pdf`).
- [x] Connect real Gmail inbox (`vanzerltd@gmail.com`) via `gmail.readonly` OAuth with 15-second auto-sync polling and `"Not spam"` (`labelAdded`) auto-pickup; real emailed invoice ingested and processed live.
- [x] Add static asset mtime cache-busting (`desk.html` / `app.py`) to eliminate stale browser JS caching.

### Open items before 28 Dec feature freeze

- [ ] Redesign the user flow to surface the live stage-by-stage run view and cross-sheet procurement checks (Vendors, POs, Receipts, Advances) clearly per Candidate Guide pp. 2–3.
- [ ] Re-verify the full happy path and 2–4 chosen edge cases (including `INV-45` consistency under live Gemini) end-to-end in Chrome.
- [ ] *(Deferred out of submission scope)* PostgreSQL rollback/posting checks and Google Cloud Pub/Sub push webhooks (SQLite + 15s OAuth polling frozen for submission).

### Earlier local milestones

- [x] Align the active PRD, architecture and supporting design records.
- [x] Select Gemini and set up FastAPI with synthetic records.
- [x] Upload a fresh PDF and extract without exposing PO values to the model (verified with `invoice_ssum.pdf` both via upload and live Gmail).
- [x] Match lines to orders and buyer receipts. Explain discrepancies and tolerance results.
- [x] Verify simulated human approval, persistence and replay locally on SQLite.

### Local verification on 26 Dec

FastAPI, Jinja and recreated synthetic fixtures are in place. Gemini was selected. The local run used pypdf and pdfplumber with SQLite. All 18 in-process tests passed, including a simulated reviewer approval of INV-42, reload and replay, contention, rollback, correction, replacement, import and source conflict. PO-A and PO-B retained ₹23,600 and ₹11,800. Completed test items below refer to this local configuration only.

The Windows sandbox blocked socket creation. Tests used a socket-free event loop with the FastAPI test client. Headless Chromium exercised Run Live, highlighting, confirmation, rejection and filters via the in-process FastAPI test client. A live hosted browser walkthrough, Gemini request, OCR and PostgreSQL checks remain open. Verify those with an unfamiliar PDF before calling the first build complete.

## 27 Dec · Product experience

All 20 local tests passed, including Tesseract scan extraction. Separate audit cases exposed the three failures above. Live Gemini and PostgreSQL remain unverified.

- [x] Connect live stages, dashboard, evidence view and history.
- [x] Test corrections, linked revisions and revalidation. Verify Excel/CSV imports.

## 28 Dec · Deploy and freeze features

- [ ] Proposed demo cases cover different product descriptions, partial billing and a financial discrepancy. Test all three before choosing the recorded exception.
- [x] Check failed extraction, competing claims, concurrent approval and rollback.
- [ ] Deploy and verify the complete workflow from a signed-out browser.

## 29 Dec · Verify and record

- [ ] Measure automation coverage, AP time saved and accuracy on unfamiliar PDFs. Report sample sizes.
- [x] Prepare local documentation and record a clean supplier email and a corrected one in 81 seconds. Hosted validation is still open.

## 30 Dec · Submit

- [ ] Verify the runnable app and video links signed out. Submit to the coordinator and retain confirmation. Keep 31 Dec as buffer.
