"""Cause the event each rule warns about, with the bad and the good example on a real cluster."""

import json
import time
from pathlib import Path

import pytest
from kube import get, kubectl, run, wait_until

pytestmark = pytest.mark.cluster
EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def pods(app: str) -> list[dict]:
    items = get("pods", "-l", f"app={app}")["items"]
    return [pod for pod in items if "deletionTimestamp" not in pod["metadata"]]


def status(pod: dict) -> dict:
    return (pod["status"].get("containerStatuses") or [{}])[0]


@pytest.fixture(params=["bad", "good"])
def example(request):
    kubectl("delete", "deployment,service,pdb,hpa", "shop", "cart", "--ignore-not-found")
    wait_until(lambda: not get("pods", "-l", "app in (shop, cart)")["items"], "a clean start")
    kubectl("apply", "-f", str(EXAMPLES / f"{request.param}.yaml"))
    kubectl("scale", "deploy/cart", "--replicas=2")  # the good one leaves the count to the HPA
    for app in ("shop", "cart"):
        kubectl("rollout", "status", f"deploy/{app}", "--timeout=120s")
    return request.param


def test_drain(example):
    node = pods("shop")[0]["spec"]["nodeName"]
    options = ("--pod-selector=app=shop", "--ignore-daemonsets", "--timeout=30s")
    try:
        result = run("drain", node, *options)
    finally:
        kubectl("uncordon", node)
    print(f"{example}: {(result.stdout + result.stderr).strip().splitlines()[-1]}")
    assert (result.returncode == 0) == (example == "good")
    if example == "bad":
        assert "would violate the pod's disruption budget" in result.stderr


def test_service_endpoints(example):
    def slices(name):
        return get("endpointslices", "-l", f"kubernetes.io/service-name={name}")["items"]

    wait_until(lambda: slices("shop") and slices("cart"), "endpoint slices")
    cart = [e for s in slices("cart") for e in s["endpoints"] or []]
    ports = [p for s in slices("shop") for p in s["ports"] or []]
    print(f"{example}: Service cart has {len(cart)} endpoints, Service shop has {len(ports)} ports")
    assert (len(cart), len(ports)) == ((0, 0) if example == "bad" else (2, 1))


def test_dependency_outage(example):
    names = [pod["metadata"]["name"] for pod in pods("cart")]
    for name in names:
        kubectl("exec", name, "--", "rm", "/tmp/database-is-up")
    time.sleep(15)  # both probes give up after 3 failures, 2 seconds apart
    restarts = [status(p)["restartCount"] for p in pods("cart")]
    ready = [status(p)["ready"] for p in pods("cart")]
    print(f"{example}: restarts per pod {restarts}, ready {ready}")
    assert all(restarts) == (example == "bad")


def test_deploy_during_a_peak(example):
    kubectl("scale", "deploy/cart", "--replicas=5")  # stands in for the autoscaler
    kubectl("apply", "-f", str(EXAMPLES / f"{example}.yaml"))
    count = json.loads(kubectl("get", "deploy/cart", "-o", "json"))["spec"]["replicas"]
    print(f"{example}: 5 replicas before the deploy, {count} after")
    assert count == (2 if example == "bad" else 5)
