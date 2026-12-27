# Zamp PS-1 | Accounts payable pain points

This register tracks problems from invoice intake through the approval decision. **Brief** reflects the case requirements as summarized in our discussion. **Inferred** marks a scenario to validate. These labels are provisional. Priorities and solutions remain open.

## 1. Document extraction and understanding

| ID | Pain point | Potential impact | Basis |
|---|---|---|---|
| P01 | Vendors place fields in different locations | AP spends time finding the same information on each invoice | Brief |
| P02 | Scans obscure digits or text | AP may record an incorrect amount | Brief |
| P03 | Vendors use different labels for the same field | AP may overlook a reference labelled “Your Ref.” | Inferred |
| P04 | Correctly read values end up in the wrong fields | AP may search for a PO using a delivery note number | Inferred |
| P05 | Several amounts appear to be the final total | AP may confuse the invoice total with the outstanding balance | Inferred |
| P06 | A blank field could mean missing, unreadable or overlooked text | AP may contact the vendor unnecessarily | Inferred |
| P07 | Page breaks split tables and repeat subtotals | AP may skip rows or count charges twice | Inferred |
| P08 | Quotes and proforma invoices resemble payable invoices | AP may record a liability in error | Inferred |

## 2. Identity and reference verification

| ID | Pain point | Potential impact | Basis |
|---|---|---|---|
| P09 | Different suppliers reuse the same invoice number | A legitimate invoice may be flagged as a duplicate | Inferred |
| P10 | The vendor bills the wrong legal entity | The wrong company may record the liability | Inferred |
| P11 | Billing and shipping addresses differ legitimately | AP may delay a valid invoice | Inferred |
| P12 | The PO reference is missing or implied | AP must distinguish between several possible orders | Brief |

## 3. Line-item reconciliation

| ID | Pain point | Potential impact | Basis |
|---|---|---|---|
| P13 | The PO and invoice describe the same product differently | AP may match the wrong item | Inferred |
| P14 | Quantities use different units, such as kg and g | Equivalent quantities may appear unequal | Inferred |
| P15 | Carton prices depend on the number and size of bottles | AP may compare prices for different pack sizes | Inferred |
| P16 | One invoice row bundles multiple PO items | AP may be unable to verify individual charges | Brief |

## 4. Financial reconciliation

| ID | Pain point | Potential impact | Basis |
|---|---|---|---|
| P17 | One document includes tax in prices and the other lists it separately | AP may flag a valid price as inflated | Brief |
| P18 | Several invoices draw against one PO | Individually plausible charges may exceed the approved total | Brief |
| P19 | A vendor submits the same invoice twice | The buyer may pay twice | Brief |
| P20 | Billed rates or quantities differ from the PO | The buyer may pay above agreed terms | Brief |
| P21 | Reviewers interpret tolerance thresholds differently | Similar discrepancies may receive different decisions | Inferred |

## 5. Decision-making

| ID | Pain point | Potential impact | Basis |
|---|---|---|---|
| P22 | Critical evidence is missing | AP cannot confidently approve or reject the invoice | Brief |
| P23 | The decision lacks a clear explanation | Reviewers struggle to reconstruct why an invoice passed or failed | Brief |

## Maintaining the register

Keep existing IDs stable. Add the next distinct pain point as P24 under the relevant stage. Expand an existing entry when a new example illustrates the same problem.
