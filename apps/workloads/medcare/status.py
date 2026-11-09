"""A workload's live status, served as JSON on STATUS_PORT.

The console reads these to draw each scenario's live panel: how many units
of work succeeded and failed, the last error, and where the credential came
from. A workload reports facts about itself; it never reports a product
decision it did not observe.
"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import credentials


class Status:
    def __init__(self, workload):
        self.workload = workload
        self.lock = threading.Lock()
        self.ok = 0
        self.failed = 0
        self.last_ok_at = None
        self.last_error = None
        self.last_error_at = None
        self.started_at = time.time()
        self.extra = {}

    def success(self, **extra):
        with self.lock:
            self.ok += 1
            self.last_ok_at = time.time()
            self.extra.update(extra)

    def failure(self, error):
        with self.lock:
            self.failed += 1
            self.last_error = str(error)[:300]
            self.last_error_at = time.time()

    def snapshot(self):
        with self.lock:
            return {"workload": self.workload, "credential_source": credentials.SOURCE,
                    "ok": self.ok, "failed": self.failed, "last_ok_at": self.last_ok_at,
                    "last_error": self.last_error, "last_error_at": self.last_error_at,
                    "started_at": self.started_at, **self.extra}

    def serve(self, port=None):
        port = int(port or os.environ.get("STATUS_PORT", "9100"))
        status = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path not in ("/", "/status"):
                    self.send_error(404)
                    return
                body = json.dumps(status.snapshot()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server


def log(workload, message, **fields):
    print(json.dumps({"t": round(time.time(), 3), "workload": workload, "msg": message, **fields}),
          flush=True)
