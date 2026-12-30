# Zamp AP — Invoice Review & 3-Way Match Engine

**Automated Accounts Payable verification from PDF intake to human-approved ERP export.**

Mid-size AP teams manually cross-check messy vendor PDFs (digital exports, skewed scans, GST tables, advances) against spreadsheets of approved vendors, purchase orders, and warehouse goods receipts. One missed short delivery, price overcharge, or renumbered duplicate bill turns into an irreversible payment error.

**Live app:** [invoice-management-system-zamp-ai.onrender.com](https://invoice-management-system-zamp-ai.onrender.com/) · **Walkthrough:** [1-minute demo](https://invoice-management-system-zamp-ai.onrender.com/static/demo.mp4)

---

## How It Works (and Honest Verification Boundaries)

1. **Blind Extraction (Zero PO Leakage):** Gemini Vision (`gemini-3.5-flash-lite`) reads uploaded PDFs in a parallel 4-worker pool without ever seeing purchase orders, rates, or vendor master records.
2. **Independent Verification (Fail-Closed):**
   - **Digital PDFs:** Grounded word-for-word against the embedded `pdfplumber` PDF text layer.
   - **Scanned PDFs (Default-Deny, Column-Bound & Row-Grounded):** Every page is OCR'd unconditionally in parallel with Gemini (using word-level bounding boxes, plus a targeted ruled-table cell fallback when needed). Every header field (`supplier`, `GSTIN/ID`, `buyer`, `invoice #`, `date`, `net`, `gross`) and every goods-line field (`code`, `qty`, `rate`, `amount`, `tax %`, `unit`, `PO`, `GRN`) starts unverified (`verified=False`) and must be grounded on a unique physical row via column-bound, single-use token matching (with strict Mod-36 GSTIN checksum + unique vendor/buyer guards, split CGST/SGST% support, and header-level PO/GRN inheritance only when a single clearly labelled reference appears above the table). Blank pages, header-only scans without a goods table, duplicated model rows, serial-number-as-quantity collisions, or altered values fail closed as `Model-read · unconfirmed`.
   - **Accounting Math & ERP 3-Way Match:** Every line must satisfy exact-paisa `Qty × Rate`, split GST (`CGST == SGST` or `IGST`), `±₹1` round-off, ERP vendor/buyer GSTIN match, open PO & GRN capacity, `±2% / ₹2,000` price tolerance, advance balance, and tamper-proof renumbered duplicate checks (grouped by supplier + PO/GRN lines + quantities, ignoring `₹1` total tweaks).
3. **Autonomous Exception Investigation & Human Approval Gate:**
   - Clean invoices route to **`Ready`** for explicit AP approval (never auto-paid).
   - Exceptions trigger an asynchronous Gemini tool-selection agent (`search_pos`, `compare_price`, `check_history`, `draft_message`) with bounded retries (`15s → 60s → 180s`) for transient API outages.

---

## 5-Minute Live Demo Path

Open the live app in a fresh browser session (isolated demo workspace with resettable balances):

1. **Happy Path (`INV-81`):** Download **Original PDF** ([samples/INV-81.pdf](samples/INV-81.pdf)) and click **Upload Invoice**. Watch live processing stages clear 3-way match (`PO-B` / `R-B`, `5 EA @ ₹1,000 + 18% GST = ₹5,900`). Click **Accept → Confirm approval**.
2. **Edge Case 1 — Renumbered Duplicate (`INV-81A`):** Upload **Renumbered PDF** ([samples/INV-81A.pdf](samples/INV-81A.pdf)). Even with a new invoice number (or a `₹1` total tweak), the duplicate control blocks approval and preserves a single clean entry in **Ready for ERP**.
3. **Edge Case 2 — Price Overcharge (`INV-44`):** Run `INV-44` from **Try demo** → holds with exact pre-GST (`₹2,000`) and GST-inclusive (`₹2,360`) variance and a supplier correction draft.
4. **Edge Case 3 — Missing PO Reference:** Use **Try demo → Missing PO and receipt** (`25 units` proposes unique `PO-A / R-A` for confirmation; `10 units` preserves ambiguity across two open orders).
5. **Custom Messy Workbooks:** Click **Start empty workspace → Data Import** to upload clean templates ([samples/procurement.xlsx](samples/procurement.xlsx), [samples/procurement-advances.xlsx](samples/procurement-advances.xlsx)) or messy multi-tab Excel folders via the Sheet Ingestion Agent.

---

## Run Locally

Requires Python 3.12 and [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) (`eng` language data) for scanned PDFs.

```powershell
# Windows PowerShell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:PYTHONPATH = 'src'
$env:AP_REQUIRE_HUMAN_APPROVAL = '1'
# Set GEMINI_API_KEY and OCR_ONLY=0 in .env for live AI extraction (or OCR_ONLY=1 for offline local mode)
.\.venv\Scripts\python -m uvicorn zamp_ap.app:app --host 127.0.0.1 --port 8765
```

```sh
# macOS / Linux
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export PYTHONPATH=src AP_REQUIRE_HUMAN_APPROVAL=1
.venv/bin/python -m uvicorn zamp_ap.app:app --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765`. Uses SQLite locally (`review.sqlite`) and PostgreSQL when `DATABASE_URL` is configured.

---

## Verification & Known Limits

Run the full automated regression & security suite (also enforced on every push via [GitHub Actions CI](.github/workflows/ci.yml)):

```powershell
$env:AP_TESTING = '1'; $env:PYTHONPATH = 'src'
.\.venv\Scripts\python -m unittest discover -s tests -v
```

- **Automated coverage:** 147 tests covering 3-way matching, split GST, round-off, advances, competing claims, renumbered duplicates (including `±₹1` tweaks), blank-white-page, header-only, cancelled-prose, duplicate-row, serial-number-collision, ID `0/O` collision & end-anchor, tax-basis derivation, multi-page, and hallucinated-ID scan attacks, retries, and Gmail/workbook integrations.
- **Sample scan check (local laptop):** 3 of 3 sample scans cleared (`samples/INV-46-scan.pdf`: ~1.9s OCR; `01_classic_cgst_clean_scan.pdf`: ~2.5s; `02_minimal_igst_faded_scan.pdf`: ~2.2s). On Render's free tier, OCR and the ruled-table fallback pass will be slower and should be measured directly on the deployed service.
- **Known limits:**
  - Clearing 3 sample scans does not prove zero false holds on unseen layouts; genuinely illegible, unlabelled, ambiguous, or handwritten scans (or scans combining an unverified tax basis with a round-off residual) intentionally stay in **`Needs Review`** for human verification rather than risking a false **`Ready`**.
  - Headerless rows containing extra unexplained words (such as `"Cancelled … NOT SUPPLIED"` in a prose sentence) are rejected, and goods rows never anchor above a detected table header. However, a separate cancellation or exclusion note printed *below* a real table row is not caught automatically — document-level negation semantics require human review before approval.
  - Approval records an audited ledger decision and CSV/JSON ERP export (`Ready for ERP`); no live bank payout or ERP write is performed.

Further docs: [Architecture](docs/technical-architecture.md) · [Evaluation](docs/evaluation.md) · [Operations](docs/operations.md)
