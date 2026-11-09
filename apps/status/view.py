"""What the status page shows, from what it read. No I/O, so it can be tested
without FastAPI or AWS. It reports what workloads and files say; it never
decides anything, and it has no way to mark a question answered by hand.
"""

import time
from datetime import datetime, timezone

DOCKER = "Data centre: Docker on an EC2 host"
K3S = "Kubernetes (k3s)"

# Status endpoints: loopback ports for Docker; for k3s, the service's key in
# services.json, which root writes at deploy (this user cannot run kubectl).
WORKLOADS = [
    {"id": "hl7-bridge", "name": "HL7 bridge", "runs_on": DOCKER, "port": 9101},
    {"id": "pharmacy-sync", "name": "Pharmacy sync", "runs_on": DOCKER, "port": 9102},
    {"id": "claims-job", "name": "Claims job", "runs_on": DOCKER, "port": 9103},
    {"id": "patient-portal", "name": "Patient portal", "runs_on": K3S, "service": "patient-portal", "service_port": 9100},
    {"id": "telehealth", "name": "Telehealth", "runs_on": K3S, "service": "telehealth", "service_port": 9100,
     "account_prefix": "ehr_tele_"},
    {"id": "appointment-reminders", "name": "Appointment reminders", "runs_on": "AWS Lambda", "source": "tag"},
    {"id": "ci-pipeline", "name": "Portal deploy pipeline", "runs_on": "GitHub Actions", "source": "ci"},
    {"id": "imaging-export", "name": "Imaging export", "runs_on": DOCKER, "port": 9104},
    {"id": "prior-auth-agent", "name": "Prior-auth agent + MCP server", "runs_on": K3S,
     "services": [("prior-auth-agent", 8080), ("mcp-server", 8080)],
     "idira_note": "no stored credential; does not act for a person until the Identity Broker is added"},
]

QUESTIONS = [
    {"n": 1, "act": "Discover", "text": "What machine credentials do we have, where, and who owns them?"},
    {"n": 2, "act": "Control", "text": "If one is stolen tomorrow, how far does it get, and can we stop needing them?"},
    {"n": 3, "act": "Govern", "text": "Does it stay that way: who is accountable, who may do what, and can we prove it?"},
]

FINGERPRINT_STALE_AFTER = 45  # seconds: the timer writes every 10


def mode_of(source):
    return {"static": "today", "idira": "idira"}.get(source)


def health_of(snapshot):
    if snapshot is None:
        return "unreachable"
    error_at, ok_at = snapshot.get("last_error_at"), snapshot.get("last_ok_at")
    if error_at and (not ok_at or error_at > ok_at):
        return "failing"
    return "healthy" if ok_at else "up, no work yet"


def row(spec, **fields):
    return {"id": spec["id"], "name": spec["name"], "runs_on": spec["runs_on"], "mode": None, "health": None,
            "ok": None, "failed": None, "last_ok_at": None, "error": None, "account": None, "key_kind": None,
            "detail": None, **fields}


def http_row(spec, snapshots):
    """One workload's row, from its own /status. A pair of services is one row."""
    present = [s for s in snapshots if s]
    healths = [health_of(s) for s in snapshots]
    health = next((h for h in ("unreachable", "failing", "healthy") if h in healths), "up, no work yet")
    modes = {mode_of(s.get("credential_source")) for s in present}
    mode = modes.pop() if len(modes) == 1 else None
    account = next((s.get("db_user") for s in present if s.get("db_user")), None)
    detail = None
    # Telehealth keeps its cloud's own store on both paths; on idira, Secrets Hub
    # keeps the accounts in it in step, and it reads them with minted credentials.
    if spec.get("account_prefix") and mode == "idira" and account and account.startswith(spec["account_prefix"]):
        detail = "reads AWS Secrets Manager, kept in step by Secrets Hub"
    if mode == "idira" and spec.get("idira_note"):
        detail = spec["idira_note"]
    errors = [str(s.get("last_error"))[:110] for s, h in zip(snapshots, healths) if s and h == "failing"]
    oks = [s.get("last_ok_at") for s in present if s.get("last_ok_at")]
    return row(spec, mode=mode, health=health, account=account, detail=detail,
               ok=sum(s.get("ok") or 0 for s in present) if present else None,
               failed=sum(s.get("failed") or 0 for s in present) if present else None,
               last_ok_at=max(oks) if oks else None, error=errors[0] if errors else None,
               key_kind=next((s.get("aws_key_kind") for s in present if s.get("aws_key_kind")), None))


