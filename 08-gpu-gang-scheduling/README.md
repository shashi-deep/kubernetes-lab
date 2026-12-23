# Gang scheduling for GPU jobs

A distributed training job needs all of its workers before it can start, but Kubernetes places pods one at a
time. If several jobs arrive together, each can get a part of the GPUs and wait for the rest. All GPUs are then
taken, no job runs, and nothing resolves it. This project reproduces the deadlock on a real scheduler and tests
the gang scheduling that is built into Kubernetes 1.37.

The GPUs are pretend. Each node advertises 4 units of `example.com/gpu`, which the scheduler counts in the same
way as real ones. The workers wait for each other as `torchrun` does, then sleep instead of training.

## Run it

You need Linux, Docker and [uv](https://docs.astral.sh/uv/).

```
tools/cluster.sh 08-gpu-gang-scheduling
export PATH="$PWD/.bin:$PATH"
uv run python 08-gpu-gang-scheduling/demo.py        # about 5 minutes, "demo.py 2" is shorter
uv run pytest 08-gpu-gang-scheduling --cluster
```

From CI:

```
=== 1. Three jobs with 6 workers each, submitted together. The cluster has 8 GPUs.
                    rounds   stuck   all done   time for all
pod by pod               5       3          2     18 to 18 s
gang scheduling          5       0          5     24 to 26 s

The first stuck round, 15 seconds after the last progress:
  red    holds 5 GPUs and waits for 1 more
  green  holds 3 GPUs and waits for 3 more
  blue   holds 0 GPUs and waits for 6 more

=== 2. A gang of 6 arrives while one-GPU jobs keep the cluster full
same priority     has no GPU after 40 s         47 small jobs finished meanwhile
higher priority   has its GPUs after 5 s        0 small jobs finished meanwhile
```

- How often the first case gets stuck depends on the order in which the pods are created, so it varies between
  runs. With gangs it cannot happen: either all 6 workers get a node, or none does.
- Gang scheduling was slower than the rounds that did not get stuck.
- A gang can starve. It needs 6 free GPUs at the same moment, and small jobs take each one as soon as it is
  free. A higher priority solves this by evicting small pods, which then start again from the beginning.

## How it works

- A `PodGroup` with `gang.minCount: 6` describes the group, and the pod template of the Job points to it with
  `schedulingGroup.podGroupName`. [kind.yaml](kind.yaml) turns the feature on.
- Priority is set on the PodGroup and on the pods. If the two differ, the scheduler refuses the whole group.
- The tests also use a job that is larger than the cluster. Pod by pod it takes all 8 GPUs and never starts. As
  a gang it holds none, and another job runs next to it.
- The scheduler writes the reason for waiting into the status of the PodGroup.

## Limits

- `PodGroup` is beta in 1.37 and off by default. Most clusters need one of the tools below.
- No GPU, driver or network is involved. Placement close together on the network, which matters for real
  training, is not tested.
- The gang rule covers the start only. If a worker is lost later, the others keep their GPUs.
- There are no quotas or queues for teams.

## Sources and other tools

- [Gang scheduling](https://kubernetes.io/docs/concepts/scheduling-eviction/gang-scheduling/),
  [PodGroup API](https://kubernetes.io/docs/concepts/workloads/podgroup-api/),
  [extended resources](https://kubernetes.io/docs/tasks/administer-cluster/extended-resource-node/)
- [Kueue](https://kueue.sigs.k8s.io/) admits whole jobs from queues with quotas, and
  [Volcano](https://volcano.sh/) is a batch scheduler with gangs. Both work on older versions.
