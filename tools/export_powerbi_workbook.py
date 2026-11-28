"""Package the fictional Power BI export CSVs as typed Excel tables.

This is an import convenience for Power BI service, not a PBIX and not a
replacement for the Power Query/DAX model in docs/06_powerbi_spec.md.
"""
import csv
import argparse
import os
import shutil
import tempfile
from datetime import date
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo


ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "powerbi"
OUT = DATA / "ThreeWayMatch_import.xlsx"
TABLES = [
    "dim_base", "dim_product", "dim_rule", "dim_supplier",
    "fact_exception", "fact_population", "fact_invoice_line",
    "fact_inventory_period", "dq_status_values",
    "exception_resolution_log", "validation_finding",
]
DATE_COLUMNS = {"event_date", "detected_date", "period_month", "invoice_date", "resolved_date"}
INTEGER_COLUMNS = {
    "base_id", "product_id", "supplier_id", "exception_id", "entity_id",
    "invoice_id", "invoice_line_id", "closing_count_id", "severity",
    "default_severity", "payment_terms_days", "records_tested", "records",
    "is_valid", "is_true_positive", "flagged", "line_exception",
    "duplicate_exception", "no_po_exception",
}
DECIMAL_COLUMNS = {
    "lb_per_gal", "water_gal_per_conc_gal", "dollar_exposure",
    "opening_gal", "received_gal", "loaded_gal", "adjustment_gal",
    "actual_closing_gal", "expected_closing_gal", "variance_gal",
    "tolerance_gal", "billed_conc_gal", "received_conc_gal",
    "billed_amount",
}


def typed(header, value):
    if value == "":
        return None
    if header in DATE_COLUMNS:
        return date.fromisoformat(value[:10])
    if header in INTEGER_COLUMNS:
        return int(value)
    if header in DECIMAL_COLUMNS:
        return float(value)
    return value


def build(output=OUT, replace_existing=False):
    output = Path(output)
    if output.exists() and not replace_existing:
        raise FileExistsError(f"Refusing to overwrite {output}; use --replace-existing")
    book = Workbook()
    book.remove(book.active)
    counts = {}
    for name in TABLES:
        with (DATA / f"{name}.csv").open(newline="", encoding="utf-8-sig") as handle:
            source = csv.DictReader(handle)
            headers = list(source.fieldnames or ())
            rows = list(source)
        if not headers:
            raise ValueError(f"No headers in {name}")
        sheet = book.create_sheet(name)
        sheet.append(headers)
        for row in rows:
            sheet.append([typed(header, row[header]) for header in headers])
        # Excel tables need a data row to remain importable when the log is empty.
        # Power Query must filter the blank exception_id placeholder after import.
        if not rows:
            sheet.append([None] * len(headers))
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="17365D")
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        table = Table(displayName=name, ref=sheet.dimensions)
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2", showFirstColumn=False,
            showLastColumn=False, showRowStripes=True, showColumnStripes=False,
        )
        sheet.add_table(table)
        counts[name] = len(rows)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix="powerbi-import-", suffix=".xlsx",
                                     dir=output.parent, delete=False) as staged:
        staged_path = Path(staged.name)
    try:
        book.save(staged_path)
        if output.exists():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = output.with_name(f"{output.stem}.{stamp}.backup{output.suffix}")
            if backup.exists():
                raise FileExistsError(f"Backup already exists: {backup}")
            shutil.copy2(output, backup)
            print(f"Backup: {backup}")
        os.replace(staged_path, output)
    finally:
        staged_path.unlink(missing_ok=True)
    print(output)
    for name, count in counts.items():
        print(f"{name}: {count}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Rebuild the Power BI import workbook from exported CSV tables")
    parser.add_argument("--output", type=Path, default=OUT)
    parser.add_argument("--replace-existing", action="store_true",
                        help="Back up and replace an existing workbook")
    args = parser.parse_args()
    build(args.output, args.replace_existing)
