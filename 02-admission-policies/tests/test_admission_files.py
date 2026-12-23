"""Checks on the policy and case files that need no API server."""

import admission
import yaml


def load(path):
    return list(yaml.safe_load_all(path.read_text("utf-8")))


def test_every_policy_is_bound_and_fails_closed():
    policies = [load(path)[0] for path in admission.POLICIES]
    bound = {doc["spec"]["policyName"] for doc in load(admission.BINDINGS)}
    assert {policy["metadata"]["name"] for policy in policies} == bound
    assert all(policy["spec"]["failurePolicy"] == "Fail" for policy in policies)


def test_every_bad_case_says_which_message_it_expects():
    assert all("expect" in c["metadata"]["annotations"] for c in admission.cases("bad").values())
