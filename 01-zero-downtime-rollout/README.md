# Zero-downtime rolling update

With default settings, a rolling update drops requests even though it replaces pods one at a time. This
project counts the failed requests on a real cluster, adds one fix at a time, and counts again.

The app is a web server that needs 6 seconds to start and 0.2 seconds per request. There are 3 replicas
and 100 requests per second.

## Run it

You need Linux, Docker and [uv](https://docs.astral.sh/uv/).

```
tools/cluster.sh 01-zero-downtime-rollout
export PATH="$PWD/.bin:$PATH"
uv run python 01-zero-downtime-rollout/demo.py          # before and after
uv run python 01-zero-downtime-rollout/demo.py steps    # after each part of the fix
uv run python 01-zero-downtime-rollout/demo.py drain    # a node drain
uv run pytest 01-zero-downtime-rollout --cluster        # all of it, about six minutes
```

From the cluster tests in CI, without the column that lists the types of error:

```
rollout, 1-before            741 sent    452 failed   61.0%
rollout, 2-readiness        2842 sent    102 failed    3.6%
rollout, 3-graceful-stop    2818 sent     72 failed    2.6%
rollout, 4-prestop-delay    3339 sent      0 failed    0.0%

drain, no budget            1304 sent    146 failed   11.2%
drain, with budget          3306 sent      0 failed    0.0%
```

The failure counts before the full fix vary between runs. In eight measurements, the first line was between
39.4% and 62.6%. The tests require 0 failures for the two lines with the full fix.

## What each step changes

1. Without a readiness probe, a pod counts as ready when its process starts. The old pods are gone before
   the new ones listen, and most requests get "connection refused".
2. A readiness probe makes the rollout wait for the new pods. The remaining failures happen when old pods
   stop.
3. With a graceful stop, the server finishes its open requests on SIGTERM. Answers that were cut off fell
   from 20 to 0. New connections still fail, because nodes keep sending them to a pod that has stopped.
4. A 5 second preStop sleep covers that gap. Kubernetes stops the pod and takes it out of the Service at
   the same time, and the sleep keeps the pod serving until every node has removed it.

A node drain needs one more object. If all three pods run on that node, they all leave together, and the
fix above is not enough. A [PodDisruptionBudget](pdb.yaml) makes them leave one by one. It has no effect on
a rolling update, which follows `maxSurge` and `maxUnavailable` instead.

## Stale connection entries in the measurement

Connections to a dead pod stay in the node's connection table for up to two minutes, and kube-proxy only
cleans up such entries for UDP. If the load generator uses the same source port again, the new connection
follows the old entry to a pod that no longer exists.

With one load generator pod for all measurements, this added 9 to 25 failures to the full fix when it ran
after the broken setups. The source ports of 25 failures in two runs were compared with the connection
table, and all 25 had an old entry. With a new load generator pod, and so a new address, 0 of 6873 requests
failed. Every measurement therefore starts a new pod. A real client that sends many requests from one
address could see the same effect shortly after an outage.

## Limits

- 5 seconds is enough for this three-node kind cluster. Large clusters and cloud load balancers are not
  tested and can need longer. `terminationGracePeriodSeconds` must cover the sleep and the slowest request.
- Each request opens a new connection. Keep-alive is not tested and the server does not support it. Clients
  that keep connections open need the server to close them while it stops.
- The load generator runs inside the cluster and calls the Service address. Ingress is not tested.
- The result covers 100 requests per second for about 30 seconds per measurement.

## Sources

- [Pod termination](https://kubernetes.io/docs/concepts/workloads/pods/pod-termination/) and
  [container lifecycle hooks](https://kubernetes.io/docs/concepts/containers/container-lifecycle-hooks/).
  The kubelet runs the `sleep` hook itself, so the image needs no shell.
- [Disruptions](https://kubernetes.io/docs/concepts/workloads/pods/disruptions/): budgets do not limit
  rolling updates.
- [cleanup.go](https://github.com/kubernetes/kubernetes/blob/v1.37.0/pkg/proxy/conntrack/cleanup.go) in
  kube-proxy and the [kernel timeouts](https://docs.kernel.org/networking/nf_conntrack-sysctl.html).