def reminders_row(spec, tags):
    """The mode comes from a tag, so the function's configuration, which holds
    the secret on the today path, is never read."""
    source = (tags or {}).get("credential_source")
    return row(spec, mode=mode_of(source), health="not measured",
               detail="mode from the function's tag" if source else "the function's tag could not be read")


def ci_row(spec, deploy):
    """Facts one run wrote about itself. A failed run writes nothing."""
    deploy = deploy or {}
    if not (deploy.get("credential_source") and deploy.get("at")):
        return row(spec, health="not measured", detail="no deploy recorded yet")
    return row(spec, mode=mode_of(deploy["credential_source"]), health="not measured",
               key_kind=str(deploy.get("key_kind") or "")[:4] or None,
               detail=f"last deploy, at {deploy['at']}, run {deploy.get('run_id') or '?'}")


def fingerprints_view(data, now=None):
    now = time.time() if now is None else now
    if not data or not data.get("at"):
        return {"at": None, "roles": {}, "stale": True}
    return {"at": data["at"], "roles": data.get("roles") or {}, "stale": now - data["at"] > FINGERPRINT_STALE_AFTER}


def clearinghouse_view(doc):
    """The partner's log, grouped by caller and key. It names no caller as MedCare
    or as an attacker, because it cannot tell them apart. That is the point of C1."""
    if not doc:
        return {"reachable": False, "valid_key": None, "callers": [], "shared": False, "calls": 0}
    groups = {}
    for call in doc.get("calls") or []:
        g = groups.setdefault((call.get("from"), call.get("key")), {
            "from": call.get("from"), "key": call.get("key"), "agent": call.get("agent"),
            "accepted": 0, "refused": 0, "last_at": 0})
        g["accepted" if call.get("accepted") else "refused"] += 1
        g["last_at"] = max(g["last_at"], call.get("t") or 0)
    callers = sorted(groups.values(), key=lambda g: g["last_at"], reverse=True)
    per_key = {}
    for g in callers:
        if g["accepted"]:
            per_key.setdefault(g["key"], set()).add(g["from"])
    return {"reachable": True, "valid_key": doc.get("valid_key"), "callers": callers,
            "shared": any(len(addresses) > 1 for addresses in per_key.values()),
            "calls": len(doc.get("calls") or [])}


def snapshot_of(rows, fingerprints, clearinghouse, deploy):
    """Everything the timeline compares, from what the page already read."""
    return {
        "workloads": {r["id"]: {"name": r["name"], "mode": r["mode"], "health": r["health"], "account": r["account"],
                                "key_kind": r["key_kind"], "error": r["error"]} for r in rows},
        "roles": dict((fingerprints or {}).get("roles") or {}),
        "valid_key": (clearinghouse or {}).get("valid_key"),
        "calls": list((clearinghouse or {}).get("calls") or []),
        "deploy": deploy or {},
    }


