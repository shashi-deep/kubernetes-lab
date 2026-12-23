"""Lint the bad example and then the fixed one. No cluster needed.

python demo.py
"""

from pathlib import Path

from lint import lint, read, report

EXAMPLES = Path(__file__).resolve().parent / "examples"


def main() -> None:
    for name in ("bad.yaml", "good.yaml"):
        print(f"\n=== {name}")
        print(report(lint(read([str(EXAMPLES / name)]))))


if __name__ == "__main__":
    main()
