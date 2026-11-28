# Audit provenance log

Who wrote each audit file. Keep this honest; it goes into the README ("Method and limitations") and the scoring report in Instruction 5, where precision and recall are reported **separately for human-written and AI-assisted checks**.

Status: DRAFT, updated 2026-10-14. Nick to confirm or correct every row marked *confirm*.

| File | Check | Written by | Evidence | Reviewed / quizzed by Claude |
|---|---|---|---|---|
| `01_received_without_po.sql` | Receipt with no PO | Nick | Built step by step in-session; `WHERE WHERE` typo fixed; quiz answered | Yes, quiz passed |
| `01b_record_exceptions.sql` | Record 01 findings | Nick (insert logic), file saved by Claude verbatim | Insert pasted in chat | Yes |
| `02_duplicate_invoices.sql` Step A, Step B | Duplicate invoices, exact and normalized number | Nick | Pasted in chat, matches file | Yes |
| `02_duplicate_invoices.sql` Step C | Duplicate invoices, same bill | **AI-assisted** *(confirm)* | Nick: "I had help on the last one" | Closed-book quiz answered correctly |
| `02b_record_exceptions.sql` | Record 02 findings | **AI-generated** *(confirm)* | Created 20:49, minutes after the prior file | Read; tested on a DB copy 2026-10-14; run (idempotent) |
| `03_billed_gt_received.sql` | Billed > received | **AI-generated** *(confirm)* | Created 20:56; revised 2026-10-14 to start from invoice lines (26 -> 28 candidates) | Reviewed 2026-10-13; revision count verified |
| `06_price_vs_contract.sql` | Price vs. contract | **AI-generated** *(confirm)* | Created 20:56 | Reviewed 2026-10-13 |
| `11_running_balance.sql` | Running balance | **AI-generated** *(confirm)* | Created 20:57; revised 2026-10-14 (10 episodes + 5 status-review rows = 15) | Reviewed 2026-10-13; revision count verified |
| `12_monthly_roll_forward.sql` | Monthly roll-forward | **AI-generated** *(confirm)* | Created 20:55; revised 2026-10-14 (adds status-only review periods) | Reviewed 2026-10-13; revision counts verified 2026-10-14 |
| `03a_billed_gt_received_initial.sql` | First draft of 03, kept for the interview story | AI-generated | Preserved by helper | Counts verified (26) |
| `06a_price_coverage.sql` | Accounts for every scoped invoice line | AI-generated *(confirm)* | Created 2026-10-14 | Counts verified (764 evaluated + 2 excluded = 766) |
| `04_units_mismatch.sql`, `05_off_by_digit.sql`, `07_date_order.sql`, `08_manifests.sql`, `09_orphaned_loads.sql`, `10_bad_status.sql` | Six remaining read-only checks | AI-generated *(confirm)* | Created 2026-10-14 from audit brief and raw DB; no sealed files | Read-only counts verified; not yet human-explained |
| `03b`–`12b_record_exceptions.sql` | Record candidate findings at source-record grain | AI-generated mechanically from corresponding checks *(confirm)* | Built with `tools/build_record_scripts.py`; tested in memory before live insert | All ten ran; live exception count 200, no duplicate keys; rerun in memory inserted zero |
| `04_excel_audit_workbook_guide.md` | Independent Excel rebuild plan | AI-generated *(confirm)* | Uses only raw CSV structure and SQL controls | Guide written; only check 01 workbook exists so far |
| `excel/01_received_without_po.xlsx` | Excel check 01 | AI-generated *(confirm)* | Four raw CSV sheets, formula-based Audit sheet, independently CSV-derived Findings sheet | CSV findings match SQL IDs 11/11; Excel formula recalculation not observed on this host |

## Blind-audit integrity

Open question for Nick: **did any other tool or person that helped read `ground_truth/` or `generator/` before scoring?** File modified-times cannot show reads. This helper has not opened either during these audit turns, but that does not verify other helpers' histories. Scoring will note the boundary as self-reported where independent verification is unavailable.

## Why this is documented

Instruction 9 of the project is "use an LLM to draft work, then validate it independently." An AI-generated audit scored against ground truth is that exercise. Mixing it with human-written work without labels would make both claims worthless.

## Gate record

- 2026-10-14 16:03: Nick declared Instruction 4 complete (option A). The Excel check was **not** built by Nick; the helper's workbook stands as the AI-generated cross-check.
- Frozen audit database: `data/raw/retardant_ops.audit_frozen.db`, SHA-256 `39412c58071cdf98c782a123c7d84ad633fe75131e5c4d769d0c565c9ef799f4`, 200 exceptions, 12 rules. Scoring runs on this file only.
- The answer key was first opened by Claude at this point, after the freeze.