def events_between(before, after, now=None):
    """What changed, as (tone, text). Only what the page can see for itself: it
    never says who a caller is, and never reports a decision it did not observe."""
    now = time.time() if now is None else now
    out = []
    for key, cur in after["workloads"].items():
        old = before["workloads"].get(key)
        if not old:
            continue
        name = cur["name"]
        if old["mode"] != cur["mode"] and cur["mode"]:
            out.append(("good" if cur["mode"] == "idira" else "warn",
                        f"{name} moved to {'Idira' if cur['mode'] == 'idira' else 'its stored secret (today)'}"))
        if old["health"] != cur["health"]:
            if cur["health"] == "failing":
                out.append(("bad", f"{name} is failing: {cur['error'] or 'no detail'}"))
            elif cur["health"] == "unreachable":
                out.append(("bad", f"{name} stopped answering"))
            elif cur["health"] == "healthy" and old["health"] in ("failing", "unreachable"):
                out.append(("good", f"{name} recovered by itself"))
        if old["account"] and cur["account"] and old["account"] != cur["account"]:
            out.append(("info", f"{name} is now using account {cur['account']} (was {old['account']})"))
        if old["key_kind"] and cur["key_kind"] and old["key_kind"] != cur["key_kind"]:
            out.append(("info", f"{name}'s AWS key kind changed: {old['key_kind']} to {cur['key_kind']}"))
    for role, value in after["roles"].items():
        if before["roles"].get(role) and before["roles"][role] != value:
            out.append(("info", f"Password changed in the EHR database: {role}"))
    if before["valid_key"] and after["valid_key"] and before["valid_key"] != after["valid_key"]:
        out.append(("info", f"The clearinghouse issued a new key: {after['valid_key']}. {before['valid_key']} is refused from now on"))
    out.extend(_call_events(before["calls"], after["calls"]))
    new_run, old_run = after["deploy"].get("run_id"), before["deploy"].get("run_id")
    if new_run and old_run and new_run != old_run:
        kind = after["deploy"].get("key_kind") or "?"
        out.append(("good" if kind == "ASIA" else "warn", f"Deploy run {new_run} on key kind {kind}"))
    return [{"t": now, "tone": tone, "text": text} for tone, text in out]


def _call_events(before, after):
    """Refused calls, and accepted ones from an address and key not seen before. A
    routine accepted call is not news."""
    last = max((c.get("t") or 0) for c in before) if before else 0
    known = {(c.get("from"), c.get("key")) for c in before if c.get("accepted")}
    fresh = [c for c in after if (c.get("t") or 0) > last]
    out, accepted, refused = [], {}, {}
    for c in fresh:
        pair = (c.get("from"), c.get("key"))
        if not c.get("accepted"):
            refused[pair] = refused.get(pair, 0) + 1
        elif pair not in known:
            accepted[pair] = accepted.get(pair, 0) + 1
    for (source, key), n in accepted.items():
        out.append(("warn", f"The clearinghouse accepted {n} claim{'s' if n > 1 else ''} from {source}, a new address for key {key}"))
    for (source, key), n in refused.items():
        out.append(("bad", f"The clearinghouse refused {n} claim{'s' if n > 1 else ''} from {source}, key {key}"))
    return out


def _discover(e):
    d = e["discover"]
    stores = ", ".join(f"{s['secrets']} in {s['kind']}" for s in d["stores"])
    listed = [x for s in d["stores"] for x in s["secrets_list"]]
    unowned = [x["name"] for x in listed if not x.get("owner")]
    # Secrets in the inventory came from a scan that worked, even if the latest one failed.
    unscanned = [s["name"] for s in d["stores"] if s["kind"] != "Privilege Cloud" and not s.get("last_scan") and not s["secrets"]]
    gaps = []
    if unowned:
        gaps.append(f"{len(unowned)} with no owner: {', '.join(unowned[:3])}")
    if unscanned:
        gaps.append(f"never scanned: {', '.join(unscanned)}")
    what = f"For every secret store: {d['total']} MedCare secrets, {stores}."
    return gaps, f"{what} Every one has a named owner." if not gaps else f"{what} Still open: {'; '.join(gaps)}."


