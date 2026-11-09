"""X.509-SVID mTLS between workloads: each side proves its SPIFFE ID.

The SWA agent on the node issues each pod an X.509-SVID (a certificate whose
only identity is a URI SAN, its SPIFFE ID) and the trust bundle. Both sides
of a connection present their SVID and check the other's against the bundle;
then each checks the peer's SPIFFE ID against the one it expects. No shared
password, no hostname: who the peer IS, not where it is.

SVIDs live 10 minutes, so they are fetched again well before expiry and every
new connection uses the current one (an open connection keeps its old one).

    SWA_AGENT_BIN, SWA_AGENT_SOCKET   as in credentials.py
"""

import os
import ssl
import subprocess
import tempfile
import threading
import time

REFRESH = 120  # seconds between fetches; the SVID lives 600+


class SpiffeError(Exception):
    pass


class X509Source:
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="svid-")
        self.lock = threading.Lock()
        self.fetched_at = 0.0
        self.not_after = None
        self.spiffe_id = None
        self._contexts = {}

    def _fetch(self):
        out = subprocess.run(
            [os.environ.get("SWA_AGENT_BIN", "/opt/swa/swa-agent"), "api", "fetch", "x509",
             f"--socketPath={os.environ.get('SWA_AGENT_SOCKET', '/tmp/swa-agent/public/api.sock')}",
             f"--write={self.dir}", "--silent"], capture_output=True, text=True, timeout=15)
        if out.returncode != 0 or not os.path.exists(self.path("svid.0.pem")):
            raise SpiffeError(f"the SWA agent gave no X.509-SVID: {(out.stderr or out.stdout)[:200]}")
        # The standard library's own PEM decoder (private, but in every
        # CPython since 2.7): enough to show our SPIFFE ID and expiry.
        info = ssl._ssl._test_decode_cert(self.path("svid.0.pem"))
        self.spiffe_id = spiffe_ids(info)[0] if spiffe_ids(info) else None
        self.not_after = info.get("notAfter")
        self.fetched_at = time.time()

    def path(self, name):
        return os.path.join(self.dir, name)

    def current(self):
        with self.lock:
            if time.time() - self.fetched_at > REFRESH:
                self._fetch()
            return self.path("svid.0.pem"), self.path("svid.0.key"), self.path("bundle.0.pem")

    def context(self, server):
        # Built once per fetched SVID, not per connection.
        cert, key, bundle = self.current()
        cached = self._contexts.get(server)
        if cached and cached[0] == self.fetched_at:
            return cached[1]
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cert, key)
        ctx.load_verify_locations(bundle)
        ctx.verify_mode = ssl.CERT_REQUIRED
        if not server:
            ctx.check_hostname = False  # SPIFFE identifies by URI SAN; checked after the handshake
        self._contexts[server] = (self.fetched_at, ctx)
        return ctx


def spiffe_ids(cert):
    return [v for k, v in cert.get("subjectAltName", ()) if k == "URI" and v.startswith("spiffe://")]


def peer_id(sock):
    ids = spiffe_ids(sock.getpeercert() or {})
    return ids[0] if ids else None
