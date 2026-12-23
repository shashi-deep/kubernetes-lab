"""Find risky access in Kubernetes RBAC objects, including access that nobody granted directly.

kubectl get sa,roles,rolebindings,clusterroles,clusterrolebindings -A -o json > rbac.json
python rbac_audit.py rbac.json                 a dump of a live cluster
python rbac_audit.py manifests/                or YAML files in a repo
python rbac_audit.py rbac.json --member alice=dev-team --fail-on critical
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

RBAC = "rbac.authorization.k8s.io"
READ = ("get", "list", "watch")
LEVELS = ("medium", "high", "critical")
EVERYTHING = "can do everything"
TAKEOVER = "Whoever can start a pod or get a token as an account has all of its access."
BUILT_IN = Path(__file__).with_name("builtin-roles.yaml")
# Creating any of these runs a pod, and a pod can use any service account in its namespace.
POD_MAKERS = [
    ("", "pods"),
    ("", "replicationcontrollers"),
    ("apps", "deployments"),
    ("apps", "statefulsets"),
    ("apps", "daemonsets"),
    ("apps", "replicasets"),
    ("batch", "jobs"),
    ("batch", "cronjobs"),
]


@dataclass(frozen=True)
class Subject:
    kind: str  # ServiceAccount, User or Group
    name: str
    namespace: str = ""

    def __str__(self) -> str:
        return f"{self.kind} {self.namespace + '/' if self.namespace else ''}{self.name}"


@dataclass(frozen=True)
class Grant:
    """One RBAC rule, as it reaches one subject through one binding."""

    rule: dict
    scope: str | None  # a namespace, or None for the whole cluster
    path: tuple[str, ...]

    def allows(self, verb: str, group: str, resource: str, name: str = "") -> bool:
        rule = self.rule
        subresource = resource.partition("/")[2]
        return (
            bool({"*", verb} & set(rule.get("verbs", [])))
            and bool({"*", group} & set(rule.get("apiGroups", [])))
            and bool(
                {"*", resource, f"*/{subresource}" if subresource else resource}
                & set(rule.get("resources", []))
            )
            and (not rule.get("resourceNames") or name in rule["resourceNames"])
        )

    def covers(self, namespace: str | None) -> bool:
        return self.scope is None or self.scope == namespace

    def where(self) -> str:
        return f"in namespace {self.scope}" if self.scope else "in the whole cluster"


@dataclass(frozen=True)
class Finding:
    level: str
    subject: Subject
    what: str
    why: str
    path: tuple[str, ...]


# --- reading the objects ------------------------------------------------------------------


def read_objects(paths: Iterable[Path]) -> Iterator[dict]:
    for path in paths:
        files = sorted(path.rglob("*.y*ml")) if path.is_dir() else [path]
        for file in files:
            text = file.read_text("utf-8-sig")
            for doc in [json.loads(text)] if file.suffix == ".json" else yaml.safe_load_all(text):
                if isinstance(doc, dict):
                    yield from doc.get("items", [doc])


class Cluster:
    def __init__(self, objects: Iterable[dict], members: dict[str, list[str]] | None = None):
        self.members = members or {}
        self.roles: dict[tuple[str, str], dict] = {}
        self.accounts: set[Subject] = set()
        self.direct: dict[Subject, list[Grant]] = {}
        bindings = []
        for obj in [*read_objects([BUILT_IN]), *objects]:  # input replaces built-in roles
            kind, meta = obj.get("kind"), obj.get("metadata", {})
            if kind in ("Role", "ClusterRole"):
                namespace = meta.get("namespace", "default") if kind == "Role" else ""
                self.roles[namespace, meta["name"]] = obj
            elif kind in ("RoleBinding", "ClusterRoleBinding"):
                bindings.append(obj)
            elif kind == "ServiceAccount":
                account = Subject(kind, meta["name"], meta.get("namespace", "default"))
                self.accounts.add(account)
        for binding in bindings:
            self._bind(binding)

    def _bind(self, binding: dict) -> None:
        meta, ref = binding["metadata"], binding["roleRef"]
        scope = meta.get("namespace", "default") if binding["kind"] == "RoleBinding" else None
        role_key = (scope if ref["kind"] == "Role" else "", ref["name"])
        step = f"{binding['kind']} {scope + '/' if scope else ''}{meta['name']}"
        for item in binding.get("subjects") or []:
            namespace = item.get("namespace", "") if item["kind"] == "ServiceAccount" else ""
            subject = Subject(item["kind"], item["name"], namespace)
            if subject.kind == "ServiceAccount":
                self.accounts.add(subject)
            grants = self.direct.setdefault(subject, [])
            for rule, role_path in self.rules(role_key):
                grants.append(Grant(rule, scope, (step, *role_path)))

    def rules(self, key: tuple[str, str], seen: tuple = ()) -> Iterator[tuple[dict, tuple]]:
        """The rules of a role. An aggregated ClusterRole gets them from others, by label."""
        role = self.roles.get(key)
        if role is None or key in seen:
            return
        namespace, name = key
        step = f"{role['kind']} {namespace + '/' if namespace else ''}{name}"
        known = []
        for selector in (role.get("aggregationRule") or {}).get("clusterRoleSelectors", []):
            for other_key, other in self.roles.items():
                if other["kind"] == "ClusterRole" and matches(selector, other):
                    for rule, path in self.rules(other_key, (*seen, key)):
                        known.append(rule)
                        yield rule, (f"{step} (aggregated)", *path)
        for rule in role.get("rules") or []:
            if rule not in known:  # a live cluster stores the aggregated copy here as well
                yield rule, (step,)

    # --- questions ------------------------------------------------------------------------

    def groups(self, subject: Subject) -> list[Subject]:
        """Kubernetes adds these groups to every service account and every signed-in user."""
        names = ["system:authenticated"]
        if subject.kind == "ServiceAccount":
            names += ["system:serviceaccounts", f"system:serviceaccounts:{subject.namespace}"]
        names += self.members.get(subject.name, []) if subject.kind == "User" else []
        return [] if subject.kind == "Group" else [Subject("Group", name) for name in names]

    def grants(self, subject: Subject) -> list[Grant]:
        found = list(self.direct.get(subject, []))
        user = f"system:serviceaccount:{subject.namespace}:{subject.name}"
        if subject.kind == "ServiceAccount":  # a binding may name the account as a plain user
            found += self.direct.get(Subject("User", user), [])
        for group in self.groups(subject):
            for grant in self.direct.get(group, []):
                step = f"member of {group}"
                found.append(Grant(grant.rule, grant.scope, (step, *grant.path)))
        return found

    def find(self, subject, verb, group, resource, namespace=None, name="") -> Grant | None:
        for grant in self.grants(subject):
            if grant.covers(namespace) and grant.allows(verb, group, resource, name):
                return grant
        return None


def matches(selector: dict, obj: dict) -> bool:
    labels = obj["metadata"].get("labels") or {}
    if any(labels.get(key) != value for key, value in (selector.get("matchLabels") or {}).items()):
        return False
    for rule in selector.get("matchExpressions") or []:
        key, values = rule["key"], rule.get("values", [])
        ok = {
            "In": labels.get(key) in values,
            "NotIn": labels.get(key) not in values,
            "Exists": key in labels,
            "DoesNotExist": key not in labels,
        }[rule["operator"]]
        if not ok:
            return False
    return True


# --- the checks ---------------------------------------------------------------------------


def direct_risks(grant: Grant) -> Iterator[tuple[str, str, str]]:
    """(level, what, why) for one rule on its own."""
    wide, where = grant.scope is None, grant.where()
    if grant.allows("*", "*", "*"):
        yield (
            "critical" if wide else "high",
            f"{EVERYTHING} {where}",
            "This is cluster-admin." if wide else "It includes every service account token there.",
        )
        return
    rule = grant.rule
    if "*" in rule.get("verbs", []) or "*" in rule.get("resources", []):
        yield (
            "medium",
            f"has a wildcard {where}",
            "It also covers verbs and resources that are added later.",
        )
    if any(grant.allows(verb, "", "secrets") for verb in READ):
        yield (
            "critical" if wide else "high",
            f"can read all secrets {where}",
            "list and watch return the contents too, not only the names.",
        )
    # escalate on clusterroles only counts cluster-wide. bind on them also works in one namespace.
    for verb, targets in (
        ("escalate", ["roles", "clusterroles"] if wide else ["roles"]),
        ("bind", ["roles", "clusterroles"]),
    ):
        if any(grant.allows(verb, RBAC, target) for target in targets):
            what = f"has the {verb} verb on roles {where}"
        elif verb == "bind" and grant.allows(verb, RBAC, "clusterroles", "cluster-admin"):
            what = f"can bind the role cluster-admin {where}"
        else:
            continue
        yield (
            "critical" if wide else "high",
            what,
            "It switches off the rule that you can only hand out access you already have.",
        )
    people = [kind for kind in ("users", "groups") if grant.allows("impersonate", "", kind)]
    whom = f"all {' and '.join(people)}" if people else "the group system:masters"
    if wide and (people or grant.allows("impersonate", "", "groups", "system:masters")):
        yield (
            "critical",
            f"can impersonate {whom}",
            "Acting as the group system:masters skips RBAC completely.",
        )
    if wide and any(grant.allows(verb, "", "nodes/proxy") for verb in ("get", "create")):
        yield (
            "critical",
            "can reach the kubelet through nodes/proxy",
            "get is enough to run commands in pods, and it skips admission and audit logs.",
        )
    if grant.allows("create", "", "pods/exec"):  # since Kubernetes 1.35, get alone is not enough
        yield (
            "high",
            f"can run commands in any pod {where}",
            "That gives the token and the mounted secrets of every pod there.",
        )


def takeovers(cluster: Cluster, subject: Subject) -> Iterator[tuple[Subject, str, Grant]]:
    """Service accounts this subject can act as, with the way in."""
    for account in sorted(cluster.accounts, key=str):
        namespace = account.namespace
        for group, resource in POD_MAKERS:
            if grant := cluster.find(subject, "create", group, resource, namespace):
                yield account, f"create {resource} in {namespace}", grant
                break
        else:
            args = (subject, "create", "", "serviceaccounts/token", namespace, account.name)
            if grant := cluster.find(*args):
                yield account, f"create a token for {account.name}", grant
            args = (subject, "impersonate", "", "serviceaccounts", namespace, account.name)
            if grant := cluster.find(*args):
                yield account, f"impersonate {account.name}", grant


def worst_risk(cluster: Cluster, subject: Subject) -> tuple[str, Grant] | None:
    """The most serious cluster-wide access this subject has, admin first."""
    risks = [
        (what, grant)
        for grant in cluster.grants(subject)
        for level, what, _ in direct_risks(grant)
        if level == "critical"
    ]
    return min(risks, key=lambda risk: (not risk[0].startswith(EVERYTHING), risk[0]), default=None)


def escalations(cluster: Cluster, start: Subject) -> Iterator[Finding]:
    """Follow takeovers from account to account, looking for cluster-wide access."""
    if worst_risk(cluster, start):
        return
    best = None
    queue: list[tuple[Subject, tuple[str, ...]]] = [(start, ())]
    seen = {start}
    while queue:
        current, path = queue.pop(0)
        for account, way, grant in takeovers(cluster, current):
            if account in seen:
                continue
            seen.add(account)
            here = (*path, *grant.path, way, f"act as {account}")
            queue.append((account, here))
            if risk := worst_risk(cluster, account):
                what, last = risk
                admin = what.startswith(EVERYTHING)
                if best is None or admin:
                    text = f"can become {account}, which {what}"
                    best = Finding("critical", start, text, TAKEOVER, (*here, *last.path))
                if admin:
                    yield best
                    return
    if best:
        yield best


def audit(cluster: Cluster, include_system: bool = False) -> list[Finding]:
    found = []
    for subject, grants in cluster.direct.items():
        if skip(subject, include_system):
            continue
        for grant in grants:
            for level, what, why in direct_risks(grant):
                found.append(Finding(level, subject, what, why, grant.path))
    people = {s for s in cluster.direct if s.kind != "ServiceAccount"}
    people |= {Subject("User", name) for name in cluster.members}
    for subject in sorted(people | cluster.accounts, key=str):
        if not skip(subject, include_system):
            found += escalations(cluster, subject)
    unique = {(f.subject, f.what): f for f in reversed(found)}
    return sorted(unique.values(), key=lambda f: (-LEVELS.index(f.level), str(f.subject), f.what))


def skip(subject: Subject, include_system: bool) -> bool:
    """Leave out the accounts Kubernetes creates for itself, but not the groups it defines."""
    if include_system:
        return False
    if subject.kind == "ServiceAccount":
        return subject.namespace == "kube-system"
    return subject.name in ("system:masters", "system:nodes") or subject.name.startswith(
        ("system:kube-", "kubeadm:", "system:bootstrappers", "system:monitoring")
    )


def report(findings: list[Finding], cluster: Cluster) -> str:
    lines = []
    for f in findings:
        lines.append(f"{f.level.upper():<9}{f.subject} {f.what}")
        lines.append(f"         why:  {f.why}")
        lines.append(f"         path: {' -> '.join(f.path)}")
        if f.subject.kind == "Group":
            inside = sorted(str(a) for a in cluster.accounts if f.subject in cluster.groups(a))
            users = [u for u, groups in cluster.members.items() if f.subject.name in groups]
            who = ", ".join([*inside, *(f"User {u}" for u in users)]) or "members not known"
            lines.append(f"         who:  {who}")
    counts = ", ".join(f"{sum(f.level == x for f in findings)} {x}" for x in reversed(LEVELS))
    return "\n".join([*lines, counts])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--member", action="append", default=[], metavar="USER=GROUP")
    parser.add_argument("--include-system", action="store_true")
    parser.add_argument("--fail-on", choices=LEVELS, default="high")
    args = parser.parse_args()
    members: dict[str, list[str]] = {}
    for pair in args.member:
        user, _, group = pair.partition("=")
        if not (user and group):
            parser.error(f"--member needs USER=GROUP, not {pair!r}")
        members.setdefault(user, []).append(group)
    cluster = Cluster(read_objects(args.paths), members)
    findings = audit(cluster, args.include_system)
    print(report(findings, cluster))
    return int(any(LEVELS.index(f.level) >= LEVELS.index(args.fail_on) for f in findings))


if __name__ == "__main__":
    sys.exit(main())
