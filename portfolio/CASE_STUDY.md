# Three-Way Match and Inventory Reconciliation

**Portfolio project · synthetic operations data · local Power BI report**

## The problem

A fictional fire-retardant supply operation needs to reconcile purchase orders, receipts, invoices, inventory movements, and status records. A mismatch can signal a billing issue, a receiving error, or a data-quality problem. The goal was to identify records for human review and make the reasoning traceable.

## What I built

I worked through an audit workflow that uses SQL checks against a frozen SQLite dataset, an Excel cross-check, Python exports and scoring, and a Power BI report. The report has an executive summary, exception drill-down, inventory reconciliation, data-quality review, and audit-validation page. Its filters and drill-down let a reviewer move from a summary to the underlying record.

The work was AI-assisted. The audit provenance log identifies one human-written rule, one AI-assisted rule, and ten AI-generated rules. The synthetic dataset and scoring were also AI-generated, so the evaluation is a controlled exercise rather than independent evidence of production accuracy.

## What the synthetic test showed

- 43,020 rule-level tests produced 200 findings across 191 distinct records; the test-level exception rate was 0.46%.
- 686 of 766 invoice lines matched under the report's definition, a match rate of 89.56%.
- 32 of 131 inventory periods exceeded tolerance. Absolute period variance was about 259,070 gallons; the signed net was about −153,493 gallons.
- 192 of 200 findings aligned with seeded problems under lenient scoring (96% precision). Exact-record precision was 132 of 200 (66%). Lenient recall was 152 of 180 (84.4%); exact-record recall was 126 of 180 (70%).

These measures describe this synthetic dataset only. Estimated exposure and overbill figures are triage estimates, not confirmed losses or realized savings. About $56,082 of the $255,994 estimated overbill measure traces to receiving-record errors rather than vendor billing. All findings require human review.

## What this demonstrates

I can turn a multi-table operations question into testable controls, reconcile results across SQL and Excel, prepare a reporting model, and present both the useful findings and the failure modes. The scoring exposed attribution errors and false positives that a dashboard headline alone would hide.

## Files and status

- [Five-page report PDF](ThreeWayMatch_report.pdf) — static, portfolio-ready export.
- [Executive Summary preview](Executive_Summary.png) — image for a portfolio card.
- [Editable Power BI report](../powerbi/ThreeWayMatch.pbix) — local PBIX; the source workbook is in `../data/powerbi/ThreeWayMatch_import.xlsx`.
- [Full project README](../README.md) — reproduction path, definitions, and limitations.

The PBIX was saved and its workbook refresh completed locally on November 7, 2026. A public Power BI Service report and scheduled refresh have not been verified. The PDF's second-page heading was cleaned in the static export because the Power BI back button overlaps it in the PBIX layout; move that button in Power BI Desktop before exporting again.
