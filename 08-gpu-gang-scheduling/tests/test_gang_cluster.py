import time

import gang
import pytest
from kube import kubectl, wait_until

pytestmark = pytest.mark.cluster


@pytest.fixture(scope="module", autouse=True)
def gpus():
    total = gang.setup()
    gang.cleanup()
    yield total
    gang.cleanup()


@pytest.fixture(autouse=True)
def clean():
    yield
    gang.cleanup()


def test_pod_by_pod_a_job_that_never_fits_takes_every_gpu(gpus):
    gang.create(gang.training_job("huge", gpus + 2, gang=False))
    wait_until(lambda: gang.placed(gang.job_pods(), "huge") == gpus, "a full cluster")


def test_a_gang_that_never_fits_holds_nothing_and_others_can_run(gpus):
    gang.create(gang.training_job("huge", gpus + 2, gang=True))
    wait_until(lambda: len(gang.job_pods()) == gpus + 2, "the pods")
    gang.create(gang.training_job("fits", gpus, gang=True, seconds=1))
    deadline = time.monotonic() + 60
    while gang.succeeded("fits") < gpus:
        assert gang.placed(gang.job_pods(), "huge") == 0
        assert time.monotonic() < deadline
        time.sleep(0.3)


def test_gangs_that_compete_run_one_after_the_other(gpus):
    assert set(gang.race(gang=True, gpus=gpus).finished) == set(gang.JOBS)


def test_the_scheduler_says_why_a_gang_waits(gpus):
    gang.create(gang.training_job("huge", gpus + 2, gang=True))

    def reason():
        query = "jsonpath={.status.conditions[?(@.type=='PodGroupInitiallyScheduled')]}"
        return kubectl("get", "podgroup", "huge", "-n", gang.SPACE, "-o", query)

    condition = wait_until(reason, "a condition on the PodGroup")
    print(condition)
    assert '"status":"False"' in condition


def test_a_gang_with_a_higher_priority_gets_past_small_jobs(gpus):
    waited, _ = gang.queue_behind_small_jobs(gang.URGENT, gpus)
    assert waited is not None
