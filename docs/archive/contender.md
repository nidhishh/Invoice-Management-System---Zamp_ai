# Zamp PS-1 | Contender Review (Pre-PRD Audit)

**Date:** 25 December 2026  
**Reviewer role:** Independent LLM-as-a-Judge / Secondary Verifier  
**Scope audited:** `work/decisions.md`, `pain-points.md`, `research.md`, `timeline.md`, and `Zamp-Explorer.html` against the Zamp AI Solutions Analyst Case Study brief (pp. 1–7).  
**Status:** Pre-PRD review brief (does **not** modify any existing project files).

---

## 1. How to Use This Document (For ChatGPT)

This is a direct, constructive peer review of the current Zamp PS-1 planning files ahead of drafting the PRD. The goal is to catch accounting invariants, logic traps, open decisions, and stale file contradictions *before* they harden into code.

Please respond to **every numbered challenge (`C01`–`C15`)** explicitly using one of three verdicts:

- **Accept** — Incorporate the change or rule directly into the PRD (and cite the PRD section).
- **Push Back** — Explain clearly why you disagree or propose a stronger alternative.
- **Defer** — Move explicitly to Tier 2 / post-MVP with a documented boundary (never silently leave it hanging).

> **Hard rule for PRD drafting:** Do **not** copy-paste `"remains open"`, `"under discussion"`, or `"unfinished"` into the PRD for core MVP behavior. Per the Zamp FAQ (p. 7), treat ambiguity as part of the exercise: make a reasonable assumption, document it explicitly, and move on.

---

## 2. Confirmed YESes (Strengths to Keep Locked in the PRD)

The domain thinking already in `work/decisions.md` and `research.md` is strong and well above typical placement submissions. Keep these locked:

1. **Mandatory individual human approval & explicit ban on bulk approval** (`work/decisions.md`, `timeline.md`): Limiting blast radius and deferring autonomous AI-agent approval demonstrates strong product judgment.
2. **Idempotent deduct-only-on-final-approval PO balance policy** (`work/decisions.md`, `research.md`): Original PO remains immutable; pending, rejected, retried approval, and payment events deduct nothing.
3. **Many-to-many line-level allocations** (`work/decisions.md`, `timeline.md`): One PO billed across multiple invoices, and one consolidated invoice covering multiple POs (demonstrated by partially billing `PO-101`, then billing its remainder + part of `PO-102` together).
4. **Three-way matching as core workflow** (`work/decisions.md`): PO + buyer's counted Goods Receipt (GRN, distinct from supplier's delivery note) + Invoice.
5. **Problem 5 blind extraction & bidirectional error test** (`work/decisions.md`): Extracting **without PO values** avoids prompt leakage / confirmation bias. Testing both directions (`₹1,500 → ₹2,000` false alarm and `₹2,000 → ₹1,500` silent overcharge) is high-signal AI engineering.
6. **Problem 4B single active version per rejected claim** (`work/decisions.md`): Verifying revised PDFs purely against the PO/GRN/balance regardless of email text prevents social-engineering bypasses.
7. **Zamp grocery-tech precedent** (`research.md`): Citing Zamp's own deployment where specialists still give final approval cleanly grounds mandatory human sign-off.

---

## 3. Critical Accounting & Logic Challenges (`C01`–`C06`)

### `C01` — Missing Cumulative GRN Ceiling Formula (Three-Way Match + Partial Billing)
- **Observation:** `work/decisions.md` makes three-way matching *and* partial billing core, yet both `work/decisions.md` and `research.md` only define remaining balance using `PO_ordered_qty - cumulative_approved_invoiced_qty`. Cumulative accepted Goods Receipt (GRN) quantity is not part of the ceiling formula.
- **Failure mode:** Suppose `PO-101` orders `100` units, Delivery #1 delivers `60` (GRN-1 = `60`), Invoice #1 bills `60` (approved), and Invoice #2 arrives early billing `40` *before* Delivery #2 arrives. Remaining PO quantity is `40`, **but unbilled accepted GRN quantity is `0`**.
- **Required PRD lock:** Add the exact invariant for every PO line:
  ```text
  currently_billable_qty = min(PO_ordered_qty, cumulative_accepted_GRN_qty) - cumulative_approved_invoiced_qty
  ```
  *(Also track unbilled, undelivered, and unpaid separately as already noted.)*

