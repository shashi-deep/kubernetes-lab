"""Every rule on the smallest change that should trigger it, and on ones that should not."""

import copy
from pathlib import Path

import pytest
import yaml
from lint import RULES, allowed_disruptions, lint, read

ROOT = Path(__file__).resolve().parent.parent
GOOD = list(read([str(ROOT / "examples" / "good.yaml")]))


def rules_after(change) -> list[str]:
    """Rules that fire when one thing in the good example is changed."""
    objects = copy.deepcopy(GOOD)
    change({(o["kind"], o["metadata"]["name"]): o for o in objects})
    return [problem.rule for problem in lint(objects)]


def container(objects, name="cart"):
    return objects["Deployment", name]["spec"]["template"]["spec"]["containers"][0]


def test_good_example_is_clean():
    assert lint(GOOD) == []


def test_bad_example_triggers_every_rule_once():
    found = [p.rule for p in lint(read([str(ROOT / "examples" / "bad.yaml")]))]
    assert sorted(found) == sorted(RULES)


def test_missing_readiness_probe():
    assert rules_after(lambda o: container(o).pop("readinessProbe")) == ["no-readiness-probe"]


def test_no_readiness_probe_is_fine_without_a_service():
    def change(o):
        container(o).pop("readinessProbe")
        o["Service", "cart"]["spec"].pop("selector")

    assert rules_after(change) == []


def test_same_probe_with_more_patience_is_fine():
    def same(o):
        container(o)["livenessProbe"] = dict(container(o)["readinessProbe"])

    def patient(o):
        same(o)
        container(o)["livenessProbe"]["failureThreshold"] = 30

    assert rules_after(same) == ["liveness-equals-readiness"]
    assert rules_after(patient) == []


@pytest.mark.parametrize(
    ("spec", "count", "allowed"),
    [
        ({"minAvailable": 1}, 1, 0),
        ({"minAvailable": 1}, 2, 1),
        ({"minAvailable": "50%"}, 3, 1),
        ({"minAvailable": "90%"}, 5, 0),  # rounds up to 5
        ({"maxUnavailable": 0}, 5, 0),
        ({"maxUnavailable": "10%"}, 3, 1),  # rounds up to 1
        ({"maxUnavailable": "0%"}, 9, 0),
    ],
)
def test_allowed_disruptions(spec, count, allowed):
    assert allowed_disruptions(spec, count) == allowed


def test_pdb_uses_the_minimum_of_the_autoscaler():
    def change(o):
        budget = copy.deepcopy(o["PodDisruptionBudget", "shop"])
        o["PodDisruptionBudget", "shop"]["spec"] = {
            "minAvailable": 1,
            "selector": {"matchLabels": {"app": "cart"}},
        }
        assert budget["spec"]["maxUnavailable"] == 1
        o["HorizontalPodAutoscaler", "cart"]["spec"]["minReplicas"] = 1

    assert rules_after(change) == ["blocking-pdb"]


@pytest.mark.parametrize(
    ("spec", "found"),
    [
        ({"minAvailable": 2}, []),  # 2 shop pods plus 2 cart pods, so 2 may go
        ({"minAvailable": 4}, ["blocking-pdb"]),
        ({"minAvailable": "100%"}, ["blocking-pdb"]),
    ],
)
def test_a_budget_counts_the_pods_of_every_workload_it_covers(spec, found):
    def change(o):
        o["PodDisruptionBudget", "shop"]["spec"] = {**spec, "selector": {}}

    assert rules_after(change) == found


def test_a_budget_without_a_selector_covers_nothing():
    def change(o):
        o["PodDisruptionBudget", "shop"]["spec"] = {"maxUnavailable": 0}

    assert rules_after(change) == []


def test_empty_keys_as_helm_writes_them():
    def change(o):
        spec = o["Deployment", "cart"]["spec"]["template"]["spec"]
        spec["initContainers"] = spec["resources"] = None
        container(o)["ports"] = None

    assert rules_after(change) == []


def test_pod_level_memory_limit_counts():
    def without(o):
        container(o)["resources"].pop("limits")

    def on_the_pod(o):
        without(o)
        limits = {"limits": {"memory": "64Mi"}}
        o["Deployment", "cart"]["spec"]["template"]["spec"]["resources"] = limits

    assert rules_after(without) == ["no-memory-limit"]
    assert rules_after(on_the_pod) == []


def test_sidecars_are_checked_and_plain_init_containers_are_not():
    def add(o, **extra):
        spec = o["Deployment", "cart"]["spec"]["template"]["spec"]
        spec["initContainers"] = [{"name": "extra", "image": "x", **extra}]

    assert rules_after(add) == []
    assert rules_after(lambda o: add(o, restartPolicy="Always")) == ["no-memory-limit"]


def test_selector_that_matches_in_another_namespace_only():
    def change(o):
        for kind in ("Service", "Deployment"):
            o[kind, "shop"]["metadata"]["namespace"] = "a" if kind == "Service" else "b"

    assert "selector-mismatch" not in rules_after(change)  # nothing in "a" to compare with


def test_workload_selector_must_match_its_own_pods():
    def change(o):
        o["Deployment", "cart"]["spec"]["selector"] = {"matchLabels": {"app": "typo"}}

    assert rules_after(change) == ["selector-mismatch"]


def test_every_problem_explains_itself():
    bad = lint(yaml.safe_load_all((ROOT / "examples" / "bad.yaml").read_text("utf-8")))
    assert all(len(p.why) > 40 and p.fix for p in bad)
