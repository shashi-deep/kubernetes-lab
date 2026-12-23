# Network policy tests

A test that tries every connection between a set of pods and compares the result with a table of what should
work. It finds policies that are too wide, which nothing else reports: if a rule allows too much, or the
network plugin does not support policies at all, every app keeps working.

The apps are invented: `web`, `api` and `db` in the namespace `shop`, Prometheus and Grafana in
`monitoring`, and a visitor in `default`. Six sources and six targets give 30 connections, not counting
pods that would call themselves.

## Run it

You need Linux, Docker and [uv](https://docs.astral.sh/uv/).

```
tools/cluster.sh 03-network-policy-tests
export PATH="$PWD/.bin:$PATH"
uv run python 03-network-policy-tests/demo.py
uv run pytest 03-network-policy-tests --cluster
```

From CI, shortened. Upper case marks a result that differs from the table of allowed connections:

```
=== No policy
22 open that should be blocked, 0 blocked that should be open

=== Default deny plus allow rules
            web:8080   api:8080   db:8080    web:9090   api:9090   db:9090
web         .          open       blocked    .          blocked    blocked
api         blocked    .          open       blocked    .          blocked
db          blocked    blocked    .          blocked    blocked    .
prometheus  open       blocked    blocked    open       open       open
grafana     open       blocked    blocked    blocked    blocked    blocked
visitor     open       blocked    blocked    blocked    blocked    blocked
0 open that should be blocked, 0 blocked that should be open
web to api by name: ok

=== The same rules with one extra dash in the metrics policy
grafana     open       blocked    blocked    OPEN       OPEN       OPEN
3 open that should be blocked, 0 blocked that should be open
```

## Mistakes it catches

- One extra dash in `from`. As one item, the namespace and the pod label must both match. As two items,
  either is enough, and all of `monitoring` gets in. Compare
  [the policy](policies/50-metrics.yaml) with [the mistake](mistakes/metrics-extra-dash.yaml).
- A missing DNS rule. One test removes it. Every connection by IP still works and the name lookup fails.
- A plugin that ignores policies. The API server accepts them anyway, so one test only checks that
  default-deny blocks the connections it covers.
- A table that is wrong about direction. The web port accepts any source, but `api` and `db` still cannot
  call it. Both ends must allow a connection, and default-deny covers what `api` and `db` send as well.

## How it works

- Each source pod runs `agnhost connect`, the tool that the Kubernetes project uses in its own tests. It
  tells a timeout from a refused connection and from a DNS error.
- Connections go to Service IPs, so DNS cannot change the result. DNS has its own check.
- kind's default network plugin enforces policies
  [since v0.24.0](https://github.com/kubernetes-sigs/kind/releases/tag/v0.24.0), so nothing extra is
  installed. This uses v0.33.0.

## Limits

- TCP only, and only between pods. Traffic from nodes, ingress controllers and pods with `hostNetwork`
  follows other rules.
- The API does not say when a node has applied a policy, so the tests wait three seconds. That was enough
  in CI.
- Connections that are already open when a policy changes are not tested. What happens to them depends on
  the plugin.
- The result is for one plugin, and another one can behave differently.

## Sources and other tools

- [Network Policies](https://kubernetes.io/docs/concepts/services-networking/network-policies/), including
  the two forms of `from` and the DNS warning
- [Network policy recipes](https://github.com/ahmetb/kubernetes-network-policy-recipes)
- [Cyclonus](https://github.com/mattfenwick/cyclonus) generates test cases for the plugin itself.
