"""Score the frozen audit (exceptions table) against the ground-truth log.

    python scoring/score_audit.py

Inputs : data/raw/retardant_ops.audit_frozen.db, ground_truth/ground_truth.csv
Outputs: scoring/finding_classification.csv   one row per recorded exception
         scoring/error_detection.csv          one row per injected (ROOT) error
         scoring/summary.json                 headline metrics used in the report

Matching rules (decided before looking at results):
  * A finding is a TRUE POSITIVE if its (entity_type, entity_id) is the ROOT record of
    an injected error, or a logged SYMPTOM of one (a record correct logic may also
    flag because of that error).
  * INVENTORY_COUNT findings also match BASE_PRODUCT_PERIOD symptoms by
    base | product | month of the closing count.
  * LOAD findings also match BASE_PRODUCT_FROM symptoms (a book-quantity error that can
    push later running balances negative) when the load is in or after that month.
  * Otherwise a finding that lands on a logged TRAP is a FALSE POSITIVE (trap). Traps
    logged on an invoice also cover that invoice's lines (e.g. credit-memo rebills).
  * A finding on an invoice line whose delivery's RECEIPT is the ROOT of a different
    injected error is a FALSE POSITIVE (misattributed): a real problem, wrong rule.
  * Anything else is a FALSE POSITIVE (unexplained) and is investigated by hand.
  * An error is DETECTED (lenient) if any finding matches its ROOT or a SYMPTOM;
    DETECTED (strict) only if a finding is on the ROOT record itself.
"""
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "raw" / "retardant_ops.audit_frozen.db"
GT = ROOT / "ground_truth" / "ground_truth.csv"
OUT = ROOT / "scoring"

# Who wrote each rule (docs/audit_provenance.md).
PROVENANCE = {"REC_NO_PO": "human", "DUP_INVOICE": "ai_assisted"}
DEFAULT_PROVENANCE = "ai_generated"

# The error type each rule was written to find (for "right rule" attribution).
INTENDED = {
    "REC_NO_PO": {"RECEIVED_WITHOUT_PO"},
    "DUP_INVOICE": {"DUPLICATE_INVOICE"},
    "BILLED_GT_RECEIVED": {"BILLED_GT_RECEIVED"},
    "UNIT_LABEL_MISMATCH": {"UOM_MISMATCH"},
    "DIGIT_QTY_REVIEW": {"OFF_BY_A_DIGIT"},
    "PRICE_VS_CONTRACT": {"PRICE_NE_CONTRACT"},
    "DATE_ORDER_REVIEW": {"DATE_ORDER_VIOLATION"},
    "MANIFEST_INCOMPLETE": {"MISSING_TRUNCATED_MANIFEST"},
    "ORPHAN_LOAD_TAIL": {"ORPHANED_LOAD"},
    "INVALID_STATUS": {"STALE_INCONSISTENT_STATUS"},
    "NEGATIVE_STOCK": {"DATE_ORDER_VIOLATION", "ORPHANED_LOAD", "OFF_BY_A_DIGIT"},
    "ROLL_FORWARD_GAP": {"UNRECORDED_INVENTORY_LOSS"},
}


def load():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    exc = [dict(r) for r in con.execute("SELECT * FROM exceptions ORDER BY exception_id")]
    counts = {r["count_id"]: dict(r) for r in con.execute("SELECT * FROM inventory_counts")}
    loads = {r["load_id"]: dict(r) for r in con.execute("SELECT * FROM loading_records")}
    links = {r["invoice_line_id"]: dict(r) for r in con.execute(
        """SELECT l.invoice_line_id, l.invoice_id, r.receipt_id
           FROM invoice_lines l
           LEFT JOIN shipments s ON s.bol_number = l.bol_number_ref
           LEFT JOIN receipts r ON r.shipment_id = s.shipment_id""")}
    gt = list(csv.DictReader(open(GT, encoding="utf-8")))
    for g in gt:
        g["entity_id"] = int(g["entity_id"]) if g["entity_id"] else None
    return exc, counts, loads, links, gt


