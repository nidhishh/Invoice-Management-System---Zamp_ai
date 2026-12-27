"""Generate authentically messy, realistic mid-size company Excel sheets (no McKinsey styling).

Produces:
1. demo_sheets/vanzer-messy-real-life.xlsx  (single cluttered workbook with junk tabs + mixed formats)
2. demo_sheets/realistic_company/           (3 separate department files an AP exec actually juggles):
   - Procurement_PO_FINAL_v3.xlsx
   - Warehouse_Dock_Log_Dec.xlsx
   - Finance_Vendors_Ledger_2026.xlsx

Leaves demo_sheets/vanzer-procurement-live.xlsx and all app code untouched.
"""
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

# Point ROOT one level above scripts/ so outputs land in <repo>/demo_sheets/.
ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = ROOT / 'demo_sheets'
DEPT_DIR = DEMO_DIR / 'realistic_company'
COMBINED_PATH = DEMO_DIR / 'vanzer-messy-ops-v3.xlsx'

# Raw, realistic Excel formatting (default yellow highlighter, mixed fonts, strikethrough, uneven widths).
YELLOW = PatternFill(start_color='FFFF00', end_color='FFFF00', fill_type='solid')
RED_LIGHT = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
GRAY = PatternFill(start_color='D9D9D9', end_color='D9D9D9', fill_type='solid')
FONT_ARIAL = Font(name='Arial', size=10)
FONT_CALIBRI = Font(name='Calibri', size=11)
FONT_BOLD = Font(name='Arial', size=10, bold=True)
FONT_STRIKE = Font(name='Calibri', size=10, strike=True, color='7F7F7F')
FONT_RED_BOLD = Font(name='Calibri', size=10, bold=True, color='9C0006')


def add_junk_sheet(wb: Workbook, title: str, lines: list[list]) -> None:
    """Add realistic leftover scratchpad / old backup tabs that finance folks forget to delete."""
    ws = wb.create_sheet(title=title)
    for row in lines:
        ws.append(row)


def add_vendor_tab(wb: Workbook) -> None:
    ws = wb.create_sheet(title='Vendors_Active')
    ws.append(['Vendor Master - updated by Priya (dont delete old rows)'])
    ws.append([])
    ws.append([
        'Vendor ID', 'Legal Name', 'Trade Name', 'GSTIN / ID',
        'Bank & IFSC', 'MSME', 'TDS', 'Terms', 'Email', 'Status', 'Notes',
    ])
    for c in range(1, 12):
        ws.cell(row=3, column=c).font = FONT_BOLD
        ws.cell(row=3, column=c).fill = GRAY

    rows = [
        ['V1', ' Meridian Drives Pvt Ltd ', 'Meridian', 'SYN-MD01', 'HDFC0001234 / 502000441122', 'Yes', '194C 2%', 'Net 30', 'billing@meridian.example', ' approved ', 'check prices carefully!!'],
        ['V2', 'Kaveri Controls LLP', 'Kaveri', 'SYN-KC02', 'ICIC0000812 / 000805019933', 'Yes', '194C 2%', 'Net 30', 'billing@kaveri.example', 'Approved', 'never writes PO on bill, match DC#'],
        ['V3', 'Bharat Precision Bearings Ltd', 'BPB', 'SYN-BP03', 'SBIN0004421 / 30918822104', 'No', '194C 2%', '45 days', 'ar@bpb.example', 'approved', ''],
        ['V4', 'Deccan Industrial Packaging', 'Deccan Pack', 'SYN-DP04', 'AXIS0000319 / 91802007118', 'Yes - 45d', '194C 2%', 'Net 30', 'accounts@deccanpack.example', 'APPROVED', 'MSME priority'],
        ['V5', 'Apex Calibration Labs', 'Apex', 'SYN-AC05', 'KKBK0000422 / 7711902234', 'No', '194J 10%', 'Net 15', 'invoices@apexlabs.example', 'approved', 'service vendor'],
        ['V6', 'Horizon Freight & Logistics', 'Horizon', 'SYN-HF06', 'HDFC0000511 / 50200088121', 'No', '194C 1%', 'Net 30', 'dispatch@horizon.example', 'approved', 'needs LR copy'],
        ['V7', 'Southern Switchgear Works', 'SSW', 'SYN-SS07', 'ICIC0001122 / 00110500991', 'Yes', '194C 2%', 'Net 30', 'finance@ssw.example', 'approved', 'paid advance'],
        [],
        ['V8', 'Nova Unverified Traders', 'Nova', 'SYN-NU08', 'KYC PENDING', '?', 'N/A', 'HOLD', 'sales@novatraders.example', 'suspended', 'DO NOT PAY - bank mismatch 18 Dec'],
    ]
    for i, r in enumerate(rows, start=4):
        ws.append(r)
        if not r:
            continue
        for c in range(1, len(r) + 1):
            ws.cell(row=i, column=c).font = FONT_CALIBRI if i % 2 else FONT_ARIAL
        if r[0] == 'V8':
            for c in range(1, len(r) + 1):
                ws.cell(row=i, column=c).fill = RED_LIGHT
                ws.cell(row=i, column=c).font = FONT_RED_BOLD
    # Random floating side note out in column N, like real spreadsheets
    ws['N5'] = 'TODO: ask Rahul for Meridian revised rate mail'
    ws['N5'].fill = YELLOW


