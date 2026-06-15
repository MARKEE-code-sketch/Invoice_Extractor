"""Command-line entrypoint for the invoice extractor.

Thin argument parsing over the backend: extract one image, or run eval over a folder.
No extraction logic lives here — it just calls the orchestrator / evaluator and prints.
"""

from __future__ import annotations

import argparse
import json

from .eval import evaluate, format_report
from .routing import extract_invoice


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="invoice-extract",
        description="Extract structured data from an invoice image (hybrid OCR + rules + Claude).",
    )
    parser.add_argument(
        "args",
        nargs="*",
        help="An invoice image to extract, or 'eval <folder>' to run the accuracy report.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)
    args = ns.args

    if args and args[0] == "eval":
        if len(args) < 2:
            parser.error("eval requires a folder: invoice-extract eval <folder>")
        print(format_report(evaluate(args[1])))
        return 0

    if not args:
        parser.print_help()
        return 0

    env = extract_invoice(args[0])
    print(
        json.dumps(
            {
                "invoice": env.invoice.model_dump(),
                "path_taken": env.path_taken,
                "score": env.score,
                "status": env.status,
                "metrics": env.metrics,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
