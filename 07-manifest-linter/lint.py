"""Find manifest mistakes that pass "kubectl apply" and cause an outage later.

    python lint.py deploy/                     YAML files or folders
    python lint.py app.yaml --ignore no-memory-limit
    helm template . | python lint.py -

Exit code 1 if anything is found. Rules look at all the files together, because most of these
mistakes are two objects that do not fit each other.
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

WORKLOADS = ("Deployment", "StatefulSet", "DaemonSet")
RULES: dict[str, Callable] = {}


@dataclass(frozen=True)
class Problem:
    rule: str
    where: str
    what: str
    why: str
    fix: str


def rule(name: str):
    def register(check):
        RULES[name] = check
        return check

    return register


# --- reading manifests --------------------------------------------------------------------


class Manifests:
    def __init__(self, objects: Iterable[dict]):
        self.objects = list(objects)

    def all(self, *kinds: str) -> list[dict]:
        return [obj for obj in self.objects if obj.get("kind") in kinds]

    def selected(self, selector: dict, namespace: str) -> list[dict]:
        """Workloads whose pods a selector matches."""
        return [
            w
            for w in self.all(*WORKLOADS)
            if space(w) == namespace and matches(selector, pod_labels(w))
        ]

    def scaler(self, workload: dict) -> dict | None:
        for hpa in self.all("HorizontalPodAutoscaler"):
            ref = hpa["spec"]["scaleTargetRef"]
            if (ref["kind"], ref["name"], space(hpa)) == (
                workload["kind"],
                workload["metadata"]["name"],
                space(workload),
            ):
                return hpa
        return None

    def replicas(self, workload: dict) -> int | None:
        """The lowest replica count this workload runs with. None if it depends on the nodes."""
        if workload["kind"] == "DaemonSet":
            return None
        if hpa := self.scaler(workload):
            return hpa["spec"].get("minReplicas", 1)
        return workload["spec"].get("replicas", 1)


def read(paths: Iterable[str]) -> Iterator[dict]:
    for path in paths:
        folder = Path(path)
        files = sorted(folder.rglob("*.y*ml")) if folder.is_dir() else [folder]
        for text in (
            [sys.stdin.read()] if path == "-" else (f.read_text("utf-8-sig") for f in files)
        ):
            for doc in yaml.safe_load_all(text):
                if isinstance(doc, dict):
                    yield from doc.get("items", [doc])


def space(obj: dict) -> str:
    return obj["metadata"].get("namespace", "default")


def label(obj: dict) -> str:
    return f"{obj['kind']} {space(obj)}/{obj['metadata']['name']}"


def pod_labels(workload: dict) -> dict:
    return (workload["spec"]["template"].get("metadata") or {}).get("labels") or {}


def containers(workload: dict) -> list[dict]:
    """Main containers, plus init containers that keep running as sidecars."""
    spec = workload["spec"]["template"]["spec"]
    inits = spec.get("initContainers") or []  # Helm charts often leave an empty key
    sidecars = [c for c in inits if c.get("restartPolicy") == "Always"]
    return spec["containers"] + sidecars


def matches(selector: dict, labels: dict) -> bool:
    if any(labels.get(k) != v for k, v in (selector.get("matchLabels") or {}).items()):
        return False
    for item in selector.get("matchExpressions") or []:
        key, values = item["key"], item.get("values", [])
        ok = {
            "In": labels.get(key) in values,
            "NotIn": labels.get(key) not in values,
            "Exists": key in labels,
            "DoesNotExist": key not in labels,
        }[item["operator"]]
        if not ok:
            return False
    return True


def text(labels: dict) -> str:
    return ", ".join(f"{k}={v}" for k, v in labels.items()) or "no labels"


# --- rules --------------------------------------------------------------------------------


@rule("no-readiness-probe")
def no_readiness_probe(files: Manifests) -> Iterator[Problem]:
    for service in files.all("Service"):
        chosen = service["spec"].get("selector")
        for workload in files.selected({"matchLabels": chosen}, space(service)) if chosen else []:
            if not any("readinessProbe" in c for c in containers(workload)):
                yield Problem(
                    "no-readiness-probe",
                    label(workload),
                    f"gets traffic from {label(service)} and has no readiness probe",
                    "The pod counts as ready when its process starts, so each rollout sends "
                    "requests to pods that are not listening yet.",
                    "Add a readinessProbe that fails until the app can answer.",
                )


@rule("liveness-equals-readiness")
def liveness_equals_readiness(files: Manifests) -> Iterator[Problem]:
    handlers = ("httpGet", "tcpSocket", "exec", "grpc")
    for workload in files.all(*WORKLOADS):
        for container in containers(workload):
            live, ready = (container.get(p) or {} for p in ("livenessProbe", "readinessProbe"))
            same = [h for h in handlers if h in live and live[h] == ready.get(h)]
            later = live.get("failureThreshold", 3) * live.get("periodSeconds", 10) > ready.get(
                "failureThreshold", 3
            ) * ready.get("periodSeconds", 10)
            if same and same != ["tcpSocket"] and not later:  # a TCP check has no dependencies
                yield Problem(
                    "liveness-equals-readiness",
                    label(workload),
                    f"container {container['name']} uses the same check, with the same patience, "
                    "for liveness and readiness",
                    "A slow dependency should only take pods out of the Service. Here it also "
                    "restarts all of them, at the moment they are needed most.",
                    "Point liveness at a check with no dependencies, or drop it.",
                )


@rule("blocking-pdb")
def blocking_pdb(files: Manifests) -> Iterator[Problem]:
    for budget in files.all("PodDisruptionBudget"):
        spec = budget["spec"]
        if spec.get("selector") is None:  # covers no pods, while an empty selector covers them all
            continue
        covered = files.selected(spec["selector"], space(budget))
        counts = [files.replicas(workload) for workload in covered]
        if None in counts and "minAvailable" in spec:
            continue
        total = sum(count or 0 for count in counts)  # one budget is shared by all these pods
        if total and allowed_disruptions(spec, total) <= 0:
            limit = "minAvailable" if "minAvailable" in spec else "maxUnavailable"
            yield Problem(
                "blocking-pdb",
                label(budget),
                f"{limit}: {spec[limit]} with {total} replica{'s' * (total > 1)} of "
                f"{' and '.join(map(label, covered))} allows no eviction",
                "kubectl drain waits forever, so node upgrades stop, or someone forces them.",
                "Run one more replica, or use maxUnavailable: 1.",
            )


def allowed_disruptions(spec: dict, count: int) -> int:
    def pods(value) -> int:  # Kubernetes rounds a percentage up, for both fields
        if isinstance(value, str) and value.endswith("%"):
            return math.ceil(int(value[:-1]) * count / 100)
        return int(value)

    if "minAvailable" in spec:
        return count - pods(spec["minAvailable"])
    return pods(spec["maxUnavailable"]) if "maxUnavailable" in spec else 1


@rule("no-memory-limit")
def no_memory_limit(files: Manifests) -> Iterator[Problem]:
    for workload in files.all(*WORKLOADS):
        if has_memory_limit(workload["spec"]["template"]["spec"]):
            continue  # a limit for the whole pod
        for container in containers(workload):
            if not has_memory_limit(container):
                yield Problem(
                    "no-memory-limit",
                    label(workload),
                    f"container {container['name']} has no memory limit",
                    "A leak grows until the node runs out, and then the kernel or the kubelet "
                    "also kills pods that did nothing wrong.",
                    "Set resources.limits.memory, usually equal to the request.",
                )


def has_memory_limit(spec: dict) -> bool:
    return "memory" in ((spec.get("resources") or {}).get("limits") or {})


@rule("selector-mismatch")
def selector_mismatch(files: Manifests) -> Iterator[Problem]:
    for workload in files.all(*WORKLOADS):
        if not matches(workload["spec"].get("selector") or {}, pod_labels(workload)):
            yield Problem(
                "selector-mismatch",
                label(workload),
                f"its selector does not match its own pod labels ({text(pod_labels(workload))})",
                "The API server refuses it, so the old version keeps running.",
                "Use the same labels in spec.selector and in the pod template.",
            )
    for service in files.all("Service"):
        chosen = service["spec"].get("selector")
        if not chosen or service["spec"].get("type") == "ExternalName":
            continue
        same_space = [w for w in files.all(*WORKLOADS) if space(w) == space(service)]
        if same_space and not files.selected({"matchLabels": chosen}, space(service)):
            yield Problem(
                "selector-mismatch",
                label(service),
                f"selects {text(chosen)}, and no workload in these files has those labels",
                "The Service exists and resolves, but it has no endpoints. Every connection fails.",
                f"Closest pod labels: {text(closest(chosen, same_space))}.",
            )


def closest(chosen: dict, workloads: list[dict]) -> dict:
    return max(map(pod_labels, workloads), key=lambda have: len(have.items() & chosen.items()))


@rule("unknown-target-port")
def unknown_target_port(files: Manifests) -> Iterator[Problem]:
    for service in files.all("Service"):
        chosen = service["spec"].get("selector")
        for workload in files.selected({"matchLabels": chosen}, space(service)) if chosen else []:
            ports = {p.get("name") for c in containers(workload) for p in c.get("ports") or []}
            for port in service["spec"].get("ports") or []:
                target = port.get("targetPort", port["port"])
                if isinstance(target, str) and target not in ports:
                    yield Problem(
                        "unknown-target-port",
                        label(service),
                        f"targetPort {target} is not a named port of {label(workload)}",
                        "The pods are skipped for this port, so connections to it fail.",
                        f"Named ports there: {', '.join(sorted(filter(None, ports))) or 'none'}.",
                    )


@rule("replicas-with-hpa")
def replicas_with_hpa(files: Manifests) -> Iterator[Problem]:
    for workload in files.all("Deployment", "StatefulSet"):
        if files.scaler(workload) and "replicas" in workload["spec"]:
            yield Problem(
                "replicas-with-hpa",
                label(workload),
                f"sets replicas: {workload['spec']['replicas']} and also has an autoscaler",
                "Each deploy puts the count back to this number, even at peak traffic.",
                "Remove spec.replicas and let the autoscaler own it.",
            )


# --- command line -------------------------------------------------------------------------


def lint(objects: Iterable[dict], ignore: Iterable[str] = ()) -> list[Problem]:
    files = Manifests(objects)
    return [p for name, check in RULES.items() if name not in ignore for p in check(files)]


def report(problems: list[Problem]) -> str:
    lines = []
    for p in problems:
        lines += [f"{p.where}: {p.what} [{p.rule}]", f"    why: {p.why}", f"    fix: {p.fix}"]
    return "\n".join([*lines, f"{len(problems)} problem{'s' * (len(problems) != 1)}"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--ignore", action="append", default=[], choices=RULES)
    args = parser.parse_args()
    problems = lint(read(args.paths), args.ignore)
    print(report(problems))
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
