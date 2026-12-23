"""Training jobs that each hold some of the GPUs and wait for the rest, with and without gangs.

python demo.py [ROUNDS]
"""

import sys

import gang


def main(rounds: int = 5) -> None:
    gpus = gang.setup()
    print(
        f"=== 1. Three jobs with 6 workers each, submitted together. The cluster has {gpus} GPUs."
    )
    print(f"{'':<18}{'rounds':>8}{'stuck':>8}{'all done':>11}{'time for all':>15}")
    example = None
    for title, use_gang in (("pod by pod", False), ("gang scheduling", True)):
        races = [gang.race(use_gang, gpus) for _ in range(rounds)]
        stuck, done = [r for r in races if r.stuck], [r for r in races if not r.held]
        times = [max(race.finished.values()) for race in done]
        span = f"{min(times):.0f} to {max(times):.0f} s" if times else "-"
        print(f"{title:<18}{rounds:>8}{len(stuck):>8}{len(done):>11}{span:>15}")
        example = example or next(iter(stuck), None)
    if example:
        print("\nThe first stuck round, 15 seconds after the last progress:")
        for name in example.finished:
            print(f"  {name:<6} finished")
        for name, held in example.held.items():
            print(f"  {name:<6} holds {held} GPUs and waits for {example.workers - held} more")

    print("\n=== 2. A gang of 6 arrives while one-GPU jobs keep the cluster full")
    for title, priority in (("same priority", ""), ("higher priority", gang.URGENT)):
        waited, small = gang.queue_behind_small_jobs(priority, gpus)
        start = f"has its GPUs after {waited:.0f} s" if waited else "has no GPU after 40 s"
        print(f"{title:<18}{start:<30}{small} small jobs finished meanwhile")


if __name__ == "__main__":
    main(*map(int, sys.argv[1:]))