### `C02` — Dual Balance Tracking & Live Re-Evaluation of Competing Pending Claims
- **Observation:** `work/decisions.md` rightly deducts PO balance *only* on final human approval, while leaving detection of competing pending claims as a "candidate to revisit." `timeline.md` also asks to verify that approving one of two pending invoices leaves the other pending and deducts only the approved allocations.
- **Failure mode:** Without tracking pending exposure alongside approved consumption, two individually valid pending invoices claiming `60` + `60` against `100` will both appear "Clean Match" until one is approved—and the second could stay falsely marked ready after the balance drops to `40`.
- **Required PRD lock:** Track **both** measures per PO line from Day 1 (without violating deduct-only-on-approval):
  - `approved_consumed_qty` (changes **only** on final human approval inside an atomic transaction).
  - `pending_exposure_qty` (sum of open pending claims; **never** reduces `approved_consumed_qty`, used only to surface conflict warnings).
  - **Re-evaluation rule:** When Invoice #1 is approved and Invoice #2 remains `PENDING` on any shared PO line, Invoice #2 must re-evaluate against the new post-approval balance (flipping from ready to flagged if remaining `currently_billable_qty` is now insufficient).

### `C03` — Many-to-Many + Missing PO Reference Combinatorial Trap
- **Observation:** Allowing many-to-many matching (one invoice across multiple POs) *and* implied PO matching (no PO number printed) can create subset-matching ambiguity where multiple combinations of open PO lines sum to the invoice total.
- **Failure mode:** Guessing how to split an unreferenced invoice across multiple open POs risks allocating spend to the wrong PO or contract.
- **Required PRD lock:** Explicitly state: *automatic multi-PO matching requires line-level PO/GRN references (or unambiguous unique SKU/delivery links). Never auto-split an unreferenced invoice across multiple POs—display candidate POs/lines and escalate to human allocation.*

### `C04` — Problem 5 Needs a Concrete Verification Mechanism
- **Observation:** `work/decisions.md` requires independently verifying critical numbers *even when they match the PO* (to catch `₹2,000 → ₹1,500` silent overcharges), and delegates technical verification to implementation.
- **Failure mode:** Arithmetic alone (`qty × unit_price == line_total`) will **not** catch a misread if an LLM misreads both unit price and line total consistently, or on a single-line invoice.
- **Required PRD lock:** Specify the exact verification layers:
  1. **Blind multimodal/LLM extraction** with zero PO values in the prompt.
  2. **Deterministic PDF text-layer cross-check** (e.g., `pdfplumber` / `PyMuPDF`) on digital PDFs to compare extracted critical amounts/IDs directly against embedded text.
  3. **Internal invoice arithmetic verification** (`qty × unit_price == line_total`, `sum(lines) + tax == grand_total`).
  4. **Side-by-side PDF evidence / source quote (or crop)** displayed next to critical fields for human sign-off.
  - Also clarify explicitly: *Can the human reviewer manually edit a misread extracted field in the UI and rerun validation (`"Rerun validation after correction"` in `work/decisions.md`), or only Reject/Hold?*

### `C05` — Problem 4B Superseding Audit Trail & Email Scope Guardrails
- **Observation:** `work/decisions.md` allows a passing revised PDF to replace the active review copy even if its invoice number changed, and mentions requesting a corrected PDF by email.
- **Failure mode:** (a) If the old invoice number is deleted or forgotten on replacement, a resent copy of the old rejected PDF can slip past duplicate detection. (b) Building live inbound email parsing/polling adds auth and demo fragility for limited gain before the Dec 28 freeze.
- **Required PRD lock:**
  - Never delete replaced versions: mark them `SUPERSEDED` in an immutable audit trail and **retain old invoice numbers in duplicate checks**.
  - Scope `"request corrected PDF by email"` as a **drafted outbound message + `"Upload Revised Version"` UI action** linked to the claim (no live inbox polling in Tier 1 MVP).

