from __future__ import annotations

from functools import lru_cache

from src.graph_settings import settings
from src.llm import build_openai_embeddings


def get_active_embedding_info() -> dict[str, object]:
    """Return validated metadata for the active embedding provider/model/dimensions."""
    return settings.validate_embedding_config()


@lru_cache(maxsize=4)
def _build_embeddings(
    provider: str,
    model_name: str,
    device: str,
    dimensions: int,
    batch_size: int,
):
    if provider == "openai":
        return build_openai_embeddings(model=model_name, dimensions=dimensions)

    try:
        from langchain_huggingface import HuggingFaceEmbeddings
    except ImportError as error:
        raise RuntimeError(
            "Install the embedding dependencies with "
            "`uv sync --extra embeddings`."
        ) from error

    return HuggingFaceEmbeddings(
        model_name=model_name,
        model_kwargs={"device": device},
        encode_kwargs={"normalize_embeddings": True, "batch_size": batch_size},
    )


def get_embeddings():
    """Return the configured embedding model (defaults to local MiniLM 384-dim)."""
    info = get_active_embedding_info()
    return _build_embeddings(
        str(info["provider"]),
        str(info["model"]),
        settings.embedding_device,
        int(info["dimensions"]),
        settings.embedding_batch_size,
    )
