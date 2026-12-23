# kubernetes-lab

Reproductions and fixes for common Kubernetes problems: requests lost in a rollout, unsafe pods, open
network paths, indirect admin access, half-built objects, unstable autoscaling, manifests that cause an
outage and GPU jobs that block each other. Each project shows the problem happening and tests the fix.

The cluster tests run in GitHub Actions on a [kind](https://kind.sigs.k8s.io/) cluster with Kubernetes
1.37.0. The output in each README is copied from those runs.

| Project | Problem | Approach and result |
| --- | --- | --- |
| [01-zero-downtime-rollout](01-zero-downtime-rollout) | A rolling update drops requests | Readiness probe, graceful stop and preStop delay. 0 of 3339 requests failed, compared with 452 of 741 before |
| [02-admission-policies](02-admission-policies) | Unsafe pods get past review | CEL policies in the API server, tested with manifests that must be refused and others that must be accepted |
| [03-network-policy-tests](03-network-policy-tests) | It is unclear what a NetworkPolicy really allows | Every connection between the pods is tried and compared with a table. 22 were wrongly open before, 0 after |
| [04-rbac-auditor](04-rbac-auditor) | Harmless-looking access leads to cluster-admin | An auditor that follows groups, aggregated roles and service accounts. Same answer as the API server on 320 of 320 questions |
| [05-tiny-operator](05-tiny-operator) | An operator that crashes partway leaves objects half built | A loop that compares state, tested with a crash after each of its 6 writes |
| [06-hpa-behaviour-lab](06-hpa-behaviour-lab) | The autoscaler flaps, or reacts too late | A simulator that matches the real controller on 180 of 180 decisions |
| [07-manifest-linter](07-manifest-linter) | Valid manifests cause an outage later | A linter that states the consequence of each mistake, with most of its rules confirmed on a cluster |
| [08-gpu-gang-scheduling](08-gpu-gang-scheduling) | Training jobs each hold some of the GPUs and wait for the rest | Gang scheduling in Kubernetes 1.37 with pretend GPUs. 3 of 5 rounds got stuck without it, 0 of 5 with it |

## Run it

You need [uv](https://docs.astral.sh/uv/). The demos of 04, 06 and 07 need no cluster:

```
uv run python 04-rbac-auditor/demo.py
uv run python 06-hpa-behaviour-lab/demo.py
uv run python 07-manifest-linter/demo.py
uv run pytest
```

The others need Linux and Docker. The script downloads pinned versions of kind and kubectl, checks their
checksums, and creates the cluster that project needs. It replaces an existing kind cluster called `kind`.

```
tools/cluster.sh 05-tiny-operator
export PATH="$PWD/.bin:$PATH"
uv run python 05-tiny-operator/demo.py
uv run pytest 05-tiny-operator --cluster
```

## Layout

- Each folder has its own README with the problem, real output, how it works and its limits.
- `tools/cluster.sh` creates the cluster, and `tools/kube.py` is a thin wrapper around kubectl.
- CI runs one job per project. Tools are pinned by version and checksum, actions by commit, and images by
  digest where the tests depend on them.

## Scope and limits

- The tests use kind clusters with one to three nodes on one CI machine. Large clusters, cloud load
  balancers and ingress are not tested.
- Everything is checked against Kubernetes 1.37.0 only.
- Names, traffic and secrets are invented.
