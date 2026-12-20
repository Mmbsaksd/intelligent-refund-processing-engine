from __future__ import annotations

from typing import Any

from .schemas import ContextResult


def format_source(index: int, source: dict[str, Any]) -> str:
    entities = ", ".join(
        f"{entity['name']} ({entity['entity_type']})"
        for entity in source.get("entities", [])
    )
    relations = "; ".join(
        f"{relation['source']} {relation['relation']} {relation['target']}"
        for relation in source.get("relations", [])
    )
    return (
        f"[S{index}] Source: {source.get('source_name') or 'Unknown'}; "
        f"location: {source.get('locator') or 'Unknown'}\n"
        f"Text: {source.get('text') or ''}\n"
        f"Entities: {entities or 'None'}\n"
        f"Graph relations: {relations or 'None'}"
    )


class ContextBuilder:
    def __init__(self, max_chars: int = 12000) -> None:
        self.max_chars = max_chars

    def build(self, sources: list[dict[str, Any]]) -> ContextResult:
        selected: list[dict[str, Any]] = []
        seen: set[str] = set()
        for source in sources:
            chunk_id = source.get("chunk_id")
            text = source.get("text")
            if not chunk_id or not isinstance(text, str) or not text.strip():
                continue
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            selected.append(source)

        parts: list[str] = []
        used = 0
        truncated = False
        for index, source in enumerate(selected, start=1):
            formatted = format_source(index, source)
            if used + len(formatted) > self.max_chars:
                truncated = True
                break
            parts.append(formatted)
            used += len(formatted)

        context_text = "\n\n".join(parts)
        return ContextResult(
            text=context_text,
            sources=selected[: len(parts)],
            truncated=truncated,
            sufficient=bool(context_text),
        )
