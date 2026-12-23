"""An operator without a framework. One Site becomes a ConfigMap, a Deployment, a Service and a
line in a shared route table.

Every pass reads the current state and writes the wanted state, and events only decide when a pass
runs. A pass that was cut short is therefore repaired by the next one. Standard library only.
"""

import datetime
import hashlib
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

GROUP, OWNER = "lab.example.com/v1", "tiny-operator"
FINALIZER = "lab.example.com/remove-route"
ROUTES = "/api/v1/namespaces/edge/configmaps/routes"
IMAGE = "python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e"
CRASHED = Path("/state/crashed")
APPLY, MERGE = "application/apply-patch+yaml", "application/merge-patch+json"


class ApiError(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(f"HTTP {status}: {text}")
        self.status = status


def error_message(body: bytes) -> str:
    """The message in a Status object. An overloaded API server answers in plain text instead."""
    try:
        return json.loads(body).get("message", "")
    except ValueError:
        return body.decode(errors="replace").strip()


class Kube:
    """The few Kubernetes API calls this needs, with the pod's own service account."""

    home = "/var/run/secrets/kubernetes.io/serviceaccount/"

    def __init__(self, crash_after: int = 0):
        self.trust = ssl.create_default_context(cafile=self.home + "ca.crt")
        self.crash_after, self.writes = crash_after, 0

    def open(self, method: str, path: str, body=None, kind="application/json", timeout=10):
        with open(self.home + "token") as file:  # read again each time, because it is rotated
            headers = {"Authorization": f"Bearer {file.read()}", "Content-Type": kind}
        data = json.dumps(body).encode() if body is not None else None
        url = "https://kubernetes.default.svc" + path
        request = urllib.request.Request(url, data, headers, method=method)
        try:
            return urllib.request.urlopen(request, context=self.trust, timeout=timeout)
        except urllib.error.HTTPError as error:
            raise ApiError(error.code, error_message(error.read())) from None

    def get(self, path: str) -> dict | None:
        try:
            with self.open("GET", path) as reply:
                return json.load(reply)
        except ApiError as error:
            if error.status == 404:
                return None
            raise

    def patch(self, path: str, body: dict, kind: str = MERGE) -> dict:
        if kind == APPLY:
            path += f"?fieldManager={OWNER}&force=true"
        with self.open("PATCH", path, body, kind) as reply:
            result = json.load(reply)
        self.wrote(path)
        return result

    def wrote(self, path: str) -> None:
        """For the crash tests: die once, right after write number `crash_after`."""
        self.writes += 1
        if self.writes == self.crash_after and not CRASHED.exists():
            CRASHED.touch()  # on a volume that outlives the container, so the next run is normal
            print(f"test crash after write {self.writes}, {path.split('?')[0]}")
            os._exit(1)

    def wait_for_change(self, path: str, version: str, seconds: int) -> None:
        """Return at the first event, or when the time is up. The event itself is not used."""
        query = f"?watch=1&resourceVersion={version}&timeoutSeconds={seconds}"
        with self.open("GET", path + query, timeout=seconds + 5) as events:
            events.readline()


# --- the wanted state ----------------------------------------------------------------------


def children(site: dict) -> list[tuple[str, dict]]:
    """(API path, object) for everything a Site owns, always in the same order."""
    meta, spec = site["metadata"], site["spec"]
    name, namespace, labels = meta["name"], meta["namespace"], {"site": meta["name"]}
    owner = {
        "apiVersion": GROUP,
        "kind": "Site",
        "name": name,
        "uid": meta["uid"],
        "controller": True,
    }
    base = {"name": name, "namespace": namespace, "ownerReferences": [owner]}
    digest = hashlib.sha256(spec["text"].encode()).hexdigest()[:16]
    container = {
        "name": "web",
        "image": IMAGE,
        "command": ["python", "-m", "http.server", "8080", "--directory", "/site"],
        "readinessProbe": {"httpGet": {"path": "/", "port": 8080}, "periodSeconds": 1},
        "resources": {
            "requests": {"cpu": "10m", "memory": "24Mi"},
            "limits": {"memory": "64Mi"},
        },
        "securityContext": {
            "allowPrivilegeEscalation": False,
            "runAsNonRoot": True,
            "runAsUser": 65532,
        },
        "volumeMounts": [{"name": "site", "mountPath": "/site"}],
    }
    template = {
        # A new text changes this annotation, which makes the Deployment roll.
        "metadata": {"labels": labels, "annotations": {"lab.example.com/text": digest}},
        "spec": {
            "terminationGracePeriodSeconds": 1,
            "containers": [container],
            "volumes": [{"name": "site", "configMap": {"name": name}}],
        },
    }
    core, apps = f"/api/v1/namespaces/{namespace}", f"/apis/apps/v1/namespaces/{namespace}"
    return [
        (
            f"{core}/configmaps/{name}",
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": base,
                "data": {"index.html": spec["text"]},
            },
        ),
        (
            f"{apps}/deployments/{name}",
            {
                "apiVersion": "apps/v1",
                "kind": "Deployment",
                "metadata": base,
                "spec": {
                    "replicas": spec["replicas"],
                    "selector": {"matchLabels": labels},
                    "template": template,
                },
            },
        ),
        (
            f"{core}/services/{name}",
            {
                "apiVersion": "v1",
                "kind": "Service",
                "metadata": base,
                "spec": {"selector": labels, "ports": [{"port": 80, "targetPort": 8080}]},
            },
        ),
    ]


