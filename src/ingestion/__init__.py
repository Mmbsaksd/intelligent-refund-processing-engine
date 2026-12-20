from typing import TYPE_CHECKING

__all__ = ["IngestionPipeline"]

if TYPE_CHECKING:
    from .pipeline import IngestionPipeline


def __getattr__(name: str):
    if name == "IngestionPipeline":
        from .pipeline import IngestionPipeline

        return IngestionPipeline
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
