"""Try every connection between a few pods and compare the result with a written-down table."""

import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from kube import get, kubectl, run

HERE = Path(__file__).resolve().parent
IMAGE = (
    "registry.k8s.io/e2e-test-images/agnhost:2.68.0"
    "@sha256:bca0907778bb7505ffc553c3cc7ff58d0d532ba5529797546e080e931b25d062"
)
PODS = {
    "web": "shop",
    "api": "shop",
    "db": "shop",
    "prometheus": "monitoring",
    "grafana": "monitoring",
    "visitor": "default",
}
SETTLE = 3  # the API does not say when a node has started to enforce a policy
SERVERS = ["web", "api", "db"]
TARGETS = [f"{name}:{port}" for port in (8080, 9090) for name in SERVERS]

# Everything that should connect. Any other pair must fail. The web port is public, but api and db
# still cannot call it, because default-deny covers what they send as well.
ALLOWED = {
    *((source, "web:8080") for source, namespace in PODS.items() if namespace != "shop"),
    ("web", "api:8080"),
    ("api", "db:8080"),
    *(("prometheus", f"{name}:9090") for name in SERVERS),
}
# A pod that talks to itself through its Service is a separate question, so it is left out.
PAIRS = [(s, t) for s in PODS for t in TARGETS if s != t.split(":")[0]]


def manifests() -> Iterable[dict]:
    for namespace in ("shop", "monitoring"):
        yield {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": namespace}}
    for name, namespace in PODS.items():
        meta = {"name": name, "namespace": namespace, "labels": {"app": name}}
        containers = [
            {
                "name": f"port-{port}",
                "image": IMAGE,
                "args": ["netexec", f"--http-port={port}", "--udp-port=-1"],
                "readinessProbe": {"httpGet": {"path": "/hostname", "port": port}},
            }
            for port in (8080, 9090)
        ]
        spec = {"containers": containers, "terminationGracePeriodSeconds": 0}
        yield {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec}
        ports = [{"name": f"p{port}", "port": port} for port in (8080, 9090)]
        spec = {"selector": {"app": name}, "ports": ports}
        yield {"apiVersion": "v1", "kind": "Service", "metadata": meta, "spec": spec}


def start_pods() -> None:
    kubectl("apply", "-f", "-", stdin=yaml.safe_dump_all(manifests()))
    for name, namespace in PODS.items():
        kubectl("wait", "-n", namespace, "--for=condition=Ready", f"pod/{name}", "--timeout=120s")


def clear_policies() -> None:
    kubectl("delete", "networkpolicy", "--all", "-n", "shop")
    time.sleep(SETTLE)


def apply(*paths: str) -> None:
    for path in paths:
        kubectl("apply", "-f", str(HERE / path))
    time.sleep(SETTLE)


def connect(source: str, addresses: list[str]) -> list[str]:
    """Open one TCP connection per address from inside the source pod: ok, TIMEOUT, REFUSED, DNS."""
    script = 'for a in "$@"; do r=$(/agnhost connect "$a" --timeout=1s 2>&1) && r=ok; echo $r; done'
    namespace, container = PODS[source], "port-8080"
    command = ("exec", "-n", namespace, source, "-c", container, "--", "sh", "-c", script, "sh")
    result = run(*command, *addresses)
    answers = [line.split(":")[0] for line in result.stdout.splitlines()]
    if result.returncode or len(answers) != len(addresses):
        raise RuntimeError(f"probe from {source} failed: {result.stdout}{result.stderr}")
    return answers


def probe() -> dict[tuple[str, str], str]:
    """The result of every pair, by Service IP, so that DNS cannot affect the answer."""
    ips = {name: get("service", name, "-n", PODS[name])["spec"]["clusterIP"] for name in SERVERS}

    def from_pod(source: str) -> dict:
        targets = [t for s, t in PAIRS if s == source]
        addresses = [t.replace(t.split(":")[0], ips[t.split(":")[0]]) for t in targets]
        return {(source, t): r for t, r in zip(targets, connect(source, addresses), strict=True)}

    with ThreadPoolExecutor(4) as pool:
        return {pair: r for part in pool.map(from_pod, PODS) for pair, r in part.items()}


def connected(results: dict) -> set[tuple[str, str]]:
    return {pair for pair, result in results.items() if result == "ok"}


def table(results: dict) -> str:
    """Upper case marks a result that differs from the ALLOWED table."""
    rows = [f"{'':<12}" + "".join(f"{t:<11}" for t in TARGETS)]
    for source in PODS:
        cells = []
        for target in TARGETS:
            if (source, target) not in results:
                cells.append(".")
                continue
            open_now, wanted = results[source, target] == "ok", (source, target) in ALLOWED
            cell = "open" if open_now else "blocked"
            cells.append(cell if open_now == wanted else cell.upper())
        rows.append(f"{source:<12}" + "".join(f"{c:<11}" for c in cells))
    return "\n".join(row.rstrip() for row in rows)


def summary(results: dict) -> str:
    extra, missing = connected(results) - ALLOWED, ALLOWED - connected(results)
    return f"{len(extra)} open that should be blocked, {len(missing)} blocked that should be open"
