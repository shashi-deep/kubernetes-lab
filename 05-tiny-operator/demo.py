"""Kill two operators right after they created the ConfigMap, and see what each leaves behind.

python demo.py
"""

import time

from kube import kubectl
from operate import OPERATOR, condition, install, make_site, objects, restarts


def show(title: str, script: str, crash_after: int) -> None:
    install(script, crash_after)
    make_site("hello", "<h1>hello</h1>")
    time.sleep(15)
    print(f"\n=== {title}")
    print("operator log before the crash:")
    log = kubectl("logs", *OPERATOR, "--previous")
    print("".join(f"  {line}\n" for line in log.splitlines()), end="")
    print("after the restart:")
    log = kubectl("logs", *OPERATOR)
    print("".join(f"  {line}\n" for line in log.splitlines()), end="")
    print(f"15 seconds later, {restarts()} restart:")
    for kind, found in objects("hello").items():
        print(f"  {kind:<12}{'exists' if found else 'MISSING'}")
    print(f"  Ready       {condition('hello')['status']}")


def main() -> None:
    show("Reacts to events (naive.py)", "naive.py", crash_after=1)
    show("Compares state (controller.py)", "controller.py", crash_after=2)


if __name__ == "__main__":
    main()
