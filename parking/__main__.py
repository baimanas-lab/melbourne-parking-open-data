from argparse import ArgumentParser, ArgumentTypeError
import json
import math
from pathlib import Path

from . import accessibility, availability, history


def positive_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ArgumentTypeError("provide a finite number greater than zero")
    return number


def positive_integer(value: str) -> int:
    number = int(value)
    if number < 1:
        raise ArgumentTypeError("provide an integer greater than zero")
    return number


def main() -> None:
    parser = ArgumentParser(description="Build auditable open-data parking analyses for Melbourne.")
    sub = parser.add_subparsers(dest="pipeline", required=True)

    live = sub.add_parser("availability", help="Scope the accessible layer and assess sensor evidence")
    live.add_argument("--accessible", type=Path, required=True)
    live.add_argument("--boundaries", type=Path, required=True)
    live.add_argument("--sensors", type=Path, required=True)
    live.add_argument("--as-of", required=True)
    live.add_argument("--area", default="Melbourne (CBD)")
    live.add_argument("--radius-m", type=positive_number, default=4)
    live.add_argument("--freshness-minutes", type=positive_number, default=10)
    live.add_argument("--output", type=Path, required=True)
    live.set_defaults(handler=availability.run)

    access = sub.add_parser("accessibility", help="Link buildings and footpath context to parking")
    access.add_argument("--inventory", type=Path, required=True)
    access.add_argument("--buildings", type=Path, required=True)
    access.add_argument("--footpaths", type=Path, required=True)
    access.add_argument("--area", default="Melbourne (CBD)")
    access.add_argument("--building-radius-m", type=positive_number, default=200)
    access.add_argument("--footpath-radius-m", type=positive_number, default=20)
    access.add_argument("--output-dir", type=Path, required=True)
    access.set_defaults(handler=accessibility.run)

    past = sub.add_parser("history", help="Reconcile street segments and count historical parking events")
    past.add_argument("--inventory", type=Path, required=True)
    past.add_argument("--bay-reference", type=Path, required=True)
    past.add_argument("--archive", type=Path, required=True)
    past.add_argument("--segment-radius-m", type=positive_number, default=12)
    past.add_argument("--batch-rows", type=positive_integer, default=100000)
    past.add_argument("--max-rows", type=positive_integer, help="Use only the first N archive rows for a smoke run")
    past.add_argument("--timestamp-format", default=history.ARCHIVE_FORMAT)
    past.add_argument("--output-dir", type=Path, required=True)
    past.set_defaults(handler=history.run)

    args = parser.parse_args()
    try:
        stats = args.handler(args)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"error: {exc}\n")
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
