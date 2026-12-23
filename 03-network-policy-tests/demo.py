"""The same 30 connections with no policy, with one common mistake, and with the full set.

python demo.py
"""

from netcheck import apply, clear_policies, connect, probe, start_pods, summary, table

NAME = "api.shop.svc.cluster.local:8080"


def show(title: str) -> None:
    results = probe()
    print(f"\n=== {title}\n{table(results)}\n{summary(results)}")


def main() -> None:
    start_pods()
    clear_policies()
    show("No policy")

    apply("policies")
    show("Default deny plus allow rules")
    print("web to api by name:", *connect("web", [NAME]))

    apply("mistakes/metrics-extra-dash.yaml")
    show("The same rules with one extra dash in the metrics policy")


if __name__ == "__main__":
    main()