def add_po_tab(wb: Workbook) -> None:
    ws = wb.create_sheet(title='PO Tracker Dec')
    ws.append(['PO Master Dec 2026 - FINAL v3'])
    ws.append(['Yellow = pending delivery / check with dock'])
    ws.append([])
    ws.append([
        'PO #', 'Line', 'PO Date', 'Dept', 'Req By', 'Vendor', 'Buyer',
        'Item Code', 'Description', 'Unit', 'Qty', 'Unit Price', 'GST',
        'PO Gross', 'Curr', 'Rev', 'Status', 'Remarks',
    ])
    for c in range(1, 19):
        ws.cell(row=4, column=c).font = FONT_BOLD
        ws.cell(row=4, column=c).fill = GRAY

    rows = [
        ['PO-A', '1', '01-Dec-26', 'Mfg', 'Rahul', 'V1', 'B-01', 'MTR-10', 'Industrial electric motor', 'EA', '100 nos', 'Rs. 1,000/-', '18%', '1,18,000', 'INR ', '1', 'Open', 'partial ship'],
        ['PO-B', '1', '03/12/2026', 'Mfg', 'Rahul', 'V1', 'B-01', 'MTR-10', 'Industrial electric motor', 'EA', 20, 1000, 0.18, '₹23,600.00', 'INR', '1', 'Open', 'ADV-7 paid'],
        ['PO-C', '1', '2026-12-05', 'Auto', 'Priya', 'V2', 'B-01', 'DRV-20', 'Drive controller', 'EA', '12 pcs', 'INR 2000', 'GST 18%', 28320, 'INR', '1', 'Open', 'urgent'],
        # Strikethrough cancelled PO left in sheet instead of deleted
        ['PO-X99', '1', '06-Dec-26', 'Mfg', 'Rahul', 'V1', 'B-01', 'MTR-10', 'Duplicate motor PO - cancelled', 'EA', 10, 1000, '18%', 11800, 'INR', '1', 'Cancelled', 'cancelled by Rahul on Slack'],
        ['--- WEEK 2 ORDERS ---'],  # Mid-table human divider row
        ['PO-D', '1', '08-Dec-26', 'Maint', 'Suresh', 'V3', 'B-01', 'BRG-6205', 'Deep groove ball bearing 6205', 'EA', 150, '400.00', '18', 70800, 'INR', '1', 'Open', ''],
        ['PO-D', '2', '08-Dec-26', 'Maint', 'Suresh', 'V3', 'B-01', 'BRG-6308', 'Heavy duty roller bearing 6308', 'EA', '50 EA', 'Rs.1200', '18%', '70,800.00', 'INR', '1', 'Open', 'full recd'],
        ['PO-E', '1', '10/12/2026', 'Dispatch', 'Ananya', 'V4', 'B-01', 'PKG-CRT', 'Export corrugated shipping crate', 'EA', 200, 250, '12%', 56000, 'INR', '1', 'Open', ''],
        ['PO-E', '2', '10/12/2026', 'Dispatch', 'Ananya', 'V4', 'B-01', 'PKG-FOAM', 'Anti-static foam insert set', 'SET', 200, 100, 0.18, 23600, 'INR', '1', 'Open', ''],
        ['PO-F', '1', '12-Dec-26', 'QA', 'Meera', 'V5', 'B-01', 'CAL-TRQ', 'Torque sensor annual calibration', 'JOB', 10, '3,500', '18%', '₹41,300', 'INR', '1', 'Open', 'need NABL cert'],
        ['PO-G', '1', '14-Dec-26', 'Fac', 'Vikram', 'V7', 'B-01', 'SWG-MCB', '3-phase industrial MCB panel', 'EA', 15, 4500, '18%', 79650, 'INR', '1', 'Open', 'ADV-15'],
        ['PO-G', '2', '14-Dec-26', 'Fac', 'Vikram', 'V7', 'B-01', 'SWG-RLY', 'Overload protection relay', 'EA', 30, 800, '18%', 28320, 'INR', '1', 'Partial', '10 backordered'],
        ['PO-H', '1', '20-Dec-26', 'Log', 'Ananya', 'V6', 'B-01', 'FRT-PLT', 'Scheduled factory pallet haulage', 'TRIP', 8, 'Rs. 5,000/-', '12%', 44800, 'INR', '1', 'Open', 'NO GRN YET!!'],
        ['PO-H', '2', '20-Dec-26', 'Maint', 'Suresh', 'V3', 'B-01', 'BRG-SEAL', 'High-temp shaft oil seal', 'EA', 80, 150, '18%', 14160, 'INR', '1', 'Open', 'NO GRN YET'],
        ['GRAND TOTAL', '', '', '', '', '', '', '', '', '', '', '', '', '₹5,99,350', '', '', '', 'excl cancelled'],
    ]
    for i, r in enumerate(rows, start=5):
        ws.append(r)
        if r and r[0] == 'PO-X99':
            for c in range(1, len(r) + 1):
                ws.cell(row=i, column=c).font = FONT_STRIKE
        elif r and r[0] == 'PO-H':
            for c in range(1, len(r) + 1):
                ws.cell(row=i, column=c).fill = YELLOW
        elif r and r[0] == 'GRAND TOTAL':
            for c in range(1, len(r) + 1):
                ws.cell(row=i, column=c).font = FONT_BOLD
                ws.cell(row=i, column=c).fill = GRAY
    # Leftover scratchpad math off to the right
    ws['U7'] = 'call Vikram before Friday!'
    ws['U7'].fill = YELLOW
    ws['U8'] = 'old total was 5.4L'


