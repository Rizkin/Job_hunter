"""Write a tiny valid PDF with text (tests only; the container has no LibreOffice Writer)."""

from __future__ import annotations

from pathlib import Path


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(path: Path, pages: list[list[str]]) -> Path:
    objs: list[bytes] = []
    kids = []
    n_pages = len(pages)
    font_id = 3 + 2 * n_pages
    for i, lines in enumerate(pages):
        page_id, content_id = 3 + 2 * i, 4 + 2 * i
        kids.append(f"{page_id} 0 R")
        stream = "BT /F1 10 Tf 50 780 Td 12 TL " + " ".join(
            f"({_esc(line)}) Tj T*" for line in lines) + " ET"
        objs.append((page_id, f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents"
                              f" {content_id} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>"))
        objs.append((content_id, f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"))
    objs.append((font_id, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"))
    objs.insert(0, (2, f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {n_pages} >>"))
    objs.insert(0, (1, "<< /Type /Catalog /Pages 2 0 R >>"))
    objs.sort()
    out = b"%PDF-1.4\n"
    offsets = {}
    for num, body in objs:
        offsets[num] = len(out)
        out += f"{num} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    total = max(offsets) + 1
    out += f"xref\n0 {total}\n0000000000 65535 f \n".encode()
    for num in range(1, total):
        out += f"{offsets[num]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {total} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(out)
    return path


def fake_to_pdf(docx_path: Path, *args, **kwargs) -> Path:
    """Stand-in for LibreOffice: a PDF containing the DOCX text."""
    from jobhunter.tailor.verify import docx_text

    text, _ = docx_text(docx_path)
    lines = [line for line in text.splitlines() if line.strip()]
    return make_pdf(docx_path.with_suffix(".pdf"), [lines])
