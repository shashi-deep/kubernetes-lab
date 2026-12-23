"""Distributed jobs on a cluster with pretend GPUs, with and without gang scheduling."""

import json
import time
from dataclasses import dataclass
from pathlib import Path

import yaml
from kube import get, kubectl, wait_until

GPU, GPUS_PER_NODE = "example.com/gpu", 4
SPACE = "training"
IMAGE = "python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e"
URGENT = "urgent"
JOBS = ("red", "green", "blue")


# --- manifests -------------------------------------------------------------------------------


def pod(script: list[str], env: dict[str, str] | None = None, priority: str = "") -> dict:
    container = {
        "name": "main",
        "image": IMAGE,
        "command": script,
        "env": [{"name": name, "value": value} for name, value in (env or {}).items()],
        # For an extended resource, the request always equals the limit.
        "resources": {"limits": {GPU: 1}},
        "volumeMounts": [{"name": "code", "mountPath": "/app"}],
    }
    spec = {
        "restartPolicy": "Never",
        "terminationGracePeriodSeconds": 1,
        "containers": [container],
        "volumes": [{"name": "code", "configMap": {"name": "worker"}}],
    }
    return spec | ({"priorityClassName": priority} if priority else {})


def training_job(name: str, workers: int, gang: bool, seconds: int = 3, priority="") -> list[dict]:
    """A Job whose workers all need each other. With `gang`, its pods point to a PodGroup."""
    meta = {"name": name, "namespace": SPACE}
    env = {
        "WORLD_SIZE": str(workers),
        "LEADER_HOST": name,
        "LEADER_PORT": "29500",
        "TRAIN_SECONDS": str(seconds),
    }
    spec = pod(["python", "/app/worker.py"], env, priority)
    objects = []
    if gang:
        spec["schedulingGroup"] = {"podGroupName": name}
        group = {"schedulingPolicy": {"gang": {"minCount": workers}}}
        if priority:
            group["priorityClassName"] = priority
        objects.append(
            {
                "apiVersion": "scheduling.k8s.io/v1beta1",
                "kind": "PodGroup",
                "metadata": meta,
                "spec": group,
            }
        )
    leader = {
        "batch.kubernetes.io/job-name": name,
        "batch.kubernetes.io/job-completion-index": "0",
    }
    service = {"selector": leader, "ports": [{"port": 29500}]}
    job = {
        "completionMode": "Indexed",
        "completions": workers,
        "parallelism": workers,
        "backoffLimit": 0,
        "template": {"spec": spec},
    }
    objects.append({"apiVersion": "v1", "kind": "Service", "metadata": meta, "spec": service})
    objects.append({"apiVersion": "batch/v1", "kind": "Job", "metadata": meta, "spec": job})
    return objects


def small_jobs(name: str = "small") -> list[dict]:
    """More one-GPU pods than there are GPUs, so that another one is always waiting."""
    script = "import random, time; time.sleep(random.uniform(2, 6))"
    job = {
        "completions": 1000,
        "parallelism": 12,
        "backoffLimit": 0,
        # An evicted pod is replaced and does not count as a failure.
        "podFailurePolicy": {
            "rules": [{"action": "Ignore", "onPodConditions": [{"type": "DisruptionTarget"}]}]
        },
        "template": {"spec": pod(["python", "-c", script])},
    }
    meta = {"name": name, "namespace": SPACE}
    return [{"apiVersion": "batch/v1", "kind": "Job", "metadata": meta, "spec": job}]


# --- the cluster -----------------------------------------------------------------------------


def create(objects: list[dict], verb: str = "create") -> None:
    kubectl(verb, "-f", "-", stdin=yaml.safe_dump_all(objects))


