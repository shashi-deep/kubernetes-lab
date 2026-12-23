# A tiny operator that survives a crash halfway

Many first operators react to "a new object was added" by creating things one by one. That works until
the process dies in the middle. After the restart the first create fails with "already exists", the
handler gives up, and the object stays half built for good.

This operator turns a `Site` into a ConfigMap, a Deployment, a Service and a line in a shared route
table. It is one Python file without a framework, so every API call is visible.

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

- **It compares, it does not react.** Each pass lists the Sites and writes the wanted state. The watch
  only wakes it up early; what the event says is not used.
- **Writes can be repeated.** Children use
  [server-side apply](https://kubernetes.io/docs/reference/using-api/server-side-apply/). Applying the
  same thing again changes nothing: a test checks that no `resourceVersion` moves in 16 quiet seconds.
- **Owner references** let Kubernetes delete the children. They cannot cross namespaces, and the route
  table is in another one, so that line needs a **finalizer**. The finalizer is written before the
  route. The other way round, a crash in between would leave a route that nobody removes.
- **Status conditions** say whether the objects are applied (`Synced`) and the pods are up (`Ready`),
  for which generation, and since when. The time only moves when the status changes.
- **It never takes over a stranger's object.** If a ConfigMap with that name already exists, the Site
  gets `Ready=False` with reason `NameTaken`.

## Limits

- One replica and no leader election. The Deployment uses `Recreate`, so an update never runs two at
  once.
- It watches Sites, not their children. Drift is repaired on the next pass, up to 5 seconds later.
- One Site at a time, one namespace, and no backoff per object.
- If the operator is removed while Sites exist, deleting them hangs until the finalizer is gone.
- `create` on Deployments means it can start pods with any service account in the `sites` namespace.
  Project 04 explains why that matters.

## Sources and other tools

- [Controllers](https://kubernetes.io/docs/concepts/architecture/controller/),
  [finalizers](https://kubernetes.io/docs/concepts/overview/working-with-objects/finalizers/) and
  [garbage collection](https://kubernetes.io/docs/concepts/architecture/garbage-collection/)
- For real work use [Kubebuilder](https://book.kubebuilder.io/) or
  [Kopf](https://github.com/nolar/kopf). They add caching, work queues and leader election.
