"""Generate realistic demo Excel sheets, CSV exports, and company-organized invoice folders.

All generated tables strictly match procurement.py's 6-sheet contract (zero formulas, INR currency)
and preserve the core V1/V2/PO-A/PO-B/PO-C/ADV-7 keys so every existing sample invoice PDF works seamlessly.
"""
import csv
import shutil
import sys
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# Point ROOT one level above scripts/ and add src/ so zamp_ap imports work standalone.
ROOT = Path(__file__).resolve().parent.parent
SRC = str(ROOT / 'src')
if SRC not in sys.path:
    sys.path.insert(0, SRC)
from zamp_ap import advances
from zamp_ap import procurement

OUT = ROOT / 'demo_sheets'
CSV_DIR = OUT / 'csv'
INV_DIR = OUT / 'invoices'
WORKBOOK_PATH = OUT / 'vanzer-procurement-live.xlsx'

# Six department-owned tables validated by procurement.py.
# Core rows (V1, V2, PO-A/B/C, R-A/B, DC-719, INV-39, ADV-7) match samples/INV-*.pdf exactly.
TABLES = {
    'Vendors': [
        ['vendor_id', 'legal_name', 'identity_reference', 'status'],
        ['V1', 'Meridian Drives Pvt Ltd', 'SYN-MD01', 'approved'],
        ['V2', 'Kaveri Controls LLP', 'SYN-KC02', 'approved'],
        ['V3', 'Bharat Precision Bearings Ltd', 'SYN-BP03', 'approved'],
        ['V4', 'Deccan Industrial Packaging', 'SYN-DP04', 'approved'],
        ['V5', 'Apex Calibration Labs', 'SYN-AC05', 'approved'],
        ['V6', 'Horizon Freight & Logistics', 'SYN-HF06', 'approved'],
        ['V7', 'Southern Switchgear Works', 'SYN-SS07', 'approved'],
        # Suspended vendor lets reviewers test unapproved-vendor blocking.
        ['V8', 'Nova Unverified Traders', 'SYN-NU08', 'suspended'],
    ],
    'PO_Lines': [
        [
            'po_id', 'line_id', 'vendor_id', 'buyer_id', 'item_code',
            'description', 'unit', 'ordered_qty', 'net_rate', 'tax_rate',
            'gross_limit', 'currency', 'approved_version',
        ],
        # Existing core POs matching samples/INV-42..INV-57
        ['PO-A', '1', 'V1', 'B-01', 'MTR-10', 'Industrial electric motor', 'EA', 100, 1000, 18, 118000, 'INR', '1'],
        ['PO-B', '1', 'V1', 'B-01', 'MTR-10', 'Industrial electric motor', 'EA', 20, 1000, 18, 23600, 'INR', '1'],
        ['PO-C', '1', 'V2', 'B-01', 'DRV-20', 'Drive controller', 'EA', 12, 2000, 18, 28320, 'INR', '1'],
        # Realistic enterprise multi-line POs across additional approved vendors
        ['PO-D', '1', 'V3', 'B-01', 'BRG-6205', 'Deep groove ball bearing 6205', 'EA', 150, 400, 18, 70800, 'INR', '1'],
        ['PO-D', '2', 'V3', 'B-01', 'BRG-6308', 'Heavy duty roller bearing 6308', 'EA', 50, 1200, 18, 70800, 'INR', '1'],
        ['PO-E', '1', 'V4', 'B-01', 'PKG-CRT', 'Export corrugated shipping crate', 'EA', 200, 250, 12, 56000, 'INR', '1'],
        ['PO-E', '2', 'V4', 'B-01', 'PKG-FOAM', 'Anti-static foam insert set', 'SET', 200, 100, 18, 23600, 'INR', '1'],
        ['PO-F', '1', 'V5', 'B-01', 'CAL-TRQ', 'Torque sensor annual calibration', 'JOB', 10, 3500, 18, 41300, 'INR', '1'],
        ['PO-G', '1', 'V7', 'B-01', 'SWG-MCB', '3-phase industrial MCB panel', 'EA', 15, 4500, 18, 79650, 'INR', '1'],
        ['PO-G', '2', 'V7', 'B-01', 'SWG-RLY', 'Overload protection relay', 'EA', 30, 800, 18, 28320, 'INR', '1'],
        # PO-H deliberately has no warehouse receipt yet so a live demo can add its GRN in Excel.
        ['PO-H', '1', 'V6', 'B-01', 'FRT-PLT', 'Scheduled factory pallet haulage', 'TRIP', 8, 5000, 12, 44800, 'INR', '1'],
        ['PO-H', '2', 'V3', 'B-01', 'BRG-SEAL', 'High-temp shaft oil seal', 'EA', 80, 150, 18, 14160, 'INR', '1'],
    ],
    'Receipts': [
        ['receipt_id', 'receipt_line_id', 'po_id', 'line_id', 'counted_qty', 'unit', 'received_on'],
        # Core receipts matching samples/INV-42..INV-57
        ['R-A', '1', 'PO-A', '1', 80, 'EA', '2026-12-10'],
        ['R-B', '1', 'PO-B', '1', 20, 'EA', '2026-12-10'],
        ['DC-719', '1', 'PO-C', '1', 12, 'EA', '2026-12-14'],
        # Additional full and partial warehouse GRNs
        ['GRN-301', '1', 'PO-D', '1', 100, 'EA', '2026-12-15'],
        ['GRN-302', '1', 'PO-D', '2', 50, 'EA', '2026-12-15'],
        ['GRN-303', '1', 'PO-E', '1', 160, 'EA', '2026-12-16'],
        ['GRN-304', '1', 'PO-E', '2', 200, 'SET', '2026-12-16'],
        ['GRN-305', '1', 'PO-F', '1', 6, 'JOB', '2026-12-18'],
        ['GRN-306', '1', 'PO-G', '1', 15, 'EA', '2026-12-19'],
        ['GRN-307', '1', 'PO-G', '2', 20, 'EA', '2026-12-19'],
    ],
    'Prior_Approvals': [
        [
            'claim_id', 'vendor_id', 'invoice_number', 'approved_at',
            'po_id', 'line_id', 'receipt_id', 'receipt_line_id',
            'qty', 'gross', 'positive_variance',
        ],
        # Opening approval matching samples/procurement.xlsx
        ['opening-1', 'V1', 'INV-39', '2026-12-12T09:00:00+00:00', 'PO-A', '1', 'R-A', '1', 50, 59000, 0],
        # Additional opening approvals showing partial consumption across other POs
        ['opening-2', 'V3', 'BPB-2026-101', '2026-12-16T11:30:00+00:00', 'PO-D', '1', 'GRN-301', '1', 40, 18880, 0],
        ['opening-3', 'V4', 'DIP-2026-044', '2026-12-17T14:15:00+00:00', 'PO-E', '1', 'GRN-303', '1', 60, 16800, 0],
        ['opening-4', 'V5', 'ACL-2026-019', '2026-12-19T10:05:00+00:00', 'PO-F', '1', 'GRN-305', '1', 2, 8260, 0],
    ],
    'Terms': [
        ['po_id', 'component', 'agreed_amount', 'cap', 'proof_required'],
        ['PO-A', 'freight', '', 1500, 'yes'],
        ['PO-B', 'packaging', 500, 800, 'no'],
        ['PO-D', 'freight', '', 2000, 'yes'],
        ['PO-E', 'pallet_handling', 600, 1000, 'no'],
    ],
    'Advances': [
        ['advance_id', 'vendor_id', 'po_id', 'paid_amount', 'amount_applied', 'currency'],
        # Existing core advance matching samples/INV-57-advance.pdf
        ['ADV-7', 'V1', 'PO-B', 5000, 1000, 'INR'],
        # Additional vendor advances for realistic treasury tracking
        ['ADV-12', 'V3', 'PO-D', 15000, 5000, 'INR'],
        ['ADV-15', 'V7', 'PO-G', 20000, 0, 'INR'],
    ],
}

