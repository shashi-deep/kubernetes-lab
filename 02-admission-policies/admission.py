"""Install the policies, and ask a real API server what it thinks of a manifest."""

from pathlib import Path

import yaml
from kube import KubectlError, kubectl, run, wait_until

HERE = Path(__file__).resolve().parent
POLICIES = sorted((HERE / "policies").glob("*.yaml"))
BINDINGS = HERE / "bindings.yaml"
NAMESPACE = "policy-demo"


def cases(name: str) -> dict[str, dict]:
    docs = yaml.safe_load_all((HERE / "cases" / f"{name}.yaml").read_text("utf-8"))
    return {doc["metadata"]["name"]: doc for doc in docs}


def refusal(manifest: dict) -> str | None:
    """None if the API server accepts the manifest, else its message. Nothing is stored."""
    text = yaml.safe_dump(manifest)
    result = run("apply", "--dry-run=server", "-n", NAMESPACE, "-f", "-", stdin=text)
    if result.returncode == 0:
        return None
    if "ValidatingAdmissionPolicy" not in result.stderr:
        raise KubectlError(result.stderr)
    return result.stderr.strip().split("denied request: ")[-1]


def make_namespace() -> None:
    manifest = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NAMESPACE}}
    kubectl("apply", "-f", "-", stdin=yaml.safe_dump(manifest))
    wait_until(
        lambda: run("get", "serviceaccount", "default", "-n", NAMESPACE).returncode == 0,
        "the default service account",
    )


def remove_policies() -> None:
    for path in [BINDINGS, *POLICIES]:
        kubectl("delete", "--ignore-not-found", "-f", str(path))
    bad = cases("bad").values()
    wait_until(lambda: not any(map(refusal, bad)), "the policies to go away")


def install_policies() -> None:
    for path in [*POLICIES, BINDINGS]:
        kubectl("apply", "-f", str(path))
    bad = cases("bad").values()
    wait_until(lambda: all(map(refusal, bad)), "the policies to take effect")
