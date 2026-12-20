import logging

from langchain_core.rate_limiters import InMemoryRateLimiter
from openai import OpenAIError

from src.graph_settings import settings
from .schema import ChunkKnowledge

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You extract auditable banking refund knowledge from bank policy text.
Return only facts explicitly supported by the supplied text. Do not invent policy,
regulatory requirements, timelines, amounts, or relationships. Every entity and
relationship must include a short verbatim evidence excerpt from the text. Use the
provided entity and relationship types only. If a fact is ambiguous, omit it."""

GEMINI_REQUESTS_PER_SECOND = 14 / 60


class BankingKnowledgeExtractor:
    def __init__(self) -> None:
        self.primary_provider = settings.validate_llm_credentials()
        self.fallback_provider = (
            "gemini"
            if self.primary_provider == "openai" and settings.gemini_api_key
            else None
        )
        self.llm = self._build_llm(self.primary_provider)
        self.fallback_llm = None

    def extract(self, text: str) -> ChunkKnowledge:
        messages = [
            ("system", SYSTEM_PROMPT),
            ("human", f"Extract entities and relationships from this policy excerpt:\n\n{text}"),
        ]
        try:
            return self.llm.invoke(messages)
        except OpenAIError as error:
            if self.fallback_provider is None:
                raise
            logger.warning(
                "OpenAI extraction failed (%s); retrying this chunk with Gemini.",
                type(error).__name__,
            )
            if self.fallback_llm is None:
                self.fallback_llm = self._build_llm(self.fallback_provider)
            return self.fallback_llm.invoke(messages)

    @staticmethod
    def _build_llm(provider: str):
        if provider == "openai":
            from langchain_openai import ChatOpenAI

            model = ChatOpenAI(
                model=settings.openai_model,
                temperature=0,
                api_key=settings.openai_api_key,
            )
        else:
            try:
                from langchain_google_genai import ChatGoogleGenerativeAI
            except ImportError as error:
                raise RuntimeError(
                    "Install Gemini support with `uv sync --extra gemini`."
                ) from error

            model = ChatGoogleGenerativeAI(
                model=settings.gemini_model,
                temperature=0,
                google_api_key=settings.gemini_api_key,
                rate_limiter=InMemoryRateLimiter(
                    requests_per_second=GEMINI_REQUESTS_PER_SECOND,
                    check_every_n_seconds=0.1,
                    max_bucket_size=1,
                ),
            )
        return model.with_structured_output(ChunkKnowledge)
