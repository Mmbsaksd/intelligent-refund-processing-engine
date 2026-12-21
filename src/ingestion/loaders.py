"""Load PDF, DOCX and XLSX files into normalized page/sheet-level records."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import hashlib

import pymupdf
from docx import Document as DocxDocument
from openpyxl import load_workbook


@dataclass
class SourceRecord:
    text: str
    source_path: str
    source_name: str
    source_type: str
    locator: str
    content_hash: str
    document_id: str


def _record(
    text: str,
    path: Path,
    locator: str,
    document_id: str | None = None,
) -> SourceRecord | None:
    cleaned = "\n".join(line.rstrip() for line in text.splitlines()).strip()
    if not cleaned:
        return None
    return SourceRecord(
        text=cleaned,
        source_path=str(path.resolve()),
        source_name=path.name,
        source_type=path.suffix.lower().lstrip("."),
        locator=locator,
        content_hash=hashlib.sha256(cleaned.encode("utf-8")).hexdigest(),
        document_id=document_id or hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def load_pdf(path: Path) -> list[SourceRecord]:
    records: list[SourceRecord] = []
    document_id = hashlib.sha256(path.read_bytes()).hexdigest()
    with pymupdf.open(path) as pdf:
        for index, page in enumerate(pdf, start=1):
            item = _record(page.get_text("text"), path, f"page:{index}", document_id)
            if item:
                records.append(item)
    return records


def load_docx(path: Path) -> list[SourceRecord]:
    document_id = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        doc = DocxDocument(path)
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted DOCX file: {path.name}") from exc
    blocks: list[str] = []
    blocks.extend(p.text for p in doc.paragraphs if p.text.strip())
    for table_index, table in enumerate(doc.tables, start=1):
        blocks.append(f"[Table {table_index}]")
        for row in table.rows:
            blocks.append(" | ".join(cell.text.strip() for cell in row.cells))
    item = _record("\n".join(blocks), path, "document", document_id)
    return [item] if item else []


def load_xlsx(path: Path) -> list[SourceRecord]:
    document_id = hashlib.sha256(path.read_bytes()).hexdigest()
    workbook = load_workbook(path, read_only=True, data_only=True)
    records: list[SourceRecord] = []
    try:
        for sheet in workbook.worksheets:
            lines: list[str] = [f"Worksheet: {sheet.title}"]
            for row in sheet.iter_rows(values_only=True):
                values = ["" if value is None else str(value) for value in row]
                if any(value.strip() for value in values):
                    lines.append(" | ".join(values))
            item = _record(
                "\n".join(lines),
                path,
                f"sheet:{sheet.title}",
                document_id,
            )
            if item:
                records.append(item)
    finally:
        workbook.close()
    return records


def load_file(path: str | Path) -> list[SourceRecord]:
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Input file not found: {file_path}")
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        return load_pdf(file_path)
    if suffix == ".docx":
        return load_docx(file_path)
    if suffix in {".xlsx", ".xlsm"}:
        return load_xlsx(file_path)
    raise ValueError(f"Unsupported file type: {suffix}. Supported: PDF, DOCX, XLSX/XLSM")


def load_directory(directory: str | Path) -> list[SourceRecord]:
    root = Path(directory)
    if not root.exists():
        raise FileNotFoundError(f"Input directory not found: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"Input path is not a directory: {root}")
    supported = {".pdf", ".docx", ".xlsx", ".xlsm"}
    records: list[SourceRecord] = []
    for path in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in supported):
        records.extend(load_file(path))
    return records
