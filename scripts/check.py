"""Run the same non-mutating quality checks on Windows and Linux."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS = (
    ("ruff", "check", "."),
    ("ruff", "format", "--check", "."),
    ("mypy", "src", "scripts"),
    ("pre_commit", "validate-config"),
    ("pytest", "--cov=opinion_morality", "--cov-report=term-missing"),
)


def main() -> int:
    failures = []
    for module, *args in CHECKS:
        print(">", module, *args, flush=True)
        result = subprocess.run([sys.executable, "-m", module, *args], cwd=ROOT, check=False)
        if result.returncode:
            failures.append(module)
    if failures:
        print("Failed:", ", ".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
