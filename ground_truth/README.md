# Ground truth (answer key)

This folder was named `_answer_key/` and marked "do not open" while the audit rules were
written. It is published so anyone can rerun the scoring:

    python scoring/score_audit.py

- `ground_truth.csv`: every injected error (ROOT), its downstream effects (SYMPTOM), and the
  look-alike traps that are not errors (TRAP)
- `injection_summary.csv`: realized counts against the target injection rates
- `row_changes.csv`: every row the injector changed
- `clean_baseline.db`: the data before injection
- `verify_report.txt`: the generator's proof that its log and the data agree

`generator/build.py` rebuilds these files byte for byte from a fixed seed. For new rule work, use a
new seed and keep its key hidden until the rules are frozen.
