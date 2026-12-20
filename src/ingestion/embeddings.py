from config.settings import settings


def get_embeddings():
    try:
        from langchain_huggingface import HuggingFaceEmbeddings
    except ImportError as error:
        raise RuntimeError(
            "Install the embedding dependencies with "
            "`uv sync --extra embeddings`."
        ) from error

    return HuggingFaceEmbeddings(
        model_name=settings.embedding_model,
        model_kwargs={
            "device": settings.embedding_device,
        },
        encode_kwargs={
            "normalize_embeddings": True,
            "batch_size": 32,
        },
    )