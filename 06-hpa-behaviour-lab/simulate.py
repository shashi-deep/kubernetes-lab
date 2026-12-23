"""Synthetic web traffic against a simulated HPA. Nothing here talks to a cluster."""

import math
import random
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from hpa import DOWN, UP, Autoscaler, Policy, Rules

SYNC = 15  # the default --horizontal-pod-autoscaler-sync-period
CAPACITY = 130  # requests per second one pod can serve before it starts to drop them
STARTUP = 40  # seconds from "create a pod" to "it takes traffic"
RATE_WINDOW = 60  # the metric is an average over the last minute, like rate(...[1m])


@dataclass
class Result:
    traffic: list[float]
    pods: list[int]
    dropped: float
    sent: float
    started: int
    turns: int

    @property
    def pod_minutes(self) -> float:
        return sum(self.pods) / 60


def noisy(seconds: int, seed: int = 7) -> list[float]:
    """Around 900 requests per second, with waves of a few minutes and noise on top."""
    rng = random.Random(seed)
    values, drift = [], 0.0
    for t in range(seconds):
        drift = 0.97 * drift + rng.gauss(0, 12)
        values.append(max(0.0, 900 + 250 * math.sin(2 * math.pi * t / 240) + drift))
    return values


def spike(seconds: int, seed: int = 7) -> list[float]:
    """300 requests per second, then 3000 within a minute, and back after ten minutes."""
    rng = random.Random(seed)
    values = []
    for t in range(seconds):
        rise, fall = min(1.0, max(0, t - 300) / 60), min(1.0, max(0, t - 960) / 60)
        values.append(300 + 2700 * (rise - fall) + rng.gauss(0, 10))
    return values


def run(traffic: list[float], make: Callable[[], Autoscaler], start: int) -> Result:
    scaler, wanted = make(), start
    ready_at = [0] * start  # when each running pod is ready to serve
    recent: deque[float] = deque(maxlen=RATE_WINDOW)
    pods, dropped, started, turns, direction = [], 0.0, 0, 0, 0
    for now, load in enumerate(traffic):
        recent.append(load)
        if now % SYNC == 0:
            before, wanted = wanted, scaler.sync(now, wanted, sum(recent) / len(recent))
            if wanted > before:
                ready_at += [now + STARTUP] * (wanted - before)
                started += wanted - before
            elif wanted < before:
                ready_at = sorted(ready_at)[:wanted]
            if wanted != before:
                turn = 1 if wanted > before else -1
                turns += turn == -direction
                direction = turn
        capacity = CAPACITY * sum(t <= now for t in ready_at)
        dropped += max(0.0, load - capacity)
        pods.append(wanted)
    return Result(traffic, pods, dropped, sum(traffic), started, turns)


def chart(values: list[float], width: int = 72, top: float | None = None) -> str:
    """One line of blocks, each the highest value in its slice of time."""
    blocks, size = " ▁▂▃▄▅▆▇█", len(values) / width
    top = top or max(values)
    peaks = [max(values[int(i * size) : int((i + 1) * size)]) for i in range(width)]
    return "".join(blocks[min(8, math.ceil(8 * peak / top))] for peak in peaks)


def report(label: str, result: Result) -> str:
    share = result.dropped / result.sent
    return (
        f"{label:<34}{share:>7.2%} dropped{result.started:>5} pods started"
        f"{result.turns:>4} turns{result.pod_minutes:>7.0f} pod minutes"
    )


# --- the setups the demo compares ----------------------------------------------------------

EVERY = (Policy("Percent", 100, 15),)


def scaler(target=100, low=2, up=UP, down=DOWN):
    return lambda: Autoscaler(target, low, 40, up, down)


FLAPPING = {
    "no scale-down window": scaler(down=Rules(EVERY, window=0)),
    "window 60 s": scaler(down=Rules(EVERY, window=60)),
    "window 300 s (the default)": scaler(),
}
SLOW = {
    "add 2 pods per minute": scaler(up=Rules((Policy("Pods", 2, 60),))),
    "default policies": scaler(),
    "default, target 70 instead of 100": scaler(target=70),
    "default, at least 12 pods": scaler(low=12),
}
