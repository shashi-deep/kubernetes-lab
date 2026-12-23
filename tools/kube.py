"""Thin helpers around kubectl, shared by the projects that need a cluster."""

import json
import subprocess
import time


class KubectlError(RuntimeError):
    pass


def run(*args: str, stdin: str | None = None, timeout: float = 180) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["kubectl", *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def kubectl(*args: str, stdin: str | None = None, timeout: float = 180) -> str:
    result = run(*args, stdin=stdin, timeout=timeout)
    if result.returncode:
        raise KubectlError(f"kubectl {' '.join(args)}\n{result.stderr.strip()}")
    return result.stdout


def get(*args: str) -> dict:
    return json.loads(kubectl("get", *args, "-o", "json"))


def wait_until(check, what: str, timeout: float = 60, every: float = 0.5):
    """Poll `check` until it returns something truthy, and return that."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(every)
    raise TimeoutError(f"gave up after {timeout:.0f} s waiting for {what}")
