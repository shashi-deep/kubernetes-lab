"""One pass of the controller at a time, against an in-memory API. No cluster needed."""

import copy
import io
import urllib.error

import controller
import pytest
from controller import APPLY, FINALIZER, ROUTES, ApiError, Kube, reconcile

PATH = "/apis/lab.example.com/v1/namespaces/sites/sites/hello"


class CrashError(Exception):
    pass


def merge(old: dict, new: dict) -> dict:
    """JSON merge patch (RFC 7386)."""
    result = dict(old)
    for key, value in new.items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict):
            result[key] = merge(result.get(key, {}), value)
        else:
            result[key] = value
    return result


class FakeKube:
    """Counts every write that changes something, and can crash right after one."""

    def __init__(self):
        meta = {"name": "hello", "namespace": "sites", "uid": "uid-1", "generation": 1}
        site = {"metadata": {**meta, "resourceVersion": "1"}, "spec": {"text": "hi", "replicas": 1}}
        self.store = {PATH: site, ROUTES: {"data": {"sites.other": "other.sites.svc"}}}
        self.changes: list[str] = []
        self.crash_after = 0

    def get(self, path):
        return copy.deepcopy(self.store.get(path))

    def patch(self, path, body, kind=controller.MERGE):
        body = copy.deepcopy(body)
        key = path.removesuffix("/status")
        old = self.store.get(key, {})
        sent = body.get("metadata", {}).pop("resourceVersion", None)
        if sent and sent != old["metadata"]["resourceVersion"]:
            raise ApiError(409, "conflict")
        new = merge(old, body) if kind == controller.MERGE else {**old, **body}
        if new != old:
            self.store[key] = new
            self.changes.append(path)
        if self.crash_after and len(self.changes) == self.crash_after:
            self.crash_after = 0
            raise CrashError
        return copy.deepcopy(new)

    def run(self):
        reconcile(self, self.get(PATH))

    def pods_become_ready(self):
        path = next(p for p in self.store if "deployments" in p)
        counts = dict.fromkeys(("replicas", "updatedReplicas", "availableReplicas"), 1)
        self.store[path]["status"] = counts

    def condition(self, kind="Ready"):
        conditions = self.store[PATH]["status"]["conditions"]
        return next(c for c in conditions if c["type"] == kind)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    class Clock(controller.datetime.datetime):
        hour_now = 1

        @classmethod
        def now(cls, tz=None):
            return cls(2030, 1, 1, cls.hour_now, tzinfo=tz)

    monkeypatch.setattr(controller.datetime, "datetime", Clock)
    return Clock


@pytest.fixture
def finished():
    kube = FakeKube()
    kube.run()
    return kube


def test_first_pass_writes_finalizer_first_and_status_last(finished):
    assert finished.changes[0] == PATH
    assert finished.changes[-1] == PATH + "/status"
    assert len(finished.changes) == 6
    assert finished.store[PATH]["metadata"]["finalizers"] == [FINALIZER]


@pytest.mark.parametrize("write", range(1, 7))
def test_a_crash_after_any_write_ends_in_the_same_state(write, finished):
    kube = FakeKube()
    kube.crash_after = write
    with pytest.raises(CrashError):
        kube.run()
    kube.run()
    assert kube.store == finished.store


def test_second_pass_changes_nothing(finished):
    finished.changes.clear()
    finished.run()
    assert finished.changes == []


def test_children_are_owned_by_the_site(finished):
    for path, _ in controller.children(finished.get(PATH)):
        (owner,) = finished.store[path]["metadata"]["ownerReferences"]
        assert (owner["uid"], owner["controller"]) == ("uid-1", True)


def test_transition_time_moves_only_when_the_status_changes(finished, fixed_clock):
    assert finished.condition()["status"] == "False"
    first = finished.condition("Synced")["lastTransitionTime"]
    fixed_clock.hour_now = 2
    finished.pods_become_ready()
    finished.run()
    assert finished.condition()["status"] == "True"
    assert finished.condition()["lastTransitionTime"] > first
    assert finished.condition("Synced")["lastTransitionTime"] == first


def test_delete_removes_only_its_own_route_and_then_the_finalizer(finished):
    finished.store[PATH]["metadata"]["deletionTimestamp"] = "2030-01-01T00:00:00Z"
    finished.changes.clear()
    finished.run()
    assert finished.changes == [ROUTES, PATH]
    assert finished.store[ROUTES]["data"] == {"sites.other": "other.sites.svc"}
    assert finished.store[PATH]["metadata"]["finalizers"] == []


def test_an_object_that_belongs_to_someone_else_is_left_alone():
    kube = FakeKube()
    (path, _), *_ = controller.children(kube.get(PATH))
    kube.store[path] = theirs = {"metadata": {"name": "hello"}, "data": {"theirs": "yes"}}
    kube.run()
    assert kube.store[path] == theirs
    assert kube.condition()["reason"] == "NameTaken"


def test_children_are_applied_and_not_merged(monkeypatch):
    kube, kinds = FakeKube(), {}
    real = kube.patch
    monkeypatch.setattr(
        kube, "patch", lambda p, b, k=controller.MERGE: (kinds.update({p: k}), real(p, b, k))[1]
    )
    kube.run()
    assert all(kinds[path] == APPLY for path, _ in controller.children(kube.get(PATH)))


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b'{"kind": "Status", "message": "conflict"}', "HTTP 429: conflict"),
        (b"Too many requests, please try again later.\n", "HTTP 429: Too many requests, please"),
    ],
)
def test_an_error_becomes_an_api_error_also_in_plain_text(monkeypatch, tmp_path, body, message):
    def refuse(request, **_):
        raise urllib.error.HTTPError(request.full_url, 429, "", {}, io.BytesIO(body))

    (tmp_path / "token").write_text("test")
    monkeypatch.setattr(Kube, "home", f"{tmp_path}/")
    monkeypatch.setattr(controller.ssl, "create_default_context", lambda cafile: None)
    monkeypatch.setattr(controller.urllib.request, "urlopen", refuse)
    with pytest.raises(ApiError, match=message) as raised:
        Kube().get("/api/v1/namespaces/sites/configmaps/hello")
    assert raised.value.status == 429
