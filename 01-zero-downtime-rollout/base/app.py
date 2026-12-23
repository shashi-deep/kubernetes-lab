"""A small web server that is slow to start, like many real ones, and can stop in two ways."""

import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WARMUP = float(os.environ.get("WARMUP_SECONDS", "6"))
WORK = float(os.environ.get("WORK_SECONDS", "0.2"))
PORT = int(os.environ.get("PORT", "8080"))
GRACEFUL = os.environ.get("GRACEFUL_STOP") == "true"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/healthz":
            time.sleep(WORK)
        body = b"ok\n"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = False  # server_close() then waits for requests that are still running
    request_queue_size = 256


def main() -> None:
    # A process with no handler dies at once on SIGTERM, except as PID 1, where the kernel ignores
    # the signal. This sets the first behaviour, so that the demo does not depend on PID 1.
    signal.signal(signal.SIGTERM, lambda *_: os._exit(143))
    time.sleep(WARMUP)
    server = Server(("", PORT), Handler)
    if GRACEFUL:
        stop = threading.Thread(target=server.shutdown)
        signal.signal(signal.SIGTERM, lambda *_: stop.start())
    print("listening", flush=True)
    server.serve_forever(poll_interval=0.05)
    server.server_close()
    print("drained", flush=True)


if __name__ == "__main__":
    main()