def setup() -> int:
    """Namespace, worker code, a priority class and pretend GPUs. Returns the number of GPUs."""
    code = {"worker.py": Path(__file__).with_name("worker.py").read_text("utf-8")}
    meta = {"name": "worker", "namespace": SPACE}
    pull = {"metadata": {"labels": {"app": "pull"}}, "spec": pod(["sleep", "infinity"])}
    pull["spec"] |= {"restartPolicy": "Always"}
    del pull["spec"]["containers"][0]["resources"]
    puller = {"selector": {"matchLabels": {"app": "pull"}}, "template": pull}
    create(
        [
            {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": SPACE}},
            {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta, "data": code},
            {
                "apiVersion": "scheduling.k8s.io/v1",
                "kind": "PriorityClass",
                "metadata": {"name": URGENT},
                "value": 1000,
            },
            # Puts the image on every node, so that a slow download cannot decide a round.
            {"apiVersion": "apps/v1", "kind": "DaemonSet", "metadata": meta, "spec": puller},
        ],
        "apply",
    )
    kubectl("rollout", "status", "-n", SPACE, "daemonset/worker", "--timeout=120s")
    path = "/status/capacity/" + GPU.replace("/", "~1")
    patch = json.dumps([{"op": "add", "path": path, "value": str(GPUS_PER_NODE)}])
    nodes = [node["metadata"]["name"] for node in gpu_nodes()]
    for name in nodes:
        kubectl("patch", "node", name, "--subresource=status", "--type=json", "-p", patch)
    total = GPUS_PER_NODE * len(nodes)
    wait_until(lambda: allocatable() == total, "the GPUs to show up")
    return total


def gpu_nodes() -> list[dict]:
    return get("nodes", "-l", "!node-role.kubernetes.io/control-plane")["items"]


def allocatable() -> int:
    return sum(int(node["status"]["allocatable"].get(GPU, 0)) for node in gpu_nodes())


def cleanup() -> None:
    for kind in ("jobs", "podgroups", "services"):
        kubectl("delete", kind, "--all", "-n", SPACE, "--cascade=foreground", "--timeout=60s")
    wait_until(lambda: not job_pods(), "the pods to go")


def job_pods() -> list[dict]:
    return get("pods", "-n", SPACE, "-l", "batch.kubernetes.io/job-name")["items"]


def placed(pods: list[dict], job: str) -> int:
    """Pods of this job that have a node and have not ended, so each of them holds a GPU."""
    return sum(
        pod["metadata"]["labels"]["batch.kubernetes.io/job-name"] == job
        and bool(pod["spec"].get("nodeName"))
        and pod["status"]["phase"] in ("Pending", "Running")
        for pod in pods
    )


def succeeded(job: str) -> int:
    return get("job", job, "-n", SPACE).get("status", {}).get("succeeded", 0)


# --- experiments -----------------------------------------------------------------------------


@dataclass
class Race:
    workers: int  # per job
    gpus: int
    finished: dict[str, float]  # seconds until each finished job was done
    held: dict[str, int]  # GPUs that each unfinished job holds at the end

    @property
    def stuck(self) -> bool:
        """All GPUs are taken, and no job holds enough to start. Nobody will let go."""
        full = sum(self.held.values()) == self.gpus
        return full and all(held < self.workers for held in self.held.values())


def race(gang: bool, gpus: int, workers: int = 6, patience: float = 15) -> Race:
    """Submit three jobs at once. Give up when `patience` seconds pass and none finishes."""
    create([part for name in JOBS for part in training_job(name, workers, gang)])
    start = last = time.monotonic()
    finished: dict[str, float] = {}
    while len(finished) < len(JOBS) and time.monotonic() - last < patience:
        for name in JOBS:
            if name not in finished and succeeded(name) == workers:
                last = time.monotonic()
                finished[name] = last - start
        time.sleep(0.3)
    pods = job_pods()
    held = {name: placed(pods, name) for name in JOBS if name not in finished}
    cleanup()
    return Race(workers, gpus, finished, held)


def queue_behind_small_jobs(gang_priority: str, gpus: int, patience: float = 40):
    """Send a gang of 6 to a cluster that is full of short jobs, with more of them waiting.

    Returns the seconds until the gang had its GPUs, or None, and the small pods that finished.
    """
    create(small_jobs())
    wait_until(lambda: placed(job_pods(), "small") == gpus, "a full cluster")
    before = succeeded("small")
    create(training_job("big", 6, gang=True, priority=gang_priority))
    start, waited = time.monotonic(), None
    while waited is None and time.monotonic() - start < patience:
        if placed(job_pods(), "big") == 6:
            waited = time.monotonic() - start
        time.sleep(0.3)
    done = succeeded("small") - before
    cleanup()
    return waited, done
