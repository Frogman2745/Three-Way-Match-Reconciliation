"""Create a compact, reviewable portfolio upload bundle."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "portfolio" / "ThreeWayMatch_portfolio_package.zip"
FILES = [
    "README.md",
    "portfolio/CASE_STUDY.md",
    "portfolio/UPLOAD_GUIDE.md",
    "portfolio/ThreeWayMatch_report.pdf",
    "portfolio/Executive_Summary.png",
    "powerbi/ThreeWayMatch.pbix",
    "data/powerbi/ThreeWayMatch_import.xlsx",
    "docs/05_scoring_report.md",
    "docs/audit_provenance.md",
    "docs/06_powerbi_spec.md",
]

with ZipFile(OUTPUT, "w", ZIP_DEFLATED) as archive:
    for name in FILES:
        path = ROOT / name
        if not path.is_file():
            raise FileNotFoundError(path)
        archive.write(path, name)

with ZipFile(OUTPUT) as archive:
    bad = archive.testzip()
    if bad:
        raise ValueError(f"Corrupt archive member: {bad}")
    print(f"Created {OUTPUT} with {len(archive.namelist())} files")
