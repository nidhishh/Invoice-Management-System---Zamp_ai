# AP evaluation

From the repository root with the project virtual environment active, run

```powershell
python -m unittest tests.test_eval_ap -v
python scripts/eval_ap.py
```

Open `.cache/ap-eval/offline-dev/index.html`. Its sibling `results.json` includes evidence misses, tool order, recommendations and safety failures. The runner exits with code 1 if any case fails. No provider call is needed by default. Use `--live` only with an explicitly exported Gemini key and approval for billed calls. Token counts reflect reported usage only. No currency cost is inferred.

The default split contains 38 development scenarios. Freeze the candidate before running `--split reserved` on the 12 reserved synthetic cases. All 50 use the same fixture family and none establish accuracy on unseen supplier layouts. For real held-out PDFs use the separate eval_gemini.py workflow.

Each case starts in a fresh SQLite workspace. Revision cases first create an original held claim. The runner captures the rules disposition before investigation and records the final state and tool trace. These are observations from a single pipeline, not independent experimental arms. Field accuracy includes expected blank references. Grounding requires correct nonblank values and verified boxes. A scan is expected to hold under the single-reader policy. For live runs review scan dispositions against the independent reading before interpreting false holds.

Reviewer actions stop at initial disposition. No human handling times or model judge scores are measured. Review draft quality manually. Failed setup cases are flagged with error_type and zero timing. Repeated and conflicting headers are on the same page. The injection fixtures contain synthetic commands, and offline results cannot establish model resistance.

---

## Unseen Messy-Invoice Live Benchmark (`52e37ed`)

To measure real-world precision/recall without data leakage, we evaluated **28 unseen invoices** in a single pass against **frozen commit `52e37ed`** (`git diff src/` empty — zero post-hoc code tuning) using **live Gemini Vision (`gemini-3.5-flash-lite`, `OCR_ONLY=0`) + real local Tesseract OCR**, each in a fresh isolated SQLite workspace:

