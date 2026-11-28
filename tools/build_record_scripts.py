"""Mechanically freeze read-only audit queries into portable SQL recording files.

Run only after reviewing the source queries. Never reads generator or answer key.
Refuses to overwrite an existing recording file.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent

CHECKS = [
    dict(number="03", source="03_billed_gt_received.sql", code="BILLED_GT_RECEIVED",
         name="Billed quantity exceeds accepted receipt", severity=2,
         description="Invoice line crosses the received quantity threshold; missing or nonstandard receipts require review.",
         entity="'INVOICE_LINE'", ident="c.invoice_line_id", base="c.base_id",
         supplier="(SELECT i.supplier_id FROM invoices i WHERE i.invoice_id=c.invoice_id)",
         exposure="CASE WHEN c.review_class='QTY_GAP' AND c.line_billed_conc_gal>0 THEN ROUND(c.billed_line_amount*c.excess_on_this_line_gal/c.line_billed_conc_gal,2) END",
         detail="'class='||c.review_class||'; invoice='||c.invoice_id||'; BOL='||COALESCE(c.bol_number_ref,'?')||'; excess gal='||c.excess_on_this_line_gal",
         condition="1=1"),
    dict(number="04", source="04_units_mismatch.sql", code="UNIT_LABEL_MISMATCH",
         name="Suspected invoice unit label mismatch", severity=2,
         description="Raw billed and received quantities agree but different units yield a material converted difference.",
         entity="'INVOICE_LINE'", ident="c.invoice_line_id", base="c.base_id",
         supplier="c.supplier_id", exposure="NULL",
         detail="'BOL='||c.bol_number_ref||'; billed='||c.qty_billed||' '||c.billed_uom||'; received='||c.raw_received_qty||' '||c.receipt_uom",
         condition="1=1"),
    dict(number="05", source="05_off_by_digit.sql", code="DIGIT_QTY_REVIEW",
         name="Implausible quantity scale", severity=2,
         description="Receipt-to-manifest decimal shift candidate or load exceeding aircraft capacity; not proof of a typo.",
         entity="c.entity_type", ident="c.entity_id", base="c.base_id",
         supplier="c.supplier_id", exposure="NULL",
         detail="'class='||c.review_class||'; observed='||c.observed_gal||'; reference='||c.reference_gal||'; reference id='||c.reference_id",
         condition="1=1"),
    dict(number="06", source="06_price_vs_contract.sql", code="PRICE_VS_CONTRACT",
         name="Price differs from governing contract", severity=2,
         description="Invoice unit price exceeds approved tolerance from receipt-date contract or fixed-price PO.",
         entity="'INVOICE_LINE'", ident="c.invoice_line_id", base="c.base_id",
         supplier="(SELECT i.supplier_id FROM invoices i WHERE i.invoice_id=c.invoice_id)",
         exposure="CASE WHEN c.review_class='PRICE_VARIANCE' THEN MAX(0,c.signed_dollar_impact) END",
         detail="'class='||c.review_class||'; billed unit='||c.billed_unit_price||'; expected unit='||c.expected_unit_price||'; signed impact='||c.signed_dollar_impact",
         condition="1=1"),
    dict(number="07", source="07_date_order.sql", code="DATE_ORDER_REVIEW",
         name="Date ordering inconsistency", severity=3,
         description="A recorded transaction precedes its prerequisite; source dates and late entry require investigation.",
         entity="c.entity_type", ident="c.entity_id", base="c.base_id",
         supplier="c.supplier_id", exposure="NULL",
         detail="'class='||c.review_class||'; event='||c.event_at||'; prerequisite='||c.reference_at",
         condition="1=1"),
    dict(number="08", source="08_manifests.sql", code="MANIFEST_INCOMPLETE",
         name="Missing or incomplete manifest", severity=3,
         description="Noncancelled shipment lacks a manifest or required vendor document fields.",
         entity="c.entity_type", ident="c.entity_id", base="c.base_id",
         supplier="c.supplier_id", exposure="NULL",
         detail="'class='||c.review_class||'; BOL='||c.bol_number||'; manifest id='||COALESCE(CAST(c.manifest_id AS VARCHAR(20)),'none')",
         condition="1=1"),
    dict(number="09", source="09_orphaned_loads.sql", code="ORPHAN_LOAD_TAIL",
         name="Load with unmatched aircraft identifier", severity=3,
         description="Active loading record has no matching aircraft after normalizing case and separators.",
         entity="'LOAD'", ident="c.entity_id", base="c.base_id",
         supplier="NULL", exposure="NULL",
         detail="'ticket='||c.load_ticket_number||'; raw tail='||c.aircraft_tail||'; normalized='||c.normalized_tail",
         condition="1=1"),
    dict(number="10", source="10_bad_status.sql", code="INVALID_STATUS",
         name="Unrecognized raw status code", severity=3,
         description="Raw case-sensitive status has no exact reference-table match.",
         entity="c.entity_type", ident="c.entity_id", base="c.base_id",
         supplier="c.supplier_id", exposure="NULL",
         detail="'status entity='||c.status_entity||'; raw code=['||c.status_code||']'",
         condition="1=1"),
    dict(number="11", source="11_running_balance.sql", code="NEGATIVE_STOCK",
         name="Pooled inventory becomes negative", severity=2,
         description="First completed load crossing below minus five concentrate gallons since a physical count.",
         entity="'LOAD'", ident="c.event_id",
         base="(SELECT b.base_id FROM bases b WHERE b.base_code=c.base_code)",
         supplier="NULL", exposure="NULL",
         detail="'opening count='||c.opening_count_id||'; shortfall gal='||c.shortfall_conc_gal||'; uncertain-active balance='||c.on_hand_if_uncertain_active_gal",
         condition="c.review_class='NEGATIVE_BALANCE'"),
    dict(number="12", source="12_monthly_roll_forward.sql", code="ROLL_FORWARD_GAP",
         name="Physical count differs from expected stock", severity=2,
         description="Closing count variance exceeds one percent of accepted throughput.",
         entity="'INVENTORY_COUNT'", ident="c.closing_count_id",
         base="(SELECT b.base_id FROM bases b WHERE b.base_code=c.base_code)",
         supplier="NULL", exposure="NULL",
         detail="'class='||c.review_class||'; actual-minus-expected gal='||c.actual_minus_expected_gal||'; tolerance gal='||c.tolerance_gal||'; alternate variance='||c.variance_if_uncertain_active_gal",
         condition="c.review_class IN ('VARIANCE','VARIANCE_AND_STATUS_REVIEW')"),
]


def build(spec, refresh=False):
    source_path = ROOT / "audit" / spec["source"]
    source = source_path.read_text(encoding="utf-8").strip().rstrip(";")
    target = ROOT / "audit" / f"{spec['number']}b_record_exceptions.sql"
    if target.exists():
        if not refresh or not target.read_text(encoding="utf-8").startswith(
            f"-- Generated from {spec['source']};"
        ):
            raise FileExistsError(f"Refusing to overwrite {target}")
    code = spec["code"]
    rule = (
        "INSERT INTO exception_rules (rule_code,rule_name,default_severity,description)\n"
        f"SELECT '{code}','{spec['name']}',{spec['severity']},'{spec['description']}'\n"
        f"WHERE NOT EXISTS (SELECT 1 FROM exception_rules WHERE rule_code='{code}');"
    )
    insert = f"""WITH candidates AS (
{source}
), unique_candidates AS (
    SELECT c.*,
           ROW_NUMBER() OVER (
             PARTITION BY {spec['entity']},{spec['ident']}
             ORDER BY {spec['ident']}
           ) AS recording_rank
    FROM candidates c
    WHERE {spec['condition']}
)
INSERT INTO exceptions
 (rule_code,entity_type,entity_id,base_id,supplier_id,detected_at,
  severity,dollar_exposure,detail,status_code)
SELECT er.rule_code,{spec['entity']},{spec['ident']},{spec['base']},
       {spec['supplier']},CURRENT_TIMESTAMP,er.default_severity,
       {spec['exposure']},{spec['detail']},'OPEN'
FROM unique_candidates c
JOIN exception_rules er ON er.rule_code='{code}'
WHERE c.recording_rank=1
  AND NOT EXISTS (
    SELECT 1 FROM exceptions e
    WHERE e.rule_code=er.rule_code
      AND e.entity_type={spec['entity']}
      AND e.entity_id={spec['ident']}
  );"""
    target.write_text(
        f"-- Generated from {spec['source']}; do not hand-edit without syncing.\n"
        "-- Review candidates only. Safe to rerun; existing adjudications remain intact.\n"
        + rule + "\n\n" + insert + "\n",
        encoding="utf-8",
    )
    print(target.name)


if __name__ == "__main__":
    selected = set(arg for arg in sys.argv[1:] if not arg.startswith("--"))
    refresh = "--refresh" in sys.argv[1:]
    for check in CHECKS:
        if not selected or check["number"] in selected:
            build(check, refresh=refresh)
