"""The operator as a pod in a real cluster. About three minutes."""

import time

import operate
import pytest
from kube import get, kubectl, run, wait_until

pytestmark = pytest.mark.cluster
NS = ("-n", "sites")


@pytest.fixture(scope="module")
def operator():
    operate.install()


@pytest.mark.parametrize("write", range(1, 7))
def test_it_recovers_from_a_crash_after_any_write(write):
    operate.install(crash_after=write)
    operate.make_site("hello", "hello")
    operate.wait_ready("hello")
    assert operate.restarts() == 1
    assert all(operate.objects("hello").values())
    assert operate.page("hello") == "hello"
    for kind in ("configmaps", "deployments", "services"):
        owned = [i for i in get(kind, *NS)["items"] if i["metadata"].get("ownerReferences")]
        assert len(owned) == 1


def test_a_quiet_operator_writes_nothing(operator):
    operate.make_site("quiet", "quiet")
    operate.wait_ready("quiet")

    def versions():
        found = {k: v for k, v in operate.objects("quiet").items() if k != "route"}
        found["site"] = get("site", "quiet", *NS)
        found["routes"] = get("configmap", "routes", "-n", "edge")
        return {kind: obj["metadata"]["resourceVersion"] for kind, obj in found.items()}

    time.sleep(6)
    before = versions()
    time.sleep(16)  # at least three passes
    assert versions() == before


def test_it_repairs_drift_and_rolls_out_a_change(operator):
    operate.make_site("drift", "one")
    operate.wait_ready("drift")
    kubectl("delete", "service", "drift", *NS)
    wait_until(lambda: operate.objects("drift")["service"], "the service to come back")
    operate.make_site("drift", "two")
    wait_until(
        lambda: (
            run("get", "--raw", "/api/v1/namespaces/sites/services/drift:80/proxy/").stdout == "two"
        ),
        "the new text",
    )


def test_delete_waits_for_the_operator_and_cleans_both_namespaces(operator):
    operate.make_site("gone", "gone")
    operate.wait_ready("gone")
    operate.scale(0)
    kubectl("delete", "site", "gone", *NS, "--wait=false")
    time.sleep(3)
    assert "deletionTimestamp" in get("site", "gone", *NS)["metadata"]
    assert operate.objects("gone")["route"]
    operate.scale(1)
    wait_until(lambda: not any(operate.objects("gone").values()), "the clean-up")
    assert run("get", "site", "gone", *NS).returncode != 0


def test_it_does_not_take_over_an_object_with_the_same_name(operator):
    kubectl("create", "configmap", "taken", *NS, "--from-literal=theirs=yes")
    operate.make_site("taken", "mine")
    wait_until(lambda: operate.condition("taken")["reason"] == "NameTaken", "the condition")
    assert get("configmap", "taken", *NS)["data"] == {"theirs": "yes"}
