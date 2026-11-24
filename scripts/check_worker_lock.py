"""Non-invasive check for whether a WealthPilot worker lock is currently held."""
import argparse
from pathlib import Path

from paper_trading.monitor_worker import _ProcessLock


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", required=True)
    args = parser.parse_args()
    lock = _ProcessLock(Path(args.path))
    try:
        lock.__enter__()
    except RuntimeError:
        print(f"HELD: {args.path}", flush=True)
        return 2
    else:
        lock.__exit__(None, None, None)
        print(f"FREE: {args.path}", flush=True)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
