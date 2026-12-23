"""Real connections between real pods."""

import netcheck
import pytest

pytestmark = pytest.mark.cluster
NAME = "api.shop.svc.cluster.local:8080"


@pytest.fixture(scope="module", autouse=True)
def pods():
    netcheck.start_pods()


@pytest.fixture(autouse=True)
def no_policies(pods):
    netcheck.clear_policies()


def test_everything_is_open_without_policies():
    assert netcheck.connected(netcheck.probe()) == set(netcheck.PAIRS)


def test_this_cni_enforces_policies():
    """On a CNI that ignores NetworkPolicy, every other check here would be meaningless."""
    netcheck.apply("policies/00-default-deny.yaml")
    in_shop = {pair for pair in netcheck.PAIRS if netcheck.PODS[pair[0]] == "shop"}
    assert not netcheck.connected(netcheck.probe()) & in_shop


def test_the_full_set_allows_exactly_the_table():
    netcheck.apply("policies")
    assert netcheck.connected(netcheck.probe()) == netcheck.ALLOWED
    assert netcheck.connect("web", [NAME]) == ["ok"]


def test_without_the_dns_rule_lookups_fail_although_connections_by_ip_work():
    netcheck.apply("policies")
    netcheck.kubectl("delete", "networkpolicy", "allow-dns", "-n", "shop")
    assert netcheck.connected(netcheck.probe()) == netcheck.ALLOWED
    assert netcheck.connect("web", [NAME]) == ["DNS"]


def test_one_extra_dash_lets_grafana_in():
    netcheck.apply("policies", "mistakes/metrics-extra-dash.yaml")
    extra = netcheck.connected(netcheck.probe()) - netcheck.ALLOWED
    assert extra == {("grafana", f"{name}:9090") for name in netcheck.SERVERS}
