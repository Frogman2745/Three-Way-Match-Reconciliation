# Three-Way Match and Inventory Reconciliation

[![CI](https://github.com/Frogman2745/Three-Way-Match-Reconciliation/actions/workflows/ci.yml/badge.svg)](https://github.com/Frogman2745/Three-Way-Match-Reconciliation/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Problem.** Purchase orders, receiving records, and invoices disagree, and an audit has to show which of those exceptions are real problems and which are false alarms. This project audits a synthetic fire-retardant supply operation with 12 rules, then scores the findings against a hidden answer key so the accuracy is measured rather than assumed.

![Executive summary page of the Power BI report](portfolio/Executive_Summary.png)

## Check the result yourself

Python 3.11+, standard library only:

```bash
python scoring/score_audit.py            # rescores the frozen audit against ground_truth/
python -m unittest discover -s tests -v  # also confirms the frozen file's hash and regenerates the answer key from its seed
```

Expected: 200 findings on 191 records; **96% precision and 84.4% recall** under lenient matching, 66% and 70% on exact records. CI runs the tests on every push.

## Ground truth, and why it is published

`ground_truth/` is the answer key: every error the generator injected (`ground_truth.csv`), the clean data before injection, and the generator's own verification report. It was **hidden while the audit rules were written**, so the rules could not be tuned to it (the folder was named `_answer_key/` and marked "do not open" until scoring). It is published now so anyone can rerun the scoring.

What can and cannot be shown:

- The audit was frozen before scoring. `data/raw/retardant_ops.audit_frozen.db` has SHA-256 `39412c58…f799f4`, recorded in [`docs/audit_provenance.md`](docs/audit_provenance.md) at the freeze, and a test checks it.
- The answer key is not hand-edited. `generator/build.py` rebuilds it byte for byte from a fixed seed, and a test checks that too.
- The blindness during rule-writing is **self-reported**, not provable: the project's history before publication is not in git.
- Who wrote each rule is labeled: 1 human-written, 1 AI-assisted, 10 AI-generated ([`docs/audit_provenance.md`](docs/audit_provenance.md)). Scoring the AI-generated rules against ground truth was the point of the exercise.

Any future rule changes should be scored against a **new seed** with its own hidden key, not against this one.

## Details

A synthetic audit portfolio project for a fictional agency buying and using fire retardant. The question is whether the agency ordered, received, billed, paid for, and used the same quantities at the right prices. The project combines SQLite audit checks, an Excel cross-check, Python data exports and scoring, and a seven-page Power BI report. Five report pages are intended for presentation; two working pages are hidden.

**Status:** Local Power BI Desktop report. The report was saved and its source refresh completed successfully on 2026-11-07. No public report or service refresh is claimed here.

## What the report shows

| Measure | Unfiltered result | Meaning |
|---|---:|---|
| Exceptions | 200 | Rule findings; 191 distinct records were flagged. |
| Records tested | 43,020 | Rule-level tests, so one record can be tested more than once. |
| Exception rate | 0.46% | Findings divided by rule-level tests. |
| Invoice-line match rate | 89.56% | 686 of 766 invoice lines matched under the report definition. |
| Inventory periods / flagged periods | 131 / 32 | Count-to-count periods and periods exceeding the configured tolerance. |
| Absolute inventory variance | 259.07K gal | Sum of absolute period variances; net variance is −153,492.88 gal. |
| Validated precision | 96.0% | 192 of 200 findings aligned with a seeded problem under lenient synthetic scoring. Strict record-level precision was 66.0%. |

The report also displays *estimated* exposure and overbill measures. They are triage indicators, not confirmed losses or savings. In particular, $56,082.32 of the $255,993.89 estimated overbill measure traces to agency receiving-record errors rather than vendor billing. The no-PO rule recorded no exposure dollars even though the answer key contains real synthetic impact. These are reasons to review the underlying records before taking action.

## Workflow and files

1. `data/raw/retardant_ops.audit_frozen.db` is the frozen synthetic audit snapshot.
2. `audit/` contains numbered SQL checks and finding-recording queries.
3. `scoring/` compares findings with the synthetic answer key. See [`docs/05_scoring_report.md`](docs/05_scoring_report.md) for strict and lenient definitions, false positives, misses, and attribution limits.
4. `tools/export_powerbi.py` exports the Power BI fact and dimension CSVs plus `data/powerbi/_expected_values.csv` for independent KPI checks.
5. `tools/export_powerbi_workbook.py` packages the CSVs as `data/powerbi/ThreeWayMatch_import.xlsx`.
6. `powerbi/ThreeWayMatch.pbix` is the local report. Its page design and measure definitions are documented in [`docs/06_powerbi_spec.md`](docs/06_powerbi_spec.md).

To reproduce the data export, run `python tools/export_powerbi.py` from the project root. To build a new import workbook at a separate path, run `python tools/export_powerbi_workbook.py --output <path>`. See the script help before replacing the existing workbook. Open the PBIX in Power BI Desktop, point its data source at the local import workbook if necessary, and refresh. The resolution log starts empty; the report correctly shows zero resolved exceptions until a reviewed resolution is recorded.

## Method and limitations

- This is a controlled **synthetic** exercise, not an audit of a real organization. Its error mix, precision, and recall cannot be generalized to production data.
- One rule was human-written, one AI-assisted, and ten AI-generated. SQL authorship and review status are documented in [`docs/audit_provenance.md`](docs/audit_provenance.md); some AI authorship entries still need the project owner's confirmation.
- The same AI system helped generate the dataset and score the audit. The blind-audit boundary is partly self-reported, not independently proven.
- The 96.0% headline is lenient precision against seeded labels. Strict record-level precision is 66.0%; lenient and strict recall are 84.4% and 70.0%, respectively. See the scoring report before quoting these measures.
- All flagged records require human review. Neither a flag nor a dollar estimate establishes fraud, a recoverable loss, or realized savings.

## Portfolio presentation

Show the Executive Summary first, followed by Exception Drill-down, Inventory Reconciliation, Data Quality, and Audit Validation. Include the synthetic-data and human-review caveats when sharing screenshots or a PDF. This repository contains the editable local PBIX and its data source; a public interactive link has not been verified.
