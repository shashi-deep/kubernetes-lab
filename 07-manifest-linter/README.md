# Manifest linter for outages

A linter for manifests that `kubectl apply` accepts and that cause an outage later. Examples are a Service
that selects nothing, a disruption budget that blocks every node upgrade, and a liveness probe that
restarts all pods when the database is slow. Each finding says what will happen and how to fix it.

## Run it

```
uv run python 07-manifest-linter/demo.py
uv run python 07-manifest-linter/lint.py path/to/manifests/
helm template my-chart | uv run python 07-manifest-linter/lint.py -
```

It exits 1 if it finds anything. Part of the output for `examples/bad.yaml`:

```
PodDisruptionBudget default/shop: minAvailable: 1 with 1 replica of Deployment default/shop allows no eviction [blocking-pdb]
    why: kubectl drain waits forever, so node upgrades stop, or someone forces them.
    fix: Run one more replica, or use maxUnavailable: 1.
Service default/cart: selects app=cart, tier=api, and no workload in these files has those labels [selector-mismatch]
    why: The Service exists and resolves, but it has no endpoints. Every connection fails.
    fix: Closest pod labels: app=cart, tier=backend.
7 problems
```

## Rules confirmed on a cluster

CI applies the bad and the good example to a three-node kind cluster and causes the event that the rule
warns about:

| Rule | What the test does | Bad example | Good example |
| --- | --- | --- | --- |
| `blocking-pdb` | drain the node, 30 s limit | timed out | drained |
| `selector-mismatch` | count the endpoints | 0 | 2 |
| `unknown-target-port` | count the ports with endpoints | 0 | 1 |
| `liveness-equals-readiness` | make the dependency fail | every pod restarted | no restarts, pods left the Service |
| `replicas-with-hpa` | deploy again while at 5 replicas | back to 2 | still 5 |
| `no-readiness-probe` | see [project 01](../01-zero-downtime-rollout) | requests fail in a rollout | |
| `no-memory-limit` | not tested here | | |

## How it works

- All files are read first, because most of these mistakes are two objects that do not fit together.
- For a budget it works out how many pods may be evicted, over all workloads the budget covers. Percentages
  round up, as in Kubernetes, and if there is an autoscaler it uses `minReplicas`.
- The same check for liveness and readiness is fine if liveness is more patient. The Kubernetes docs call
  that a common pattern, so only an equal or shorter patience is reported.
- A missing liveness probe is not reported, because it is safer than a wrong one.
- Sidecars (init containers with `restartPolicy: Always`) are checked, other init containers are not.

## Limits

- It only knows the files it gets. A Service whose pods come from another repo is reported as a mismatch
  if there are other workloads in the same namespace. Use `--ignore selector-mismatch` there.
- Only Deployments, StatefulSets and DaemonSets count as workloads. A Service for a bare Pod or a custom
  workload type is reported in the same way.
- It does not check the manifests against a schema. `kubectl apply --dry-run=server` does.
- The set of rules is narrow. The tools below cover far more and can run next to it.

## Sources and other tools

- [Probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/),
  [disruption budgets](https://kubernetes.io/docs/tasks/run-application/configure-pdb/) and
  [moving a Deployment to an HPA](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/#migrating-deployments-and-statefulsets-to-horizontal-autoscaling)
- [kube-linter](https://github.com/stackrox/kube-linter), [kube-score](https://github.com/zegl/kube-score) and
  [Polaris](https://github.com/FairwindsOps/polaris) also check manifest files.
