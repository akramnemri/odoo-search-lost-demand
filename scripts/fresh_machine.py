"""Run the README's quick start exactly as written, on a machine that has nothing of the project (Task 11.1).

A code block is part of the test when the line above it is `<!-- fresh-machine: title -->`. Every command runs in
a new login shell, as in a new terminal. The first failure stops the test. Used by .github/workflows/fresh-machine.yml.

Usage: python3 scripts/fresh_machine.py [--list]
"""

import os
import re
import subprocess
import sys
import textwrap
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BLOCK = re.compile(
    r"^ *<!-- fresh-machine: (?P<title>[^\n]+?) -->\n *```bash\n(?P<code>.*?)^ *```$",
    re.MULTILINE | re.DOTALL,
)


def read_steps(readme: str) -> list[tuple[str, list[str]]]:
    """The title and the commands of every marked block, in the order of the page."""
    steps = []
    for match in BLOCK.finditer(readme):
        lines = textwrap.dedent(match["code"]).splitlines()
        steps.append((match["title"], [line for line in lines if line.strip()]))
    if len(steps) != readme.count("<!-- fresh-machine:"):
        raise ValueError("a fresh-machine mark is not followed by a bash block")
    return steps


def run(steps: list[tuple[str, list[str]]]) -> tuple[list[str], bool]:
    """Run the commands; return the rows of the report and whether all of them passed."""
    rows, passed = [], True
    for title, commands in steps:
        for command in commands:
            print(f"\n### {title}: {command}", flush=True)
            start = time.monotonic()
            code = subprocess.run(["bash", "-lc", command], cwd=ROOT, check=False).returncode
            seconds = time.monotonic() - start
            passed = code == 0
            result = "passed" if passed else f"**failed** (exit code {code})"
            shown = command.replace("|", "\\|")
            rows.append(f"| {title} | `{shown}` | {seconds:.0f} s | {result} |")
            if not passed:
                return rows, False
    return rows, passed


def main(argv: list[str]) -> int:
    steps = read_steps((ROOT / "README.md").read_text(encoding="utf-8"))
    if argv == ["--list"]:
        for title, commands in steps:
            print(title, *commands, sep="\n  ")
        return 0
    rows, passed = run(steps)
    report = "\n".join(["| Step | Command | Time | Result |", "|---|---|---:|---|", *rows, ""])
    print("\n" + report)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as file:
            file.write(report)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
