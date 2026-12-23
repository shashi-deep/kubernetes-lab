"""Feed the same metric values to the real HPA controller and to the simulator, and compare.

The simulator gets the times and values the controller saw, and runs on from its own answers. One
wrong decision would therefore also show up in the syncs after it.
"""

import json
import subprocess
import tempfile
import time
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import yaml
from hpa import Autoscaler, Policy, Rules
from kube import get, kubectl, wait_until

HERE = Path(__file__).resolve().parent
NS = "hpa-lab"
SYNCS = 36
TARGET, LOW, HIGH = 100, 2, 16


@dataclass(frozen=True)
class Scenario:
    script: list[int]
    up: Rules | None = None  # None: leave "behavior" out of the HPA
    down: Rules | None = None

    def simulator(self) -> Autoscaler:
        if self.up is None:  # 42 s is the controller flag in kind.yaml
            return Autoscaler(TARGET, LOW, HIGH, down=Rules((), window=42), has_behavior=False)
        return Autoscaler(TARGET, LOW, HIGH, self.up, self.down)

    def behavior(self) -> dict:
        def spec(rules: Rules) -> dict:
            policies = [
                {"type": p.kind, "value": p.value, "periodSeconds": p.period}
                for p in rules.policies
            ]
            return {
                "stabilizationWindowSeconds": rules.window,
                "selectPolicy": rules.select,
                "policies": policies,
                "tolerance": str(rules.tolerance),
            }

        if self.up is None:
            return {}
        return {"behavior": {"scaleUp": spec(self.up), "scaleDown": spec(self.down)}}


BRIEF_SPIKE = [200] * 4 + [1600] + [200] * 31
UNEVEN = [400, 900, 500, 1100, 300, 1000, 450, 800, 350] * 4
WAVE = [300] * 3 + [1500] * 12 + [250] * 21
SMALL = [500, 540, 560, 640, 660, 600, 570, 480, 560, 700, 680, 690] * 3
# Periods and windows are not multiples of the 5 s sync. Otherwise a few milliseconds would decide
# whether an earlier change still counts.
EVERY_SYNC = (Policy("Pods", 4, 4), Policy("Percent", 100, 4))
SCENARIOS = {
    "behavior-left-out": Scenario(BRIEF_SPIKE),
    "behavior-written-out": Scenario(
        BRIEF_SPIKE, Rules(EVERY_SYNC), Rules((Policy("Percent", 100, 4),), window=42)
    ),
    "no-window": Scenario(UNEVEN, Rules(EVERY_SYNC), Rules((Policy("Percent", 100, 4),), window=0)),
    "slow-policies": Scenario(
        WAVE,
        Rules((Policy("Pods", 2, 12),)),
        Rules((Policy("Pods", 3, 17), Policy("Percent", 40, 12)), window=22, select="Min"),
    ),
    "tolerance-and-up-window": Scenario(
        SMALL,
        Rules(EVERY_SYNC, window=12, tolerance=0.2),
        Rules((Policy("Percent", 100, 4),), window=12, tolerance=0.02),
    ),
}


def manifests() -> list[dict]:
    made = []
    for name, scenario in SCENARIOS.items():
        meta = {"name": name, "namespace": NS}
        labels = {"app": name}
        pod = {
            # No node matches, so the pods stay Pending and cost nothing. For this metric type the
            # controller only looks at how many pods exist.
            "nodeSelector": {"never": "scheduled"},
            "containers": [{"name": "pause", "image": "registry.k8s.io/pause:3.10.2"}],
        }
        template = {"metadata": {"labels": labels}, "spec": pod}
        spec = {"replicas": LOW, "selector": {"matchLabels": labels}, "template": template}
        made.append({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta, "spec": spec})
        metric = {
            "metric": {"name": name},
            "target": {"type": "AverageValue", "averageValue": str(TARGET)},
        }
        spec = {
            "scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": name},
            "minReplicas": LOW,
            "maxReplicas": HIGH,
            "metrics": [{"type": "External", "external": metric}],
            **scenario.behavior(),
        }
        kind = "HorizontalPodAutoscaler"
        made.append({"apiVersion": "autoscaling/v2", "kind": kind, "metadata": meta, "spec": spec})
    return made


def start_metrics_server() -> None:
    kubectl("delete", "namespace", NS, "--ignore-not-found")
    kubectl("create", "namespace", NS)
    scripts = json.dumps({name: scenario.script for name, scenario in SCENARIOS.items()})
    with tempfile.TemporaryDirectory() as folder:
        key, cert = f"{folder}/tls.key", f"{folder}/tls.crt"
        openssl = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1"]
        command = [*openssl, "-subj", "/CN=fake-metrics", "-keyout", key, "-out", cert]
        subprocess.run(command, check=True, capture_output=True)
        create = ("create", "-n", NS)
        kubectl(*create, "secret", "tls", "fake-metrics", f"--cert={cert}", f"--key={key}")
    code = f"--from-file={HERE / 'cluster' / 'fake_metrics.py'}"
    kubectl(*create, "configmap", "fake-metrics", code, f"--from-literal=scripts.json={scripts}")
    kubectl("apply", "-f", str(HERE / "cluster" / "server.yaml"))
    kubectl("rollout", "status", "-n", NS, "deploy/fake-metrics", "--timeout=120s")
    api = "apiservice/v1beta1.external.metrics.k8s.io"
    kubectl("wait", "--for=condition=Available", api, "--timeout=60s")


def replicas() -> dict[str, int]:
    items = get("deployments", "-n", NS)["items"]
    return {item["metadata"]["name"]: item["spec"]["replicas"] for item in items}


def record() -> tuple[dict[str, list[dict]], list[tuple[float, float, dict[str, int]]]]:
    """What the controller asked for, and replica counts with the time before and after each look."""
    kubectl("apply", "-f", "-", stdin=yaml.safe_dump_all(manifests()))
    samples, logs = [], {}

    def done() -> bool:
        before, found = time.time(), replicas()
        samples.append((before, time.time(), found))
        if len(samples) % 20:
            return False
        lines = kubectl("logs", "-n", NS, "deploy/fake-metrics", "--tail=-1").splitlines()
        questions = [json.loads(line) for line in lines if line.startswith("{")]
        for name in SCENARIOS:
            logs[name] = [q for q in questions if q["metric"] == name]
        return all(len(log) > SYNCS for log in logs.values())

    wait_until(done, f"{SYNCS} syncs", timeout=SYNCS * 5 + 120)
    return logs, samples


def compare() -> dict[str, dict[str, list[int]]]:
    """For each scenario, the replica count after every sync: real and simulated."""
    start_metrics_server()
    logs, samples = record()
    results = {}
    for name, scenario in SCENARIOS.items():
        scaler, current = scenario.simulator(), LOW
        real, simulated = [], []
        for question, after in list(pairwise(logs[name]))[:SYNCS]:
            start, end = question["time"], after["time"]
            seen = [found[name] for a, b, found in samples if start < a and b < end]
            real.append(seen[-1])
            current = scaler.sync(question["time"], current, question["value"])
            simulated.append(current)
        results[name] = {"real": real, "simulated": simulated}
    return results
