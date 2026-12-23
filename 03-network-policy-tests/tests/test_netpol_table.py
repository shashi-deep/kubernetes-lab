"""The expected table and the policy files, checked without a cluster."""

import netcheck
import yaml


def test_table_covers_every_pair():
    assert len(netcheck.PAIRS) == 6 * 6 - 6
    assert set(netcheck.PAIRS) >= netcheck.ALLOWED


def test_wrong_results_are_shown_in_upper_case():
    results = dict.fromkeys(netcheck.PAIRS, "TIMEOUT")
    for pair in netcheck.ALLOWED:
        results[pair] = "ok"
    assert netcheck.table(results) == netcheck.table(results).lower()
    results["grafana", "db:9090"] = "ok"
    assert "OPEN" in netcheck.table(results)
    assert netcheck.summary(results).startswith("1 open that should be blocked, 0 blocked")


def test_the_mistake_is_one_dash():
    def rules(path):
        return yaml.safe_load((netcheck.HERE / path).read_text("utf-8"))["spec"]["ingress"][0]

    right, wrong = rules("policies/50-metrics.yaml"), rules("mistakes/metrics-extra-dash.yaml")
    assert len(right["from"]) == 1
    assert len(wrong["from"]) == 2
