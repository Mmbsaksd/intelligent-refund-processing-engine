from __future__ import annotations

import argparse
import json

from .hybrid_retriever import HybridRetriever


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Ask a refund question using the Neo4j policy graph."
    )
    parser.add_argument("query", help="Refund policy question")
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args(argv)

    retriever = HybridRetriever()
    try:
        result = retriever.answer(args.query, top_k=args.top_k)
    finally:
        retriever.close()

    print(json.dumps(result, indent=2, ensure_ascii=False))
