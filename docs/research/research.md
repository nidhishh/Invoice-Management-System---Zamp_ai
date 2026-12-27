# Zamp PS-1 | Invoice processing research

**Research date** 25 December 2026 · **Scope** Supplier invoice PDF through accounts payable (AP) decision and the resulting purchase order (PO) balance.

[Records](#how-the-records-fit-together) · [Matching](#what-a-match-establishes) · [Incidents](#what-went-wrong-in-practice) · [Benchmarks](#how-to-read-the-numbers) · [Products](#documented-product-behaviour) · [Technical facts](#technical-reference) · [Implementation](#implementation-context) · [Examples](#public-examples-and-templates)

## What is settled

| Source of authority | What it establishes |
|---|---|
| Zamp candidate guide, pp. 1–3, 6–7 | PS-1 requires a runnable invoice-to-decision process with visible reasoning, realistic inputs and 2–4 deliberate edge cases. The guide asks for a live run view and history. Submission consists of a working link and a video of at most five minutes showing a successful run and at least one exception. Synthetic inputs are allowed. Zamp and Pace cannot be used to build it. |
| Project decisions | The approved PO is authoritative for negotiated terms. Market movements leave that price unchanged. Underlying tax calculations are assumed correct, though the presentation can differ. Approval consumes the appropriate PO lines exactly once. Receipt, pending review, rejection and payment do not consume them. |
| Still open | Approval authority, tolerance values, handling of a competing pending claim, sufficiency of evidence for an implied PO, and the response to a corrected invoice. No particular tool, feature or approval threshold is selected here. |

In project discussions, **happy path** names the full baseline scope. In the guide's video instructions it means a particular successful run. A scanned document or different pack size can appear in that successful run.

## How the records fit together

An email, an invoice and an accounting entry can all describe the same purchase. Counting them answers three different questions. A supplier can send the same bill twice, a reviewer can correct its transcription, and a later credit can change the net charge. The number of files alone settles none of these questions.

| Record | What AP can learn | What remains unknown |
|---|---|---|
| Incoming message and attachment | What arrived, when and from which address | Whether this is a new financial claim |
| Supplier record | Which internal supplier is associated with a name or identifier | Whether the particular charge is authorised |
| Approved PO and line | Buyer, supplier, applicable terms, units, quantity and negotiated rate | What was delivered or previously billed |
| Invoice header and lines | Supplier's reference, date, billed products, amounts and adjustments | Whether the claim matches the agreement |
| Match against a PO line | How much of this invoice was attributed to a specific ordered item | Whether a person has approved it |
| Decision history | What was checked, held, corrected or approved and when | Whether funds actually moved |
| Receipt or inspection record | What receiving staff recorded or accepted | Whether a price or tax calculation is correct |

This is a conceptual map. The brief names emailed PDFs and a PO spreadsheet. It leaves their actual columns, owners and synchronisation unspecified. Oracle publishes separate [purchase order import](https://docs.oracle.com/en/cloud/saas/procurement/25d/oefbp/purchaseordersimport-3198.html) and [invoice import](https://docs.oracle.com/en/cloud/saas/financials/25d/fappp/how-payables-standard-invoice-import-data-is-processed.html) formats. They illustrate how records can be separated in an ERP, without establishing how Zamp's fictional customer stores them.

### Where the status changes

1. **Intake.** Zamp's [grocery customer](https://www.zamp.ai/case-studies/grocery-tech-ap-invoice-processing) used a dedicated inbox. One message could yield several documents. Supporting spreadsheets accompanied the relevant invoice. An attachment entering a queue did not itself create an Oracle payable.
2. **Validation.** A check can fail because a price conflicts with the PO or because evidence is absent. Oracle documents [holds](https://docs.oracle.com/en/cloud/saas/financials/26c/fappp/types-of-holds.html) with different release conditions. A manually applied hold needs manual release. A hold is a pause, distinct from a final rejection.
3. **Approval.** In [Oracle Fusion](https://docs.oracle.com/en/cloud/saas/financials/26b/fappp/how-invoices-are-approved.html), configurable rules determine approvers and the order of notification. In the Zamp customer example, a specialist approved the prepared record before creation in Oracle. The sequence is specific to that deployment.
4. **Subsequent correction.** Changing a misread quantity fixes the buyer's transcription. A revised document changes the supplier's claim. A credit is a separate financial adjustment. These actions can produce the same net amount but leave different evidence. The brief does not specify a correction policy.

## What a match establishes

| Comparison | Evidence | Limit |
|---|---|---|
| Two-way | Invoice and PO | Commercial consistency only. Quantity and price tests vary by configuration. |
| Three-way | Adds a receiving record | Physical receipt can include goods that fail inspection. |
| Four-way | Adds inspection or acceptance evidence | Still separate from authority to release payment. |

The terminology comes from [Oracle Payables](https://docs.oracle.com/cd/A60725_05/html/comnls/us/ap/point04.htm). [Dynamics 365 Finance](https://learn.microsoft.com/dynamics365/finance/accounts-payable/accounts-payable-invoice-matching) describes two-way price checks, including comparing cumulative line amounts with the corresponding PO line. Identical labels can conceal different calculations.

### Three examples with the same supplier

The following examples are synthetic. Each starts from its own stated balance. Values exclude tax and shared charges unless specified.

**Packaging.** PO-1082 authorises 120 one-litre bottles of oil at ₹120 each. The invoice lists 10 cartons at ₹1,440. With confirmed evidence of 12 identical bottles per carton, both equal 120 bottles and ₹14,400. Without pack-size evidence, dividing the two totals cannot prove the quantity or product identity.

**Earlier billing.** With 48 bottles already approved, the same PO line has 72 bottles left. A new claim for 120 bottles exceeds it by 48 bottles, worth ₹5,760. A different line with unused value cannot establish that more oil was ordered.

**Offsetting prices.** The PO allows two items at ₹100 each and one at ₹300. The invoice charges ₹110 each and ₹280 respectively. Both totals are ₹500. The first line is ₹20 over and the second ₹20 under. A total comparison loses both facts. Whether either variance is permitted depends on the policy.

### Pending exposure and approved consumption

Consider two claims for ₹70,000 and ₹60,000 on an unused ₹1,00,000 PO. Both are pending. The project's approved balance remains ₹1,00,000, while the combined requests exceed it by ₹30,000. If the first claim is approved, the balance becomes ₹30,000. Counting that same claim again at payment would incorrectly reduce it twice.

[Microsoft's price totals check](https://learn.microsoft.com/dynamics365/finance/accounts-payable/accounts-payable-invoice-matching) can include pending and already posted lines. That check asks how much is being claimed. Our agreed deduction rule asks how much has been approved. These quantities can coexist. Neither establishes priority between competing invoices.

### What went wrong in practice

The [Northern Ireland Audit Office, National Fraud Initiative 2026](https://www.niauditoffice.gov.uk/files/niauditoffice/documents/2026-12/NI%20Audit%20Office%20Report%20-%20The%20National%20Fraud%20Initiative%20in%20NI%202026.pdf#page=14), trade creditors section, reports 62 duplicate payments identified in the exercise. Two cases show why detection and recovery dates matter.

| Event | Detection | Resolution |
|---|---|---|
| £11,235 paid twice in June 2024 | Data matching in June 2025 | Supplier account credited in August 2025. The balance cleared by November. |
| £9,973.91 duplicated in January 2023 following changes in ownership and bank account | September 2025 | Supplier acknowledged the mistake and issued a credit note in February 2026. |

The report gives confirmed events. These counts cannot establish a percentage of all invoices, fraud intent or an expected loss rate for this case.

## How to read the numbers

| Measure | Published figure | Population and boundary |
|---|---:|---|
| AP process cost per invoice | $6.00 median | [APQC](https://www.apqc.org/What-Is-the-Average-Cost-to-Process-an-Invoice), 5,846 organisations across industries. Total AP process cost divided by invoices processed. |
| All-inclusive invoice cost | $9.84 average | [Ardent Partners 2025](https://www.bottomline.com/download_file/view/3d6cd137-fa7a-43be-9d71-71e265098e90/6211), Table 1. Survey of 204 AP and finance leaders, March–May 2025, with follow-up interviews. |
| Processing time | 8.2 days | Same survey. Organisational elapsed time includes work outside document extraction. |
| Invoice exception rate | 18.4% | Same survey. A correctly detected discrepancy can count as an exception. |
| Straight-through processing | 35.4% | Same survey. Measures automation through the process. |
| Duplicate **or erroneous** disbursements | 1.5% median | [APQC](https://www.apqc.org/resources/benchmarking/open-standards-benchmarking/measures/percentage-total-annual-number), 2,386 organisations. Denominator is payments by count. The duplicate-only share and value lost are unknown. |

APQC's median and Ardent's average refer to different populations and cost definitions. Subtracting them gives no estimate of automation savings. APQC's public pages were consulted on the research date. A common observation period for the two datasets was not established.

### Automation and manual effort

[Ardent, Table 2](https://www.bottomline.com/download_file/view/3d6cd137-fa7a-43be-9d71-71e265098e90/6211) compares its high-performing group with other respondents. The respective figures were $2.65 versus $12.42 per invoice, 2.9 versus 13.5 days, and 51% versus 29% straight-through processing. These groups differ on multiple dimensions. The comparison cannot isolate the effect of automation or identify a purely manual control group.

[Zamp's grocery customer](https://www.zamp.ai/case-studies/grocery-tech-ap-invoice-processing) reported a change from roughly one to two weeks to one to two days. About 80% of invoices passed specialist review without field edits, compared with roughly 65–70% early in deployment. A specialist still approved them. No-edit approval, straight-through processing and extraction accuracy have different denominators. The case study supplies no independent accuracy audit.

For example, if a specialist approves all 100 invoices and edits 20, the no-edit share is 80%. With mandatory human approval, zero invoices complete that entire flow without human involvement. Neither number reveals how many incorrect fields went unnoticed.

## Documented product behaviour

The links below describe a specific feature or implementation. They establish availability in the documented context. They do not establish comparative accuracy, coverage of every plan or the absence of undocumented features.

| Product | What the source documents | Scope of the evidence |
|---|---|---|
| [Zamp](https://www.zamp.ai/case-studies/grocery-tech-ap-invoice-processing) | An AP specialist resolves uncertain fields and approves the record prepared for Oracle. | One grocery technology deployment. |
| [Tipalti](https://tipalti.com/en-eu/ap-automation/po-matching/) | Matching policies can vary by supplier or amount, with configurable tolerance ranges. | Product description. No universal threshold is given. |
| [BILL](https://www.bill.com/integrations/qbo/) | Invoice intake via email or upload and two- or three-way matching for QuickBooks Desktop. | The named integration matters. The page does not establish parity across accounting systems. |
| [Stampli](https://www.stampli.com/ai-line-level-po-matching/) | Compares both header information and individual lines. | An exact match demonstration does not quantify accuracy on ambiguous bundles. |
| [Rossum](https://rossum.ai/platform/validate-data/) | Cross-checks extracted transaction details against reference data. | Results depend on which reference records exist. |
| [Ramp](https://support.ramp.com/importing-and-matching-purchase-orders-pos-on-ramp-bill-pay/) | OCR attempts to associate a printed PO number with an imported PO. | The cited behaviour assumes a usable reference and imported order. |
| [SAP](https://help.sap.com/docs/SUPPORT_CONTENT/fiaccounting/3361878522.html) | Its FI duplicate check compares vendor, currency, company code, gross amount, reference and document date. | Configuration and document path matter. This is a record comparison, distinct from file identity. |
| [Oracle Fusion](https://docs.oracle.com/en/cloud/saas/financials/26b/fappp/how-invoices-are-approved.html) | Approval rules form a sequence of approvers. [Holds](https://docs.oracle.com/en/cloud/saas/financials/26c/fappp/types-of-holds.html) have separate release conditions. | A successful match does not define the approval authority. |
| [Microsoft Dynamics 365](https://learn.microsoft.com/dynamics365/finance/accounts-payable/accounts-payable-invoice-matching) | Price totals can account for prior and pending invoices. Receipt comparisons depend on matching policy. | The comparison basis differs between unit-price and cumulative tests. |

## Technical reference

### What an extraction result can prove

A text layer contains characters and their locations. A scan initially supplies pixels. Optical character recognition (OCR) estimates text from those pixels. [Azure's invoice model](https://learn.microsoft.com/en-us/azure/ai-services/document-intelligence/concept-invoice?view=doc-intel-4.0.0) documents extraction of named fields and line items. Associating a number with the correct row is a separate task from reading it. [OpenAI Structured Outputs](https://platform.openai.com/docs/guides/structured-outputs) constrains the response to a supported schema. A valid numeric field can still contain the wrong amount.

[CloudScan, 2017](https://arxiv.org/abs/1708.07403) evaluated eight fields on 326,471 invoices. Its recurrent model reported mean F1 of 0.891 on seen layouts and 0.840 on unseen layouts. F1 combines precision and recall. These are historical field scores, not probabilities that a complete invoice is correct. [DocILE, 2023](https://arxiv.org/abs/2302.05658) distinguishes locating key information from assigning extracted values to the correct line item. Neither paper measures this project's approval accuracy.

### Billing and capacity

Published USD examples checked on 25 December 2026. Region, tier, discounts, retries, free allowances and model version can change actual charges. No API calls were benchmarked against a paid account.

| Service | Documented unit or limit | Consequence |
|---|---|---|
| [Google Document AI Invoice Parser](https://cloud.google.com/document-ai/pricing) | Standard example charges $0.10 for 1–10 pages of one document and $0.20 for 11–20. | Ten separate one-page invoices cost $1 at that rate. A single ten-page invoice costs $0.10. |
| [AWS Textract Analyze Expense](https://aws.amazon.com/textract/pricing/?c=textract&p=pm&z=4) | US West (Oregon) example uses $0.01 per page through the first million pages. | Ten one-page invoices and one ten-page invoice each represent ten billable pages, or $0.10 before allowances. |
| [Document AI quotas](https://docs.cloud.google.com/document-ai/quotas) | Generic provisioned synchronous processing lists 120 requests/minute per project and processor type in the US or EU multi-region and 6 in a single region. | The two quotas refer to different locations. Generative processor versions have separate rules. |
| [Gemini API](https://ai.google.dev/gemini-api/docs/rate-limits) | Rate limits apply to the project. Tier and model affect capacity. | Several keys under one project share the applicable limits. |
| [Render free services](https://render.com/docs/free) | Free web services sleep after 15 idle minutes. Local changes disappear on restart, redeploy or spin-down. Free Postgres expires after 30 days. | A successful demo run alone does not establish that uploaded PDFs or saved history survive a restart. |

The two document pricing examples cover different services. They exclude hosting, extra model calls, storage and review labour. A billable page count says nothing about extraction quality or supported file limits.

## Implementation context

The following trace expresses the agreed behaviour without choosing a stack. Identifiers and field names are illustrative. No code, data or deployment is implied.

| What would be observable | Evidence available at that point | What remains undecided |
|---|---|---|
| PDF received | A specific file arrived for a specific run. | Inbox versus upload, attachment handling and retention. |
| Fields read | Source text, page and interpreted field can be compared. | How to represent unreadable versus absent values. |
| PO identified | Supplier and order candidates with supporting fields. | What makes indirect evidence sufficient. |
| Lines compared | Billed quantity in PO units, agreed price, current variance and prior approvals. | Allowed variance and authority to override. |
| Decision recorded | Outcome, evidence, decision time and responsible party. | Human, automated or mixed approval. |
| Balance changed | Approved allocation against a particular PO line and before/after quantities. | How to handle corrections after approval. |

### A reproducible bookkeeping check

Using PO-1082 above, assume 48 bottles were already approved. Each row below follows the preceding row. The invoice for 6 cartons contains 72 bottles. This traces a policy already decided in the project.

| Event | Cumulative approved bottles | Remaining bottles | Remaining line value |
|---|---:|---:|---:|
| Starting state | 48 | 72 | ₹8,640 |
| Receive invoice for 6 cartons | 48 | 72 | ₹8,640 |
| Match succeeds, approval pending | 48 | 72 | ₹8,640 |
| Final approval recorded | 120 | 0 | ₹0 |
| Same approval acknowledgement arrives again | 120 | 0 | ₹0 |
| Payment is recorded elsewhere | 120 | 0 | ₹0 |

A repeated approval and two distinct simultaneous approvals create different problems. The first concerns whether one event takes effect twice. The second concerns whether two decisions can rely on the same stale balance. [PostgreSQL row locking](https://www.postgresql.org/docs/current/explicit-locking.html) illustrates one database mechanism. A transaction holding a row for update blocks conflicting writers until it ends. That fact alone does not identify a replay or define which claim deserves approval.

### Measurement boundaries

| Measure | Numerator | Denominator |
|---|---|---|
| Field correctness | Expected fields whose interpreted values match the labelled values | All expected fields, including missed fields |
| Accepted PO match precision | Correct automatic PO links | All automatic PO links |
| Automatic match coverage | Invoices assigned a PO automatically | All invoices in the stated test set |
| Unsafe approval rate | Cases approved despite requiring a hold or rejection | All labelled cases requiring a hold or rejection |
| No-edit approval share | Specialist approvals with no corrected fields | All specialist approvals in the stated sample |

A zero denominator leaves the rate undefined. On a deliberately constructed sample, counts describe that sample only. A run timer measures software elapsed time. A business cycle may include waiting for an employee or supplier.

## Public examples and templates

| Source | Contents | Boundary |
|---|---|---|
| [Microsoft invoice sample and PDF reference](https://learn.microsoft.com/azure/ai-services/content-understanding/quickstart/use-rest-api) | Azure's quickstart identifies the sample as document/invoice.pdf. | The raw PDF could not be opened independently. No matched PO was supplied. |
| [University of Tennessee MTAS purchasing procedures, p. 14](https://www.mtas.tennessee.edu/system/files/mrln/mknowledge/reference/MTAS%20Sample%20Purchasing%20Procedures%202023%20Final.pdf#page=14) | Sample municipal PO form with item, quantity and price columns. | A public-sector example from 2023. |
| [Oracle PO import workbook](https://docs.oracle.com/en/cloud/saas/procurement/25d/oefbp/purchaseordersimport-3198.html) | Page linking the XLSM template for purchasing records. | ERP import fields, not a supplier-facing PO layout. |
| [Oracle payables import instructions](https://docs.oracle.com/en/cloud/saas/financials/25d/fappp/how-payables-standard-invoice-import-data-is-processed.html) | How the spreadsheet template and invoice interface records relate. | Importing a record does not establish final approval. |

These public examples are independent. There is no evidence that any two belong to the same transaction. External files are linked only. No actual supplier data, account credentials or personal contact details have been added.
