"""Print "started", send requests at a fixed rate until stdin closes, then print JSON counts.

    python load.py HOST:PORT RATE

The rate does not slow down when the server does. A load generator that waits for each answer
before sending the next would send almost nothing during an outage and report a small number.
"""

import http.client
import json
import math
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

TIMEOUT = 5  # seconds to connect, and again to read the answer


def fetch(address: str) -> str:
    """ok, or where it failed and how: "connect TimeoutError", "read ConnectionResetError"."""
    connection, step = http.client.HTTPConnection(address, timeout=TIMEOUT), "connect"
    try:
        connection.connect()
        step = "read"
        connection.request("GET", "/")
        connection.getresponse().read()
        return "ok"
    except (OSError, http.client.HTTPException) as error:
        return f"{step} {type(error).__name__}"
    finally:
        connection.close()


def main() -> None:
    address, rate = sys.argv[1], float(sys.argv[2])
    stop = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), stop.set()), daemon=True).start()
    print("started", flush=True)
    futures, start = [], time.monotonic()
    # Enough threads to start each request on time, even if every earlier one is still waiting.
    with ThreadPoolExecutor(math.ceil(rate * 2 * TIMEOUT)) as pool:
        while not stop.wait(max(0, start + len(futures) / rate - time.monotonic())):
            futures.append(pool.submit(fetch, address))
    results = [future.result() for future in futures]
    errors = Counter(result for result in results if result != "ok")
    print(json.dumps({"sent": len(results), "failed": errors.total(), "errors": dict(errors)}))


if __name__ == "__main__":
    main()
