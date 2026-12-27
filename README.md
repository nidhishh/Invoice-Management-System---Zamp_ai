# Zamp AP · Invoice review

**27 Dec · Core MVP and happy path** — A supplier emails the central AP inbox. The system retrieves attachments and thread context, syncs SQL/Excel purchasing records, extracts and verifies the invoice, matches orders and receipts, reconciles existing advances and presents a decision to AP. Vendor corrections include drafting, reply detection, revision linking and revalidation. Only individual human approval posts balances and history. Manual uploads and imports remain available.

See the [timeline](docs/timeline.md) for implementation status. An earlier 81-second local walkthrough recording is kept locally at `local_artifacts/Zamp-AP-local.webm` (ignored by Git). This recording predates the updated queue. Demo controls now live under Try demo. It uses synthetic supplier messages, SQLite and the local reader. The connected inbox requires Google configuration.

## Run the workflow

See [operations and live checks](docs/operations.md) for the private mailbox, Excel/SQL refresh, advance register, PostgreSQL and deployment. Choose **Try demo**, then **Simulate clean email** to review INV-42 and confirm both allocations. In a fresh session, use **Simulate incoming email** in an isolated demo workspace to try a supplier correction. Reject INV-44 with a reason, then choose **Simulate corrected reply**. This uses the same MIME parser and revision logic as the connector without sending any email. Use a fresh session for a clean set of balances.

### Test a preloaded Gmail inbox

