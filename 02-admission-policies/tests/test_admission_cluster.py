"""Good and bad manifests against a real API server."""

import copy

import admission
import pytest
from kube import get, kubectl, run, wait_until

pytestmark = pytest.mark.cluster
GOOD, BAD = admission.cases("good"), admission.cases("bad")
NS = ("-n", admission.NAMESPACE)

LEGACY = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: legacy}
spec:
  replicas: 0
  selector: {matchLabels: {app: legacy}}
  template:
    metadata: {labels: {app: legacy}}
    spec:
      containers: [{name: web, image: nginx}]
---
apiVersion: v1
kind: Pod
metadata: {name: legacy}
spec:
  terminationGracePeriodSeconds: 0
  containers: [{name: web, image: "nginx:latest"}]
"""


@pytest.fixture(scope="module", autouse=True)
def without_policies():
    admission.make_namespace()
    admission.remove_policies()
    leftovers = ("pod/debug-target", "pod/image-target", "pod/legacy", "deploy/legacy")
    kubectl("delete", *NS, *leftovers, "--ignore-not-found", "--grace-period=1")
    kubectl("apply", *NS, "-f", "-", stdin=LEGACY)
    return {name: admission.refusal(manifest) for name, manifest in BAD.items()}


@pytest.fixture(scope="module", autouse=True)
def policies(without_policies):
    admission.install_policies()


def test_bad_manifests_are_accepted_without_the_policies(without_policies):
    assert set(without_policies.values()) == {None}


@pytest.mark.parametrize("name", GOOD)
def test_good_manifest_is_accepted(name):
    assert admission.refusal(GOOD[name]) is None


@pytest.mark.parametrize("name", BAD)
def test_bad_manifest_is_refused_with_its_message(name):
    assert admission.refusal(BAD[name]) == BAD[name]["metadata"]["annotations"]["expect"]


def test_privileged_debug_container_is_refused():
    pod = copy.deepcopy(GOOD["version-tag"])
    pod["metadata"]["name"] = "debug-target"
    kubectl("apply", *NS, "-f", "-", stdin=admission.yaml.safe_dump(pod))
    debug = ("debug", *NS, "debug-target", "--image=busybox:1.37.0", "--attach=false")
    allowed = run(*debug, "--profile=general")
    refused = run(*debug, "--profile=sysadmin")
    assert allowed.returncode == 0, allowed.stderr
    assert "not allowed: privileged container debugger" in refused.stderr


def test_image_of_a_running_pod_cannot_be_changed_to_latest():
    pod = copy.deepcopy(GOOD["version-tag"])
    pod["metadata"]["name"] = "image-target"
    kubectl("apply", *NS, "-f", "-", stdin=admission.yaml.safe_dump(pod))
    kubectl("set", "image", *NS, "pod/image-target", "web=nginx:1.29.3")
    refused = run("set", "image", *NS, "pod/image-target", "web=nginx:latest")
    assert "image needs a version tag or a digest: web (nginx:latest)" in refused.stderr


def test_old_pod_can_be_labelled_and_deleted_but_gets_no_debug_container():
    kubectl("label", *NS, "pod/legacy", "team=web")
    debug = run("debug", *NS, "legacy", "--image=busybox:1.37.0", "--attach=false")
    assert "image needs a version tag or a digest: web (nginx:latest)" in debug.stderr
    kubectl("delete", *NS, "pod/legacy", "--cascade=foreground", "--timeout=60s")


def test_old_deployment_can_be_labelled_scaled_and_deleted_but_not_made_worse():
    kubectl("label", *NS, "deploy/legacy", "team=web")
    kubectl("patch", *NS, "deploy/legacy", "-p", '{"spec":{"replicas":1}}')
    worse = run("set", "image", *NS, "deploy/legacy", "web=nginx:latest")
    # It breaks two policies, and the API server does not promise which one it reports.
    assert "image needs a version tag" in worse.stderr or "set cpu and memory" in worse.stderr
    # Foreground deletion ends with an update that removes a finalizer, so it goes through admission.
    kubectl("delete", *NS, "deploy/legacy", "--cascade=foreground", "--timeout=60s")


def test_expressions_pass_type_checking():
    def checked():
        policies = get("validatingadmissionpolicies")["items"]
        return all("typeChecking" in p.get("status", {}) for p in policies) and policies

    for policy in wait_until(checked, "type checking"):
        assert not policy["status"]["typeChecking"].get("expressionWarnings")
