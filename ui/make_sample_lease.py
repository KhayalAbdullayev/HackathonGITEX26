"""Generate mock documents for the Ejari demo: a signed tenancy contract and a matching ID.

Fields are written as "Label: value" lines so Textract FORMS reads them as key-value pairs.
All values are fictional except the name, which matches seeded citizen CIT-01.

Usage: python make_sample_lease.py <output_dir> "<tenant name>"
"""

import sys
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


def _write(path: Path, title: str, fields: list[tuple[str, str]]) -> None:
    pdf = canvas.Canvas(str(path), pagesize=A4)
    _, height = A4
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(72, height - 80, title)
    pdf.setFont("Helvetica", 9)
    pdf.drawString(72, height - 98, "Mock document for the GovEase demo. Not a real document.")
    pdf.setFont("Helvetica", 12)
    y = height - 140
    for label, value in fields:
        pdf.drawString(72, y, f"{label}: {value}")
        y -= 26
    pdf.save()


def make_lease(path: Path, tenant: str) -> None:
    start = date.today() - timedelta(days=14)  # Dated within 3 months, as proof of address requires
    _write(path, "Tenancy Contract (Sample)", [
        ("Contract Number", "TC-2026-048213"),
        ("Contract Date", start.isoformat()),
        ("Tenant Name", tenant),
        ("Landlord Name", "Al Noor Properties LLC"),
        ("Property Address", "Apartment 1204, Marina Heights Tower, Dubai Marina, Dubai"),
        ("Property Type", "Residential Apartment"),
        ("Lease Start Date", start.isoformat()),
        ("Lease End Date", (start + timedelta(days=365)).isoformat()),
        ("Annual Rent", "AED 95,000"),
        ("DEWA Premise Number", "684512397"),
        # Filled in so the demo's happy path is not stopped by the unsigned-contract check
        ("Tenant Signature", f"Signed by {tenant} on {start.isoformat()}"),
        ("Landlord Signature", f"Signed by Al Noor Properties LLC on {start.isoformat()}"),
    ])


def make_id(path: Path, name: str) -> None:
    issued = date.today() - timedelta(days=400)
    _write(path, "National ID Card (Sample)", [
        ("Full Name", name),
        ("ID Number", "784-1991-4827365-2"),
        ("Date of Birth", "1991-03-14"),
        ("Gender", "F"),
        ("Nationality", "United Arab Emirates"),
        ("Issue Date", issued.isoformat()),
        ("Expiry Date", (issued + timedelta(days=365 * 5)).isoformat()),  # Valid for years to come
        ("Place of Issue", "Dubai"),
    ])


if __name__ == "__main__":
    out, name = Path(sys.argv[1]), sys.argv[2]
    out.mkdir(parents=True, exist_ok=True)
    slug = name.split()[0].lower()
    make_lease(out / f"lease-contract-{slug}.pdf", name)
    make_id(out / f"national-id-{slug}.pdf", name)
    print("written:", *sorted(p.name for p in out.glob(f"*-{slug}.pdf")))
