from __future__ import annotations
import hashlib

from langchain_text_splitters import RecursiveCharacterTextSplitter
from .loaders import SourceRecord


def chunk_records(records: list[SourceRecord], chunk_size: int = 900, chunk_overlap: int = 150) -> list[dict]:
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", " ", ""],
        add_start_index=True,
    )
    chunks: list[dict] = []
    for record in records:
        for index, part in enumerate(splitter.create_documents([record.text]), start=0):
            identity = (
                f"{record.document_id}:{record.locator}:"
                f"{record.content_hash}:{index}"
            )
            chunks.append({
                "chunk_id": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
                "text": part.page_content,
                "source_path": record.source_path,
                "source_name": record.source_name,
                "source_type": record.source_type,
                "locator": record.locator,
                "content_hash": record.content_hash,
                "document_id": record.document_id,
                "chunk_index": index,
                "start_index": part.metadata.get("start_index", 0),
            })
    return chunks