# Organize verified sample PDFs by company folder (root -> company -> multiple invoices).
COMPANY_INVOICES = {
    'Meridian_Drives_Pvt_Ltd': [
        'INV-42.pdf',
        'INV-43.pdf',
        'INV-44.pdf',
        'INV-44-R1.pdf',
        'INV-46-scan.pdf',
        'INV-57-advance.pdf',
    ],
    'Kaveri_Controls_LLP': [
        'INV-45-unfamiliar.pdf',
    ],
}

# Numeric columns formatted cleanly in Excel without altering raw values.
INTEGER_COLS = {'ordered_qty', 'counted_qty', 'qty', 'tax_rate'}
MONEY_COLS = {'net_rate', 'gross_limit', 'gross', 'positive_variance', 'agreed_amount', 'cap', 'paid_amount', 'amount_applied'}


def write_workbook(path: Path) -> None:
    """Create a styled multi-tab Excel workbook with frozen headers and zero formulas."""
    wb = Workbook()
    wb.remove(wb.active)

    header_fill = PatternFill(start_color='1E3A8A', end_color='1E3A8A', fill_type='solid')
    zebra_fill = PatternFill(start_color='F8FAFC', end_color='F8FAFC', fill_type='solid')
    header_font = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
    body_font = Font(name='Calibri', size=10, color='0F172A')
    thin_side = Side(style='thin', color='CBD5E1')
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    for sheet_name, rows in TABLES.items():
        ws = wb.create_sheet(title=sheet_name)
        headers = rows[0]
        ws.freeze_panes = 'A2'
        for r_idx, row in enumerate(rows, start=1):
            ws.append(row)
            for c_idx, val in enumerate(row, start=1):
                cell = ws.cell(row=r_idx, column=c_idx)
                cell.border = cell_border
                if r_idx == 1:
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = Alignment(horizontal='left', vertical='center')
                else:
                    cell.font = body_font
                    if r_idx % 2 == 1:
                        cell.fill = zebra_fill
                    col_name = headers[c_idx - 1]
                    if col_name in MONEY_COLS and val != '':
                        cell.number_format = '#,##0.00'
                        cell.alignment = Alignment(horizontal='right', vertical='center')
                    elif col_name in INTEGER_COLS and val != '':
                        cell.number_format = '#,##0'
                        cell.alignment = Alignment(horizontal='right', vertical='center')
                    else:
                        cell.alignment = Alignment(horizontal='left', vertical='center')

        # Auto-fit column widths so sheets are readable immediately when opened in Excel.
        for c_idx in range(1, len(headers) + 1):
            col_letter = get_column_letter(c_idx)
            max_len = max(len(str(ws.cell(row=r, column=c_idx).value or '')) for r in range(1, len(rows) + 1))
            ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 40)
        ws.row_dimensions[1].height = 24

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def write_csvs(folder: Path) -> None:
    """Export each table as its own CSV file for individual-sheet inspection or multi-CSV upload."""
    folder.mkdir(parents=True, exist_ok=True)
    for sheet_name, rows in TABLES.items():
        with (folder / f'{sheet_name}.csv').open('w', newline='', encoding='utf-8') as f:
            csv.writer(f).writerows(rows)


