"""The server and the load generator on their own, no cluster needed."""

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows has no SIGTERM handlers")


@pytest.fixture
def server(request):
    with socket.socket() as probe:
        probe.bind(("", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "PORT": str(port), "WARMUP_SECONDS": "0", "WORK_SECONDS": "1"}
    env["GRACEFUL_STOP"] = getattr(request, "param", "true")
    command = [sys.executable, str(ROOT / "base" / "app.py")]
    proc = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline() == "listening\n"
    yield proc, f"http://127.0.0.1:{port}/"
    proc.kill()
    proc.wait()


def status_after_sigterm(proc, url) -> str:
    """Send a one second request, and SIGTERM in the middle of it."""
    result = []

    def fetch():
        try:
            result.append(urllib.request.urlopen(url, timeout=5).status)
        except OSError as error:
            result.append(type(error).__name__)

    thread = threading.Thread(target=fetch)
    thread.start()
    time.sleep(0.4)
    proc.send_signal(signal.SIGTERM)
    thread.join()
    return result[0]


@posix_only
@pytest.mark.parametrize("server", ["true"], indirect=True)
def test_graceful_stop_finishes_the_request_in_flight(server):
    proc, url = server
    assert status_after_sigterm(proc, url) == 200
    assert proc.wait(5) == 0


@posix_only
@pytest.mark.parametrize("server", ["false"], indirect=True)
def test_default_stop_cuts_the_request_in_flight(server):
    proc, url = server
    assert status_after_sigterm(proc, url) != 200


def test_load_generator_keeps_its_rate_and_counts_failures():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    command = [sys.executable, str(ROOT / "load.py"), f"127.0.0.1:{port}", "50"]
    pipe = subprocess.PIPE
    proc = subprocess.Popen(command, stdin=pipe, stdout=pipe, text=True)
    assert proc.stdout.readline() == "started\n"
    time.sleep(2)
    output, _ = proc.communicate(timeout=30)
    result = json.loads(output)
    assert result["failed"] == result["sent"] >= 50


def test_load_generator_keeps_its_rate_when_nothing_answers():
    """Each request stays open until its timeout, so the open ones add up to hundreds."""
    arrived, accepted = [], []
    listener = socket.create_server(("127.0.0.1", 0), backlog=512)

    def accept():
        while True:
            try:
                accepted.append(listener.accept()[0])
            except OSError:  # the listener is closed
                return
            arrived.append(time.monotonic())

    threading.Thread(target=accept, daemon=True).start()
    command = [sys.executable, str(ROOT / "load.py"), f"127.0.0.1:{listener.getsockname()[1]}"]
    pipe = subprocess.PIPE
    proc = subprocess.Popen([*command, "200"], stdin=pipe, stdout=pipe, text=True)
    assert proc.stdout.readline() == "started\n"
    start = time.monotonic()
    time.sleep(3.5)
    proc.kill()
    proc.communicate()
    listener.close()
    for connection in accepted:
        connection.close()
    assert sum(moment < start + 3.5 for moment in arrived) > 500