Use a dedicated test mailbox. Send each original PDF in a separate message from a second account. Start with INV-45-unfamiliar.pdf and INV-44.pdf. Import existing inbox PDFs from Data Import after connecting Google. Keep INV-44-R1.pdf for a reply in the INV-44 thread after AP rejects the original. For further testing, INV-42 and INV-43 intentionally compete for the same receipt. The advance invoice uses its own workbook. See [hosted acceptance](docs/operations.md#hosted-acceptance-run).

## Run the local MVP

From the project folder in PowerShell, run `./run.ps1` and open [the invoice desk](http://127.0.0.1:8765). The current machine has a local Python 3.12 environment that references cached packages. On a new machine, the script uses uv to create the environment and install requirements. Alternatively install requirements.txt in a Python 3.12 environment, set `PYTHONPATH=src`, and run `python -m uvicorn zamp_ap.app:app --port 8765 --no-access-log`.

### Daily AP workflow

The queue organizes work into **Needs you**, **Exceptions**, **Ready for Approval**, **Waiting**, **Ready for ERP**, **Duplicate Blocked**, and **All**. Each row shows an action verb (`Ask receiving`, `Verify rate`, `Compare claims`, `Confirm invoice`), owner, amount, amount at risk, age, and status. **Waiting** tracks open follow-ups to Suppliers, Receiving, or Procurement while keeping the claim `pending` (separate from formal rejection). A linked reply returns to review automatically. **Ready for ERP** provides a read-only CSV/JSON posting batch export (with SHA-256 audit hashes) without writing to an ERP or initiating payment. In demo mode, **Morning AP Inbox · 6 PDFs** runs a 6-invoice batch and **Reset Demo** starts a fresh session. Each clean invoice requires an explicit human decision by default (`AP_REQUIRE_HUMAN_APPROVAL=1`).

### Try the five samples

Choose **Try demo** on the queue, then **Run Live**. Each action uploads the actual PDF against the active workspace. The demos share balances. Use separate browser profiles for independent scenarios.

| Sample | What to check |
|---|---|
| INV-42 | Confirm 30 units on PO-A and 10 on PO-B. The printed ₹1,180 includes tax. Both net rates are ₹1,000. Approval leaves ₹23,600 and ₹11,800 on those orders. Run again to see the duplicate block. |
| INV-43 | Leave INV-42 pending first. Both claim the same 30 received units. Compare the competing claims and explain which should proceed. |
| INV-44 | Check the 20% price difference and reject with a reason. Verified positive differences enter supplier history without consuming capacity. |
| INV-45 | Kaveri Controls uses a different column order. Delivery DC-719 links to PO-C without a printed order number. |
| INV-46 | Image-only scan. Configure Gemini and Tesseract for full extraction and verification. Local fallback leaves it unresolved. |

Use **Data Import** for [procurement.xlsx](samples/procurement.xlsx) or the named CSVs in [samples/csv](samples/csv) together. Keep identifiers as text. Posted allocations carry forward, so omit them from opening approvals. Approved Spend counts gross approvals recorded in the app. Open PO Balance includes all three seeded orders after opening approvals.

These synthetic files were recreated from the PRD with invented supplier and item identifiers. Regenerate with `PYTHONPATH=src python -m zamp_ap.samples` (PowerShell: `$env:PYTHONPATH='src'; python -m zamp_ap.samples`). Use synthetic data only. History belongs to the signed browser session. Clearing its cookie starts a separate workspace.

### Try an advance

In a fresh demo session, import [procurement-advances.xlsx](samples/procurement-advances.xlsx) and upload [INV-57-advance.pdf](samples/INV-57-advance.pdf). ADV-7 has ₹5,000 paid and ₹1,000 previously applied. Confirm the ₹4,000 deduction leaves ₹7,800 due against ₹11,800 gross. Approval consumes the remaining advance and the full order quantity claimed.

## Configuration and verification

- Without a key, a local pypdf reader supports the two digital sample layouts. Set GEMINI_API_KEY in the server environment to send rendered invoice pages to Gemini. GEMINI_MODEL defaults to gemini-3.5-flash-lite. Procurement data stays out of the model request. pdfplumber checks native rows separately. Scans require Tesseract on PATH or in the standard Windows installation directory. The OCR-only fallback cannot approve scans. The verifier uses normalized words, item row anchors and column positions. Missing or ambiguous evidence requires review.
- **Database (scope freeze):** SQLite (`review.sqlite`) is the active submission database. An optional PostgreSQL adapter (`DATABASE_URL` + `psycopg`) remains available for future hosting. Amount comparisons use integer paise and quantities use decimals. Keep `SESSION_SECRET` stable across restarts or preserve the generated `.secret` file. For HTTPS set `HTTPS_ONLY=1`.
- **Gmail auto-sync:** Connects read-only (`gmail.readonly`) via local OAuth polling (`GMAIL_POLL_SECONDS=15`, Pub/Sub optional). Tracks `messageAdded` and `labelAdded` (`INBOX`) so emails rescued via **"Not spam"** auto-sync without duplicates while untouched Spam stays ignored.
- Run `python -m unittest discover -s tests -v`, `python scripts/evaluate.py`, and `python scripts/release_checks.py` with the environment active. Tests use a temporary SQLite database, a simulated reviewer and local extraction/Tesseract.
- This build uses Jinja templates, 500 ms status polling during processing, static asset mtime cache-busting, PDFium previews and word highlights. It supports explicit splits across printed rows and unique order/receipt links. Ambiguous splits, bundles, conversions and unsupported terms remain blocked. Existing advances are checked against the register. Scans and nonstandard layouts may require a replacement document. Gmail access is read-only. Approved entries export as read-only ERP CSV/JSON batches; the app cannot send email, make payments or write to an ERP.

### Verified results on 27 Dec

**54 unit tests** (`tests/test_flow.py`, `tests/test_integrations.py`, `tests/test_decisions.py`), **6 release checks** (`scripts/release_checks.py`), and **95/95 scored checks** (`scripts/evaluate.py`) passed on SQLite. Live `Gemini 3.5 Flash-Lite` and live Gmail OAuth (`vanzerltd@gmail.com` 15s auto-sync polling + real emailed `invoice_ssum.pdf`) were verified in the local sandbox. See [timeline](docs/timeline.md) for remaining pre-freeze work (user-flow redesign and final demo walkthrough).

### Frontend

Tailwind 3.4.19 is compiled into static/app.css. The CSS, Inter variable font and Lucide sprite are served locally. After editing templates/app.css or changing utility classes, rebuild with `npx tailwindcss@3.4.19 -i templates/app.css -o static/app.css --content "./templates/*.html" --minify`. Restart the FastAPI process after changing Python files.

## Project structure

```text
src/zamp_ap/     Core FastAPI app, matching rules, OCR/Gemini reader, Gmail sync & storage
tests/           Automated unittest suite (test_flow, test_integrations, test_decisions)
scripts/         Benchmarks, release checks, live checks & demo workbook generators
templates/       Jinja2 HTML views and Tailwind input CSS
static/          Compiled CSS, JS, Inter font, and Lucide icon sprite
samples/         Core synthetic invoice PDFs, workbooks, and CSV fixtures
demo_sheets/     Extended clean & messy demo spreadsheets and vendor folders
docs/            Active docs, journey/, research/, and archive/
```

## Active documents

| Question | Open |
|---|---|
| What are we building? | [Product requirements](docs/invoice-review-PRD.md) |
| How does AP operate it? | [AP operating model](docs/ap-operating-model.md) |
| How will it work? | [Technical architecture](docs/technical-architecture.md) |
| How do I configure & test it? | [Operations & live setup](docs/operations.md) |
| What did we decide? | [Decision log](docs/decisions.md) |
| Which problems are covered? | [Problem map](docs/problem-map.md) |
| What might we add later? | [Feature bank](docs/featurebank.md) |
| What is due next? | [Timeline](docs/timeline.md) |

## Background

Use [research](docs/research/research.md), [AP pain points](docs/research/pain-points.md) and [design suggestions](docs/research/suggestions.md) for context. Earlier drafts and legacy scripts are kept in `docs/archive/`. Use the PRD under `docs/` for current scope.