def organize_company_invoices(folder: Path) -> None:
    """Copy verified sample invoice PDFs into root -> company -> invoice folders."""
    samples_dir = ROOT / 'samples'
    for company, filenames in COMPANY_INVOICES.items():
        target_dir = folder / company
        target_dir.mkdir(parents=True, exist_ok=True)
        for fname in filenames:
            src = samples_dir / fname
            if not src.exists():
                raise FileNotFoundError(f'Missing sample invoice PDF: {src}')
            shutil.copy2(src, target_dir / fname)


def validate_outputs() -> None:
    """Run the exact app importer and advance calculator on both the .xlsx and CSV exports."""
    xlsx_data = procurement.imported({WORKBOOK_PATH.name: WORKBOOK_PATH.read_bytes()}, [])
    csv_files = {p.name: p.read_bytes() for p in sorted(CSV_DIR.glob('*.csv'))}
    csv_data = procurement.imported(csv_files, [])
    assert xlsx_data == csv_data, 'Workbook and CSV datasets diverged'
    po_bal, rec_bal = procurement.balances(xlsx_data, [])
    adv_free = advances.remaining({'data': xlsx_data, 'applied': []}, xlsx_data)
    print(f'VALIDATED {WORKBOOK_PATH.name}: {len(xlsx_data["Vendors"])} vendors, '
          f'{len(xlsx_data["PO_Lines"])} PO lines, {len(xlsx_data["Receipts"])} receipts, '
          f'{len(xlsx_data["Prior_Approvals"])} prior approvals, {len(xlsx_data["Terms"])} terms, '
          f'{len(xlsx_data["Advances"])} advances.')
    print(f'Open PO lines: {len(po_bal)} | Open receipt lines: {len(rec_bal)} | Active advances: {len(adv_free)}')


if __name__ == '__main__':
    write_workbook(WORKBOOK_PATH)
    write_csvs(CSV_DIR)
    organize_company_invoices(INV_DIR)
    validate_outputs()
