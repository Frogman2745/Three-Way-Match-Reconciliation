# Power BI web build attempt — 2026-10-15

Status: **not built**. The account was signed in to Power BI in the Codex
in-app browser. No semantic model, report, or workspace item was created and
no local data was uploaded.

What was tried:

1. `Create` → CSV and `New item` → Semantic model → Excel both opened Power
   Query's file connector. Its `Upload file` option explicitly uploads through
   OneDrive for Business. Selecting it returned: "Your account does not have a
   sufficient license for OneDrive for Business to complete the requested
   action."
2. `My workspace` → `Import` → `From this computer` showed text mentioning
   `.pbix`, `.rdl`, or `.xlsx`, but the browser's actual file input accepted
   only `.pbix,.rdl`. No workbook was selected or uploaded through this route.
3. `Paste or manually enter data` remained on a `Loading ...` screen during
   inspection; no table was created.

Prepared local fallback: `data/powerbi/ThreeWayMatch_import.xlsx`, generated
from the 11 exported fictional CSV tables by
`tools/export_powerbi_workbook.py`. It has not been uploaded. It is an import
container, not a `.pbix` and not a validated Power BI report.

Next viable routes: install Power BI Desktop to build/save the `.pbix` from
`docs/06_powerbi_spec.md`, or resolve the OneDrive for Business license and
retry the service's file connector. Any eventual report must still be checked
against `data/powerbi/_expected_values.csv` and screenshots from Power BI.