def add_grn_tab(wb: Workbook) -> None:
    ws = wb.create_sheet(title='Inward Gate Log')
    ws.append(['WAREHOUSE RECEIVING REGISTER - DEC 2026'])
    ws.append([])
    ws.append([
        'GRN No', 'Line', 'Gate #', 'PO #', 'PO Line',
        'Recd Qty', 'Damaged', 'Accepted Qty', 'UOM', 'Date Recd', 'Dock Notes',
    ])
    for c in range(1, 12):
        ws.cell(row=3, column=c).font = FONT_BOLD
        ws.cell(row=3, column=c).fill = GRAY

    rows = [
        ['R-A', '1', 'GE-9011', 'PO-A', '1', 82, 2, '80 EA', 'EA', '10-Dec-26', '2 dented - sent back'],
        ['R-B', '1', 'GE-9014', 'PO-B', '1', 20, 0, 20, 'EA', '10/12/2026', 'ok'],
        ['DC-719', '1', 'GE-9032', 'PO-C', '1', 12, 0, 12, 'EA', '14-Dec-2026', 'challan DC-719'],
        [],
        ['GRN-301', '1', 'GE-9040', 'PO-D', '1', 100, 0, '100 nos', 'EA', '2026.12.15', '50 pending'],
        ['GRN-302', '1', 'GE-9041', 'PO-D', '2', 50, 0, 50, 'EA', '15-Dec-26', 'ok'],
        ['GRN-303', '1', 'GE-9055', 'PO-E', '1', 165, 5, 160, 'EA', '16/12/2026', '5 wet crates rejected'],
        ['GRN-304', '1', 'GE-9056', 'PO-E', '2', 200, 0, 200, 'SET', '16-Dec-26', 'ok'],
        ['GRN-305', '1', 'GE-9072', 'PO-F', '1', 6, 0, 6, 'JOB', '18-Dec-26', 'QA signed'],
        ['GRN-306', '1', 'GE-9080', 'PO-G', '1', 15, 0, 15, 'EA', '19-Dec-26', 'ok'],
        ['GRN-307', '1', 'GE-9081', 'PO-G', '2', 20, 0, 20, 'EA', '19-Dec-26', '10 short'],
        ['TOTAL', '', '', '', '', 670, 7, 663, '', '', ''],
    ]
    for i, r in enumerate(rows, start=4):
        ws.append(r)
        if r and r[0] in ('R-A', 'GRN-303'):
            ws.cell(row=i, column=7).fill = YELLOW
        if r and r[0] == 'TOTAL':
            for c in range(1, len(r) + 1):
                ws.cell(row=i, column=c).font = FONT_BOLD


