"""Show a run plan, reserve a fresh layout or verify the original spreadsheets."""

import argparse
from pathlib import Path

from opinion_morality.workspace import initialize, plan, verify_sources

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify-raw", help="Validate XLSX inventory and SHA-256")
    for name in ("plan", "init"):
        command = commands.add_parser(name)
        command.add_argument("--event", required=True)
        command.add_argument("--run-id", required=True)
    args = parser.parse_args()
    try:
        if args.command == "verify-raw":
            verify_sources(ROOT)
            print("Raw workbook inventory and SHA-256 match.")
            return
        action = plan if args.command == "plan" else initialize
        for name, path in action(ROOT, args.event, args.run_id).items():
            print(f"{name:16} {path.as_posix()}")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
