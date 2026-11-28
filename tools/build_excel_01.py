"""Build the blind received-without-PO Excel exercise from source CSVs.

Uses no generator or answer key. Requires openpyxl. The Findings sheet is
computed independently from CSV rows; the Audit sheet contains Excel formulas
for the learner to filter and inspect when Excel recalculates the workbook.
"""
import csv
import sqlite3
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.properties import CalcProperties


ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "data" / "raw" / "csv"
OUT = ROOT / "excel" / "01_received_without_po.xlsx"


def read_csv(name):
    with (CSV / f"{name}.csv").open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


receipts = read_csv("receipts")
shipments = read_csv("shipments")
bases = read_csv("bases")
suppliers = read_csv("suppliers")

shipment_by_id = {row["shipment_id"]: row for row in shipments}
base_by_id = {row["base_id"]: row for row in bases}
supplier_by_id = {row["supplier_id"]: row for row in suppliers}

# Do the independent CSV-side test before touching the SQL database.
findings = []
for receipt in receipts:
    if receipt["status_code"] != "POSTED" or receipt["po_line_id"] != "":
        continue
    shipment = shipment_by_id.get(receipt["shipment_id"])
    supplier = supplier_by_id.get(shipment["supplier_id"]) if shipment else None
    findings.append(
        (
            int(receipt["receipt_id"]),
            receipt["receipt_number"],
            base_by_id[receipt["base_id"]]["base_code"],
            supplier["supplier_name"] if supplier else "",
            receipt["qty_received"],
            receipt["uom"],
            "NO_SHIPMENT" if shipment is None else "SHIPMENT_FOUND",
        )
    )
findings.sort()

db = sqlite3.connect(f"file:{ROOT / 'data' / 'raw' / 'retardant_ops.db'}?mode=ro", uri=True)
sql_ids = [row[0] for row in db.execute(
    "SELECT receipt_id FROM receipts WHERE status_code='POSTED' "
    "AND po_line_id IS NULL ORDER BY receipt_id"
)]
csv_ids = [row[0] for row in findings]
if csv_ids != sql_ids:
    raise AssertionError(f"CSV/SQL id mismatch: CSV={csv_ids}; SQL={sql_ids}")

book = Workbook()
readme = book.active
readme.title = "Read Me"
readme.append(["Received without linked PO — blind Excel check"])
readme.append(["Input", "Source CSVs only; generator and answer key unopened"])
readme.append(["Audit grain", "One receipt_id per row"])
readme.append(["Rule", "status_code exactly POSTED AND po_line_id empty"])
readme.append(["Join", "Receipt shipment_id LEFT lookup to Shipments, then supplier_id to Suppliers"])
readme.append(["Why left", "A receipt may have no shipment; it must not disappear from the audit"])
readme.append(["Findings", "CSV-derived IDs on Findings; filter Audit candidate column to REVIEW in Excel"])
readme.append(["Calculation", "Audit formulas require Excel 365/2021+ recalculation; not evaluated by openpyxl"])

sources = (
    ("Receipts", receipts),
    ("Shipments", shipments),
    ("Bases", bases),
    ("Suppliers", suppliers),
)
for sheet_name, records in sources:
    sheet = book.create_sheet(sheet_name)
    headers = list(records[0])
    sheet.append(headers)
    for record in records:
        sheet.append([record[key] for key in headers])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

audit = book.create_sheet("Audit")
audit.append([
    "receipt_id", "candidate", "base_id", "base_code", "shipment_id",
    "supplier_id", "supplier_name", "qty_received", "uom", "raw_status",
    "raw_po_line_id",
])
last_receipt = len(receipts) + 1
last_shipment = len(shipments) + 1
last_base = len(bases) + 1
last_supplier = len(suppliers) + 1
for row_num in range(2, last_receipt + 1):
    audit.append([
        f"=Receipts!A{row_num}",
        f'=IF(AND(Receipts!L{row_num}="POSTED",Receipts!E{row_num}=""),"REVIEW","")',
        f"=Receipts!C{row_num}",
        f'=XLOOKUP(C{row_num},Bases!$A$2:$A${last_base},Bases!$B$2:$B${last_base},"")',
        f"=Receipts!D{row_num}",
        f'=IF(E{row_num}="","",XLOOKUP(E{row_num},Shipments!$A$2:$A${last_shipment},Shipments!$B$2:$B${last_shipment},""))',
        f'=IF(F{row_num}="","",XLOOKUP(F{row_num},Suppliers!$A$2:$A${last_supplier},Suppliers!$C$2:$C${last_supplier},""))',
        f"=Receipts!I{row_num}",
        f"=Receipts!J{row_num}",
        f"=Receipts!L{row_num}",
        f"=Receipts!E{row_num}",
    ])
audit.freeze_panes = "A2"
audit.auto_filter.ref = audit.dimensions

finding_sheet = book.create_sheet("Findings")
finding_sheet.append([
    "receipt_id", "receipt_number", "base_code", "supplier_name",
    "qty_received", "uom", "shipment_lookup", "sql_id_match",
])
for row in findings:
    finding_sheet.append([*row, "YES"])
finding_sheet.freeze_panes = "A2"
finding_sheet.auto_filter.ref = finding_sheet.dimensions

for sheet in book:
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="17365D")
    for column in sheet.columns:
        letter = get_column_letter(column[0].column)
        width = min(45, max(12, max(len(str(cell.value or "")) for cell in column[: min(len(column), 30)]) + 2))
        sheet.column_dimensions[letter].width = width

book.calculation = CalcProperties(calcMode="auto", fullCalcOnLoad=True)
OUT.parent.mkdir(parents=True, exist_ok=True)
book.save(OUT)
print(f"Workbook: {OUT}")
print(f"CSV-derived IDs ({len(csv_ids)}): {csv_ids}")
print("SQL IDs match exactly: yes")
