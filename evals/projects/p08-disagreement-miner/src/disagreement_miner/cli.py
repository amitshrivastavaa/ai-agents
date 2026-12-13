"""Command-line entry point for Project 08.

Sub-commands are added as the project is implemented; the scaffold only
reports project metadata so the entry point is wired end to end.
"""

from __future__ import annotations

import argparse
import json
import sys

from disagreement_miner import PROJECT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="disagreement-miner", description=PROJECT.title)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="print project metadata as JSON")
    args = parser.parse_args(argv)
    if args.command == "info":
        json.dump(PROJECT.model_dump(mode="json"), sys.stdout, indent=2)
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
