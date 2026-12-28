"""Get the text out of a PDF, Word, Excel or plain text file."""

import io
import zipfile

import docx
import openpyxl
import pypdf
from docx.table import Table


class UnreadableFile(Exception):
    """The file cannot be read as text. The message says why."""


def extract_text(data: bytes) -> str:
    # PDF text can hold broken characters that cannot be sent as JSON.
    return _read(data).encode("utf-8", "replace").decode()


def _read(data: bytes) -> str:
    """Pick a reader from the file's content, since names and types can be wrong."""
    try:
        if b"%PDF-" in data[:1024]:
            return _pdf(data)
        if data.startswith(b"PK\x03\x04"):
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
            if "word/document.xml" in names:
                return _word(data)
            if "xl/workbook.xml" in names:
                return _excel(data)
    except Exception as e:  # The parsers raise many types on damaged or locked files.
        raise UnreadableFile("The file is damaged or password-protected.") from e
    return _plain(data)


def _pdf(data: bytes) -> str:
    return "\n\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(data)).pages)


def _word(data: bytes) -> str:
    lines = []
    for block in docx.Document(io.BytesIO(data)).iter_inner_content():
        if isinstance(block, Table):
            lines += ["\t".join(cell.text for cell in row.cells) for row in block.rows]
        else:
            lines.append(block.text)
    return "\n".join(lines)


def _excel(data: bytes) -> str:
    lines = []
    for sheet in openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets:
        rows = [row for row in sheet.iter_rows(values_only=True) if any(v is not None for v in row)]
        if rows:
            lines.append(f"[Sheet: {sheet.title}]")
            lines += ["\t".join("" if v is None else str(v) for v in row) for row in rows]
    return "\n".join(lines)


def _plain(data: bytes) -> str:
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")  # Common for text saved on Windows.
    # Binary formats (images, old .doc and .xls) are full of control characters.
    if any(ord(c) < 32 and c not in "\t\n\r\f" for c in text):
        raise UnreadableFile("Only PDF, Word (.docx), Excel (.xlsx) and plain text files are supported.")
    return text
