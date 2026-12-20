from __future__ import annotations

import argparse
import json

from src.graph_settings import settings

from .pipeline import RetrievalPipeline


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Ask a refund question using the Neo4j policy graph."
    )
    parser.add_argument("query", help="Refund policy question")
    parser.add_argument(
        "--top-k",
        type=int,
        default=settings.retrieval_default_top_k,
    )
    args = parser.parse_args(argv)

    pipeline = RetrievalPipeline()
    try:
        result = pipeline.answer(args.query, top_k=args.top_k)
    finally:
        pipeline.close()

    print(json.dumps(result, indent=2, ensure_ascii=False))