### `C06` — Tax Presentation Boundary Rule
- **Observation:** `work/decisions.md` assumes *"correct underlying tax calculations"* while handling tax-inclusive vs. tax-exclusive presentation.
- **Failure mode:** Taken too literally, this could skip checking `net + tax == gross` (missing OCR errors) or encourage an LLM to guess a statutory tax rate when none is printed.
- **Required PRD lock:** Explicitly clarify:
  - *"Assume correct underlying tax calculations"* means **do not audit statutory tax slabs/law**.
  - **Still** verify internal invoice arithmetic (`net + tax == grand_total`).
  - If a line or invoice is tax-inclusive with **no** stated tax rate or tax breakdown printed on the PDF, **flag as unverifiable** rather than guessing a rate to normalize against a tax-exclusive PO.

---

## 4. Open Decisions That MUST Be Frozen Inside the PRD (`C07`–`C12`)

### `C07` — Problems 2 & 3 Concrete Tolerance & Rolling History Rules
- **Observation:** `work/decisions.md` marks Problems 2 and 3 `"unfinished, deferred pending company context."` You cannot implement tolerance or repeat-creep checks without concrete numbers.
- **Required PRD lock:** Once the fictional company context is chosen, lock explicit documented assumptions:
  - Per-invoice price tolerance: **both** a percentage cap **and** an absolute rupee cap (e.g., `≤ 2%` **AND** `≤ ₹2,000` per invoice — adjust to fit your chosen domain).
  - Rolling repeat-creep window: handle **last up to `N` invoices** (e.g., up to `5`) so new vendors with `<5` prior invoices do not break the check.
  - Define clearly whether **previously rejected** overcharges count toward repeat-creep history (recommended: **yes**, because repeated overcharge attempts are the exact pattern AP wants to catch).
  - Specify the exact trigger and outcome (e.g., `≥ 2` prior positive price variances in the window revokes tolerance and escalates to `NEEDS_REVIEW`).
  - Keep the rule intact: *tolerance never increases the PO balance.*

### `C08` — Missing Rules for Blocked Vendors & Urgent Requests
- **Observation:** `work/decisions.md` (under *Override authority*) mentions `"blocked vendors and urgent requests"` with zero decision rules defined.
- **Required PRD lock:** Either define crisp rules or explicitly defer them:
  - Recommended **Blocked vendor:** hard blocker (`REJECT_RECOMMENDED`, non-overridable in AP).
  - Recommended **Urgent request:** UI priority/sort badge **only** — *never* bypasses validation checks, tolerance caps, or mandatory individual human approval.

### `C09` — Problem 6 Deterministic PO/GRN Matching Criteria
- **Observation:** `work/decisions.md` states `"No matching threshold decided"` for identifying an order when PO references are missing or ambiguous.
- **Required PRD lock:** Replace open language with deterministic criteria (e.g., exact/verified vendor match + matching SKU/normalized description + `invoice_date >= PO_date` + open billable balance + matching buyer receipt evidence).
  - `1` unambiguous candidate with sufficient evidence → link as `IMPLIED_MATCH` with evidence shown and require reviewer confirmation.
  - `0` candidates or `>1` plausible candidates → `NEEDS_REVIEW`, display competing records, leave balances unchanged.

### `C10` — Exact Two-Layer State Machine & Decision Labels
- **Observation:** `work/decisions.md` lists decision labels as an open question. Frontend, backend, and dashboard history depend on fixed enums.
- **Required PRD lock:** Lock two distinct layers:
  - **System Recommendation:** `READY_FOR_APPROVAL` | `NEEDS_REVIEW` | `REJECT_RECOMMENDED`
  - **Human / Lifecycle Status:** `PENDING` | `APPROVED` | `REJECTED` | `SUPERSEDED`
  - Also define **override policy:** Can a human reviewer approve a `NEEDS_REVIEW` invoice with a mandatory written reason? Which hard blockers are **non-overridable** (e.g., duplicate invoice, blocked vendor, insufficient `currently_billable_qty`)?

