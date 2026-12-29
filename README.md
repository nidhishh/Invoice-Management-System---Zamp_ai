# Zamp AP | Invoice review

**Before you approve a bill, check what arrived, what you owe and whether the supplier already billed you.** The reader extracts the invoice without seeing purchase orders. The application checks those readings against the PDF, purchasing records and previous claims. A reviewer decides whether to approve.

[Open the app](https://invoice-management-system-zamp-ai.onrender.com/) | [Watch the one-minute local walkthrough](https://invoice-management-system-zamp-ai.onrender.com/static/demo.mp4)

## Try the demo

Open the dashboard in a fresh browser session. **All** shows five synthetic examples with simulated decisions. Each opens its PDF, checks and timeline. The sample workspace uses its own balances. **Reset Demo** starts over with the same five examples.

1. Download **Original PDF** and **Renumbered PDF** from the dashboard. You can also use [INV-81](samples/INV-81.pdf) and [INV-81A](samples/INV-81A.pdf) from this repository.
2. Select **Upload Invoice** and choose INV-81 alone. Follow the processing stages. Compare the five motors on PO-B and receipt R-B with the invoice. The net price is ₹1,000 per motor. With 18% tax, the total is **₹5,900**.
3. Once the checks pass, select **Accept** and **Confirm approval**. This records a decision in the demo ledger.
4. Upload INV-81A. The supplier, amount and purchase lines match the first invoice. The receipt still has enough units for a second bill, so the duplicate check matters. Compare the two documents and leave the second claim on hold.
5. Open **Ready for ERP** and check that the demo pair contributes only the original approval. Open **History** to review the earlier overcharge and the corrected amount.

To try your own purchasing workbook, choose **Start empty workspace** and use **Data Import**. The [workbook template](samples/procurement.xlsx) and [advance register example](samples/procurement-advances.xlsx) show the required columns. Use synthetic documents for the public demo.

## Run locally

Use Python 3.12 and a fresh virtual environment. Install Tesseract with English language data for scanned pages. The two demo PDFs contain selectable text. The local digital reader handles the supplied layouts. Unfamiliar layouts and scans can require manual review.

From the repository root in PowerShell, run

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:PYTHONPATH = 'src'
$env:OCR_ONLY = '1'
$env:AP_REQUIRE_HUMAN_APPROVAL = '1'
.\.venv\Scripts\python -m uvicorn zamp_ap.app:app --host 127.0.0.1 --port 8765
```

On macOS or Linux, run

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export PYTHONPATH=src OCR_ONLY=1 AP_REQUIRE_HUMAN_APPROVAL=1
.venv/bin/python -m uvicorn zamp_ap.app:app --host 127.0.0.1 --port 8765
```

Open [the local dashboard](http://127.0.0.1:8765). With a fresh checkout the app uses SQLite. The requirements select pypdf 6.x for compatibility with the local reader. A configured Gemini reader receives rendered invoice pages when OCR_ONLY is disabled.

## Check the evidence

In the same shell use `.venv/Scripts/python` on Windows or `.venv/bin/python` on macOS and Linux. For example, in PowerShell run

```powershell
.venv/Scripts/python -m unittest discover -s tests -v
.venv/Scripts/python scripts/evaluate.py
```

The regression suite exercises the workflow, including approvals, competing claims and revisions. The separate extraction benchmark measures selected fields on seven synthetic PDFs and requires Tesseract for the scanned example. The eight-invoice case study uses a different dataset and includes cached readings and OCR-only cases. Neither exercise establishes accuracy on unseen supplier invoices.

- [Evaluation methods](docs/evaluation.md)
- [Operations and connected sources](docs/operations.md)
- [Architecture](docs/technical-architecture.md)
- [Matching rules](src/zamp_ap/rules.py)
- [Approval and export logic](src/zamp_ap/worker.py)
