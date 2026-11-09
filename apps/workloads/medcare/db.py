"""A database client that survives password rotation.

Measured with zero caller-visible failures across rotations:

  - a short-lived connection per unit of work, no pool, so a new password
    takes effect on the next connection;
  - on an authentication failure (SQLSTATE 28P01 or 28000), fetch the
    credential again and retry once. With CREDENTIAL_SOURCE=static the
    second fetch reads the same stale file and fails again, which is the
    Monday outage; with idira it gets the rotated value.
"""

import psycopg

from . import credentials

AUTH_FAILURES = {"28P01", "28000"}


_preferred = {}  # name -> the user that last logged in, tried first next time


def _is_auth_failure(e):
    return getattr(e, "sqlstate", None) in AUTH_FAILURES or "password authentication failed" in str(e)


def _connect(cred, work):
    with psycopg.connect(host=cred["host"], port=cred["port"], dbname=cred["dbname"],
                         user=cred["user"], password=cred["password"], connect_timeout=3) as conn:
        return work(conn)


def run(name, work):
    """Run work(connection) with the named database credential: the account
    that last worked first; on an authentication failure, the other half of
    a dual pair (if there is one), then one fresh fetch of all. The vault
    rotates one half at a time, so one always works. With a single account
    this is the retry-once above: Monday's stale file fails twice."""
    for attempt in (1, 2):
        candidates = credentials.database_candidates(name)
        candidates.sort(key=lambda c: c["user"] != _preferred.get(name))
        last = None
        for cred in candidates:
            try:
                result = _connect(cred, work)
                _preferred[name] = cred["user"]
                return result
            except psycopg.OperationalError as e:
                if not _is_auth_failure(e):
                    raise
                last = e
        if attempt == 2:
            raise last
