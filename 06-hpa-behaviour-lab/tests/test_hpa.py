"""The decision rules, one at a time. Expected numbers follow from the documented formula."""

import pytest
from hpa import DOWN, UP, Autoscaler, Policy, Rules
from simulate import FLAPPING, SLOW, noisy, run, spike

ANY = (Policy("Percent", 100, 15),)


def play(scaler, start, totals, step=15):
    """Replica counts after each sync."""
    counts, current = [], start
    for n, total in enumerate(totals):
        current = scaler.sync(n * step, current, total)
        counts.append(current)
    return counts


@pytest.mark.parametrize(
    ("current", "total", "wanted"),
    [
        (4, 400, 4),
        (4, 440, 4),  # exactly 10% over: inside the tolerance
        (4, 441, 5),
        (4, 360, 4),
        (4, 300, 3),
        (10, 1099, 10),
        (10, 1101, 12),  # ceil(1101 / 100)
    ],
)
def test_formula_and_tolerance(current, total, wanted):
    assert Autoscaler(100, 1, 50).raw(current, total) == wanted


def test_default_up_policies_allow_double_or_four_more():
    assert play(Autoscaler(100, 1, 100), 1, [5000] * 5, step=16) == [5, 10, 20, 40, 50]


def test_pods_policy_counts_changes_from_the_whole_period():
    scaler = Autoscaler(100, 1, 100, up=Rules((Policy("Pods", 2, 60),)))
    assert play(scaler, 2, [5000] * 9) == [4, 4, 4, 4, 6, 6, 6, 6, 8]


def test_down_window_keeps_the_highest_recent_recommendation():
    scaler = Autoscaler(100, 1, 100, down=Rules(ANY, window=60))
    assert play(scaler, 10, [1000, 200, 200, 200, 200, 200]) == [10, 10, 10, 10, 2, 2]


def test_up_window_ignores_a_short_peak():
    scaler = Autoscaler(100, 1, 100, up=Rules(UP.policies, window=60))
    assert play(scaler, 3, [300, 900, 900, 300]) == [3, 3, 3, 3]


@pytest.mark.parametrize(("select", "wanted"), [("Max", 5), ("Min", 8), ("Disabled", 10)])
def test_select_policy_on_the_way_down(select, wanted):
    rules = Rules((Policy("Pods", 2, 60), Policy("Percent", 50, 60)), window=0, select=select)
    assert play(Autoscaler(100, 1, 100, down=rules), 10, [100]) == [wanted]


def test_after_a_brief_peak_only_the_hpa_without_behavior_keeps_growing():
    totals = [200, 1600, 200, 200, 200]
    written_out = play(Autoscaler(100, 1, 100, UP, DOWN), 2, totals, step=16)
    left_out = play(Autoscaler(100, 1, 100, has_behavior=False), 2, totals, step=16)
    assert written_out == [2, 6, 6, 6, 6]
    assert left_out == [2, 4, 8, 16, 16]


def test_the_window_stops_the_flapping():
    results = {label: run(noisy(1800), make, 9) for label, make in FLAPPING.items()}
    assert results["no scale-down window"].turns > 10
    assert results["window 300 s (the default)"].turns == 0


def test_the_slow_policy_drops_more_than_the_defaults():
    results = {label: run(spike(1800), make, 3) for label, make in SLOW.items()}
    assert results["add 2 pods per minute"].dropped > 4 * results["default policies"].dropped
