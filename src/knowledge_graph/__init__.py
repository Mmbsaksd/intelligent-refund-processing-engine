from typing import TYPE_CHECKING

__all__ = ["KnowledgeGraphPipeline"]

if TYPE_CHECKING:
    from .pipeline import KnowledgeGraphPipeline


def __getattr__(name: str):
    if name == "KnowledgeGraphPipeline":
        from .pipeline import KnowledgeGraphPipeline

        return KnowledgeGraphPipeline
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
