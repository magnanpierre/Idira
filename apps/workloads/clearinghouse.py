"""The payer clearinghouse: a stand-in for the partner MedCare submits claims to.

    POST /claims        X-API-Key: <key>   accept a claim if the key is valid
    GET  /calls                            the last 100 calls, newest first

It knows one valid key (CLEARINGHOUSE_KEY_FILE). It records every call by
the key's fingerprint and the caller's address -- and that is the point of
Tuesday: MedCare's claims job and an attacker holding a leaked copy of the
key look exactly the same in this log.

Changing the key is the clearinghouse's decision, not MedCare's: the
partner issues a new one. Here, that is a new value in the key file.
"""

import collections
import hashlib
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY_FILE = os.environ.get("CLEARINGHOUSE_KEY_FILE", "/etc/clearinghouse/api-key")
CALLS = collections.deque(maxlen=100)
LOCK = threading.Lock()


def valid_key():
    return open(KEY_FILE, encoding="utf-8").read().strip()


def fingerprint(key):
    return hashlib.sha256(key.encode()).hexdigest()[:8] if key else None


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/claims":
            return self.reply(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length") or 0)
        claim = json.loads(self.rfile.read(length) or b"{}")
        key = self.headers.get("X-API-Key", "")
        accepted = bool(key) and key == valid_key()
        caller = self.headers.get("X-Forwarded-For", self.client_address[0])
        with LOCK:
            CALLS.appendleft({"t": round(time.time(), 3), "key": fingerprint(key), "from": caller,
                              "agent": self.headers.get("User-Agent", ""), "claim": claim.get("claim_id"),
                              "accepted": accepted})
        if not accepted:
            return self.reply(401, {"error": "invalid API key"})
        return self.reply(200, {"accepted": True, "claim_id": claim.get("claim_id")})

    def do_GET(self):
        if self.path == "/calls":
            with LOCK:
                return self.reply(200, {"valid_key": fingerprint(valid_key()), "calls": list(CALLS)})
        return self.reply(404, {"error": "not found"})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
