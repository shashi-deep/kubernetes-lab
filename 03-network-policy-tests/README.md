# Network policy tests

A NetworkPolicy never says no to you. If the network plugin does not support policies, or a rule is a
little too wide, everything still works and nobody notices. So this project writes down which
connections should work, tries every pair of pods and ports, and compares.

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

## Three mistakes it catches

- **One extra dash.** With one item in `from`, the namespace and the pod label must both match. As two
  items, either is enough, and all of `monitoring` gets in. Compare
  [the policy](policies/50-metrics.yaml) with [the mistake](mistakes/metrics-extra-dash.yaml).
- **No DNS rule.** A test removes it. Every connection by IP still works and every name lookup fails,
  which looks like a much bigger outage than it is.
- **A plugin that ignores policies.** The API server accepts them anyway. One test only checks that
  default-deny blocks anything at all.

It also caught one of mine. My first table said that everyone may call the public web port. The test
reported api and db as blocked. The policies were right: both ends must allow a connection, and nothing
lets api or db call web. I corrected the table.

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
- The result is for one plugin. Run it on the one you use.

## Sources and other tools

- [Network Policies](https://kubernetes.io/docs/concepts/services-networking/network-policies/), including
  the two forms of `from` and the DNS warning
- [Network policy recipes](https://github.com/ahmetb/kubernetes-network-policy-recipes)
- [Cyclonus](https://github.com/mattfenwick/cyclonus) generates many more cases to test a plugin itself.