def path_of(site: dict) -> str:
    meta = site["metadata"]
    return f"/apis/{GROUP}/namespaces/{meta['namespace']}/sites/{meta['name']}"


# --- one pass ------------------------------------------------------------------------------


def reconcile(kube, site: dict) -> None:
    meta = site["metadata"]
    route, target = f"{meta['namespace']}.{meta['name']}", f"{meta['name']}.{meta['namespace']}.svc"
    finalizers = meta.get("finalizers", [])
    if "deletionTimestamp" in meta:
        if FINALIZER in finalizers:
            kube.patch(ROUTES, {"data": {route: None}})
            set_finalizers(kube, site, [f for f in finalizers if f != FINALIZER])
        return  # the garbage collector removes the children, through their owner reference
    if FINALIZER not in finalizers:  # before the route exists, or a crash could leave it behind
        set_finalizers(kube, site, [*finalizers, FINALIZER])
    try:
        for path, wanted in children(site):
            current = kube.get(path)
            if current and not owned_by(current, meta["uid"]):
                raise NameTakenError(f"{wanted['kind']} {meta['name']} belongs to something else")
            applied = kube.patch(path, wanted, APPLY)
            if wanted["kind"] == "Deployment":
                deployment = applied
        kube.patch(ROUTES, {"data": {route: target}})
    except (ApiError, NameTakenError) as error:
        reason = "NameTaken" if isinstance(error, NameTakenError) else "ApiError"
        set_status(kube, site, synced=(False, reason, str(error)), ready=(False, reason, ""))
        return
    set_status(
        kube,
        site,
        synced=(True, "Applied", "all objects are applied"),
        ready=pods(deployment),
    )


class NameTakenError(Exception):
    pass


def owned_by(obj: dict, uid: str) -> bool:
    return any(owner["uid"] == uid for owner in obj["metadata"].get("ownerReferences", []))


def pods(deployment: dict) -> tuple[bool, str, str]:
    wanted, status = deployment["spec"]["replicas"], deployment.get("status", {})
    current = status.get("observedGeneration", 0) >= deployment["metadata"].get("generation", 0)
    updated = min(status.get("updatedReplicas", 0), status.get("availableReplicas", 0))
    ready = current and updated == wanted and status.get("replicas", 0) == wanted
    text = f"{updated if current else 0} of {wanted} pods are ready"
    return ready, "PodsReady" if ready else "PodsNotReady", text


def set_finalizers(kube, site: dict, finalizers: list[str]) -> None:
    # The resourceVersion turns a clash with another writer into an error instead of a lost edit.
    version = site["metadata"]["resourceVersion"]
    body = {"metadata": {"finalizers": finalizers, "resourceVersion": version}}
    site["metadata"] = kube.patch(path_of(site), body)["metadata"]


def set_status(kube, site: dict, **conditions: tuple[bool, str, str]) -> None:
    """Write the status only if it says something new, so a quiet pass writes nothing."""
    generation, old = site["metadata"]["generation"], site.get("status", {})
    before = {condition["type"]: condition for condition in old.get("conditions", [])}
    now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    made = []
    for name, (ok, reason, message) in conditions.items():
        kind, status = name.capitalize(), str(ok)
        last = before.get(kind, {})
        since = last["lastTransitionTime"] if last.get("status") == status else now
        made.append(
            {
                "type": kind,
                "status": status,
                "reason": reason,
                "message": message,
                "observedGeneration": generation,
                "lastTransitionTime": since,
            }
        )
    status = {"observedGeneration": generation, "conditions": made}
    if status != old:
        kube.patch(path_of(site) + "/status", {"status": status})


def main() -> None:
    kube = Kube(crash_after=int(os.environ.get("CRASH_AFTER_WRITE", "0")))
    path = f"/apis/{GROUP}/namespaces/sites/sites"
    print("started")
    while True:
        try:
            sites = kube.get(path)
            for site in sites["items"]:
                try:
                    reconcile(kube, site)
                except ApiError as error:  # one broken Site must not stop the others
                    print(f"{site['metadata']['name']}: {error}", file=sys.stderr)
            kube.wait_for_change(path, sites["metadata"]["resourceVersion"], seconds=5)
        except (ApiError, OSError) as error:
            print(error, file=sys.stderr)
            time.sleep(1)


if __name__ == "__main__":
    main()
