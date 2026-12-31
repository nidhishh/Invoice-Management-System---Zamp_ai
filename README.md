# Zamp AP — Fail-Closed Accounts Payable & 3-Way Match Engine

**Automated Accounts Payable verification from messy vendor PDFs and spreadsheets to human-approved ERP export.**

Mid-market AP teams cross-check messy vendor PDFs (digital exports, skewed scans, phone photos, GST tables, advances) against department Excel sheets of suppliers, purchase orders, and warehouse receipts. The financial risk is asymmetric: a **false hold** costs a reviewer 60 seconds on the PDF light-table, whereas a **false clearance** (a hallucinated rate, short delivery, or `±₹1` renumbered duplicate) wires real company cash irreversibly.

**Live app:** [invoice-management-system-zamp-ai.onrender.com](https://invoice-management-system-zamp-ai.onrender.com/)

---

## Architecture — Where AI Is (and Isn't) Used

```mermaid
flowchart LR
    PDF["Vendor PDF<br/>(Digital / Scan / Photo)"] --> BLIND["Blind Gemini Vision<br/>Zero POs or rates in prompt"]
    PDF --> OCR["Parallel Full-Page Proof<br/>pdfplumber / Tesseract + Photo Unwarp"]
    BLIND --> GATE{"Default-Deny Grounding<br/>verified = False"}
    OCR --> GATE
    GATE -- "Missing cells" --> REC["Blind Local Crop Recovery<br/>gstin_ocr · line_crops · tax_strip · summary_crops"]
    REC --> GATE
    XLS["Clean or Messy<br/>Excel / CSV Folder"] --> IMP["2-Step Data Import<br/>Dry-Run Preview -> Local-First $0 Mapper -> Gemini Fallback"]
    GATE --> RULES["Deterministic 3-Way Controls<br/>Exact GST · PO/GRN Capacity · ±₹1 Anti-Dup"]
    IMP --> RULES
    RULES -- "All checks pass" --> READY["Ready for Approval<br/>Human Sign-Off -> CSV/JSON ERP Batch"]
    RULES -- "Discrepancy" --> ROUTE["Deterministic Exception Routing<br/>Supplier / Receiving / Procurement / AP Audit Desk"]
```

- **Blind AI Extraction + Default-Deny Proof ([reader.py](src/zamp_ap/reader.py), [recovery.py](src/zamp_ap/recovery.py)):** Gemini Vision (`gemini-3.5-flash-lite`) runs in a parallel 4-worker pool with bounded retries (`15s → 60s → 180s`) and **never sees POs, rates, or vendor records**. Digital PDFs ground against `pdfplumber`; scanned/photographed PDFs unconditionally run full-page OCR (with perspective unwarping and normalized cell boxes for live `[L1]` SVG Proof Tethers) followed by bounded blind local crop recovery (`gstin_ocr`, `line_crops`, `tax_strip`, `summary_crops`). Every header and goods-line cell starts `verified=False` and must match a unique physical row via single-use column tokens (blocking blank pages, header-only scans, duplicated rows, serial-as-quantity collisions, `0/O` ID collisions, and `"Cancelled … NOT SUPPLIED"` prose).
- **Deterministic 3-Way Controls ([rules.py](src/zamp_ap/rules.py), [controls.py](src/zamp_ap/controls.py)):** Pure Python owns every money gate: exact-paisa `Qty × Rate`, split GST (`CGST == SGST` or `IGST`), `±₹1` round-off (including 1-click verification for faded `0:31` punctuation), open PO/GRN capacity, `±2% / ₹2,000` pre-GST price caps, advance deductions, competing claims, and tamper-proof renumbered duplicate blocking keyed on `(vendor, PO, GRN, qty)` regardless of `±₹1` total tweaks.
- **Safe 2-Step Data Import ([sheet_agent.py](src/zamp_ap/sheet_agent.py), [records.html](templates/records.html)):** Dropping files or an entire department folder runs a read-only dry-run preview (`POST /imports/preview`) showing `"Their column" → your field` mappings, skipped cancelled/strikethrough/total rows, ignored junk (`~$*`, `desktop.ini`, unrelated tabs), and what active dataset will be replaced before clicking **Confirm & Import**. Mapping runs **Exact Template → Unambiguous Local-First (`$0`, decoy-guarded against `Gross Received` vs `Accepted Qty`) → Gemini fallback** only when needed.
- **Empirical AI Discipline ([worker.py](src/zamp_ap/worker.py), [agent.py](src/zamp_ap/agent.py), [review_ui.py](src/zamp_ap/review_ui.py)):** Verified business discrepancies route first (**Overcharge → Supplier**, **Short GRN → Receiving**, **Ambiguous PO / Suspended Vendor → Procurement**, **Exact-Unverified Supplier → inline PDF confirmation**). Exception investigation defaults to **deterministic fixed-order (`7/7`, `0.0ms`)** after our live A/B test (`scripts/eval_investigator.py --live`) showed Gemini tool selection scored `4/7` at `+3.5s` p50 / `+13.5s` p95 due to early stops.

---

## 5-Minute Live Demo Path

Open the live app in a fresh browser session (isolated, resettable demo workspace):

1. **Happy Path & Optical Proof (`INV-81`):** Download [samples/INV-81.pdf](samples/INV-81.pdf) and upload it. Click `[L1]` to watch the live SVG Proof Tether connect the ledger line to the printed PDF box (`PO-B` / `R-B`, `5 EA @ ₹1,000 + 18% GST = ₹5,900`). Click **Accept → Confirm approval**.
2. **Renumbered Duplicate (`INV-81A`):** Upload [samples/INV-81A.pdf](samples/INV-81A.pdf). Even with a different invoice number (or a `±₹1` total change), the duplicate guard blocks approval and keeps a single clean entry in **Ready for ERP**.
3. **Price Overcharge (`INV-44`):** Run `INV-44` from **Try demo** → routes to **Supplier** with exact pre-GST (`₹2,000`) and GST-inclusive (`₹2,360`) variance plus a correction draft.
4. **Missing PO Reference:** Use **Try demo → Missing PO and receipt** (`25 units` proposes unique `PO-A / R-A` for confirmation; `10 units` routes ambiguity across two open orders to **Procurement**).
5. **Safe 2-Step Messy Folder Import:** Open **Data Import** and drop a clean template ([samples/procurement.xlsx](samples/procurement.xlsx)) or messy company folder ([demo_sheets/realistic_company](demo_sheets/realistic_company)). Inspect the dry-run preview (`"Accepted Qty" → counted qty`, cancelled `PO-X99` skipped, `Office_Budget_Dec.xlsx` ignored), then click **Confirm & Import**.

---

## Measured Results (False Clearances First)

Synthetic regressions and unseen third-party benchmarks are reported separately (full breakdowns in [docs/evaluation.md](docs/evaluation.md)).

### CI-Enforced Stage-Isolated Suite (`f295d9c`, runs on every push via [GitHub Actions CI](.github/workflows/ci.yml))

| Stage | Command | Measured Result |
|---|---|---|
| **Unit & Attack Suite** | `python -m unittest discover -s tests` | **`171 / 171 OK`** (scan attacks, math, duplicates, recovery, UI, routing) |
| **Rules-Only (Zero OCR)** | `python scripts/eval_rules.py` | **`0 / 350` false clearances** (`0.85%` 95% CI upper bound `< 1%`) · **`60 / 60` clean boundaries** (`0.29s`) |
| **Messy Sheet Import** | `python scripts/eval_sheets.py` | **`6 / 6` workbooks** · **`0 / 12` downstream decision flips** (decoys, near-miss cols, injections, `desktop.ini`) |
| **Investigator A/B** | `python scripts/eval_investigator.py` | **`7 / 7` deterministic (`0.0ms` p50)** vs **`4 / 7` live Gemini (`+3.5s` p50)** |
| **Synthetic End-to-End** | `python scripts/eval_ap.py --gate-safety` | **`0 / 25` false clearances** · **`13 / 13` clean touchless** · **`0` safety violations** |
| **AP Outcome Gate** | `python scripts/eval_outcomes.py` | **`11 / 11 OK`** (clean, blank attack, `0:31` round-off, overcharge, short GRN, ambiguous PO, suspended, unverified exact GSTIN, `±₹1` dup) |

### Held-Out Third-Party Scan Stress Test (`52e37ed`, zero post-hoc tuning)

28 unseen invoices (`24` blind third-party scans from `Divya52/indian-gst-invoices` `row_index >= 30` across `classic`, `minimal`, narrow `thermal`, and `handwritten` layouts + `4` adversarial scans) run live with `gemini-3.5-flash-lite` + Tesseract OCR:
- **False clearances:** **`0 / 10` (`0.0%`)** · **Pipeline crashes:** **`0 / 28`**
- **Touchless `Ready`:** **`2 / 18` (`11.1%`)** · **Safe escalations (false holds):** **`16 / 18`** (5 unseen narrow thermal receipts, 4 strict single-cell/0%-GST holds, 4 degraded/Gemini GSTIN misreads caught by checksum/OCR, 3 dense/handwritten scans)
- *Honest caveat:* PO/GRN tables for these 24 third-party scans were generated from upstream labels and scan damage was added synthetically; treat this as a held-out layout stress test, not a substitute for real company historical bills + shadow mode.

---

## Run Locally & Verify

Requires **Python 3.12** and [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) (`eng` language data) for scanned PDFs. Uses SQLite locally (`review.sqlite`) and PostgreSQL when `DATABASE_URL` is configured.

```powershell
# Windows PowerShell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:PYTHONPATH = 'src'
$env:AP_REQUIRE_HUMAN_APPROVAL = '1'
# Set GEMINI_API_KEY and OCR_ONLY=0 in .env for live AI extraction (or OCR_ONLY=1 for offline mode)
.\.venv\Scripts\python -m uvicorn zamp_ap.app:app --host 127.0.0.1 --port 8765
```

```sh
# macOS / Linux
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export PYTHONPATH=src AP_REQUIRE_HUMAN_APPROVAL=1
.venv/bin/python -m uvicorn zamp_ap.app:app --host 127.0.0.1 --port 8765
```

Run the full offline CI verification suite:

```powershell
$env:AP_TESTING = '1'; $env:PYTHONPATH = 'src'
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python scripts/eval_rules.py
.\.venv\Scripts\python scripts/eval_sheets.py
.\.venv\Scripts\python scripts/eval_investigator.py
.\.venv\Scripts\python scripts/eval_ap.py --gate-safety
.\.venv\Scripts\python scripts/eval_outcomes.py
```

---

## Known Limits

- **Notes outside goods rows:** Handwritten or typed notes outside a goods row, such as cancellations, are not interpreted. A reviewer must read the source page before approving.
- **Fail-closed scan trade-off:** Strict default-deny grounding prioritizes `0%` false clearances over touchless automation on degraded scans, narrow non-tabular thermal receipts, handwritten bills, or `0%`-GST lines without explicit `incl`/`excl` labels.
- **No live payout / ERP write:** Approval records a SHA-256 audited ledger decision and exports `CSV`/`JSON` (`Ready for ERP`); actual bank disbursement remains outside the app.
- **Real-data validation:** Synthetic harnesses prove rule & control integrity, not real-world accuracy across unseen company bill histories. Our real-bill runner ([scripts/eval_gemini.py](scripts/eval_gemini.py)) enforces strict vendor-level `dev`/`test` splits and raw-count reporting for shadow-mode pilots.

Further docs: [Architecture](docs/technical-architecture.md) · [Evaluation](docs/evaluation.md) · [Operations](docs/operations.md)