def build_index(gt):
    direct = defaultdict(list)           # (etype, id) -> [gt rows]
    bpp = defaultdict(list)              # "b|p|YYYY-MM" -> [gt rows]
    from_keys = defaultdict(list)        # (b, p) -> [(month, gt row)]
    for g in gt:
        if g["role"] in ("ROOT", "SYMPTOM"):
            if g["entity_type"] == "BASE_PRODUCT_PERIOD":
                bpp[g["entity_key"]].append(g)
            elif g["entity_type"] == "BASE_PRODUCT_FROM":
                b, p, m = g["entity_key"].split("|")
                from_keys[(int(b), int(p))].append((m, g))
            elif g["entity_id"] is not None:
                direct[(g["entity_type"], g["entity_id"])].append(g)
    traps = defaultdict(list)
    for g in gt:
        if g["role"] == "TRAP" and g["entity_id"] is not None:
            traps[(g["entity_type"], g["entity_id"])].append(g)
    return direct, bpp, from_keys, traps


def classify(e, counts, loads, links, direct, bpp, from_keys, traps):
    key = (e["entity_type"], e["entity_id"])
    hits = [(g, "direct") for g in direct.get(key, [])]
    if e["entity_type"] == "INVENTORY_COUNT" and e["entity_id"] in counts:
        c = counts[e["entity_id"]]
        hits += [(g, "base_product_period") for g in bpp.get(f"{c['base_id']}|{c['product_id']}|{c['counted_at'][:7]}", [])]
    if e["entity_type"] == "LOAD" and e["entity_id"] in loads and not hits:
        l = loads[e["entity_id"]]
        hits += [(g, "base_product_from") for m, g in from_keys.get((l["base_id"], l["product_id"]), [])
                 if m <= l["loaded_at"][:7]]
    if hits:
        roles = {g["role"] for g, _ in hits}
        cls = "TP_ROOT" if any(g["role"] == "ROOT" and how == "direct" for g, how in hits) else "TP_SYMPTOM"
        return cls, hits, []
    trap_hits = list(traps.get(key, []))
    if e["entity_type"] == "INVOICE_LINE" and e["entity_id"] in links:
        trap_hits += traps.get(("INVOICE", links[e["entity_id"]]["invoice_id"]), [])
    if trap_hits:
        return "FP_TRAP", [], trap_hits
    if e["entity_type"] == "INVOICE_LINE" and e["entity_id"] in links:
        rid = links[e["entity_id"]]["receipt_id"]
        other = [g for g in direct.get(("RECEIPT", rid), []) if g["role"] == "ROOT"]
        if other:
            return "FP_MISATTRIBUTED", [], other
    return "FP_UNEXPLAINED", [], []


