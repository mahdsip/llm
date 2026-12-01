"""Extracción de texto de documentos para el RAG.

Formatos modernos con librerías Python ligeras (pypdf, python-docx, openpyxl,
xlrd, python-pptx). Formatos antiguos o de LibreOffice (.doc, .odt, .rtf,
.ods, .odp, .ppt) se convierten antes con LibreOffice en modo headless, si
está instalado.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

TEXT_EXTS = {".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".log"}
NATIVE_EXTS = {".pdf", ".docx", ".xlsx", ".xlsm", ".xls", ".pptx"}
# extensión -> formato intermedio al que la convierte LibreOffice
SOFFICE_EXTS = {
    ".doc": "docx",
    ".odt": "docx",
    ".rtf": "docx",
    ".ods": "xlsx",
    ".odp": "pptx",
    ".ppt": "pptx",
}
SUPPORTED_EXTS = TEXT_EXTS | NATIVE_EXTS | set(SOFFICE_EXTS)

SOFFICE_TIMEOUT_S = 120

# pypdf avisa por cada fuente o estructura rara de un PDF; con miles de PDFs
# esos avisos llenan el registro sin aportar nada.
logging.getLogger("pypdf").setLevel(logging.ERROR)


class UnsupportedFormatError(ValueError):
    """La extensión no está soportada o falta la herramienta para leerla."""


def is_supported(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_EXTS


def extract_text(path: Path) -> str:
    """Devuelve el texto de *path*. Cadena vacía si el documento no tiene texto
    (por ejemplo, un PDF escaneado sin OCR)."""
    ext = path.suffix.lower()
    if ext in TEXT_EXTS:
        return path.read_text(encoding="utf-8", errors="replace")
    if ext == ".pdf":
        return _pdf(path)
    if ext == ".docx":
        return _docx(path)
    if ext in (".xlsx", ".xlsm"):
        return _xlsx(path)
    if ext == ".xls":
        return _xls(path)
    if ext == ".pptx":
        return _pptx(path)
    if ext in SOFFICE_EXTS:
        return _via_soffice(path, SOFFICE_EXTS[ext])
    raise UnsupportedFormatError(f"Formato no soportado: {ext}")


# ----------------------------------------------------------------- formatos

def _pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:  # PDF con contraseña real
            raise UnsupportedFormatError("PDF cifrado") from exc
    pages = []
    for i, page in enumerate(reader.pages, 1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(f"[Página {i}]\n{text}")
    return "\n\n".join(pages)


def _docx(path: Path) -> str:
    import docx

    d = docx.Document(str(path))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for table in d.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append("\t".join(cells))
    return "\n".join(parts)


def _rows_to_text(title: str, rows) -> str:
    lines = []
    for row in rows:
        cells = ["" if v is None else str(v) for v in row]
        if any(c.strip() for c in cells):
            lines.append("\t".join(cells).rstrip())
    return f"[Hoja: {title}]\n" + "\n".join(lines) if lines else ""


def _xlsx(path: Path) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(str(path), read_only=True, data_only=True)
    try:
        sheets = [_rows_to_text(ws.title, ws.iter_rows(values_only=True)) for ws in wb.worksheets]
    finally:
        wb.close()
    return "\n\n".join(s for s in sheets if s)


def _xls(path: Path) -> str:
    import xlrd

    book = xlrd.open_workbook(str(path))
    sheets = []
    for sh in book.sheets():
        rows = (sh.row_values(r) for r in range(sh.nrows))
        sheets.append(_rows_to_text(sh.name, rows))
    return "\n\n".join(s for s in sheets if s)


def _pptx(path: Path) -> str:
    from pptx import Presentation

    prs = Presentation(str(path))
    slides = []
    for i, slide in enumerate(prs.slides, 1):
        texts = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                texts.append(shape.text_frame.text.strip())
        if texts:
            slides.append(f"[Diapositiva {i}]\n" + "\n".join(texts))
    return "\n\n".join(slides)


def _via_soffice(path: Path, target: str) -> str:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise UnsupportedFormatError(f"Hace falta LibreOffice para leer {path.suffix}")
    with tempfile.TemporaryDirectory(prefix="myagent-soffice-") as tmp:
        tmpdir = Path(tmp)
        # Perfil propio: no choca con un LibreOffice abierto por el usuario.
        profile = (tmpdir / "profile").as_uri()
        subprocess.run(
            [soffice, f"-env:UserInstallation={profile}", "--headless", "--norestore",
             "--convert-to", target, "--outdir", str(tmpdir), str(path)],
            check=True, capture_output=True, timeout=SOFFICE_TIMEOUT_S,
        )
        out = tmpdir / f"{path.stem}.{target}"
        if not out.exists():
            raise UnsupportedFormatError(f"LibreOffice no pudo convertir {path.name}")
        return extract_text(out)
