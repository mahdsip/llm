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

# Súbelo cuando el extractor aprenda a leer algo que antes no podía: los ficheros
# que dieron error o salieron sin texto se reintentan en el siguiente sync.
EXTRACTOR_VERSION = 3

SOFFICE_TIMEOUT_S = 120

# pypdf avisa por cada fuente o estructura rara de un PDF; con miles de PDFs
# esos avisos llenan el registro sin aportar nada.
logging.getLogger("pypdf").setLevel(logging.ERROR)
log = logging.getLogger(__name__)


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
    """pypdf y, si falla o no saca texto, pdftotext (poppler), que lee algunos
    PDF que pypdf no entiende (filtros abreviados, streams mal cerrados...)."""
    try:
        text = _pdf_pypdf(path)
    except UnsupportedFormatError:
        raise
    except Exception as exc:
        alt = _pdf_poppler(path)
        if alt is None:
            raise
        log.info("pypdf no pudo con %s (%s); usado pdftotext", path.name, exc)
        return alt
    if not text.strip():
        return _pdf_poppler(path) or text
    return text


def _pdf_poppler(path: Path) -> str | None:
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-enc", "UTF-8", "-layout", str(path), "-"],
                           capture_output=True, timeout=SOFFICE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return None
    if r.returncode != 0:
        return None
    pages = [p.strip() for p in r.stdout.decode("utf-8", errors="replace").split("\f")]
    return "\n\n".join(f"[Página {i}]\n{t}" for i, t in enumerate(pages, 1) if t)


def _pdf_pypdf(path: Path) -> str:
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

    try:
        book = xlrd.open_workbook(str(path))
    except xlrd.XLRDError:
        # Muchas aplicaciones exportan con extensión .xls un HTML o un
        # "XML Spreadsheet 2003". xlrd solo lee el formato binario.
        head = path.read_bytes()[:2048].lstrip().lower()
        if head.startswith(b"<?xml") or b"urn:schemas-microsoft-com:office:spreadsheet" in head:
            return _via_soffice(path, "xlsx", infilter="MS Excel 2003 XML")
        if b"<html" in head or b"<table" in head:
            return _html_text(path)
        raise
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


def _html_text(path: Path) -> str:
    """Texto de un HTML (celdas separadas por tabuladores, filas por líneas)."""
    from html.parser import HTMLParser

    class _P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.out, self.skip = [], 0

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style"):
                self.skip += 1
            elif tag in ("td", "th"):
                self.out.append("\t")
            elif tag in ("tr", "br", "p", "div", "li"):
                self.out.append("\n")

        def handle_endtag(self, tag):
            if tag in ("script", "style") and self.skip:
                self.skip -= 1

        def handle_data(self, data):
            if not self.skip:
                self.out.append(data.strip())

    raw = path.read_bytes()
    text = None
    for enc in ("utf-8", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    p = _P()
    p.feed(text if text is not None else raw.decode("latin-1"))
    lines = ("".join(p.out)).splitlines()
    return "\n".join(line.strip("\t ") for line in lines if line.strip("\t "))


def _via_soffice(path: Path, target: str, infilter: str | None = None) -> str:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise UnsupportedFormatError(f"Hace falta LibreOffice para leer {path.suffix}")
    with tempfile.TemporaryDirectory(prefix="myagent-soffice-") as tmp:
        tmpdir = Path(tmp)
        # Perfil propio: no choca con un LibreOffice abierto por el usuario.
        profile = (tmpdir / "profile").as_uri()
        subprocess.run(
            [soffice, f"-env:UserInstallation={profile}", "--headless", "--norestore",
             *([f"--infilter={infilter}"] if infilter else []),
             "--convert-to", target, "--outdir", str(tmpdir), str(path)],
            check=True, capture_output=True, timeout=SOFFICE_TIMEOUT_S,
        )
        out = tmpdir / f"{path.stem}.{target.split(':')[0]}"
        if not out.exists():
            raise UnsupportedFormatError(f"LibreOffice no pudo convertir {path.name}")
        try:
            return extract_text(out)
        except Exception:
            if target != "docx":
                raise
            # python-docx no entiende algunas tablas del Word convertido: texto plano.
            return _via_soffice(path, "txt:Text (encoded):UTF8")
