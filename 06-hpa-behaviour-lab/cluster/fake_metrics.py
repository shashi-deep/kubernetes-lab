"""An external metrics API that plays back a script: every question gets the next value.

The HPA controller asks once per sync, so the script lines up with its decisions exactly.
"""

import datetime
import json
import ssl
import sys
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = "/apis/external.metrics.k8s.io/v1beta1"
VERSION = "external.metrics.k8s.io/v1beta1"
SCRIPTS = json.loads(Path("/config/scripts.json").read_text("utf-8"))
asked: Counter[str] = Counter()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.partition("?")[0]
        metric = path.rpartition("/")[2]
        if path == BASE:
            self.answer({"kind": "APIResourceList", "groupVersion": VERSION, "resources": []})
        elif path.startswith(BASE + "/namespaces/") and metric in SCRIPTS:
            script = SCRIPTS[metric]
            value = script[min(asked[metric], len(script) - 1)]
            asked[metric] += 1
            print(json.dumps({"metric": metric, "time": time.time(), "value": value}), flush=True)
            now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            item = {"metricName": metric, "metricLabels": {}, "timestamp": now, "value": str(value)}
            self.answer(
                {
                    "kind": "ExternalMetricValueList",
                    "apiVersion": VERSION,
                    "metadata": {},
                    "items": [item],
                }
            )
        else:
            self.send_error(404)

    def answer(self, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


def main() -> None:
    server = ThreadingHTTPServer(("", 6443), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("/tls/tls.crt", "/tls/tls.key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    print("serving", file=sys.stderr, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
