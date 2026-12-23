"""Count the requests that fail while a Deployment rolls, and while a node drains.

python demo.py            the rollout before and after the fix
python demo.py steps      the rollout again after each part of the fix
python demo.py drain      a node drain without and with a PodDisruptionBudget
"""

import sys

from rollout import STEPS, drain, line, rollout


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "short"
    if mode == "drain":
        print(line("drain, no budget", drain(budget=False)))
        print(line("drain, with budget", drain(budget=True)))
        return
    for step in STEPS if mode == "steps" else (STEPS[0], STEPS[-1]):
        print(line(f"rollout, {step}", rollout(step)))


if __name__ == "__main__":
    main()
