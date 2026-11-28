"""Clean the exported report's static navigation overlap for portfolio sharing.

The Power BI source is untouched. Re-run after exporting a new PDF from Desktop.
"""

from io import BytesIO
from pathlib import Path
import argparse

from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    reader = PdfReader(str(args.source))
    if len(reader.pages) != 5:
        raise ValueError(f"Expected five visible report pages; found {len(reader.pages)}")

    page = reader.pages[1]
    width = float(page.mediabox.width)
    height = float(page.mediabox.height)
    if not (1400 < width < 1550 and 800 < height < 900):
        raise ValueError(f"Unexpected page size: {width} x {height}")

    overlay = BytesIO()
    cv = canvas.Canvas(overlay, pagesize=(width, height))
    cv.setFillColorRGB(1, 1, 1)
    cv.rect(16, height - 51, 370, 40, stroke=0, fill=1)
    cv.setFillColorRGB(0.1, 0.1, 0.1)
    cv.setFont("Helvetica-Bold", 13)
    cv.drawString(29, height - 39, "Exceptions by Audit Family and Rule")
    cv.save()
    overlay.seek(0)
    page.merge_page(PdfReader(overlay).pages[0])

    writer = PdfWriter()
    for report_page in reader.pages:
        writer.add_page(report_page)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("wb") as file:
        writer.write(file)


if __name__ == "__main__":
    main()
