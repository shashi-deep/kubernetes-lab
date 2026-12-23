# Admission policies for pods

Policies that refuse pods with an unversioned image, missing CPU or memory requests, or privileged access.
They are written in CEL and enforced by the API server itself, so there is no webhook to run.

Rules like these often leave gaps, and each of the following has a test:

- `registry.example.com:5000/web` contains a colon but has no tag.
- A policy that only watches Pods accepts a bad Deployment, and then no pods appear.
- A policy that checks Pods only when they are created can be bypassed with `kubectl set image`.
- A policy without `pods/ephemeralcontainers` can be bypassed with `kubectl debug`.

## Run it

You need Linux, Docker and [uv](https://docs.astral.sh/uv/). The script downloads kind and kubectl
into `.bin` and checks their checksums.

```
tools/cluster.sh 02-admission-policies
export PATH="$PWD/.bin:$PATH"
uv run python 02-admission-policies/demo.py
uv run pytest 02-admission-policies --cluster
```

The demo sends 13 manifests to the API server, first without the policies and then with them. From
CI, on Kubernetes 1.37.0:

```
manifest                    before    after
version-tag                 accepted  accepted
digest-beats-latest         accepted  accepted
registry-port-and-tag       accepted  accepted
limits-only                 accepted  accepted
deployment                  accepted  accepted
cronjob                     accepted  accepted
latest-tag                  accepted  refused, image needs a version tag or a digest: web (nginx:latest)
registry-port-is-not-a-tag  accepted  refused, image needs a version tag or a digest: web (registry.example.com:5000/web)
untagged-init-container     accepted  refused, image needs a version tag or a digest: migrate (busybox)
no-memory-request           accepted  refused, set cpu and memory requests on: web
cronjob-without-requests    accepted  refused, set cpu and memory requests on: job
privileged-pod              accepted  refused, not allowed: privileged container web
host-namespaces             accepted  refused, not allowed: hostNetwork, hostPID
```

## How it works

- `policies/` has one ValidatingAdmissionPolicy per rule. `bindings.yaml` switches them on for every
  namespace except the system ones, so a new namespace is covered from the start.
- Workloads are checked as well as Pods, so the person who runs `kubectl apply` sees the message. With a
  Pod rule alone, the error ends up in the events of a ReplicaSet.
- On an update, a policy only looks at the pod spec if it changed. Without that, a Deployment from before
  the policy could not be scaled or labelled, and a foreground delete would hang, because it ends with an
  update that removes a finalizer.
- The image policy also covers updates of a Pod. The other two do not need to: privilege is fixed when a Pod
  is created, and requests can be resized later but not removed.
- Debug containers are checked for image and privilege. They are not checked for requests, because
  Kubernetes does not allow resources on them.
- A limit counts as a request. For a Pod, Kubernetes has already copied it when the policy runs. For the
  template in a Deployment it has not, so the policy looks at both.
- `cases/bad.yaml` holds the expected message next to each manifest. A manifest that is refused for
  the wrong reason fails the test.

## Limits

- The bindings use `Deny`. On a cluster that is in use, start with `validationActions: [Warn, Audit]`, or
  existing deploys will be refused.
- A Pod that already breaks the image or privilege rule cannot get a debug container, because that changes
  its spec.
- Static pods are started by the kubelet, so admission cannot stop them.
- Anyone who can edit the bindings can switch the rules off.
- For privilege, the built-in [Pod Security Admission](https://kubernetes.io/docs/concepts/security/pod-security-admission/)
  covers more, and one namespace label turns it on.
- ReplicaSets and custom resources that create pods are only caught when the Pod itself is made.

## Sources and other tools

- [Validating Admission Policy](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/)
  and [ephemeral containers](https://kubernetes.io/docs/concepts/workloads/pods/ephemeral-containers/)
- [Kyverno](https://kyverno.io/) and [Gatekeeper](https://open-policy-agent.github.io/gatekeeper/)
  can also change objects and report on the ones that already exist.
