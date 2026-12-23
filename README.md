# kubernetes-lab

Seven small Kubernetes projects. Each takes one problem that people run into, shows it happening, and
shows a fix that is tested. The cluster tests run in GitHub Actions on a real
[kind](https://kind.sigs.k8s.io/) cluster with Kubernetes 1.37.0, and the output in each README is copied
from those runs.

| Project | Problem | Result |
| --- | --- | --- |
| [01-zero-downtime-rollout](01-zero-downtime-rollout) | A rolling update drops requests | 528 of 843 requests failed before, 0 of 3231 with the full fix |
| [02-admission-policies](02-admission-policies) | Bad pods get past review | 7 of 7 bad manifests refused with the right message, 6 of 6 good ones accepted |
| [03-network-policy-tests](03-network-policy-tests) | Nobody knows what a NetworkPolicy really allows | 30 connections tested: 22 wrongly open before, 0 after, and one extra dash reopens 3 |
| [04-rbac-auditor](04-rbac-auditor) | Harmless-looking access leads to cluster-admin | Same answer as the API server on 320 of 320 questions |
| [05-tiny-operator](05-tiny-operator) | An operator that crashes halfway leaves things half built | Recovers from a crash after each of its 6 writes |
| [06-hpa-behaviour-lab](06-hpa-behaviour-lab) | The autoscaler flaps, or arrives too late | Simulator matches the real controller on 180 of 180 decisions |
| [07-manifest-linter](07-manifest-linter) | Valid manifests that cause an outage later | 7 rules, 5 of them shown to be true on a cluster |

## Run it

You need [uv](https://docs.astral.sh/uv/). Three demos need no cluster:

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
- CI runs one job per project. Tools are pinned by version and checksum, actions by commit, images by
  digest where the tests depend on them.

Everything here is synthetic: names, traffic and secrets are invented.
