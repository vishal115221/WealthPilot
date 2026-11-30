"""Explicitly opt-in recurring market news collector."""
from __future__ import annotations
import argparse
from news_intelligence.service import run_worker


def main() -> None:
    parser = argparse.ArgumentParser(description="WealthPilot research-only news collector")
    parser.add_argument("--enable", action="store_true", help="Explicitly enable background news ingestion.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=300)
    args = parser.parse_args()
    if not args.enable:
        parser.error("News collector is OFF by default; pass --enable explicitly.")
    run_worker(interval_seconds=args.interval, once=args.once)


if __name__ == "__main__":
    main()
