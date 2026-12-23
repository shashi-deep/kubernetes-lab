"""Check the auditor against the API server, which has the final word on what is allowed."""

import json
from pathlib import Path

import pytest
import yaml
from kube import get, kubectl, run
from rbac_audit import RBAC, Cluster, Subject, audit, read_objects

pytestmark = pytest.mark.cluster
RISKY = Path(__file__).resolve().parent.parent / "examples" / "risky.yaml"
MEMBERS = {"alice": ["dev-team"], "sam": ["support"]}
SUBJECTS = [
    *(
        Subject("ServiceAccount", name, namespace)
        for namespace, name in [
            ("ci", "build-bot"),
            ("ci", "deployer"),
            ("shop", "web"),
            ("monitoring", "agent"),
            ("tools", "onboarding"),
            ("tools", "helpdesk"),
        ]
    ),
    Subject("User", "alice"),
    Subject("User", "sam"),
]
QUESTIONS = [  # verb, API group, resource, namespace, name
    *(
        (verb, "", resource, namespace, "")
        for verb in ("get", "list", "create")
        for resource in ("secrets", "pods", "pods/exec", "configmaps", "serviceaccounts/token")
        for namespace in ("ci", "shop")
    ),
    *(("create", g, r, "ci", "") for g, r in [("apps", "deployments"), ("batch", "jobs")]),
    ("get", "", "nodes/proxy", None, "node-1"),
    ("impersonate", "", "users", None, "bob"),
    ("impersonate", "", "groups", None, "system:masters"),
    ("impersonate", "", "serviceaccounts", "ci", "deployer"),
    ("bind", RBAC, "clusterroles", None, "cluster-admin"),
    ("escalate", RBAC, "clusterroles", None, "cluster-admin"),
    ("create", RBAC, "clusterrolebindings", None, ""),
    ("*", "*", "*", None, ""),
]
BUILD_POD = """
apiVersion: v1
kind: Pod
metadata: {name: ordinary-build, namespace: ci}
spec:
  serviceAccountName: deployer
  restartPolicy: Never
  containers:
    - name: build
      image: python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e
      command:
        - python
        - -c
        - |
          import base64, json, ssl, urllib.request
          home = "/var/run/secrets/kubernetes.io/serviceaccount/"
          url = "https://kubernetes.default.svc/api/v1/namespaces/vault/secrets/demo"
          token = open(home + "token").read()
          request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
          trust = ssl.create_default_context(cafile=home + "ca.crt")
          secret = json.load(urllib.request.urlopen(request, context=trust))
          print(base64.b64decode(secret["data"]["key"]).decode())
"""


@pytest.fixture(scope="module")
def live():
    kubectl("apply", "-f", str(RISKY))
    kinds = "serviceaccounts,roles,rolebindings,clusterroles,clusterrolebindings"
    return Cluster(get(kinds, "-A")["items"], MEMBERS)


def ask_api_server(subject: Subject, question: tuple) -> dict:
    verb, group, resource, namespace, name = question
    resource, _, subresource = resource.partition("/")
    user = subject.name
    if subject.kind == "ServiceAccount":
        user = f"system:serviceaccount:{subject.namespace}:{subject.name}"
    attributes = {
        "verb": verb,
        "group": group,
        "resource": resource,
        "subresource": subresource,
        "namespace": namespace or "",
        "name": name,
    }
    groups = [g.name for g in Cluster([], MEMBERS).groups(subject)]
    return {
        "apiVersion": "authorization.k8s.io/v1",
        "kind": "SubjectAccessReview",
        "spec": {"user": user, "groups": groups, "resourceAttributes": attributes},
    }


def test_same_answers_as_the_api_server(live):
    cases = [(subject, question) for subject in SUBJECTS for question in QUESTIONS]
    reviews = yaml.safe_dump_all(ask_api_server(*case) for case in cases)
    text, answers = kubectl("create", "-f", "-", "-o", "json", stdin=reviews), []
    while text.strip():
        review, end = json.JSONDecoder().raw_decode(text.strip())
        text = text.strip()[end:]
        answers.append(review["status"]["allowed"])
    files = Cluster(read_objects([RISKY]), MEMBERS)
    for source in (live, files):
        ours = [bool(source.find(subject, *question)) for subject, question in cases]
        wrong = [case for case, a, b in zip(cases, ours, answers, strict=True) if a != b]
        assert not wrong
    print(f"\n{len(answers)} questions, {sum(answers)} allowed, same answer every time")


def test_live_dump_has_every_critical_finding_of_the_files(live):
    def critical(cluster):
        return {f"{f.subject} {f.what}" for f in audit(cluster) if f.level == "critical"}

    expected = critical(Cluster(read_objects([RISKY]), MEMBERS))
    found = critical(live)
    print("\nonly in the live cluster:", *sorted(found - expected), sep="\n  ")
    assert found >= expected


def test_the_build_bot_reads_a_secret_it_has_no_access_to(live):
    if run("get", "namespace", "vault").returncode:
        kubectl("create", "namespace", "vault")
        kubectl(
            "create", "secret", "generic", "demo", "-n", "vault", "--from-literal=key=FAKE-0000"
        )
    bot = "--as=system:serviceaccount:ci:build-bot"
    direct = run("get", "secret", "demo", "-n", "vault", bot)
    assert "Forbidden" in direct.stderr
    kubectl("delete", "pod", "ordinary-build", "-n", "ci", "--ignore-not-found")
    kubectl("create", bot, "-f", "-", stdin=BUILD_POD)
    done = "--for=jsonpath={.status.phase}=Succeeded"
    kubectl("wait", "-n", "ci", "pod/ordinary-build", done, "--timeout=120s")
    logs = kubectl("logs", "-n", "ci", "ordinary-build", bot)
    print(f"\ndirect: {direct.stderr.strip()}\nthrough a pod: {logs.strip()}")
    assert logs.strip() == "FAKE-0000"


def test_exec_needs_create_and_get_alone_is_refused():
    command = ("exec", "-n", "kube-system", "kube-scheduler-kind-control-plane")
    command = (*command, "--as=exec-tester", "--", "kube-scheduler", "--version")
    role = {
        "apiVersion": f"{RBAC}/v1",
        "kind": "Role",
        "metadata": {"name": "exec-tester", "namespace": "kube-system"},
        "rules": [{"apiGroups": [""], "resources": ["pods", "pods/exec"], "verbs": ["get"]}],
    }
    binding = {
        "apiVersion": f"{RBAC}/v1",
        "kind": "RoleBinding",
        "metadata": role["metadata"],
        "roleRef": {"apiGroup": RBAC, "kind": "Role", "name": "exec-tester"},
        "subjects": [{"apiGroup": RBAC, "kind": "User", "name": "exec-tester"}],
    }
    kubectl("apply", "-f", "-", stdin=yaml.safe_dump_all([role, binding]))
    refused = run(*command)
    print(f"\nget only: {refused.stderr.strip()}")
    assert refused.returncode != 0 and "forbidden" in refused.stderr.lower()
    role["rules"][0]["verbs"] = ["get", "create"]
    kubectl("apply", "-f", "-", stdin=yaml.safe_dump(role))
    assert "Kubernetes v" in kubectl(*command)
