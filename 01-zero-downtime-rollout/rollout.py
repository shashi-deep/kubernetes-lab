"""Run traffic through a Service while its pods are replaced, and count what fails."""

import json
import subprocess
import time
from pathlib import Path
from typing import Self

from kube import get, kubectl, wait_until

HERE = Path(__file__).resolve().parent
RATE = 100
STEPS = ["1-before", "2-readiness", "3-graceful-stop", "4-prestop-delay"]
NODE = "kind-worker"


class Load:
    """Traffic from a pod inside the cluster, through the Service, for as long as the block runs."""

    def __enter__(self) -> Self:
        fresh_loader()
        address = get("service", "web")["spec"]["clusterIP"]
        code = (HERE / "load.py").read_text("utf-8")
        command = ["kubectl", "exec", "-i", "loader", "--", "python", "-c", code]
        pipe = subprocess.PIPE
        self.proc = subprocess.Popen(
            [*command, f"{address}:80", str(RATE)], stdin=pipe, stdout=pipe, text=True
        )
        self.proc.stdout.readline()  # "started"
        time.sleep(2)
        return self

    def __exit__(self, *_) -> None:
        time.sleep(3)
        output, _ = self.proc.communicate(timeout=60)
        self.result = json.loads(output)


def settled() -> bool:
    pods = get("pods", "-l", "app=web")["items"]
    return len(pods) == 3 and not any("deletionTimestamp" in p["metadata"] for p in pods)


def wait_for_rollout() -> None:
    kubectl("rollout", "status", "deploy/web", "--timeout=150s")
    wait_until(settled, "old pods to go away", timeout=90)


def deploy(step: str) -> None:
    kubectl("apply", "-k", str(HERE / "steps" / step))
    wait_for_rollout()
    time.sleep(7)  # step 1 has no readiness probe, so "rolled out" does not mean "listening"


def fresh_loader() -> None:
    """A new pod for each measurement, because an outage leaves something behind in the old one.

    Connections that were sent to a dead pod stay in the node's connection table for two minutes.
    A new connection from the same address and port then goes to that dead pod as well.
    """
    kubectl("delete", "pod", "loader", "--ignore-not-found", "--grace-period=1")
    kubectl("apply", "-f", str(HERE / "loader.yaml"))
    kubectl("wait", "--for=condition=Ready", "pod/loader", "--timeout=120s")


def rollout(step: str) -> dict:
    deploy(step)
    with Load() as load:
        kubectl("rollout", "restart", "deploy/web")
        wait_for_rollout()
    return load.result


def drain(budget: bool) -> dict:
    """Put all three pods on one node, then drain that node."""
    kubectl("delete", "pdb", "web", "--ignore-not-found")
    kubectl("cordon", "kind-worker2")
    kubectl("delete", "deployment", "web", "--ignore-not-found")
    wait_until(lambda: not get("pods", "-l", "app=web")["items"], "a clean start")
    deploy("4-prestop-delay")
    kubectl("uncordon", "kind-worker2")
    if budget:
        kubectl("apply", "-f", str(HERE / "pdb.yaml"))
        wait_until(
            lambda: get("pdb", "web").get("status", {}).get("disruptionsAllowed"), "the budget"
        )
    try:
        with Load() as load:
            kubectl("drain", NODE, "--ignore-daemonsets", "--timeout=150s")
            wait_for_rollout()
    finally:
        kubectl("uncordon", NODE)
    return load.result


def line(label: str, result: dict) -> str:
    errors = ", ".join(f"{name} {count}" for name, count in sorted(result["errors"].items()))
    share = result["failed"] / result["sent"]
    return (
        f"{label:<26}{result['sent']:>6} sent {result['failed']:>6} failed {share:>7.1%}   {errors}"
    )
