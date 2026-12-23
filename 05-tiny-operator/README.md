# Operator that recovers from a crash partway

This operator turns a `Site` into a ConfigMap, a Deployment, a Service and a line in a shared route table,
and it completes the work after a crash at any point. An operator that only reacts to "a new object was
added" does not: after the restart its first create fails with "already exists", the handler gives up, and
the object stays half built.

It is one Python file without a framework, so every API call is visible.

## Run it

You need Linux, Docker and [uv](https://docs.astral.sh/uv/).

```
tools/cluster.sh 05-tiny-operator
export PATH="$PWD/.bin:$PATH"
uv run python 05-tiny-operator/demo.py
uv run pytest 05-tiny-operator --cluster
```

The demo kills two operators right after they created the ConfigMap. From CI:

```
=== Reacts to events (naive.py)
operator log before the crash:
  started
  created ConfigMap hello
  test crash after write 1, /api/v1/namespaces/sites/configmaps/hello
after the restart:
  started
  giving up on hello: HTTP 409: configmaps "hello" already exists
15 seconds later, 1 restart:
  configmap   exists
  deployment  MISSING
  service     MISSING
  route       MISSING
  Ready       Unknown

=== Compares state (controller.py)
operator log before the crash:
  started
  test crash after write 2, /api/v1/namespaces/sites/configmaps/hello
after the restart:
  started
15 seconds later, 1 restart:
  configmap   exists
  deployment  exists
  service     exists
  route       exists
  Ready       True
```

One pass makes 6 writes. The tests crash the operator pod after each of the 6, and it reaches Ready
every time with one of each object.

## How it works

- Each pass lists the Sites and writes the wanted state. The watch only starts a pass early, and the content
  of the event is not used.
- Every write can be repeated. Children use
  [server-side apply](https://kubernetes.io/docs/reference/using-api/server-side-apply/). Applying the
  same thing again changes nothing: a test checks that no `resourceVersion` moves in 16 quiet seconds.
- Owner references let Kubernetes delete the children. They cannot cross namespaces, and the route table
  is in another one, so that line needs a finalizer. The finalizer is written before the route. In the
  opposite order, a crash in between would leave a route that nothing removes.
- Status conditions say whether the objects are applied (`Synced`) and the pods are up (`Ready`), for which
  generation, and since when. The time only moves when the status changes.
- An object that belongs to something else is left alone. If a ConfigMap with that name already exists, the
  Site gets `Ready=False` with reason `NameTaken`.

## Limits

- One replica and no leader election. The Deployment uses `Recreate`, so an update never runs two at
  once.
- It watches Sites, not their children. Drift is repaired on the next pass, up to 5 seconds later.
- One Site at a time, one namespace, and no backoff per object.
- The ownership check and the write are separate calls. An object with the same name that is created between
  them would be taken over.
- If the operator is removed while Sites exist, deleting them hangs until the finalizer is gone.
- `create` on Deployments means it can start pods with any service account in the `sites` namespace.
  [Project 04](../04-rbac-auditor) explains why that matters.

## Sources and other tools

- [Controllers](https://kubernetes.io/docs/concepts/architecture/controller/),
  [finalizers](https://kubernetes.io/docs/concepts/overview/working-with-objects/finalizers/) and
  [garbage collection](https://kubernetes.io/docs/concepts/architecture/garbage-collection/)
- [Kubebuilder](https://book.kubebuilder.io/) and [Kopf](https://github.com/nolar/kopf) are frameworks for
  production operators, with work queues, retries and protection against two active copies.