def add_history_tab(wb: Workbook) -> None:
    ws = wb.create_sheet(title='Paid_History')
    ws.append(['Already approved / paid invoices - DO NOT PAY TWICE'])
    ws.append([
        'Claim', 'Vendor', 'Inv No', 'Approved On', 'PO', 'PO Line',
        'GRN', 'GRN Line', 'Qty', 'Gross Paid', 'Variance', 'GL', 'UTR',
    ])
    for c in range(1, 14):
        ws.cell(row=2, column=c).font = FONT_BOLD
        ws.cell(row=2, column=c).fill = GRAY
    rows = [
        ['opening-1', 'V1', 'INV-39', '2026-12-12T09:00:00+00:00', 'PO-A', '1', 'R-A', '1', 50, 'Rs. 59,000/-', 0, '5100-RM', 'UTR2612138811'],
        ['opening-2', 'V3', 'BPB-2026-101', '2026-12-16T11:30:00+00:00', 'PO-D', '1', 'GRN-301', '1', 40, '₹18,880.00', 0, '5210-Spares', 'UTR2612184420'],
        ['opening-3', 'V4', 'DIP-2026-044', '2026-12-17T14:15:00+00:00', 'PO-E', '1', 'GRN-303', '1', 60, 16800, 0, '5300-Pack', 'UTR2612199012'],
        ['opening-4', 'V5', 'ACL-2026-019', '2026-12-19T10:05:00+00:00', 'PO-F', '1', 'GRN-305', '1', 2, '8,260', 0, '6120-QA', 'PENDING'],
        ['SUBTOTAL', '', '', '', '', '', '', '', 152, '1,02,940', 0, '', ''],
    ]
    for r in rows:
        ws.append(r)


def add_terms_tab(wb: Workbook) -> None:
    ws = wb.create_sheet(title='Terms_Notes')
    ws.append(['Extra charge caps agreed with vendors'])
    ws.append(['PO', 'Charge', 'Fixed', 'Cap', 'Proof?', 'Note'])
    for r in [
        ['PO-A', 'freight', '', '₹1,500', 'yes', 'LR copy needed'],
        ['PO-B', 'packaging', '500', '800', 'no', ''],
        ['PO-D', 'freight', '', 'Rs. 2,000/-', 'yes', 'courier bill'],
        ['PO-E', 'pallet_handling', 600, 1000, 'no', 'per lot'],
    ]:
        ws.append(r)


