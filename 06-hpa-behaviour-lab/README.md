# HPA behaviour simulator

A simulator of the HorizontalPodAutoscaler that shows the effect of `behavior` settings without a cluster.
It covers two common problems: an autoscaler without a scale-down window that keeps adding and removing
pods, and one with a cautious scale-up policy that reacts long after the traffic arrived.

Its decisions are checked against the real HPA controller. Both got the same 180 metric values and gave the
same 180 replica counts.

## Run it

```
uv run python 06-hpa-behaviour-lab/demo.py      # the simulation, no cluster
uv run pytest 06-hpa-behaviour-lab
```

Against the real controller (Linux and Docker, about four minutes):

```
tools/cluster.sh 06-hpa-behaviour-lab
export PATH="$PWD/.bin:$PATH"
uv run pytest 06-hpa-behaviour-lab --cluster -m cluster -rP
```

## What the simulation shows

Synthetic web traffic for 30 minutes. A pod serves 130 requests per second and needs 40 seconds to
start. The target is 100 per pod.

| Uneven traffic around 900 requests/s | Dropped | Pods started | Changes of direction |
| --- | --- | --- | --- |
| no scale-down window | 2.76% | 31 | 14 |
| window of 60 s | 1.70% | 28 | 14 |
| window of 300 s, the default | 0.00% | 2 | 0 |

| 300 to 3000 requests/s in one minute | Dropped | Pod minutes |
| --- | --- | --- |
| add 2 pods per minute | 33.99% | 359 |
| default policies | 7.13% | 538 |
| default, target 70 instead of 100 | 5.21% | 703 |
| default, at least 12 pods | 3.96% | 650 |

The defaults drop nothing in the first case and far less than the slow policy in the second. No setting
here removes the drop in the second table, because new pods need time to start. Spare capacity, through a
lower target or a higher minimum, reduces it further and costs more pod minutes.

## Default `behavior` and no `behavior` can differ

The docs list default values for `behavior` and say they match what happens without it. For a peak
that lasts one sync, they did not. Two HPAs in kind got the same metric: 200, then 1600 once, then 200.

```
behavior-left-out: 36 of 36 syncs match
  real       2  2  2  2  4  8 16 16 16 16 16 16 16  2  2 ...
behavior-written-out: 36 of 36 syncs match
  real       2  2  2  2  6  6  6  6  6  6  6  6  6  2  2 ...
```

Without `behavior`, the controller takes the highest recommendation in the scale-down window and keeps
climbing towards it after the peak is gone. With `behavior`, the window can only hold the count, not
raise it. Both paths are in the simulator.

## How the comparison works

- An [external metrics API](cluster/fake_metrics.py) plays back a script. The controller asks once
  per sync, so each decision has one known input.
- The simulator gets the times and values the controller saw, and runs on from its own answers.
- Five HPAs with 36 syncs each cover both code paths, both policy types, `selectPolicy` Max and Min,
  windows in both directions, and tolerance.
- The cluster runs three times faster than the defaults (`kind.yaml`), with a sync every 5 seconds.

## Limits

- Only a metric with an `AverageValue` target. CPU targets have extra rules for pods that are not ready
  or have no metrics yet, and those are not modelled.
- Traffic, pod capacity and start time are invented. There is no queue: a request above capacity is lost.
- When a policy period is an exact multiple of the sync period, as with the defaults, milliseconds decide
  whether the last change still counts. The simulator assumes it does not. The comparison avoids such ties.
- Compared with Kubernetes 1.37.0 only.

## Sources

- [Horizontal Pod Autoscaling](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)
- [horizontal.go](https://github.com/kubernetes/kubernetes/blob/v1.37.0/pkg/controller/podautoscaler/horizontal.go):
  `stabilizeRecommendation` is the path without `behavior`, `stabilizeRecommendationWithBehaviors` the other one.
