from __future__ import annotations

import logging
from typing import Any

from openai import OpenAIError

from src.graph_settings import settings

logger = logging.getLogger(__name__)


class RefundAnswerModel:
    def __init__(self) -> None:
        self.primary_provider = settings.validate_llm_credentials()
        self.fallback_provider = (
            "gemini"
            if self.primary_provider == "openai" and settings.gemini_api_key
            else None
        )
        self.primary_model = self._build_model(self.primary_provider)
        self.fallback_model: Any | None = None

    def invoke(self, messages: list[tuple[str, str]]) -> Any:
        try:
            return self.primary_model.invoke(messages)
        except OpenAIError as error:
            if self.fallback_provider is None:
                raise
            logger.warning(
                "OpenAI answer request failed (%s); retrying with Gemini.",
                type(error).__name__,
            )
            if self.fallback_model is None:
                self.fallback_model = self._build_model(self.fallback_provider)
            return self.fallback_model.invoke(messages)

    @staticmethod
    def _build_model(provider: str) -> Any:
        if provider == "openai":
            from langchain_openai import ChatOpenAI

            return ChatOpenAI(
                model=settings.openai_model,
                temperature=0,
                api_key=settings.openai_api_key,
            )

        try:
            from langchain_google_genai import ChatGoogleGenerativeAI
        except ImportError as error:
            raise RuntimeError(
                "Install Gemini support with `uv sync --extra gemini`."
            ) from error

        return ChatGoogleGenerativeAI(
            model=settings.gemini_model,
            google_api_key=settings.gemini_api_key,
        )