def add_advances_tab(wb: Workbook) -> None:
    ws = wb.create_sheet(title='Advances_Open')
    ws.append(['Treasury Advance Tracker'])
    ws.append(['Adv ID', 'Date', 'Vendor', 'PO', 'Paid', 'Adjusted', 'Curr', 'Remarks'])
    for r in [
        ['ADV-7', '04-Dec-26', 'V1', 'PO-B', 'Rs. 5,000/-', '1,000', 'INR', '4k left'],
        ['ADV-12', '09-Dec-26', 'V3', 'PO-D', '₹15,000.00', '₹5,000.00', 'INR', '10k left'],
        ['ADV-15', '15-Dec-26', 'V7', 'PO-G', 20000, 0, 'INR', 'full pending'],
        ['TOTAL', '', '', '', 40000, 6000, 'INR', ''],
    ]:
        ws.append(r)


def build_all() -> None:
    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    DEPT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Combined cluttered workbook (contains junk tabs + all 6 messy department tabs)
    combined = Workbook()
    combined.remove(combined.active)
    add_junk_sheet(combined, 'Sheet1', [['notes from Friday call'], ['check GST on freight'], ['ask Amit abt PO-H']])
    add_vendor_tab(combined)
    add_po_tab(combined)
    add_grn_tab(combined)
    add_history_tab(combined)
    add_terms_tab(combined)
    add_advances_tab(combined)
    add_junk_sheet(combined, 'Old_Nov_Backup', [['OLD DATA DO NOT USE'], ['PO-001', 'closed']])
    # Skip overwriting any file currently locked open in Excel so re-running never crashes.
    def _save(wb_obj, target_path):
        try:
            wb_obj.save(target_path)
        except PermissionError:
            print(f'SKIPPED (locked open in Excel): {target_path}')

    _save(combined, COMBINED_PATH)

    # 2. Three separate ugly department files (how real companies actually send sheets to AP)
    proc = Workbook()
    proc.remove(proc.active)
    add_junk_sheet(proc, 'Sheet1', [['scratchpad'], ['verify V3 discount']])
    add_po_tab(proc)
    add_terms_tab(proc)
    _save(proc, DEPT_DIR / 'Procurement_PO_FINAL_v3.xlsx')

    wh = Workbook()
    wh.remove(wh.active)
    add_grn_tab(wh)
    _save(wh, DEPT_DIR / 'Warehouse_Dock_Log_Dec.xlsx')

    fin = Workbook()
    fin.remove(fin.active)
    add_vendor_tab(fin)
    add_history_tab(fin)
    add_advances_tab(fin)
    add_junk_sheet(fin, 'Old_Backup_Ignore', [['archived Oct balances']])
    _save(fin, DEPT_DIR / 'Finance_Vendors_Ledger_2026.xlsx')

    # Unrelated junk workbook sitting in the same messy company directory (agent must ignore it).
    junk = Workbook()
    ws = junk.active
    ws.title = 'Dec Party Budget'
    ws.append(['Office Year-End Party & Snacks Budget'])
    ws.append(['Item', 'Owner', 'Est Cost'])
    ws.append(['Pizza & Drinks', 'HR Team', 'Rs. 12,000'])
    ws.append(['Decorations', 'Admin', 'Rs. 3,500'])
    _save(junk, DEPT_DIR / 'Office_Budget_Dec.xlsx')


if __name__ == '__main__':
    build_all()
    for p in [COMBINED_PATH, *sorted(DEPT_DIR.glob('*.xlsx'))]:
        print(f'CREATED: {p} ({p.stat().st_size} bytes)')