### `C11` — Intake Channel Lock
- **Observation:** `work/decisions.md` still asks `"Start with PDF upload or connect an inbox?"`
- **Required PRD lock:** Lock **PDF upload** as the core runnable intake channel (optionally paired with simulated email metadata fields such as `sender_email`, `subject`, and `received_at`) so the live demo is deterministic and never breaks on email OAuth/rate limits.

### `C12` — Explicit UI Requirements (Directly Graded by Zamp)
- **Observation:** Page 2 of the Zamp brief explicitly states: *"The UI is part of the grade — we expect an intuitive, well-designed interface with a live run view (showing each stage as it executes) and a dashboard (showing history, status, and outputs across runs)."* Current `work/decisions.md` barely specifies the UI.
- **Required PRD lock:** Include explicit requirements and acceptance criteria for:
  1. **Live Run View** — Shows each pipeline stage executing in real time (Intake → Blind Extract → Verify → Vendor/Dup → PO/GRN Match → Rules/Tolerance → Explained Recommendation).
  2. **Dashboard** — Run history, status badges (both System Recommendation and Human/Lifecycle Status), PO balance snapshots, filter/search, and outputs across runs.
  3. **Individual Review & Approval Screen** — Side-by-side Invoice PDF evidence, PO lines, GRN accepted quantities, line-level variances/blockers, pre- and post-approval PO balances, competing pending exposure warning, and single-invoice Approve / Reject actions (zero bulk-approve controls).

---

## 5. Missing Pain Points & File Hygiene (`C13`–`C15`)

### `C13` — Five Missing AP Pain Points in `pain-points.md`
`pain-points.md` currently stops at `P23` and should add the next distinct IDs (`P24`–`P28`, keeping existing IDs stable per its own maintenance rule):
1. **GRN / receiving mismatches** (currently **0** entries despite 3-way matching being core): invoice arrives before GRN is logged, GRN accepted quantity < invoiced quantity (short/damaged delivery), or multiple GRNs map to one invoice.
2. **Internal invoice arithmetic mismatch**: `qty × unit_price ≠ line_total` or `sum(lines) + tax ≠ grand_total` (primary deterministic detector for silent OCR digit misreads in `P02`).
3. **Un-ordered extra charges**: freight, packaging, or surcharges present on the invoice but absent from the PO.
4. **Currency mismatch or missing currency**: e.g., PO in INR vs. invoice in USD or missing currency symbol.
5. **Remittance / bank detail mismatch**: vendor master holds Bank Account A while the invoice requests payment to Bank Account B (real-world AP payment fraud / BEC vector).

### `C14` — Stale Contradictions in `Zamp-Explorer.html`
`Zamp-Explorer.html` has not been updated since earlier discovery and actively contradicts `work/decisions.md`:
- Says *"Receipt matching is optional here"* and places three-way matching under the **Extensions** tab (contradicts `work/decisions.md`, where 3-way matching is core).
- Says *"Reserve 60 kg against the PO"* during automated matching before approval (contradicts the deduct-only-on-approval policy in `work/decisions.md`).
- **Fix:** Either mark `Zamp-Explorer.html` as **deprecated** (making the PRD the single source of truth) or regenerate it once the PRD is locked so it cannot create confusion during interview prep or demos.

### `C15` — Domain Standardization & Submission Hygiene
- **Standardize one fictional business domain** across all docs and synthetic test data (currently files mix tomatoes/crates, 100 motors, and PO-1082 oil bottles). Pick one coherent company/catalog before writing synthetic POs, GRNs, and PDFs.
- **Verify the Day 1 coordinator email requirement** from Zamp PDF Page 1: reply to the hiring coordinator with subject `"ASA Case Study — [Your Name] — PS-1"`.
- **Exclude `work/library_file_transfer.py`** (internal Codex file-transfer utility) from any Git repository, deployed bundle, or submission package.
- **Manually verify external 2026 report links/figures** in `research.md` before citing them in the demo video or live interview.

