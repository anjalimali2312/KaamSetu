"""Quotation PDF generation (ReportLab)."""
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def build_quotation_pdf(quotation: dict, entrepreneur: dict, job: dict) -> bytes:
    body = quotation["body"]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=20 * mm, bottomMargin=20 * mm, title=f"Quotation {quotation['id']}")
    styles = getSampleStyleSheet()
    story = [
        Paragraph(f"Quotation #{quotation['id']}", styles["Title"]),
        Paragraph(f"<b>From:</b> {entrepreneur['name']} ({entrepreneur['trade']}), {entrepreneur.get('district', '')}",
                  styles["Normal"]),
        Paragraph(f"<b>For:</b> {job['card'].get('title', '')}", styles["Normal"]),
        Spacer(1, 8 * mm),
        Paragraph(body.get("intro_message", ""), styles["Normal"]),
        Spacer(1, 6 * mm),
    ]
    rows = [["Description", "Qty", "Unit", "Unit price (Rs)", "Amount (Rs)"]]
    for it in body.get("items", []):
        rows.append([it.get("description", ""), it.get("qty", ""), it.get("unit", ""),
                     f"{it.get('unit_price', 0):,.0f}", f"{it.get('amount', 0):,.0f}"])
    rows.append(["", "", "", "Total", f"{body.get('total', 0):,.0f}"])
    table = Table(rows, colWidths=[75 * mm, 15 * mm, 18 * mm, 32 * mm, 30 * mm])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F6F5C")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -2), 0.4, colors.grey),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story += [table, Spacer(1, 6 * mm),
              Paragraph(f"<b>Payment terms:</b> {body.get('payment_terms', '')}", styles["Normal"]),
              Paragraph(f"<b>Advance:</b> {body.get('advance_pct', 0)}%", styles["Normal"]),
              Paragraph(f"<b>Valid for:</b> {body.get('validity_days', 15)} days", styles["Normal"])]
    doc.build(story)
    return buf.getvalue()
