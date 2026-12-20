"""Centralized OpenAI configuration, client factory, retry, and response-safety helpers.

All OpenAI chat and embedding clients in the repository must be built here so
timeouts, retries, TLS handling, safe logging, and refusal/truncation checks
are applied consistently with zero duplicated client logic.
"""
from __future__ import annotations

import logging
import random
import time
from typing import Any, Callable, TypeVar

from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    RateLimitError,
)

from src.graph_settings import settings

logger = logging.getLogger(__name__)
T = TypeVar("T")

_TRANSIENT_OPENAI_ERRORS = (
    RateLimitError,
    APITimeoutError,
    APIConnectionError,
    InternalServerError,
)
_SSL_READY = False


class ModelRefusalError(RuntimeError):
    """Raised when an LLM refuses to fulfill a request."""


class IncompleteResponseError(RuntimeError):
    """Raised when an LLM response is truncated before completion."""


def ensure_os_trust_store() -> None:
    """Inject the OS root CA store once so TLS works behind enterprise CAs."""
    global _SSL_READY
    if _SSL_READY:
        return
    try:
        import truststore

        truststore.inject_into_ssl()
        _SSL_READY = True
    except ImportError:
        logger.debug("truststore not installed; using default SSL context")
    except Exception as exc:
        logger.debug("Unable to inject OS trust store: %s", type(exc).__name__)


def build_openai_chat_model(
    *,
    model: str | None = None,
    temperature: float = 0.0,
    timeout: float | None = None,
    max_retries: int | None = None,
):
    """Construct a centrally configured LangChain ChatOpenAI client."""
    ensure_os_trust_store()
    if not settings.openai_api_key:
        raise ValueError("OPENAI_API_KEY is required for OpenAI operations.")
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model or settings.openai_model,
        temperature=temperature,
        api_key=settings.openai_api_key,
        timeout=timeout if timeout is not None else settings.openai_timeout_seconds,
        max_retries=max_retries if max_retries is not None else 0,
    )


def build_openai_embeddings(
    *,
    model: str | None = None,
    dimensions: int | None = None,
    timeout: float | None = None,
    max_retries: int | None = None,
):
    """Construct a centrally configured LangChain OpenAIEmbeddings client."""
    ensure_os_trust_store()
    if not settings.openai_api_key:
        raise ValueError("OPENAI_API_KEY is required for OpenAI embeddings.")
    from langchain_openai import OpenAIEmbeddings

    target_model = model or settings.openai_embedding_model
    target_dims = dimensions if dimensions is not None else settings.openai_embedding_dimensions
    return OpenAIEmbeddings(
        model=target_model,
        dimensions=target_dims,
        api_key=settings.openai_api_key,
        timeout=timeout if timeout is not None else settings.openai_timeout_seconds,
        max_retries=(
            max_retries if max_retries is not None else settings.openai_max_retries
        ),
    )


def invoke_with_retry(
    fn: Callable[[], T],
    *,
    operation: str,
    max_retries: int | None = None,
    base_delay: float | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> T:
    """Execute an LLM call with exponential backoff on transient OpenAI errors.

    Never logs API keys, prompts, or sensitive payment payloads.
    """
    retries = settings.openai_max_retries if max_retries is None else max_retries
    delay_base = (
        settings.openai_retry_base_delay_seconds if base_delay is None else base_delay
    )
    attempt = 0
    while True:
        started = time.perf_counter()
        try:
            result = fn()
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            logger.debug(
                "LLM operation succeeded: op=%s attempt=%d latency_ms=%.2f",
                operation,
                attempt + 1,
                elapsed_ms,
            )
            return result
        except _TRANSIENT_OPENAI_ERRORS as exc:
            attempt += 1
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            if attempt > retries:
                logger.warning(
                    "LLM operation exhausted retries: op=%s attempts=%d error=%s latency_ms=%.2f",
                    operation,
                    attempt,
                    type(exc).__name__,
                    elapsed_ms,
                )
                raise
            # Exponential backoff with bounded jitter
            sleep_seconds = delay_base * (2 ** (attempt - 1)) + random.uniform(0.0, 0.25)
            logger.warning(
                "Transient LLM error; retrying: op=%s attempt=%d/%d error=%s wait_s=%.2f",
                operation,
                attempt,
                retries,
                type(exc).__name__,
                sleep_seconds,
            )
            sleep_fn(sleep_seconds)


def extract_text_response(response: Any) -> str:
    """Safely extract text while catching model refusals and incomplete truncations."""
    metadata = getattr(response, "response_metadata", None) or {}
    additional = getattr(response, "additional_kwargs", None) or {}

    refusal = additional.get("refusal") or metadata.get("refusal")
    if refusal:
        raise ModelRefusalError("OpenAI refused to answer this request.")

    finish_reason = metadata.get("finish_reason")
    if finish_reason == "content_filter":
        raise ModelRefusalError("OpenAI response was blocked by content filtering.")
    if finish_reason == "length":
        raise IncompleteResponseError("OpenAI response was truncated before completion.")

    content = getattr(response, "content", response)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "refusal":
                raise ModelRefusalError("OpenAI refused to answer this request.")
            parts.append(part.get("text", str(part)) if isinstance(part, dict) else str(part))
        return "\n".join(parts)
    return str(content)
