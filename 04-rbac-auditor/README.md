# RBAC auditor that follows indirect access

The dangerous permission is rarely called cluster-admin. It is "may start pods in the namespace where
the deployer account lives". This tool reads RBAC objects and reports risky access together with the
path that leads to it, including paths through groups, aggregated roles and other accounts.

## Run it

No cluster needed for the demo:

```
uv run python 04-rbac-auditor/demo.py
uv run pytest 04-rbac-auditor
```

On your own cluster or repo:

```
kubectl get sa,roles,rolebindings,clusterroles,clusterrolebindings -A -o json > rbac.json
uv run python 04-rbac-auditor/rbac_audit.py rbac.json --member alice=dev-team
uv run python 04-rbac-auditor/rbac_audit.py manifests/ --fail-on critical
```

It exits 1 if it finds something at or above `--fail-on`. Three of the eleven findings in
`examples/risky.yaml`:

```
CRITICAL ServiceAccount ci/build-bot can become ServiceAccount ci/deployer, which can do everything in the whole cluster
         why:  Whoever can start a pod or get a token as an account has all of its access.
         path: RoleBinding ci/build-bot -> Role ci/start-builds -> create pods in ci -> act as ServiceAccount ci/deployer -> ClusterRoleBinding ci-deployer -> ClusterRole cluster-admin
CRITICAL Group support can read all secrets in the whole cluster
         why:  list and watch return the contents too, not only the names.
         path: ClusterRoleBinding support-view -> ClusterRole view (aggregated) -> ClusterRole backup-status
         who:  members not known
HIGH     Group system:serviceaccounts:shop can read all secrets in namespace shop
         why:  list and watch return the contents too, not only the names.
         path: RoleBinding shop/everyone-reads-config -> Role shop/read-config
         who:  ServiceAccount shop/web
```

`examples/fixed.yaml` does the same jobs with narrower rules, and gives 0 findings.

## Is it right?

CI applies the risky example to a kind cluster and checks two things against the API server:

- **Same decisions.** 8 subjects times 40 questions, asked as SubjectAccessReviews. The auditor gave
  the same answer to all 320, from a live dump and from the YAML files alone.
- **The first finding is real.** The build bot may not read a secret in another namespace. It starts
  a pod that uses the deployer account, and reads the same secret from the pod log:

```
direct: Error from server (Forbidden): secrets "demo" is forbidden: User "system:serviceaccount:ci:build-bot" cannot get resource "secrets" in API group "" in the namespace "vault"
through a pod: FAKE-0000
```

## How it works

1. Every rule is followed from subject to binding to role. For an aggregated ClusterRole it finds the
   labelled role that supplied the rule, because that is the one to fix.
2. Service accounts get the groups Kubernetes adds by itself, such as `system:serviceaccounts:shop`.
3. Each rule is checked for wildcards, secret reads, `escalate`, `bind`, `impersonate`, `pods/exec`
   and `nodes/proxy`.
4. From each subject it walks to the accounts it can act as (start a pod, create a token, impersonate)
   and on from there, until one has cluster-wide access.

## Limits

- Kubernetes does not store who is in a group. Pass it with `--member`, or groups show as unknown.
- `system:masters` skips RBAC, so client certificates with that group are invisible here.
- Admission rules can block the pod that a path relies on. The tool does not know about them.
- Not covered: webhook configuration, certificate signing, creating PersistentVolumes, and the finer
  impersonation verbs that are beta since Kubernetes 1.36.
- For YAML files it uses a short copy of the built-in roles, in `builtin-roles.yaml`.

## Sources and other tools

- [RBAC good practices](https://kubernetes.io/docs/concepts/security/rbac-good-practices/) explains
  each risk, including why `get` on `nodes/proxy` is not read-only.
- The matching follows [evaluation_helpers.go](https://github.com/kubernetes/kubernetes/blob/v1.37.0/pkg/apis/rbac/v1/evaluation_helpers.go).
- [rbac-police](https://github.com/PaloAltoNetworks/rbac-police) and
  [KubiScan](https://github.com/cyberark/KubiScan) look for many more risky permissions.
