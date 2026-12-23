"""Two HPA problems and their fixes, in a simulation.

python demo.py
"""

import sys

from simulate import FLAPPING, SLOW, Result, chart, noisy, report, run, spike


def show(title: str, traffic: list[float], start: int, setups: dict) -> dict[str, Result]:
    results = {label: run(traffic, make, start) for label, make in setups.items()}
    top = max(max(result.pods) for result in results.values())
    print(f"\n=== {title}\n{'traffic':<10}{chart(traffic)}")
    for result in results.values():
        print(f"{'pods':<10}{chart(result.pods, top=top)}")
    print()
    for label, result in results.items():
        print(report(label, result))
    return results


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    print(
        "Simulated. Traffic is synthetic. Pod charts are in the same order as the lines below them."
    )
    show("Flapping: 30 minutes of uneven traffic", noisy(1800), 9, FLAPPING)
    show("Slow scale-up: 300 to 3000 requests per second in a minute", spike(1800), 3, SLOW)


if __name__ == "__main__":
    main()
