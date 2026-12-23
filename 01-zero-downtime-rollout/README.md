# A rolling update that drops no requests

A Deployment replaces pods one at a time, so an update should not hurt. With the defaults it does: in
this lab about half of the requests failed during the update. This project counts them on a real cluster,
adds one fix at a time, and counts again.

The app is a small web server that needs 6 seconds to start and 0.2 seconds per request. There are 3
replicas and 100 requests per second.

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
rollout, 1-before            843 sent    528 failed   62.6%
rollout, 2-readiness        2934 sent     88 failed    3.0%
rollout, 3-graceful-stop    2836 sent     72 failed    2.5%
rollout, 4-prestop-delay    3231 sent      0 failed    0.0%

drain, no budget            1311 sent    149 failed   11.4%
drain, with budget          3323 sent      0 failed    0.0%
```

The failing numbers move from run to run. The first line was between 43.5% and 62.6% in four
measurements. The two zeros are what the tests insist on.

## What each step fixes

1. **Before.** Without a readiness probe a pod counts as ready when its process starts. The old pods are
   gone before the new ones listen, and most requests get "connection refused".
2. **A readiness probe** makes the rollout wait. What still fails is at the other end, when old pods stop.
3. **A graceful stop.** On SIGTERM the server finishes the requests it has. Cut answers fell from 16 to 1.
   New connections still fail, because nodes keep sending them to a pod that has already stopped.
4. **A 5 second preStop sleep.** Kubernetes stops the pod and takes it out of the Service at the same
   time. With the sleep, the pod keeps serving until every node has heard about it.

A node drain is a different case. If all three pods are on that node, the fix above is not enough,
because they all leave together. A [PodDisruptionBudget](pdb.yaml) makes them leave one by one. It does
nothing for a rolling update, which follows `maxSurge` and `maxUnavailable` instead.

## A wrong result on the way

For a while the full fix still lost 9 to 25 requests, but only when it ran after the broken setups. On a
new cluster it lost none. The cause was the measurement. Connections that went to a dead pod stay in the
node's connection table for up to two minutes, and kube-proxy only cleans up such entries for UDP. When
the load generator used the same source port again, the new connection followed the old entry to a pod
that no longer existed.

I logged the source port of each failure and compared it with that table. All 25 failures in two runs had
such an old entry. With a new load generator pod, and so a new address, 0 of 6873 requests failed. Now
every measurement starts with a new one. A real client that sends many requests from one address could
see the same thing shortly after an outage.

## Limits

- 5 seconds is enough for this three-node kind cluster. A large cluster, or a cloud load balancer in
  front, can need longer. `terminationGracePeriodSeconds` must cover the sleep and the slowest request.
- Each request opens a new connection. Clients that keep connections open need the server to close them
  while it stops, and this server does not support keep-alive at all.
- The load generator runs inside the cluster and calls the Service address. Ingress is not tested.
- Zero failures at 100 requests per second for about 30 seconds is not proof of zero forever.

## Sources

- [Pod termination](https://kubernetes.io/docs/concepts/workloads/pods/pod-termination/) and
  [container lifecycle hooks](https://kubernetes.io/docs/concepts/containers/container-lifecycle-hooks/).
  The kubelet runs the `sleep` hook itself, so the image needs no shell.
- [Disruptions](https://kubernetes.io/docs/concepts/workloads/pods/disruptions/): budgets do not limit
  rolling updates.
- [cleanup.go](https://github.com/kubernetes/kubernetes/blob/v1.37.0/pkg/proxy/conntrack/cleanup.go) in
  kube-proxy and the [kernel timeouts](https://docs.kernel.org/networking/nf_conntrack-sysctl.html).
