"""Severity-ranked exception report, one row per root cause the audit detected.

    python scoring/exception_report.py      (run score_audit.py first)

Severity (decided up front, from the agency's point of view):
  S1 Critical  cash already paid out on a wrong bill
  S2 High      money at risk not yet paid, or inventory lost
  S3 Medium    record error that corrupts inventory or payment decisions; no direct cash
  S4 Low       documentation / status hygiene, or an underbill (vendor owed money)

Dollar columns are kept separate on purpose and must never be summed across rules:
  audit_estimate  largest dollar_exposure the audit put on any finding for this cause
  true_impact     ground-truth impact (positive = cost to the agency)
"""
import csv
import sqlite3
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "raw" / "retardant_ops.audit_frozen.db"
GT = ROOT / "ground_truth" / "ground_truth.csv"
SC = ROOT / "scoring"

CASH_TYPES = {"DUPLICATE_INVOICE", "BILLED_GT_RECEIVED", "PRICE_NE_CONTRACT", "RECEIVED_WITHOUT_PO", "UOM_MISMATCH"}
LOW_TYPES = {"MISSING_TRUNCATED_MANIFEST", "STALE_INCONSISTENT_STATUS", "DATE_ORDER_VIOLATION"}


def main():
    con = sqlite3.connect(DB)
    paid = {r[0]: r[1] for r in con.execute("SELECT invoice_id, SUM(amount_paid) FROM payments GROUP BY invoice_id")}
    line_inv = dict(con.execute("SELECT invoice_line_id, invoice_id FROM invoice_lines"))
    gt = list(csv.DictReader(open(GT, encoding="utf-8")))
    invoice_of = {}
    for g in gt:                                   # the invoice each error bills through, if any
        if g["role"] == "ROOT" and g["entity_type"] == "INVOICE":
            invoice_of[g["error_id"]] = int(g["entity_id"])
        elif g["role"] == "ROOT" and g["entity_type"] == "INVOICE_LINE":
            invoice_of[g["error_id"]] = line_inv[int(g["entity_id"])]
        elif g["role"] == "SYMPTOM" and g["entity_type"] == "INVOICE" and g["error_id"] not in invoice_of:
            invoice_of[g["error_id"]] = int(g["entity_id"])

    det = list(csv.DictReader(open(SC / "error_detection.csv", encoding="utf-8")))
    findings = list(csv.DictReader(open(SC / "finding_classification.csv", encoding="utf-8")))
    est = defaultdict(float)
    for f in findings:
        for eid in filter(None, f["matched_error_ids"].split(";")):
            est[eid] = max(est[eid], float(f["audit_dollar_exposure"] or 0))

    out = []
    for d in det:
        if d["detected_lenient"] != "1":
            continue
        eid, et, impact = d["error_id"], d["error_type"], float(d["dollar_impact"])
        inv = invoice_of.get(eid)
        is_paid = bool(inv and paid.get(inv, 0) > 0)
        if impact < 0:
            sev = "S4"
        elif et in CASH_TYPES and impact > 0:
            sev = "S1" if is_paid else "S2"
        elif et == "UNRECORDED_INVENTORY_LOSS":
            sev = "S2"
        elif et in LOW_TYPES:
            sev = "S4"
        else:
            sev = "S3"
        out.append(dict(severity=sev, error_id=eid, error_type=et, subtype=d["subtype"],
                        record=f"{d['entity_type']}:{d['entity_id']}", invoice_id=inv or "",
                        invoice_paid=int(is_paid), detected_strict=d["detected_strict"], rules=d["rules"],
                        audit_estimate=round(est[eid], 2), true_impact=round(impact, 2),
                        inventory_gal_impact=d["inventory_gal_impact"], detail=d["detail"]))
    out.sort(key=lambda r: (r["severity"], -abs(r["true_impact"]), r["error_id"]))
    with open(SC / "exception_report.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)

    print(f"{'sev':<4}{'error type':<30}{'n':>4}{'paid':>6}{'audit estimate':>16}{'true impact':>14}")
    agg = defaultdict(lambda: [0, 0, 0.0, 0.0])
    for r in out:
        a = agg[(r["severity"], r["error_type"])]
        a[0] += 1; a[1] += r["invoice_paid"]; a[2] += r["audit_estimate"]; a[3] += r["true_impact"]
    for (s, et), (n, p, e, t) in sorted(agg.items()):
        print(f"{s:<4}{et:<30}{n:>4}{p:>6}{e:>16,.2f}{t:>14,.2f}")
    tot = defaultdict(float)
    for r in out:
        tot[r["severity"]] += r["true_impact"]
    print("true impact by severity:", {k: round(v, 2) for k, v in sorted(tot.items())})


if __name__ == "__main__":
    main()
