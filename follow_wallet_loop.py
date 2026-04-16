from __future__ import annotations

import argparse
from datetime import datetime
import os
from pathlib import Path
import time


def resolve_case_dir() -> Path:
    return Path(__file__).resolve().parent


def default_config_path() -> Path:
    return resolve_case_dir() / "strategy_config.json"


def default_scan_state_path() -> Path:
    return resolve_case_dir() / "reports" / ".scan_state.json"

from scan_market import run_scan


def now_label() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the root-equivalent GMGN EARLY[FOLLOW] scan in a loop."
    )
    parser.add_argument(
        "--config",
        default=str(default_config_path()),
        help="Strategy config path",
    )
    parser.add_argument("--interval", type=int, default=60, help="Seconds between scan cycles")
    parser.add_argument("--show-all", action="store_true", help="Print non-triggered candidates too")
    parser.add_argument(
        "--max-candidates",
        type=int,
        default=100,
        help="Maximum candidates to evaluate after dedupe",
    )
    args = parser.parse_args()

    interval = max(5, args.interval)
    scan_state_path = default_scan_state_path()
    scan_state_path.parent.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("SCAN_STATE_PATH", str(scan_state_path))
    while True:
        print(f"[{now_label()}] starting scan", flush=True)
        try:
            run_scan(args.config, show_all=args.show_all, max_candidates=args.max_candidates)
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            print(f"[{now_label()}] scan_error={exc}", flush=True)
        print(f"[{now_label()}] sleeping {interval}s", flush=True)
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main())
