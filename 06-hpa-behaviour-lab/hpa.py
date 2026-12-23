"""The replica decision of the HorizontalPodAutoscaler, one sync at a time.

Written from the docs and from horizontal.go and replica_calculator.go in Kubernetes v1.37.0. It
covers a metric with an AverageValue target, such as requests per second per pod.
"""

import math
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Policy:
    kind: str  # Pods or Percent
    value: int
    period: int


@dataclass(frozen=True)
class Rules:
    policies: tuple[Policy, ...]
    window: int = 0  # stabilizationWindowSeconds
    select: str = "Max"  # Max, Min or Disabled
    tolerance: float = 0.1


UP = Rules((Policy("Pods", 4, 15), Policy("Percent", 100, 15)))
DOWN = Rules((Policy("Percent", 100, 15),), window=300)


@dataclass
class Autoscaler:
    target: float  # wanted metric value per pod
    low: int
    high: int
    up: Rules = UP
    down: Rules = DOWN
    # An HPA with no "behavior" at all takes an older path in the controller. It allows double the
    # pods (or 4) per sync, and it also scales up towards the highest recent recommendation.
    has_behavior: bool = True
    recommendations: list[tuple[float, int]] = field(default_factory=list)
    changes: list[tuple[float, int]] = field(default_factory=list)  # (time, +added or -removed)

    def raw(self, current: int, total: float) -> int:
        """ceil(total / target), unless the change is inside the tolerance."""
        ratio = total / (self.target * current)
        if 1 - self.down.tolerance <= ratio <= 1 + self.up.tolerance:
            return current
        return math.ceil(total / self.target)

    def sync(self, now: float, current: int, total: float) -> int:
        """The replica count after one sync."""
        if not self.recommendations:
            self.recommendations.append((now, current))
        if not self.low <= current <= self.high:
            return self._record(now, current, min(max(current, self.low), self.high))
        wanted = self._stabilise(now, current, self.raw(current, total))
        if wanted > current:
            wanted = min(wanted, self.high, max(current, self._up_limit(now, current)))
        elif wanted < current:
            wanted = max(wanted, self.low, min(current, self._down_limit(now, current)))
        return self._record(now, current, wanted)

    def _stabilise(self, now: float, current: int, wanted: int) -> int:
        """Up: the lowest recent recommendation. Down: the highest recent one."""

        def recent(window: int) -> list[int]:
            return [wanted, *(r for t, r in self.recommendations if t > now - window)]

        floor, ceiling = min(recent(self.up.window)), max(recent(self.down.window))
        self.recommendations.append((now, wanted))
        return min(max(current, floor), ceiling) if self.has_behavior else ceiling

    def _start_of_period(self, now: float, current: int, period: int) -> int:
        return current - sum(change for t, change in self.changes if t > now - period)

    def _up_limit(self, now: float, current: int) -> int:
        if not self.has_behavior:
            return max(2 * current, 4)
        limits = []
        for policy in self.up.policies:
            start = self._start_of_period(now, current, policy.period)
            grown = math.ceil(start * (1 + policy.value / 100))
            limits.append(start + policy.value if policy.kind == "Pods" else grown)
        return self._select(self.up, limits, current)

    def _down_limit(self, now: float, current: int) -> int:
        if not self.has_behavior:
            return self.low
        limits = []
        for policy in self.down.policies:
            start = self._start_of_period(now, current, policy.period)
            shrunk = int(start * (1 - policy.value / 100))
            limits.append(start - policy.value if policy.kind == "Pods" else shrunk)
        # "Max" means the largest change, which on the way down is the lowest number of pods.
        return -self._select(self.down, [-limit for limit in limits], -current)

    @staticmethod
    def _select(rules: Rules, limits: list[int], current: int) -> int:
        if rules.select == "Disabled":
            return current
        return max(limits) if rules.select == "Max" else min(limits)

    def _record(self, now: float, current: int, wanted: int) -> int:
        if wanted != current:
            self.changes.append((now, wanted - current))
        return wanted
