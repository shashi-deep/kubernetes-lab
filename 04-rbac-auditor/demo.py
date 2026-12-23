"""Audit the risky example and then the fixed one. No cluster needed.

python demo.py
"""

from pathlib import Path

from rbac_audit import Cluster, audit, read_objects, report

EXAMPLES = Path(__file__).resolve().parent / "examples"


def main() -> None:
    for name in ("risky.yaml", "fixed.yaml"):
        cluster = Cluster(read_objects([EXAMPLES / name]), {"alice": ["dev-team"]})
        print(f"\n=== {name}, where alice is in the group dev-team")
        print(report(audit(cluster), cluster))


if __name__ == "__main__":
    main()
