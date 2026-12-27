# Zamp AP — Accounts Payable Invoice Review System

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Database](https://img.shields.io/badge/Database-SQLite%20%7C%20PostgreSQL-4169E1?logo=postgresql&logoColor=white)](docs/operations.md)
[![AI & OCR](https://img.shields.io/badge/AI%20%26%20OCR-Gemini%20Vision%20%7C%20Tesseract-4285F4)](docs/technical-architecture.md)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind%20CSS-3.4.19-06B6D4?logo=tailwindcss&logoColor=white)](templates/app.css)
[![Checks](https://img.shields.io/badge/Verified-72%20Tests%20%7C%2095%2F95%20Eval%20%7C%206%2F6%20Release-2EA44F)](#verification-testing--frontend-build)

An end-to-end accounts payable (AP) invoice review workspace that takes supplier invoices from **read-only Gmail intake or manual PDF upload**, extracts fields **blindly** without exposing purchasing data to the AI model, independently verifies every printed value against the PDF, runs **deterministic 3-way PO / GRN / advance matching**, and routes decisions to human AP reviewers with click-to-highlight evidence and read-only ERP batch export.

> **Core design principle:** AI proposes readings from the invoice pixels alone. Deterministic Python rules verify evidence, compute balances in integer paise, detect duplicates and competing claims, and block posting until an individual human explicitly approves.

## Table of Contents

- [Core Capabilities & Safety Boundaries](#core-capabilities--safety-boundaries)
- [End-to-End Architecture](#end-to-end-architecture)
- [Quick Start](#quick-start)
- [Interactive Demo Walkthrough & Sample Scenarios](#interactive-demo-walkthrough--sample-scenarios)
- [Configuration & Environment Variables](#configuration--environment-variables)
- [Verification, Testing & Frontend Build](#verification-testing--frontend-build)
- [Project Structure & Core Module Map](#project-structure--core-module-map)
- [Tech Stack](#tech-stack)
- [Documentation Hub](#documentation-hub)

---

## Core Capabilities & Safety Boundaries

- **Zero-Touch Gmail Intake & Manual Upload** — Connects via read-only OAuth (`gmail.readonly`) with 15-second `history.list` polling (Cloud Pub/Sub push optional). Tracks both `messageAdded` (new inbox mail) and `labelAdded` (`INBOX`) so legitimate invoices rescued via **"Not spam"** auto-sync without duplicates while untouched Spam remains ignored.
- **Blind AI Extraction + Independent Verification** — Sends rendered invoice pages to Gemini Vision (`gemini-3.5-flash-lite` default) with **zero PO, GRN, or vendor ledger data in the prompt**. Independently checks extracted fields and arithmetic with `pdfplumber` and deskewed Tesseract OCR, capturing word-level bounding boxes for click-to-highlight PDF evidence.
- **Deterministic 3-Way Matching & Financial Controls** — Uses integer paise (`money`) and `Decimal` quantities (`D`) to prevent floating-point drift. Normalizes tax-inclusive vs tax-exclusive unit rates, enforces price variance tolerances (both `<= ₹2,000` and `<= 2%`), detects competing pending claims against shared receipt capacity, reconciles advance deductions, blocks normalized invoice duplicates, and commits approved allocations atomically.
- **Sheet Ingestion Agent (`src/zamp_ap/sheet_agent.py`)** — Ingests both clean canonical 6-sheet Excel/CSV templates and messy multi-tab or multi-department company spreadsheet folders. Uses Gemini to infer schema mappings with a deterministic offline alias fallback and one-shot self-correction while skipping Excel temp locks (`~$*`) and unrelated workbooks (such as `Office_Budget_Dec.xlsx`).
- **Exception investigation** searches eligible orders, compares receipt capacity and prior allocations, and drafts clarification requests. Gemini can select read-only tools after extraction. Offline mode runs deterministic checks. Only AP can confirm a proposed link, and every check runs again before approval.
- **Human approval and ERP export** keep approval separate from payment. Approved batches export to CSV or JSON with audit hashes and separate rounding, advance and payable values.

> [!IMPORTANT]
> **Safety Boundaries**
> - Gmail integration is strictly **read-only** (`gmail.readonly`) — the app **never sends emails**.
> - Approved entries export as **read-only CSV/JSON batches** — the app **never writes directly to an ERP** or **initiates payments**.
> - Explicit individual human approval is required by default (`AP_REQUIRE_HUMAN_APPROVAL=1`).

---

## End-to-End Architecture

```mermaid
flowchart TD
    subgraph Intake["1. Intake Sources"]
        G["Gmail Read-Only OAuth Sync (15s Polling / Optional Pub/Sub)"]
        U["Manual PDF Upload & Try Demo"]
        S["Clean or Messy Excel / CSV / SQL (Sheet Agent)"]
    end

    subgraph Core["2. Extraction, Verification & Rules"]
        I["Durable Intake & Deduplication (MIME + SHA-256)"]
        AI["Blind Gemini Vision / Local pypdf Reader (No PO Data)"]
        V["Independent pdfplumber + Deskewed Tesseract OCR"]
        R["Deterministic 3-Way Match, Variance, Contention & Advance Rules"]
    end

    subgraph Review["3. Human Decision & Audit"]
        UI["AP Review Workspace (PDFium Previews + Word Highlights)"]
        W["Waiting Clarification / Reject with Reason"]
        Rev["Thread-Linked Revision (e.g. INV-44 to INV-44-R1)"]
        A["Atomic Human Approval (Lock & Re-check Transaction)"]
        ERP["SQLite / PostgreSQL Ledger + Read-Only ERP CSV/JSON Export"]
    end

    G --> I
    U --> I
    I --> AI
    I --> V
    AI --> R
    V --> R
    S --> R
    R --> UI
    UI --> W
    W -->|"Supplier replies in thread"| Rev
    Rev --> I
    UI -->|"Confirm invoice"| A
    A --> ERP
```

- **Local fallback mode:** Without `GEMINI_API_KEY`, the local `pypdf` reader covers the two synthetic digital sample layouts and Tesseract handles OCR fallback (single-reader scans remain held for human review instead of auto-clearing).
- **Concurrency & integrity:** Every approval locks and re-verifies open PO, receipt, and advance balances inside one database transaction (`review.sqlite` immediate write lock or PostgreSQL `FOR UPDATE`). Pending claims reserve nothing until approved.

---

## Quick Start

### Option 1 — Windows PowerShell (Fastest)

From the repository root:

```powershell
./run.ps1
```

Then open [http://127.0.0.1:8765](http://127.0.0.1:8765). If `.venv` is missing on a new machine, `run.ps1` uses `uv` to create a Python 3.12 environment and install dependencies from [requirements.txt](requirements.txt).

### Option 2 — Manual Python 3.12 Setup

```bash
# 1. Create and activate a Python 3.12 virtual environment
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS / Linux:      source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy the environment template (leave keys blank for local SQLite demo mode)
test -f .env || cp .env.example .env

# 4. Run the FastAPI server with src/ on PYTHONPATH
# PowerShell:
$env:PYTHONPATH='src'; python -m uvicorn zamp_ap.app:app --port 8765 --no-access-log
# macOS / Linux:
PYTHONPATH=src python -m uvicorn zamp_ap.app:app --port 8765 --no-access-log
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). Health check endpoint: `GET /healthz`.

<details>
<summary><strong>Option 3 — Docker Compose with PostgreSQL</strong></summary>

Copy [.env.example](.env.example) to `.env`, set `POSTGRES_PASSWORD` and `SESSION_SECRET` to separate random URL-safe strings, and run:

```bash
docker compose up --build
```

The app starts at [http://127.0.0.1:8765](http://127.0.0.1:8765) backed by PostgreSQL 16 (configured in [compose.yaml](compose.yaml)). For Render deployment and HTTPS settings, see [docs/operations.md](docs/operations.md).

</details>

---

## Interactive Demo Walkthrough & Sample Scenarios

### Reproduce the missing-reference case

Use a fresh synthetic workspace with `OCR_ONLY=1` and the default human approval setting. Open **Try demo → Missing PO and receipt**.

1. Choose **25 units**. PO-A has 30 units available and PO-B has 20. Check the evidence, enter a reason, and confirm PO-A / R-A. The invoice should become Ready. No balance changes until a separate approval.
2. Before approving, try **10 units**. Both orders qualify. Review the Procurement draft. Copying the text leaves the claim open.
3. On a fresh workspace, open INV-44. The ₹2,360 gross excess includes ₹2,000 pre-tax variance. Record a supplier response or review a revised invoice. No email or payment is sent.

### Daily AP Queue Lanes

| Lane | Purpose |
|---|---|
| **My inbox** | Actionable items requiring AP attention right now |
| **Needs your decision** | Price variances, missing evidence, scan holds, or competing claims |
| **Ready to approve** | Cleanly matched invoices awaiting explicit human sign-off |
| **Waiting on others** | Open follow-ups to Suppliers, Receiving, or Procurement (keeps claim `pending`, separate from rejection) |
| **Ready for ERP** | Approved entries ready for read-only CSV/JSON batch export with SHA-256 audit hashes |
| **History** | Approved, rejected, superseded and duplicate-blocked invoices |
| **All** | Full ledger history with links back to extracted fields and PDF highlights |

Each row displays an action verb (`Ask receiving`, `Verify rate`, `Compare claims`, `Confirm invoice`), owner, invoice amount, amount at risk, age, and status. Under **Try demo**, **Morning AP Inbox · 6 PDFs** loads a 6-invoice batch and **Reset Demo** starts a fresh session.

### Simulated Email & Revision Flow

1. Choose **Try demo** → **Simulate clean email** to process `INV-42` and confirm both allocations.
2. In a fresh session, choose **Simulate incoming email** to ingest `INV-44` (20% overcharge), reject it with a reason, then choose **Simulate corrected reply** (`INV-44-R1`).
3. Both steps exercise the exact same MIME parser, thread matching, and revision-linking logic used by the live Gmail connector without sending any email.

### 7 Synthetic Sample Invoices

Choose **Try demo** → **Run Live** or upload any PDF from [samples/](samples) directly:

| Sample PDF | Scenario | What to Check |
|---|---|---|
| [INV-42.pdf](samples/INV-42.pdf) | Clean split invoice | 30 units on `PO-A` + 10 on `PO-B`. Printed `₹1,180` is tax-inclusive (`₹1,000` net). Leaves `₹23,600` and `₹11,800` open. Upload again to see duplicate blocking. |
| [INV-43.pdf](samples/INV-43.pdf) | Competing claim | Leave `INV-42` pending first — both claim the same 30 received units on `R-A`. Compare claims and record why one proceeds. |
| [INV-44.pdf](samples/INV-44.pdf) | Price discrepancy | 20% overcharge (`₹1,416` vs `₹1,180`). Reject with a reason; verified positive differences enter supplier history without consuming PO capacity. |
| [INV-44-R1.pdf](samples/INV-44-R1.pdf) | Corrected revision | Revised reply in the `INV-44` thread at `₹1,180`. Links to the rejected claim, revalidates, and posts once against `PO-A`. |
| [INV-45-unfamiliar.pdf](samples/INV-45-unfamiliar.pdf) | Unfamiliar layout | Kaveri Controls uses a different column order and links delivery `DC-719` → `PO-C` with no printed PO number. |
| [INV-46-scan.pdf](samples/INV-46-scan.pdf) | Image-only scan | Configure Gemini + Tesseract for full dual-reader verification; OCR-only fallback holds it for review. |
| [INV-57-advance.pdf](samples/INV-57-advance.pdf) | Advance deduction | Import [procurement-advances.xlsx](samples/procurement-advances.xlsx) in a fresh session first. `ADV-7` (`₹5,000` paid, `₹1,000` used) applies `₹4,000`, leaving `₹7,800` due against `₹11,800` gross. |

### Procurement Templates & Messy Spreadsheet Demo

- **Clean templates:** Use **Data Import** for [samples/procurement.xlsx](samples/procurement.xlsx) or all CSVs in [samples/csv/](samples/csv) together. Keep identifiers as text.
- **Extended / messy company folders:** [demo_sheets/](demo_sheets) includes a clean live workbook (`vanzer-procurement-live.xlsx`), a cluttered single workbook (`vanzer-messy-real-life.xlsx`), and a 4-file department folder (`demo_sheets/realistic_company/`) handled automatically by [sheet_agent.py](src/zamp_ap/sheet_agent.py).
- **Regenerate core samples:**
  ```powershell
  $env:PYTHONPATH='src'; python -m zamp_ap.samples
  ```
- **Preloaded Gmail testing:** See [Hosted Acceptance Run](docs/operations.md#hosted-acceptance-run) in `docs/operations.md`. An earlier 81-second local walkthrough recording is stored outside Git at `local_artifacts/Zamp-AP-local.webm`.

---

## Configuration & Environment Variables

By default, the app runs locally with **SQLite (`review.sqlite`)**, signed browser-session workspaces, and the local `pypdf`/Tesseract reader — no API keys required. Copy [.env.example](.env.example) to `.env` to enable Gemini Vision, live Gmail OAuth sync, connected SQL/Excel refresh, or PostgreSQL.

> **Never commit `.env` or `.secret`.** Both are listed in [.gitignore](.gitignore).

<details>
<summary><strong>Full Reference: All 19 Environment Variables (from .env.example)</strong></summary>

| Group | Variable | Default | Purpose |
|---|---|---|---|
| **AI & OCR** | `GEMINI_API_KEY` | *(empty)* | Google Gemini API key for blind page-image extraction and Sheet Agent mapping |
| | `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Vision model name used for extraction |
| | `OCR_ONLY` | `0` | Set to `1` to force local OCR-only fallback even if a key is present |
| **Gmail Sync** | `GMAIL_ADDRESS` | *(empty)* | Dedicated central AP test inbox allowed to connect via OAuth |
| | `GMAIL_CLIENT_ID` | *(empty)* | Google Cloud OAuth 2.0 Web Client ID |
| | `GMAIL_CLIENT_SECRET` | *(empty)* | Google Cloud OAuth 2.0 Web Client Secret |
| | `GMAIL_TOKEN_KEY` | *(empty)* | Fernet key encrypting the stored Gmail refresh token |
| | `GMAIL_TOPIC` | *(empty)* | Optional Cloud Pub/Sub topic for instant push (leave blank for 15s polling) |
| | `PUBSUB_SERVICE_ACCOUNT` | *(empty)* | Optional Pub/Sub push OIDC service account email |
| | `PUBLIC_URL` | `http://127.0.0.1:8765` | Origin URL for OAuth callbacks (no trailing slash) |
| **Security & Policy** | `SESSION_SECRET` | *(auto `.secret`)* | Secret for signed session cookies (keep stable across restarts) |
| | `AP_ACCESS_TOKEN` | *(empty)* | Operator sign-in token (24+ chars) to unlock the central AP workspace |
| | `AP_MANAGER_TOKEN` | *(empty)* | Optional separate AP Manager token (24+ chars) for elevated approval limits |
| | `AP_REQUIRE_HUMAN_APPROVAL` | `1` | Keeps explicit human approval mandatory for every clean invoice |
| | `AP_APPROVAL_LIMIT_INR` | `100000` | Central AP executive approval threshold in INR |
| | `HTTPS_ONLY` | `0` | Set to `1` when serving over HTTPS to mark session cookies `Secure` |
| **Procurement** | `PROCUREMENT_XLSX` | *(empty)* | Absolute path to a connected 6-sheet Excel workbook (set at most one source) |
| | `PROCUREMENT_SQL` | *(empty)* | Read-only PostgreSQL URL or `sqlite:///...` URL (set at most one source) |
| **Database** | `DATABASE_URL` | *(empty)* | Optional PostgreSQL DSN; when blank, uses local SQLite `review.sqlite` |

</details>

---

## Verification, Testing & Frontend Build

### Automated Local Test Suite (SQLite)

With your virtual environment active, run:

```bash
# 1. Full unit & integration test suite (72 tests)
python -m unittest discover -s tests -v

# 2. Local synthetic extraction & verification benchmark (95/95 checks across 7 PDFs)
python scripts/evaluate.py
python scripts/eval_gemini.py --development

# 3. Release regression checks (6/6 checks)
python scripts/release_checks.py
```

**Verified local baseline (27 Dec):**
- **72/72 unit and integration tests** passed (`tests/test_flow.py`, `tests/test_integrations.py`, `tests/test_decisions.py`, `tests/test_agent.py`, `tests/test_reliability.py`) covering 3-way matching, contention, advances, Gmail OAuth polling, `"Not spam"` `labelAdded` auto-sync, pending clarification, approval routing, and Sheet Ingestion Agent messy-directory parsing.
- **95/95 benchmark checks** matched across **7/7** synthetic PDFs (`scripts/evaluate.py`).
- **6/6 release regression checks** passed (`scripts/release_checks.py`).
- **Development evaluation** on the same seven synthetic PDFs scored 88/88 labelled fields, 7/7 allocation sets and 7/7 initial dispositions. Four were ready for human approval and three required investigation. No false holds, wrong clearances or failures occurred. Mean processing time was 0.628 s and maximum was 3.210 s. Each case used a fresh seeded SQLite workspace without an advance register. The scan required a second reader and the advance lacked an opening record.
- **Scope** covers offline checks only. Earlier live sandbox work is recorded in the decision log. This run did not exercise live Gmail, paid model calls or a deployed service. The restricted Windows test environment used a temporary polling event loop because local socket creation hung.
- **Unseen evaluation** uses a separate ignored `eval/unseen/` directory. Add PDFs, a canonical `procurement.xlsx` and `expected.json` keyed by PDF filename. Each entry has `fields` (printed values by key, such as `1.qty`), `links` (ordered pairs of PO and receipt IDs), and `status` (initial disposition). Run `python scripts/eval_gemini.py`. Only use `--live` with permission to transmit those PDFs and an explicitly configured key. The evaluator stops at initial disposition. Recorded reviewer actions across revisions appear in each invoice's audit panel. No human handling time was measured.

*(Optional / deferred for submission scope)* Run isolated PostgreSQL tests via Docker with:

```bash
docker compose -f compose.test.yaml up --build --abort-on-container-exit --exit-code-from tests
```

And run explicit live Gemini + disposable PostgreSQL checks with `python scripts/verify_live.py` (requires `GEMINI_API_KEY` and `AP_TEST_DATABASE_URL`).

### Frontend Assets (Tailwind CSS)

Compiled CSS (`static/app.css`), the `Inter` variable font, and the `Lucide` icon sprite are served locally with `?v=<mtime>` cache-busting so browsers never use stale assets. After editing [templates/app.css](templates/app.css) or utility classes in `templates/*.html`, rebuild with:

```bash
npx tailwindcss@3.4.19 -i templates/app.css -o static/app.css --content "./templates/*.html" --minify
```

Restart the FastAPI process after changing Python files.

---

## Project Structure & Core Module Map

```text
Zamp-AP/
├── src/zamp_ap/         Core Python package (FastAPI app, readers, rules, Sheet Agent, storage)
├── tests/               Automated unittest suite (test_flow, test_integrations, test_decisions)
├── scripts/             CLI benchmarks, release checks, live checks & demo sheet generators
├── templates/           Jinja2 HTML views and Tailwind input CSS
├── static/              Compiled CSS, JS, Inter variable font & Lucide icon sprite
├── samples/             Core synthetic PDFs, procurement workbooks & CSV fixtures
├── demo_sheets/         Extended clean & messy company spreadsheets and vendor folders
├── docs/                Active specs, journey/, research/ & archive/
├── pyproject.toml       Python src/ package layout & test metadata
├── requirements.txt     Pinned/minimum runtime dependencies
├── .env.example         Safe template for all 19 environment variables (no secrets)
├── Dockerfile           Production container image (PYTHONPATH=/app/src)
├── compose.yaml         Local PostgreSQL + app stack
├── compose.test.yaml    Isolated throwaway PostgreSQL test stack
├── render.yaml          Render deployment blueprint
└── run.ps1              Windows PowerShell local launcher
```

<details>
<summary><strong>Core Module Guide (src/zamp_ap/)</strong></summary>

| Module | Responsibility |
|---|---|
| [app.py](src/zamp_ap/app.py) | FastAPI routes, session/CSRF middleware, Jinja setup, asset cache-busting, background loops |
| [paths.py](src/zamp_ap/paths.py) | Centralized repo-root path constants (`ROOT`, `STATIC_DIR`, `TEMPLATES_DIR`, `SAMPLES_DIR`, `ENV_FILE`, `SECRET_FILE`, `DEFAULT_DB`) |
| [intake.py](src/zamp_ap/intake.py) | Unified MIME email & manual PDF intake, SHA-256 deduplication, thread revision linking |
| [mailbox_sync.py](src/zamp_ap/mailbox_sync.py) | Read-only Gmail OAuth flow, Fernet refresh-token encryption, `history.list` polling & optional Pub/Sub push |
| [reader.py](src/zamp_ap/reader.py) | PDFium rendering, blind Gemini Vision extraction, local `pypdf` reader, `pdfplumber` + deskewed Tesseract OCR verifier |
| [pipeline.py](src/zamp_ap/pipeline.py) | Real-time 6-stage run progress tracking persisted for UI polling |
| [procurement.py](src/zamp_ap/procurement.py) | Canonical 6-table schema validation, integer-paise balance math, opening approvals & seed data |
| [sheet_agent.py](src/zamp_ap/sheet_agent.py) | Multi-file messy Excel/CSV ingestion agent with Gemini mapping, offline aliases & validation self-correction |
| [advances.py](src/zamp_ap/advances.py) | Advance register balance tracking, deduction parsing & reconciliation |
| [rules.py](src/zamp_ap/rules.py) | Deterministic 3-way PO/GRN matching, tax normalization, variance tolerances, contention & duplicate rules |
| [sources.py](src/zamp_ap/sources.py) | Connected Excel/SQL periodic refresh with safe snapshot swapping |
| [storage.py](src/zamp_ap/storage.py) | Transactional SQLite / PostgreSQL workspace & binary PDF document store |
| [worker.py](src/zamp_ap/worker.py) | Queue lane classification, action verbs, `Waiting` follow-ups, demo runner & SHA-256 ERP CSV/JSON export |
| [release_checks.py](src/zamp_ap/release_checks.py) | Runtime readiness evidence checks surfaced on the Data Import page |
| [samples.py](src/zamp_ap/samples.py) | Synthetic PDF, scan, Excel & CSV fixture generator |

</details>

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Backend** | Python 3.12+, FastAPI, Starlette Sessions, Jinja2, Uvicorn, HTTPX, Pydantic v2 |
| **AI & Documents** | Google Gemini Vision (`gemini-3.5-flash-lite`), `pypdf`, `pdfplumber`, `pypdfium2`, Tesseract OCR, Pillow, ReportLab |
| **Data & Storage** | SQLite (default, immediate transactions), PostgreSQL 16 + `psycopg` (optional), `openpyxl`, `Decimal` / integer paise |
| **Frontend** | Server-rendered Jinja2, Tailwind CSS 3.4.19, Vanilla JS (500 ms run polling / 5 s queue polling), local Inter font & Lucide icons |
| **Security & Auth** | `gmail.readonly` OAuth 2.0, Fernet token encryption, CSRF tokens, `itsdangerous` signed cookies, SHA-256 audit hashes |
| **Infra & Testing** | Docker, Docker Compose, Render blueprint, `unittest` (`72` tests), synthetic benchmark (`95/95`) |

---

## Documentation Hub

| Question | Document |
|---|---|
| What are we building? | [Product requirements (PRD)](docs/invoice-review-PRD.md) |
| How does AP operate it? | [AP operating model](docs/ap-operating-model.md) |
| How does the architecture work? | [Technical architecture](docs/technical-architecture.md) |
| How do I configure Gmail, SQL & deployment? | [Operations & live setup](docs/operations.md) |
| What key decisions were made? | [Decision log](docs/decisions.md) |
| Which AP problems are covered? | [Problem map](docs/problem-map.md) |
| What might be added later? | [Feature bank](docs/featurebank.md) |
| What is implemented and what is next? | [Timeline](docs/timeline.md) |

**Background & archive:** [Research notes](docs/research/research.md) · [AP pain points](docs/research/pain-points.md) · [Design suggestions](docs/research/suggestions.md) · Earlier drafts and legacy scripts are kept in [docs/archive/](docs/archive/).
