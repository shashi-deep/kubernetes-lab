"""The auditor on small sets of objects, no cluster needed."""

from pathlib import Path

import pytest
from rbac_audit import RBAC, Cluster, Subject, audit, main, read_objects

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def rule(verbs, resources, groups=("",), names=()):
    made = {"verbs": list(verbs), "resources": list(resources), "apiGroups": list(groups)}
    return {**made, "resourceNames": list(names)} if names else made


def cluster_role(name, *rules, labels=None, collects=None):
    role = {"kind": "ClusterRole", "metadata": {"name": name, "labels": labels or {}}}
    if collects:
        role["aggregationRule"] = {"clusterRoleSelectors": [{"matchLabels": collects}]}
    return {**role, "rules": list(rules)}


def bind(role, *subjects, namespace=None):
    meta = {"name": f"bind-{role}", **({"namespace": namespace} if namespace else {})}
    kind = "RoleBinding" if namespace else "ClusterRoleBinding"
    ref = {"kind": "ClusterRole", "name": role}
    return {"kind": kind, "metadata": meta, "roleRef": ref, "subjects": list(subjects)}


def account(name, namespace="app"):
    return {"kind": "ServiceAccount", "name": name, "namespace": namespace}


def titles(*objects, members=None):
    return {f"{f.subject} {f.what}" for f in audit(Cluster(objects, members))}


@pytest.fixture(scope="module")
def risky():
    objects = read_objects([EXAMPLES / "risky.yaml"])
    return audit(Cluster(objects, {"alice": ["dev-team"]}))


def test_fixed_example_is_clean():
    objects = read_objects([EXAMPLES / "fixed.yaml"])
    assert audit(Cluster(objects, {"alice": ["dev-team"]})) == []


@pytest.mark.parametrize(
    "subject",
    ["ServiceAccount ci/build-bot", "User alice", "Group support", "ServiceAccount tools/helpdesk"],
)
def test_risky_example_names_the_subject(risky, subject):
    assert any(str(f.subject) == subject and f.level == "critical" for f in risky)


def test_path_through_aggregation_names_the_role_with_the_label(risky):
    finding = next(f for f in risky if str(f.subject) == "Group support")
    assert finding.path[-2:] == ("ClusterRole view (aggregated)", "ClusterRole backup-status")


def test_stored_copy_of_an_aggregated_rule_is_not_reported_twice():
    secrets = rule(["get"], ["secrets"])
    label = {"collect": "me"}
    objects = [
        cluster_role("top", secrets, collects=label),
        cluster_role("part", secrets, labels=label),
        bind("top", account("a")),
    ]
    (finding,) = audit(Cluster(objects))
    assert finding.path[-1] == "ClusterRole part"


@pytest.mark.parametrize("group", ["system:serviceaccounts", "system:serviceaccounts:app"])
def test_pod_starter_inherits_through_the_built_in_groups(group):
    start = cluster_role("start", rule(["create"], ["jobs"], ["batch"]))
    admin = bind("cluster-admin", account("boss"))
    found = titles(
        start,
        bind("start", {"kind": "Group", "name": group}, namespace="app"),
        admin,
        {"kind": "ServiceAccount", "metadata": {"name": "small", "namespace": "app"}},
    )
    assert (
        "ServiceAccount app/small can become ServiceAccount app/boss, "
        "which can do everything in the whole cluster" in found
    )


def test_takeovers_are_followed_over_two_steps():
    found = titles(
        cluster_role("start", rule(["create"], ["pods"])),
        cluster_role("token", rule(["create"], ["serviceaccounts/token"], names=["boss"])),
        bind("start", account("one"), namespace="app"),
        bind("token", account("two"), namespace="ops"),
        bind("cluster-admin", account("boss", "ops")),
    )
    assert any(
        t.startswith("ServiceAccount app/one can become ServiceAccount ops/b") for t in found
    )


def test_other_namespaces_are_out_of_reach():
    found = titles(
        cluster_role("start", rule(["create"], ["pods"])),
        bind("start", account("one"), namespace="app"),
        bind("cluster-admin", account("boss", "ops")),
    )
    assert not any("app/one" in title for title in found)


@pytest.mark.parametrize(
    ("made", "level"),
    [
        (rule(["get"], ["secrets"]), "critical"),
        (rule(["watch"], ["*"]), "critical"),
        (rule(["get"], ["secrets"], names=["one"]), None),
        (rule(["create"], ["secrets"]), None),
        (rule(["escalate"], ["clusterroles"], [RBAC]), "critical"),
        (rule(["bind"], ["*"], ["*"]), "critical"),
        (rule(["bind"], ["clusterroles"], [RBAC], names=["cluster-admin"]), "critical"),
        (rule(["bind"], ["clusterroles"], [RBAC], names=["view"]), None),
        (rule(["impersonate"], ["groups"]), "critical"),
        (rule(["impersonate"], ["groups"], names=["system:masters"]), "critical"),
        (rule(["impersonate"], ["users"], names=["test-user"]), None),
        (rule(["get"], ["nodes/proxy"]), "critical"),
        (rule(["get"], ["*/proxy"]), "critical"),
        (rule(["create"], ["pods/exec"]), "high"),
        (rule(["get"], ["pods/exec"]), None),
        (rule(["*"], ["configmaps"]), "medium"),
        (rule(["get"], ["configmaps"]), None),
    ],
)
def test_worst_level_of_one_rule(made, level):
    found = audit(Cluster([cluster_role("r", made), bind("r", account("a"))]))
    assert (found[0].level if found else None) == level


def test_account_bound_as_a_plain_user_name():
    user = {"kind": "User", "name": "system:serviceaccount:app:a"}
    objects = [
        {"kind": "ServiceAccount", "metadata": {"name": "a", "namespace": "app"}},
        cluster_role("r", rule(["get"], ["secrets"])),
        bind("r", user),
    ]
    subject = Subject("ServiceAccount", "a", "app")
    assert Cluster(objects).find(subject, "get", "", "secrets", "anywhere")


@pytest.mark.parametrize("member", ["alice", "alice=", "=dev-team"])
def test_an_incomplete_member_option_is_refused(monkeypatch, capsys, member):
    command = ["rbac_audit.py", str(EXAMPLES / "fixed.yaml"), "--member", member]
    monkeypatch.setattr("sys.argv", command)
    with pytest.raises(SystemExit) as stopped:
        main()
    assert stopped.value.code == 2
    assert "USER=GROUP" in capsys.readouterr().err
