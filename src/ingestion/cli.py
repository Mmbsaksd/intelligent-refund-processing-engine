from __future__ import annotations

import argparse
import json
from pathlib import Path

from .pipeline import IngestionPipeline


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Load PDF, DOCX, XLSX, or XLSM policies into Neo4j."
    )
    parser.add_argument(
        "path",
        nargs="?",
        default="data/policies",
        help="A supported document or directory (default: data/policies)",
    )
    args = parser.parse_args(argv)
    path = Path(args.path)
    if not path.exists():
        parser.error(f"path does not exist: {path}")

    pipeline = IngestionPipeline()
    try:
        result = (
            pipeline.ingest_directory(path)
            if path.is_dir()
            else pipeline.ingest_file(path)
        )
    finally:
        pipeline.close()

    print(json.dumps(result, indent=2))
