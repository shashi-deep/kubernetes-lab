"""Real rollouts and drains, with traffic running. About five and a half minutes."""

import pytest
import rollout

pytestmark = pytest.mark.cluster


@pytest.fixture(scope="module")
def failed():
    results = {step: rollout.rollout(step) for step in rollout.STEPS}
    print()
    for step, result in results.items():
        print(rollout.line(f"rollout, {step}", result))
    return {step: result["failed"] for step, result in results.items()}


def test_the_plain_rollout_drops_requests(failed):
    assert failed["1-before"] > 50


def test_readiness_alone_is_not_enough(failed):
    assert 0 < failed["2-readiness"] < failed["1-before"]


def test_the_full_fix_drops_nothing(failed):
    assert failed["4-prestop-delay"] == 0


def test_a_drain_needs_a_disruption_budget():
    without, with_budget = rollout.drain(budget=False), rollout.drain(budget=True)
    print()
    print(rollout.line("drain, no budget", without))
    print(rollout.line("drain, with budget", with_budget))
    assert without["failed"] > 0
    assert with_budget["failed"] == 0
