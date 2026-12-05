"""Extracción de texto y selección de ficheros del RAG."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agent.rag import extract, sources


def test_text_formats(tmp_path: Path):
    p = tmp_path / "n.md"
    p.write_text("# Hola\nmundo")
    assert "mundo" in extract.extract_text(p)


def test_docx(tmp_path: Path):
    import docx

    d = docx.Document()
    d.add_paragraph("Párrafo de prueba")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "celda1", "celda2"
    p = tmp_path / "w.docx"
    d.save(p)
    text = extract.extract_text(p)
    assert "Párrafo de prueba" in text and "celda1\tcelda2" in text


def test_xlsx(tmp_path: Path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Gastos"
    ws.append(["concepto", "importe"])
    ws.append(["luz", 42])
    p = tmp_path / "e.xlsx"
    wb.save(p)
    text = extract.extract_text(p)
    assert "[Hoja: Gastos]" in text and "luz\t42" in text


def test_pptx(tmp_path: Path):
    from pptx import Presentation

    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Título de diapositiva"
    p = tmp_path / "p.pptx"
    prs.save(p)
    assert "Título de diapositiva" in extract.extract_text(p)


def test_pdf_without_text_is_empty(tmp_path: Path):
    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    p = tmp_path / "vacio.pdf"
    with p.open("wb") as fh:
        w.write(fh)
    assert extract.extract_text(p) == ""


def test_unsupported_extension(tmp_path: Path):
    p = tmp_path / "x.jpg"
    p.write_bytes(b"")
    assert not extract.is_supported(p)
    with pytest.raises(extract.UnsupportedFormatError):
        extract.extract_text(p)


def test_legacy_format_without_libreoffice(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    p = tmp_path / "viejo.doc"
    p.write_bytes(b"x")
    with pytest.raises(extract.UnsupportedFormatError, match="LibreOffice"):
        extract.extract_text(p)


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice no instalado")
def test_odt_via_libreoffice(tmp_path: Path):
    import subprocess

    src = tmp_path / "doc.txt"
    src.write_text("Texto en ODT")
    profile = (tmp_path / "prof").as_uri()
    subprocess.run(["soffice", f"-env:UserInstallation={profile}", "--headless", "--convert-to", "odt",
                    "--outdir", str(tmp_path), str(src)], check=True, capture_output=True, timeout=120)
    assert "Texto en ODT" in extract.extract_text(tmp_path / "doc.odt")


def test_iter_source_files_filters(tmp_path: Path):
    root = tmp_path / "docs"
    (root / ".sync").mkdir(parents=True)
    (root / "node_modules").mkdir()
    (root / "ok.pdf").write_bytes(b"%PDF")
    (root / ".sync" / "x.txt").write_text("x")
    (root / "node_modules" / "y.md").write_text("y")
    (root / "~$bloqueo.docx").write_bytes(b"")
    (root / "nota (conflicted copy 2024).md").write_text("z")
    (root / "grande.txt").write_bytes(b"0" * (2 * 1024 * 1024))
    (root / "enlace.md").symlink_to(root / "ok.pdf")
    cfg = sources.SourcesConfig(max_file_mb=1)
    assert [p.name for p in sources.iter_source_files(root, cfg)] == ["ok.pdf"]


def test_sources_file_is_private(private_dir: Path, tmp_path: Path):
    d = tmp_path / "carpeta"
    d.mkdir()
    root, added = sources.add_source(d)
    assert added and sources.add_source(d) == (root, False)
    assert oct(sources.sources_path().stat().st_mode & 0o777) == "0o600"
    assert sources.load_sources().sources == [root]
    assert sources.remove_source(d) == (root, True)
    assert sources.load_sources().sources == []


def test_add_source_rejects_non_directory(private_dir: Path, tmp_path: Path):
    with pytest.raises(NotADirectoryError):
        sources.add_source(tmp_path / "no-existe")


def test_xls_that_is_really_html(tmp_path: Path):
    p = tmp_path / "informe.xls"
    p.write_text("<html><body><table><tr><th>mes</th><th>horas</th></tr>"
                 "<tr><td>nov</td><td>160</td></tr></table></body></html>", encoding="cp1252")
    text = extract.extract_text(p)
    assert "mes\thoras" in text and "nov\t160" in text


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice no instalado")
def test_xls_that_is_really_xml_spreadsheet_2003(tmp_path: Path):
    p = tmp_path / "consultas.xls"
    p.write_text(
        '<?xml version="1.0"?>\n<?mso-application progid="Excel.Sheet"?>\n'
        '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
        'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">'
        '<Worksheet ss:Name="Datos"><Table><Row><Cell><Data ss:Type="String">consulta</Data></Cell>'
        '<Cell><Data ss:Type="Number">42</Data></Cell></Row></Table></Worksheet></Workbook>')
    text = extract.extract_text(p)
    assert "consulta" in text and "42" in text


@pytest.mark.skipif(not shutil.which("pdftotext") or not shutil.which("soffice"), reason="faltan poppler o LibreOffice")
def test_pdf_falls_back_to_pdftotext(tmp_path: Path, monkeypatch):
    import subprocess

    src = tmp_path / "t.txt"
    src.write_text("Texto que lee poppler")
    profile = (tmp_path / "prof").as_uri()
    subprocess.run(["soffice", f"-env:UserInstallation={profile}", "--headless", "--convert-to", "pdf",
                    "--outdir", str(tmp_path), str(src)], check=True, capture_output=True, timeout=120)

    def roto(path):
        raise ValueError("filtro no soportado")

    monkeypatch.setattr(extract, "_pdf_pypdf", roto)
    assert "Texto que lee poppler" in extract.extract_text(tmp_path / "t.pdf")


def test_pdf_error_without_poppler_is_reported(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(extract, "_pdf_pypdf", lambda p: (_ for _ in ()).throw(ValueError("roto")))
    monkeypatch.setattr(extract, "_pdf_poppler", lambda p: None)
    with pytest.raises(ValueError, match="roto"):
        extract.extract_text(tmp_path / "x.pdf")
