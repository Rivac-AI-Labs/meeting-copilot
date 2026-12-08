"""Turn an uploaded file into plain text.

Ordinary documents are read on this PC. Images and scanned PDFs have no text
layer, so those are read by Claude through the `ocr` callback.
"""

import base64
import io
import os
import subprocess
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
SCAN_PAGES_PER_REQUEST = 5
MAX_SCAN_PAGES = 60


def extract_text(name, data, ocr):
    suffix = Path(name).suffix.lower()
    reader = {
        ".pdf": lambda: _pdf(data, ocr),
        ".docx": lambda: _docx(data),
        ".doc": lambda: _word(data),
        ".pptx": lambda: _pptx(data),
        ".xlsx": lambda: _xlsx(data),
        ".xlsm": lambda: _xlsx(data),
        ".xls": lambda: _xls(data),
        ".rtf": lambda: _rtf(data),
        ".odt": lambda: _open_document(data),
        ".odp": lambda: _open_document(data),
        ".ods": lambda: _open_document(data),
        ".html": lambda: _html(data),
        ".htm": lambda: _html(data),
    }.get(suffix)
    try:
        if reader:
            text = reader()
        elif suffix in IMAGES:
            text = _image(data, ocr)
        else:
            text = _plain(data)
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"Could not read {name}: {e}") from e
    text = text.replace("\x00", "").strip()
    if not text:
        raise ValueError(f"No text found in {name}.")
    return text


def _plain(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data[:4096]:
        raise ValueError("This file type is not supported. Save it as PDF, Word or text.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _pdf(data, ocr):
    import pypdfium2 as pdfium
    from pypdfium2.raw import FPDF_PAGEOBJ_IMAGE

    pdf = pdfium.PdfDocument(data)
    try:
        pages = [page.get_textpage().get_text_range() for page in pdf]
        has_text = any(len(t.strip()) >= 25 for t in pages)
        # A scan is a page with hardly any text but a picture. Blank and title pages are not.
        scanned = [
            i for i, t in enumerate(pages)
            if len(t.strip()) < 25
            and (not (has_text or t.strip()) or any(True for _ in pdf[i].get_objects(filter=[FPDF_PAGEOBJ_IMAGE])))
        ]
        if len(scanned) > MAX_SCAN_PAGES:
            raise ValueError(f"{len(scanned)} scanned pages; the limit is {MAX_SCAN_PAGES}. Split the PDF.")
        batches = []
        for i in scanned:
            if batches and i == batches[-1][-1] + 1 and len(batches[-1]) < SCAN_PAGES_PER_REQUEST:
                batches[-1].append(i)
            else:
                batches.append([i])
        for batch in batches:
            try:
                text = ocr([_page_image(pdf[i]) for i in batch])
            except ValueError:
                if not has_text:
                    raise
                text = f"[Pages {batch[0] + 1}-{batch[-1] + 1}: scanned content could not be read]"
            pages[batch[0]] = text  # a batch's text is kept at its first page
            for i in batch[1:]:
                pages[i] = ""
        return "\n\n".join(p for p in pages if p.strip())
    finally:
        pdf.close()


def _page_image(page):
    width, height = page.get_size()
    image = page.render(scale=min(2.0, 1800 / max(width, height))).to_pil()
    return _image_block(image)


def _image_block(image):
    image = image.convert("RGB")
    image.thumbnail((1800, 1800))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(out.getvalue()).decode()}}


def _image(data, ocr):
    from PIL import Image

    return ocr([_image_block(Image.open(io.BytesIO(data)))])


def _docx(data):
    import docx
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = docx.Document(io.BytesIO(data))
    out = []
    for section in doc.sections:
        out += [p.text for p in section.header.paragraphs if p.text.strip()]
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            out.append(Paragraph(child, doc).text)
        elif child.tag == qn("w:tbl"):
            for row in Table(child, doc).rows:
                out.append(" | ".join(cell.text.strip() for cell in row.cells))
        else:  # content controls and the like
            out += ["".join(t.text or "" for t in p.iter(qn("w:t"))) for p in child.iter(qn("w:p"))]
    return "\n".join(out)


def _word(data):
    """Old .doc files: let the installed Microsoft Word read them, macros disabled."""
    script = (
        "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "$w=New-Object -ComObject Word.Application; try { $w.Visible=$false; $w.DisplayAlerts=0; "
        "$w.AutomationSecurity=3; $d=$w.Documents.Open($env:MC_DOC,$false,$true,$false); "
        "$d.Content.Text; $d.Close($false) } finally { $w.Quit() }"
    )
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "upload.doc")
        Path(path).write_bytes(data)
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, timeout=90, env={**os.environ, "MC_DOC": path},
        )
    if done.returncode:
        raise ValueError("Could not open this .doc file. Save it as .docx and upload again.")
    return done.stdout.decode("utf-8", errors="replace").replace("\r", "\n").replace("\x07", " | ")


def _pptx(data):
    from pptx import Presentation

    def shapes_text(shapes):
        for shape in shapes:
            if shape.shape_type == 6:  # group
                yield from shapes_text(shape.shapes)
            elif shape.has_text_frame:
                yield shape.text_frame.text
            elif shape.has_table:
                for row in shape.table.rows:
                    yield " | ".join(c.text for c in row.cells)

    out = []
    for number, slide in enumerate(Presentation(io.BytesIO(data)).slides, 1):
        out.append(f"[Slide {number}]")
        out += shapes_text(slide.shapes)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            out.append(slide.notes_slide.notes_text_frame.text)
    return "\n".join(t for t in out if t.strip())


def _rows(sheets):
    out = []
    for title, rows in sheets:
        out.append(f"[Sheet {title}]")
        for row in rows:
            cells = ["" if v is None else str(v) for v in row]
            if any(cells):
                out.append(" | ".join(cells).rstrip(" |"))
    return "\n".join(out)


def _xlsx(data):
    import openpyxl

    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    return _rows((s.title, s.iter_rows(values_only=True)) for s in book.worksheets)


def _xls(data):
    import xlrd

    book = xlrd.open_workbook(file_contents=data)
    return _rows((s.name, (s.row_values(i) for i in range(s.nrows))) for s in book.sheets())


def _rtf(data):
    from striprtf.striprtf import rtf_to_text

    return rtf_to_text(data.decode("latin-1"), errors="ignore")


def _open_document(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = ElementTree.fromstring(archive.read("content.xml"))
    text_ns = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    return "\n".join("".join(e.itertext()) for e in root.iter() if e.tag in (text_ns + "p", text_ns + "h"))


class _Visible(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        self.hidden += tag in ("script", "style")

    def handle_endtag(self, tag):
        self.hidden -= tag in ("script", "style") and self.hidden > 0

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.parts.append(data.strip())


def _html(data):
    parser = _Visible()
    parser.feed(_plain(data))
    return "\n".join(parser.parts)
