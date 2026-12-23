import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import gang
import pytest

WORKER = Path(gang.__file__).with_name("worker.py")


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as server:
        return server.getsockname()[1]


@pytest.fixture
def start_worker():
    running = []

    def start(rank: int, port: int, world: int = 3) -> subprocess.Popen:
        env = os.environ | {
            "JOB_COMPLETION_INDEX": str(rank),
            "WORLD_SIZE": str(world),
            "LEADER_HOST": "127.0.0.1",
            "LEADER_PORT": str(port),
            "TRAIN_SECONDS": "0",
        }
        running.append(subprocess.Popen([sys.executable, WORKER], env=env))
        return running[-1]

    yield start
    for process in running:
        process.kill()
        process.wait()


def test_no_worker_starts_before_the_last_one_is_there(start_worker):
    port = free_port()
    early = [start_worker(1, port), start_worker(0, port)]
    time.sleep(2)
    assert [worker.poll() for worker in early] == [None, None]
    everyone = [*early, start_worker(2, port)]
    assert [worker.wait(timeout=10) for worker in everyone] == [0, 0, 0]


def test_a_worker_that_restarts_is_not_counted_twice(start_worker):
    port = free_port()
    leader, first = start_worker(0, port), start_worker(1, port)
    time.sleep(1.5)
    first.kill()
    first.wait()
    start_worker(1, port)
    time.sleep(1.5)
    assert leader.poll() is None
    start_worker(2, port)
    assert leader.wait(timeout=10) == 0


def test_a_gang_asks_for_all_its_workers_and_every_pod_belongs_to_it():
    group, _, job = gang.training_job("red", 6, gang=True, priority=gang.URGENT)
    assert group["spec"]["schedulingPolicy"] == {"gang": {"minCount": 6}}
    pod = job["spec"]["template"]["spec"]
    assert pod["schedulingGroup"]["podGroupName"] == group["metadata"]["name"]
    # The scheduler refuses the whole group if these two differ.
    assert pod["priorityClassName"] == group["spec"]["priorityClassName"]


def test_without_a_gang_there_is_no_group():
    objects = gang.training_job("red", 6, gang=False)
    assert [part["kind"] for part in objects] == ["Service", "Job"]
    assert "schedulingGroup" not in objects[-1]["spec"]["template"]["spec"]


@pytest.mark.parametrize(
    ("finished", "held", "stuck"),
    [
        ({}, {"red": 4, "green": 4, "blue": 0}, True),
        ({"red": 5.0}, {"green": 5, "blue": 3}, True),
        ({}, {"red": 6, "green": 2, "blue": 0}, False),  # red can run, it is only slow
        ({}, {"red": 3, "green": 2, "blue": 0}, False),  # three GPUs are still free
        ({"red": 5.0, "green": 9.0, "blue": 14.0}, {}, False),
    ],
)
def test_stuck_means_that_no_job_can_ever_start(finished, held, stuck):
    assert gang.Race(workers=6, gpus=8, finished=finished, held=held).stuck is stuck
