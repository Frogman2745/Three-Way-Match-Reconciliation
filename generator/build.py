"""Build the dataset: python generator/build.py

Outputs
  data/raw/retardant_ops.db         the audit database (dirty)          <- you work on this
  data/raw/csv/<table>.csv          the same tables as CSV (Excel / Power BI)
  ground_truth/ground_truth.csv      ROOT / SYMPTOM / TRAP rows           <- DO NOT OPEN until Instruction 5
  ground_truth/injection_summary.csv realised counts vs target rates
  ground_truth/row_changes.csv       every row the injector touched
  ground_truth/clean_baseline.db     the data before injection
  ground_truth/verify_report.txt     proof that log and data agree

Deterministic: same seed -> byte-identical data.
"""
import copy
import csv
import random
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common import SEED  # noqa: E402
from master import build_master  # noqa: E402
from simulate import Sim  # noqa: E402
from inject import Injector  # noqa: E402
import verify  # noqa: E402

ROOT = HERE.parent
DATA = ROOT / "data" / "raw"
KEY = ROOT / "ground_truth"
ORDER = ["bases", "products", "suppliers", "contract_prices", "personnel", "aircraft", "status_codes",
         "purchase_orders", "po_lines", "shipments", "manifests", "receipts", "loading_records",
         "inventory_adjustments", "inventory_counts", "invoices", "invoice_lines", "payments"]
GT_COLS = ["error_id", "role", "error_type", "subtype", "entity_type", "entity_id", "entity_key", "base_id",
           "product_id", "supplier_id", "period", "dollar_impact", "inventory_gal_impact", "detail"]


def write_db(T, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript((ROOT / "sql" / "schema.sql").read_text(encoding="utf-8"))
    for t in ORDER:
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]
        con.executemany(f"INSERT INTO {t} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                        [[row.get(c) for c in cols] for row in T[t]])
    con.commit()
    bad = con.execute("PRAGMA foreign_key_check").fetchall()
    assert not bad, f"foreign key violations: {bad[:5]}"
    con.close()


def export_csv(db, folder):
    folder.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    for t in ORDER:
        cur = con.execute(f"SELECT * FROM {t}")
        with open(folder / f"{t}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([d[0] for d in cur.description])
            w.writerows(cur)
    con.close()


def write_rows(path, rows, cols):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main():
    rng = random.Random(SEED)
    T = build_master(rng)
    traps = Sim(rng, T).run()
    KEY.mkdir(exist_ok=True)
    write_db(T, KEY / "clean_baseline.db")

    D, traps_d = copy.deepcopy(T), copy.deepcopy(traps)
    gt, changes, summary = Injector(random.Random(SEED + 1), D, traps_d).run()
    write_db(D, DATA / "retardant_ops.db")
    export_csv(DATA / "retardant_ops.db", DATA / "csv")

    for i, t in enumerate(traps_d, 1):
        t["error_id"] = f"T{i:04d}"
    write_rows(KEY / "ground_truth.csv", gt + traps_d, GT_COLS)
    write_rows(KEY / "injection_summary.csv", summary,
               ["error_type", "population", "population_n", "target_rate", "injected"])
    write_rows(KEY / "row_changes.csv", changes, ["table", "pk", "change", "error_id"])

    ok, report = verify.run(KEY / "clean_baseline.db", DATA / "retardant_ops.db", gt, traps_d, changes)
    (KEY / "verify_report.txt").write_text(report, encoding="utf-8")

    # Only non-revealing totals go to the console.
    con = sqlite3.connect(DATA / "retardant_ops.db")
    print("Rows per table:")
    for t in ORDER:
        print(f"  {t:<22} {con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]:>6}")
    print(f"\nVerification: {'PASS' if ok else 'FAIL'}  (details in ground_truth/verify_report.txt)")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
