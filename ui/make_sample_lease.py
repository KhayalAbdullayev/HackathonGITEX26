"""Generate the mock Ejari demo documents for one citizen.

Writes, from one set of contract terms so they always agree:
  ui/samples/lease-contract-<name>.pdf     signed tenancy contract (upload it in the UI)
  ui/samples/national-id-<name>.pdf        matching, valid national ID
  AgentCoreProject/knowledge/<citizen>/tenancy-contract.md   the contract text the agent answers from

All terms are fictional sample data for the demo, not legal advice. Only the name matches the
seeded citizen. Key fields are "Label: value" lines so Textract FORMS reads them as key-value pairs.

Usage: python make_sample_lease.py "<name>" <citizen_id>
"""

import sys
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent


def add_months(d: date, months: int) -> date:
    month = d.month - 1 + months
    return d.replace(year=d.year + month // 12, month=month % 12 + 1)


def contract_terms(tenant: str) -> dict:
    start = date.today() - timedelta(days=14)  # Dated within 3 months, as proof of address requires
    end = add_months(start, 12) - timedelta(days=1)
    rent = 95_000
    cheques = [(f"00041{i + 1}", add_months(start, 3 * i), rent // 4) for i in range(4)]
    return {
        "number": "TC-2026-048213",
        "tenant": tenant,
        "landlord": "Al Noor Properties LLC",
        "address": "Apartment 1204, Marina Heights Tower, Dubai Marina, Dubai",
        "start": start,
        "end": end,
        "rent": rent,
        "cheques": cheques,
        "deposit": rent * 5 // 100,
        "early_penalty": rent * 2 // 12,
        "dewa": "684512397",
    }


def clauses(t: dict) -> list[tuple[str, str]]:
    cheque_list = "; ".join(f"cheque {n} for AED {a:,} dated {d.isoformat()}" for n, d, a in t["cheques"])
    renewal_notice = (t["end"] - timedelta(days=90)).isoformat()
    return [
        ("1. Term", f"The lease runs from {t['start'].isoformat()} to {t['end'].isoformat()} (12 months)."),
        ("2. Rent and payment", f"Annual rent is AED {t['rent']:,}, paid by 4 post-dated cheques drawn on "
                                f"Emirates NBD: {cheque_list}. A bounced cheque incurs a fee of AED 500."),
        ("3. Security deposit", f"AED {t['deposit']:,} (5% of annual rent), refunded within 30 days of handover, "
                                "less the cost of any damage beyond normal wear and tear."),
        ("4. Chiller and utilities", "Chiller (district cooling) charges are INCLUDED in the rent and paid by the "
                                     f"landlord. Electricity and water (DEWA premise {t['dewa']}) and internet are "
                                     "paid by the tenant."),
        ("5. Maintenance", "The tenant pays for minor repairs up to AED 500 each. The landlord pays for major "
                           "repairs and for the building's air-conditioning, plumbing, and electrical systems."),
        ("6. Parking", "One covered parking bay, B2-114, is included."),
        ("7. Use and subletting", "Residential use for the tenant's family only. Subletting and short-term "
                                  "rental are not allowed. Pets need the landlord's written consent."),
        ("8. Renewal", f"Either party must give written notice of any change to the terms, or of not renewing, "
                       f"at least 90 days before the end date, that is by {renewal_notice}. Any rent increase "
                       "follows the RERA rental index."),
        ("9. Early termination", f"The tenant may end the lease early with 60 days' written notice and a "
                                 f"penalty of two months' rent, AED {t['early_penalty']:,}. Cheques dated after "
                                 "the move-out date are returned once the penalty is paid."),
        ("10. Moving out", f"The tenant must vacate and return all keys and access cards by 12:00 on "
                           f"{t['end'].isoformat()}, after a joint inspection. The tenant must settle the final "
                           "DEWA bill and cancel the Ejari registration when moving out."),
        ("11. Ejari", "The tenant registers this contract with Ejari within 30 days of signing."),
    ]


def write_lease_pdf(path: Path, t: dict) -> None:
    pdf = canvas.Canvas(str(path), pagesize=A4)
    _, height = A4
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(50, height - 55, "Tenancy Contract (Sample)")
    pdf.setFont("Helvetica", 8)
    pdf.drawString(50, height - 68, "Mock document for the GovEase demo. Not a real or legal contract.")
    fields = [
        ("Contract Number", t["number"]), ("Contract Date", t["start"].isoformat()),
        ("Tenant Name", t["tenant"]), ("Landlord Name", t["landlord"]),
        ("Property Address", t["address"]), ("Property Type", "Residential Apartment"),
        ("Lease Start Date", t["start"].isoformat()), ("Lease End Date", t["end"].isoformat()),
        ("Annual Rent", f"AED {t['rent']:,}"), ("Number of Cheques", "4"),
        ("Security Deposit", f"AED {t['deposit']:,}"), ("Chiller", "Included in rent"),
        ("DEWA Premise Number", t["dewa"]),
    ]
    pdf.setFont("Helvetica", 10)
    y = height - 92
    for label, value in fields:
        pdf.drawString(50, y, f"{label}: {value}")
        y -= 15
    y -= 6
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(50, y, "Terms and conditions")
    y -= 13
    for title, text in clauses(t):
        pdf.setFont("Helvetica-Bold", 8)
        pdf.drawString(50, y, title)
        y -= 10
        pdf.setFont("Helvetica", 8)
        # Wrap the clause text to the page width
        line = ""
        for word in text.split():
            if pdf.stringWidth(line + " " + word, "Helvetica", 8) > 495:
                pdf.drawString(58, y, line)
                y -= 10
                line = word
            else:
                line = f"{line} {word}".strip()
        pdf.drawString(58, y, line)
        y -= 13
    pdf.setFont("Helvetica", 10)
    pdf.drawString(50, y - 6, f"Tenant Signature: Signed by {t['tenant']} on {t['start'].isoformat()}")
    pdf.drawString(50, y - 21, f"Landlord Signature: Signed by {t['landlord']} on {t['start'].isoformat()}")
    pdf.save()


def write_contract_markdown(path: Path, t: dict, citizen_id: str) -> None:
    lines = [
        f"# Tenancy contract {t['number']} for {t['tenant']} ({citizen_id})",
        "",
        "Sample contract for the GovEase demo. Not a real or legal contract.",
        "",
        "## Summary",
        f"- Tenant: {t['tenant']}",
        f"- Landlord: {t['landlord']}",
        f"- Property: {t['address']}",
        f"- Lease start: {t['start'].isoformat()}",
        f"- Lease end and move-out date: {t['end'].isoformat()}",
        f"- Annual rent: AED {t['rent']:,}, paid by 4 cheques",
        f"- Security deposit: AED {t['deposit']:,}",
        "- Chiller: included in rent",
        f"- DEWA premise number: {t['dewa']}",
        "",
        "## Cheque schedule",
        *[f"- Cheque {n}: AED {a:,} dated {d.isoformat()}" for n, d, a in t["cheques"]],
        "",
        "## Terms and conditions",
        *[f"### {title}\n{text}\n" for title, text in clauses(t)],
    ]
    path.write_text("\n".join(lines))


def write_id_pdf(path: Path, name: str) -> None:
    issued = date.today() - timedelta(days=400)
    pdf = canvas.Canvas(str(path), pagesize=A4)
    _, height = A4
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(72, height - 80, "National ID Card (Sample)")
    pdf.setFont("Helvetica", 9)
    pdf.drawString(72, height - 98, "Mock document for the GovEase demo. Not a real document.")
    pdf.setFont("Helvetica", 12)
    y = height - 140
    for label, value in [
        ("Full Name", name), ("ID Number", "784-1991-4827365-2"), ("Date of Birth", "1991-03-14"),
        ("Gender", "F"), ("Nationality", "United Arab Emirates"), ("Issue Date", issued.isoformat()),
        ("Expiry Date", (issued + timedelta(days=365 * 5)).isoformat()), ("Place of Issue", "Dubai"),
    ]:
        pdf.drawString(72, y, f"{label}: {value}")
        y -= 26
    pdf.save()


if __name__ == "__main__":
    name, citizen_id = sys.argv[1], sys.argv[2]
    slug = name.split()[0].lower()
    terms = contract_terms(name)
    samples = ROOT / "ui" / "samples"
    knowledge = ROOT / "AgentCoreProject" / "knowledge" / citizen_id
    samples.mkdir(parents=True, exist_ok=True)
    knowledge.mkdir(parents=True, exist_ok=True)
    write_lease_pdf(samples / f"lease-contract-{slug}.pdf", terms)
    write_id_pdf(samples / f"national-id-{slug}.pdf", name)
    write_contract_markdown(knowledge / "tenancy-contract.md", terms, citizen_id)
    print("written:", f"lease-contract-{slug}.pdf", f"national-id-{slug}.pdf", f"knowledge/{citizen_id}/tenancy-contract.md")