---

## 6. Scope-vs-Clock Guardrail (Feature Freeze: 28 December 2026)

With planning still active late on Day 2 (25 Dec) and **Feature Freeze on 28 Dec** (3 build days left), the PRD must explicitly classify every single requirement into one of two tiers:

- **Tier 1 — Coded & Live-Tested MVP:** What will actually run end-to-end, deploy cleanly, and be rehearsed live in the 5-minute video and interview.
- **Tier 2 — Documented Policy / Post-MVP Extension:** Explicitly scoped out of code with clear reasoning and extension path (not silently half-built).

> Remember Zamp PDF Page 6: *"A process that handles 3 scenarios well beats one that half-handles ten."*

---

## 7. Resolution Tracker Table (For ChatGPT to Complete)

| ID | Topic | GPT Verdict (Accept / Push Back / Defer) | PRD Resolution & Section |
| --- | --- | --- | --- |
| `C01` | Cumulative GRN ceiling formula (`min(PO, GRN) - approved`) | Accept | PRD §3.1 — An open PO can include undelivered goods. Cap billing by accepted receipts. |
| `C02` | Dual balance tracking (`approved_consumed` + `pending_exposure`) & pending re-evaluation | Accept | PRD §3.2 — Show competing exposure without reservations and refresh stale advice immediately. |
| `C03` | No auto-splitting unreferenced invoices across multiple POs | Accept | PRD §2.2 — Equal totals can hide different allocations. Require traceable splits. |
| `C04` | Problem 5 concrete verification layers & in-UI manual field edit policy | Accept | PRD §1.2 — Consistent misreads pass arithmetic. Cross-check source text and audit edits. |
| `C05` | Problem 4B `SUPERSEDED` audit trail, duplicate retention & outbound-draft email scope | Accept | PRD §1.3 — Retained aliases catch resends. Linked uploads avoid mailbox dependencies. |
| `C06` | Tax presentation boundary (keep `net + tax == gross`; flag missing tax rate as unverifiable) | Accept | PRD §1.4 — Balanced totals alone cannot establish comparable net prices. Hold missing tax evidence. |
| `C07` | Problems 2 & 3 concrete tolerance (% + ₹ cap), `<5` window & rejected-overcharge rule | Accept | PRD §3.3 — Dual caps bound exposure. Count rejected attempts once per claim to detect repetition without counting retries. |
| `C08` | Blocked vendor & urgent request rules (urgent never bypasses controls) | Accept | PRD §2.1 — Eligibility controls approval. Urgency affects sorting only. |
| `C09` | Problem 6 deterministic PO/GRN matching & ambiguity escalation criteria | Accept | PRD §2.2 — Unique receipt evidence reduces false links. Dates alone cannot identify a purchase. |
| `C10` | Two-layer decision state machine, enums & human override policy | Accept | PRD §4.1 — Separate advice and action so a hold cannot be mistaken for rejection. No overrides. |
| `C11` | Intake channel lock (PDF upload + optional simulated email metadata) | Accept | PRD §1.1 — PDF upload makes intake reproducible without inbox credentials. |
| `C12` | Explicit UI specs (live run view, history dashboard, individual review screen) | Accept | PRD §4.2 — Live stages, persistent history and individual evidence make decisions inspectable. |
| `C13` | Add 5 missing AP pain points (`P24`–`P28`) to `pain-points.md` | Defer | PRD §5.1 — Map all five risks now. Defer separate register edits and bank checks to §6 because payment integration is excluded. |
| `C14` | Deprecate or regenerate stale `Zamp-Explorer.html` | Accept | PRD §5.2 — Retire the explorer as guidance because its receipt and reservation rules conflict with approval controls. |
| `C15` | One domain, coordinator email check, exclude `library_file_transfer.py`, verify links | Accept | PRD §5.2 — Reuse the existing facilities fixtures and require release checks to prevent unverified claims and utility leakage. |