def _control(e, counts):
    c = e["control"]
    kinds = {}
    for r in c["readers"]:
        kinds[r["proves_with"]] = kinds.get(r["proves_with"], 0) + 1
    how = ", ".join(f"{n} by {k}" for k, n in kinds.items())
    keys = c.get("old_keys") or []
    live = [k["user"].rsplit("-", 1)[-1] for k in keys if k["state"] != "Inactive"]
    gaps = []
    if counts["on_idira"] != counts["total"]:
        gaps.append(f"{counts['total'] - counts['on_idira']} workloads not on Idira")
    if live or not keys:
        gaps.append(f"old keys still active: {', '.join(live) or 'not checked'}")
    what = (f"{counts['on_idira']} of {counts['total']} workloads are on Idira. In {e['window_minutes']} minutes, "
            f"{len(c['readers'])} identities read secrets {c['reads']} times: {how}.")
    if gaps:
        return gaps, f"{what} Still open: {'; '.join(gaps)}."
    return gaps, (f"{what} All {len(keys)} old keys are off. Long-lived by design: the issuer's key, which mints "
                  "the short-lived credentials, and the agent's demo key in scenario 1.")


def _govern(e):
    g = e["govern"]
    live = sum(p["state"] == "ENABLED" for p in g["policies"])
    owners = g.get("accountable") or []
    unowned = [x["name"] for x in owners if not x["owners"]]
    grants = g.get("grants") or []
    gaps = []
    if unowned or not owners:
        gaps.append(f"no owner on: {', '.join(unowned) or 'not checked'}")
    if not grants:
        gaps.append("grants not read")
    if not g["audit_records"]:
        gaps.append("no audit records")
    what = (f"{len(owners)} safes, agents and policies, {len(grants)} sets of grants, {live} sync "
            f"{'policy' if live == 1 else 'policies'}. In {e['window_minutes']} minutes the audit recorded {g['audit_records']} events for "
            f"MedCare, with {g['syncs']} {'sync' if g['syncs'] == 1 else 'syncs'} and {g['failures']} {'failure' if g['failures'] == 1 else 'failures'}.")
    return gaps, f"{what} Every one has a named owner." if not gaps else f"{what} Still open: {'; '.join(gaps)}."


def questions_view(rows=(), evidence=None):
    """A question stays unanswered until a check backs it, and only those checks can change it.
    "completely" means every check for that question passed, on what Idira's services and the
    workloads report (tenant/questions.py). Anything open is named on the card."""
    if not evidence:
        return [{**q, "state": "cannot answer", "answer": None} for q in QUESTIONS]
    counts = summary(rows)
    checks = {"Discover": _discover(evidence), "Control": _control(evidence, counts), "Govern": _govern(evidence)}
    return [{**q, "state": "partly" if checks[q["act"]][0] else "completely", "answer": checks[q["act"]][1]} for q in QUESTIONS]


def evidence_view(evidence):
    """What the page lists under the questions. Names and counts only."""
    if not evidence:
        return None
    return {k: evidence[k] for k in ("at", "window_minutes", "cut_short", "discover", "control", "govern")}


def rotation_view(snapshot, account):
    """No credential is in a workload's status. Only these fields reach the page."""
    if not snapshot:
        return None
    return {"ok": snapshot.get("ok", 0), "failed": snapshot.get("failed", 0), "db_user": snapshot.get("db_user"),
            "last_ok_at": snapshot.get("last_ok_at"), "last_error_at": snapshot.get("last_error_at"),
            "last_error": (snapshot.get("last_error") or "")[:160],
            "aws_written_at": (snapshot.get("secrets_written") or {}).get(account)}


def summary(rows):
    measured = [r for r in rows if r["ok"] is not None]
    return {"total": len(rows), "on_idira": sum(r["mode"] == "idira" for r in rows),
            "on_today": sum(r["mode"] == "today" for r in rows),
            "ok": sum(r["ok"] for r in measured), "failed": sum(r["failed"] for r in measured)}


def utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds")