def main():
    exc, counts, loads, links, gt = load()
    direct, bpp, from_keys, traps = build_index(gt)
    roots = {g["error_id"]: g for g in gt if g["role"] == "ROOT"}

    rows, detected_by = [], defaultdict(list)
    for e in exc:
        cls, hits, trap_hits = classify(e, counts, loads, links, direct, bpp, from_keys, traps)
        err_ids = sorted({g["error_id"] for g, _ in hits})
        for g, how in hits:
            detected_by[g["error_id"]].append(dict(rule=e["rule_code"], exception_id=e["exception_id"],
                                                  on_root=(g["role"] == "ROOT" and how == "direct"),
                                                  how=how))
        rows.append(dict(
            exception_id=e["exception_id"], rule_code=e["rule_code"],
            provenance=PROVENANCE.get(e["rule_code"], DEFAULT_PROVENANCE),
            entity_type=e["entity_type"], entity_id=e["entity_id"], classification=cls,
            matched_error_ids=";".join(err_ids),
            matched_error_types=";".join(sorted({roots[i]["error_type"] for i in err_ids})),
            right_rule=int(bool({roots[i]["error_type"] for i in err_ids} & INTENDED.get(e["rule_code"], set()))),
            trap_types=";".join(sorted({t["error_type"] + ("(" + t["error_id"] + ")" if t["role"] == "ROOT" else "")
                                        for t in trap_hits})),
            audit_dollar_exposure=e["dollar_exposure"], detail=e["detail"]))

    det_rows = []
    for eid, r in roots.items():
        d = detected_by.get(eid, [])
        intended_rules = [x for x in d if r["error_type"] in INTENDED.get(x["rule"], set())]
        det_rows.append(dict(
            error_id=eid, error_type=r["error_type"], subtype=r["subtype"], entity_type=r["entity_type"],
            entity_id=r["entity_id"], dollar_impact=float(r["dollar_impact"]),
            inventory_gal_impact=float(r["inventory_gal_impact"]),
            detected_lenient=int(bool(d)), detected_strict=int(any(x["on_root"] for x in d)),
            detected_by_intended_rule=int(bool(intended_rules)),
            rules=";".join(sorted({x["rule"] for x in d})), detail=r["detail"]))

    OUT.mkdir(exist_ok=True)
    for name, data in (("finding_classification.csv", rows), ("error_detection.csv", det_rows)):
        with open(OUT / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)

    n = len(rows)
    cls = Counter(r["classification"] for r in rows)
    tp = cls["TP_ROOT"] + cls["TP_SYMPTOM"]
    nerr = len(det_rows)
    rec_l = sum(d["detected_lenient"] for d in det_rows)
    rec_s = sum(d["detected_strict"] for d in det_rows)
    prec_l, prec_s = tp / n, cls["TP_ROOT"] / n
    r_l, r_s = rec_l / nerr, rec_s / nerr
    summary = dict(
        findings=n, distinct_records=len({(r["entity_type"], r["entity_id"]) for r in rows}),
        classification=dict(cls), injected_errors=nerr,
        precision_lenient=round(prec_l, 4), precision_strict=round(prec_s, 4),
        recall_lenient=round(r_l, 4), recall_strict=round(r_s, 4),
        recall_intended_rule=round(sum(d["detected_by_intended_rule"] for d in det_rows) / nerr, 4),
        f1_lenient=round(2 * prec_l * r_l / (prec_l + r_l), 4),
        by_rule={}, by_error_type={}, by_provenance={})
    for rule in sorted({r["rule_code"] for r in rows}):
        rr = [r for r in rows if r["rule_code"] == rule]
        c = Counter(r["classification"] for r in rr)
        summary["by_rule"][rule] = dict(n=len(rr), tp=c["TP_ROOT"] + c["TP_SYMPTOM"], tp_root=c["TP_ROOT"],
                                        fp_trap=c["FP_TRAP"], fp_misattributed=c["FP_MISATTRIBUTED"],
                                        fp_unexplained=c["FP_UNEXPLAINED"],
                                        provenance=PROVENANCE.get(rule, DEFAULT_PROVENANCE))
    for et in sorted({d["error_type"] for d in det_rows}):
        dd = [d for d in det_rows if d["error_type"] == et]
        summary["by_error_type"][et] = dict(
            injected=len(dd), detected_lenient=sum(d["detected_lenient"] for d in dd),
            detected_strict=sum(d["detected_strict"] for d in dd),
            detected_intended=sum(d["detected_by_intended_rule"] for d in dd),
            dollar_impact=round(sum(d["dollar_impact"] for d in dd), 2),
            dollar_impact_detected=round(sum(d["dollar_impact"] for d in dd if d["detected_lenient"]), 2))
    for prov in ("human", "ai_assisted", "ai_generated"):
        rr = [r for r in rows if r["provenance"] == prov]
        if rr:
            c = Counter(r["classification"] for r in rr)
            summary["by_provenance"][prov] = dict(n=len(rr), tp=c["TP_ROOT"] + c["TP_SYMPTOM"],
                                                  precision=round((c["TP_ROOT"] + c["TP_SYMPTOM"]) / len(rr), 4))
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if not k.startswith("by_")}, indent=2))


if __name__ == "__main__":
    main()
