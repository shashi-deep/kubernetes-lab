"""Run the operator in a cluster and look at what it did."""

import json
from pathlib import Path

import yaml
from kube import get, kubectl, run, wait_until

HERE = Path(__file__).resolve().parent
OPERATOR = ("-n", "edge", "deploy/tiny-operator")


def install(script: str = "controller.py", crash_after: int = 0) -> None:
    """Start from no Sites and a fresh operator pod."""
    kubectl("apply", "-f", str(HERE / "deploy" / "crd.yaml"))
    kubectl("wait", "--for=condition=Established", "crd/sites.lab.example.com", "--timeout=30s")
    kubectl("apply", "-f", str(HERE / "deploy" / "operator.yaml"))
    code = {name: (HERE / name).read_text("utf-8") for name in ("controller.py", "naive.py")}
    meta = {"name": "tiny-operator", "namespace": "edge"}
    config = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta, "data": code}
    kubectl("apply", "-f", "-", stdin=yaml.safe_dump(config))
    kubectl("delete", "sites", "--all", "-n", "sites", "--timeout=60s")
    scale(0)
    container = {
        "name": "operator",
        "command": ["python", "-u", f"/app/{script}"],
        "env": [{"name": "CRASH_AFTER_WRITE", "value": str(crash_after)}],
    }
    patch = {"spec": {"replicas": 1, "template": {"spec": {"containers": [container]}}}}
    kubectl("patch", *OPERATOR, "-p", json.dumps(patch))
    kubectl("rollout", "status", *OPERATOR, "--timeout=90s")


def scale(replicas: int) -> None:
    kubectl("scale", *OPERATOR, f"--replicas={replicas}")
    wait_until(lambda: len(operator_pods()) == replicas, f"{replicas} operator pods")


def operator_pods() -> list[dict]:
    return get("pods", "-n", "edge", "-l", "app=tiny-operator")["items"]


def restarts() -> int:
    (pod,) = operator_pods()
    return pod["status"]["containerStatuses"][0]["restartCount"]


def make_site(name: str, text: str, replicas: int = 1) -> None:
    site = {
        "apiVersion": "lab.example.com/v1",
        "kind": "Site",
        "metadata": {"name": name, "namespace": "sites"},
        "spec": {"text": text, "replicas": replicas},
    }
    kubectl("apply", "-f", "-", stdin=yaml.safe_dump(site))


def condition(name: str, kind: str = "Ready") -> dict:
    site = get("site", name, "-n", "sites")
    found = [c for c in site.get("status", {}).get("conditions", []) if c["type"] == kind]
    return found[0] if found else {"status": "Unknown", "reason": "", "message": ""}


def wait_ready(name: str) -> None:
    wait_until(lambda: condition(name)["status"] == "True", f"site {name}", timeout=60)


def objects(name: str) -> dict[str, dict | None]:
    """The three children of a Site and its route, as they are now."""
    found: dict[str, dict | None] = {}
    for kind in ("configmap", "deployment", "service"):
        result = run("get", kind, name, "-n", "sites", "-o", "json")
        found[kind] = json.loads(result.stdout) if result.returncode == 0 else None
    routes = get("configmap", "routes", "-n", "edge").get("data", {})
    found["route"] = routes.get(f"sites.{name}")
    return found


def page(name: str) -> str:
    return kubectl("get", "--raw", f"/api/v1/namespaces/sites/services/{name}:80/proxy/")
