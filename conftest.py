import pytest


def pytest_addoption(parser):
    parser.addoption("--cluster", action="store_true", help="also run tests that need kubectl")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--cluster"):
        return
    skip = pytest.mark.skip(reason="needs a cluster, run with --cluster")
    for item in items:
        if "cluster" in item.keywords:
            item.add_marker(skip)