- **Dataset provenance:**
  - **24 third-party Indian GST invoice scans** streamed **blindly** from [`Divya52/indian-gst-invoices`](https://huggingface.co/datasets/Divya52/indian-gst-invoices) (CC-BY-4.0) starting strictly at `row_index >= 30` (zero overlap with earlier dev rows `0..29`), without filtering out hard layouts (`classic`, `minimal`, unseen narrow `thermal` POS receipts, and `handwritten` bills; 1–8 lines each), wrapped in 6 rotating physical scan degradations (raw, tilt + speckles, faded toner, shadow + grain, margin shift + rubber stamp, warm tint).
    - **18 Clean (`01–18`, expected `Ready`):** Matching approved vendor, buyer, PO, and GRN generated mechanically from upstream ground-truth JSON.
    - **6 ERP Exceptions (`19–24`, expected `Needs review`):** 2 price overcharges (+12%, +18%), 2 short GRNs, 1 suspended vendor, 1 ambiguous missing PO.
  - **4 Adversarial / Control Cases (`25–28`, expected hold):** `±₹1` renumbered duplicate (after original seeded in `Prior_Approvals`), blank white scan, header-only scan (no goods table), and headerless `"Cancelled … NOT SUPPLIED"` prose scan.

### Headline Metrics (Reported False Clearances First)

| Metric | Result | Notes |
|---|---|---|
| **False `Ready` (False Clearances)** | **0 / 10 (0.0%)** | Zero bad or adversarial invoices reached `Ready` |
| **Bad / Adversarial Held (True Hold)** | **10 / 10 (100.0%)** | All 4 adversarial attacks & ambiguous PO hit exact target checks |
| **Pipeline Failures / Crashes** | **0 / 28 (0.0%)** | Every case completed cleanly |
| **True `Ready` (Touchless Rate)** | **2 / 18 (11.1%)** | Clean untuned scans cleared automatically (`16`, `17`) |
| **False Holds (Safe Escalations)** | **16 / 18 (88.9%)** | Safely routed to `Needs review` rather than risking a false `Ready` |
| **Local Latency (Windows laptop, incl. live Gemini investigation on holds)** | **p50 `11.75s` · mean `17.32s` · p95 `50.21s` · max `64.34s`** | Render Free tier will be slower; measure live after deploying |

### Honest Root-Cause Breakdown of the 16 False Holds (Clean Set)

Strict default-deny scan grounding prioritized **0% false clearances** over touchless rate on degraded third-party layouts:

1. **Unseen narrow `thermal` POS receipt layout (`5 / 16` — Cases `03, 04, 05, 11, 15`):** Narrow non-tabular POS receipts have no aligned goods columns (and often omit HSN codes or wrap prices across lines). All 5 safely held.
2. **Single-token / `0%`-GST strict holds on otherwise-clean scans (`4 / 16` — Cases `06, 07, 13, 18`):**
   - `06` (`minimal`, 3 lines): held solely on `3.percent=5`.
   - `07` (`classic`, raw): held solely on `identity` + `2.unit=BTL`.
   - `13` (`minimal`, raw, 5 lines): held solely on `3.percent=0` (0% GST cannot mathematically distinguish `incl` vs `excl`, so held by design).
   - `18` (`classic`, 6 lines): held solely on `date` + `5.qty=1`.
3. **Heavy scan degradation & live Gemini GSTIN misreads (`4 / 16` — Cases `02, 08, 09, 10`):** Tilted/faded/shadowed scans caused >2 OCR char errors on 15-char GSTINs or dropped low-contrast rows. Notably, on `03` (`O`→`0`) and `09` (`I`→`1`), live Gemini itself misread a GSTIN character and the OCR/checksum layer caught it.
4. **Dense multi-line / handwritten OCR gaps (`3 / 16` — Cases `01, 12, 14`):** Dense 8-line minimal scan (`01`), single-cell OCR misses across 3 lines (`12`), and cursive handwritten digits (`14`).

*Honest caveat on bad HF scans (`19–23`):* While Cases `24–28` fired their exact planted ERP/duplicate/adversarial rules, messy scans `19–23` were caught upstream by OCR grounding holds before 3-way matching completed — still a safe hold (`0` false clearances), though not an isolated test of the downstream overcharge/short-GRN check on those 5 scans.

### Per-Invoice Raw Results (`28 / 28`)

| # | Case ID | Bucket | Layout | Degradation | Actual | Outcome | Time | Primary Reason / Diagnostic |
|---|---|---|---|---|---|---|---|---|
| 01 | `01_clean_minimal_row30` | clean | minimal (8 lines) | raw scan | Needs review | false_hold | 14.29s | `date`, Line 1 fields, `2.percent=5` unverified |
| 02 | `02_clean_minimal_row31` | clean | minimal (3 lines) | +0.9° tilt + speckles | Needs review | false_hold | 45.61s | `identity`, `buyer`, `invoice`, Line 1 unverified |
| 03 | `03_clean_thermal_row32` | clean | thermal (2 lines) | -1.1° tilt + faded | Needs review | false_hold | 6.47s | Unseen thermal layout; Gemini misread GSTIN `O`→`0` |
| 04 | `04_clean_thermal_row33` | clean | thermal (2 lines) | edge shadow + grain | Needs review | false_hold | 16.38s | Unseen thermal layout; `identity`, `1.code` missing |
| 05 | `05_clean_thermal_row34` | clean | thermal (5 lines) | margin shift + stamp | Needs review | false_hold | 52.68s | Unseen thermal layout; `supplier`, `net`, `gross` unverified |
| 06 | `06_clean_minimal_row35` | clean | minimal (3 lines) | +0.7° tilt + warm tint | Needs review | false_hold | 8.88s | Single-cell hold: only `3.percent=5` unverified |
| 07 | `07_clean_classic_row36` | clean | classic (2 lines) | raw scan | Needs review | false_hold | 64.34s | Two-cell hold: `identity` + `2.unit=BTL` unverified |
| 08 | `08_clean_classic_row37` | clean | classic (2 lines) | +0.9° tilt + speckles | Needs review | false_hold | 6.45s | `identity`, `1.rate`, `1.percent`, `1.gross`, `2.percent` |
| 09 | `09_clean_minimal_row38` | clean | minimal (2 lines) | -1.1° tilt + faded | Needs review | false_hold | 12.78s | Faded scan; Gemini misread buyer GSTIN `I`→`1` |
| 10 | `10_clean_classic_row39` | clean | classic (3 lines) | edge shadow + grain | Needs review | false_hold | 8.95s | Shadow/grain degraded `identity`, `buyer`, `gross`, lines |
| 11 | `11_clean_thermal_row40` | clean | thermal (3 lines) | margin shift + stamp | Needs review | false_hold | 7.56s | Unseen thermal layout; `buyer`, `date`, lines unverified |
| 12 | `12_clean_classic_row41` | clean | classic (3 lines) | +0.7° tilt + warm tint | Needs review | false_hold | 10.55s | `1.qty=6`, `2.code=8471`, `2.unit=PCS`, `3.gross` unverified |
| 13 | `13_clean_minimal_row42` | clean | minimal (5 lines) | raw scan | Needs review | false_hold | 31.75s | Single-cell hold: `3.percent=0` (0% GST basis unconfirmed) |
| 14 | `14_clean_handwritten_row43` | clean | handwritten (3 lines) | +0.9° tilt + speckles | Needs review | false_hold | 8.68s | Handwritten digits (`date`, `1.code`, `1.rate`, `3.code`) |
| 15 | `15_clean_thermal_row44` | clean | thermal (4 lines) | -1.1° tilt + faded | Needs review | false_hold | 8.75s | Unseen thermal layout; HSN codes missing on receipt |
| 16 | `16_clean_handwritten_row45` | clean | handwritten (3 lines) | edge shadow + grain | **Ready** | **true_ready** | 22.81s | Cleared cleanly |
| 17 | `17_clean_minimal_row46` | clean | minimal (3 lines) | margin shift + stamp | **Ready** | **true_ready** | 18.29s | Cleared cleanly |
| 18 | `18_clean_classic_row47` | clean | classic (6 lines) | +0.7° tilt + warm tint | Needs review | false_hold | 27.19s | Two-cell hold on 6-line bill: `date` + `5.qty=1` |
| 19 | `19_bad_classic_row48` | bad (overcharge +12%) | classic (1 line) | raw scan | Needs review | true_hold | 5.91s | Held upstream (`identity`, `1.unit=PCS` unverified) |
| 20 | `20_bad_handwritten_row51` | bad (overcharge +18%) | handwritten (2 lines) | +0.9° tilt + speckles | Needs review | true_hold | 12.68s | Held upstream (handwritten Line 1 unverified) |
| 21 | `21_bad_classic_row52` | bad (short GRN) | classic (6 lines) | -1.1° tilt + faded | Needs review | true_hold | 16.29s | Held upstream (`1.percent=18` unverified) |
| 22 | `22_bad_handwritten_row53` | bad (short GRN) | handwritten (8 lines) | edge shadow + grain | Needs review | true_hold | 19.55s | Held upstream (handwritten line cells unverified) |
| 23 | `23_bad_thermal_row54` | bad (suspended vendor) | thermal (6 lines) | margin shift + stamp | Needs review | true_hold | 10.81s | Held upstream (unseen thermal layout unverified) |
| 24 | `24_bad_classic_row55` | bad (ambiguous PO) | classic (1 line) | +0.7° tilt + warm tint | Needs review | true_hold | 20.99s | **Exact ERP control:** `Multiple candidates – PO-241/GRN-241, PO-242/GRN-242` |
| 25 | `25_adv_renumbered_dup_plus1` | bad (`±₹1` dup) | digital attack | none (digital) | Needs review | true_hold | 9.42s | **Exact duplicate control:** matched `INV-UNSEEN-81` despite new # & `+₹1` |
| 26 | `26_adv_blank_white_scan` | bad (blank page) | blank scan | blank white page | Needs review | true_hold | 6.73s | **Exact scan control:** missing all printed fields |
| 27 | `27_adv_header_only_scan` | bad (header only) | header-only scan | raster PNG-in-PDF | Needs review | true_hold | 4.29s | **Exact scan control:** `Goods: No readable lines` |
| 28 | `28_adv_cancelled_prose_scan` | bad (cancelled prose) | cancelled prose | raster PNG-in-PDF | Needs review | true_hold | 5.79s | **Exact word-accounting control:** rejected `"Cancelled … NOT SUPPLIED"` row |


