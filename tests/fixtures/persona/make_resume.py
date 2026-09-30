"""Build the fake persona's base_resume.docx (the visual template) at test time."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor


def build_base_resume(path: Path) -> Path:
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Georgia"
    normal.font.size = Pt(10.5)
    h1 = doc.styles["Heading 1"]
    h1.font.name = "Georgia"
    h1.font.size = Pt(12)
    h1.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)

    name = doc.add_paragraph()
    name.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = name.add_run("Asha Testperson")
    run.bold = True
    run.font.size = Pt(18)
    contact = doc.add_paragraph(
        "Bangalore, Karnataka, India | asha.testperson@example.com | +91 90000 00000"
    )
    contact.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_heading("Summary", level=1)
    doc.add_paragraph("Old summary text that the tailor replaces.")
    doc.add_heading("Experience", level=1)
    role = doc.add_paragraph()
    r = role.add_run("Senior Analytics Engineer, Northwind Analytics | Mar 2021 - Present")
    r.bold = True
    doc.add_paragraph("Old bullet one", style="List Bullet")
    doc.add_paragraph("Old bullet two", style="List Bullet")
    doc.add_heading("Projects", level=1)
    proj = doc.add_paragraph()
    pr = proj.add_run("Old project")
    pr.bold = True
    doc.add_paragraph("Old project bullet", style="List Bullet")
    doc.add_heading("Skills", level=1)
    doc.add_paragraph("Languages: SQL, Python")
    doc.add_heading("Education", level=1)
    doc.add_paragraph("B.Tech, Computer Science, Example Institute of Technology, 2008 - 2012")
    doc.add_heading("Certifications", level=1)
    doc.add_paragraph("CFA Level II, CFA Institute, 2020")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path
