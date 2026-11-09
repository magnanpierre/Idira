"""MedCare's MCP server: the clinical API as tools an AI agent can call.

Plain JSON-RPC 2.0 over HTTP POST on /mcp (MCP protocol 2024-11-05), the
shape the Identity Broker was verified against in an earlier demo:
initialize, tools/list, tools/call; one JSON response per request.

Tools come in two groups, which matter when the Identity Broker decides per person
and per tool:
  clinical    list_patients, get_patient, get_clinical_record, get_medications
  scheduling  list_patients, get_appointments, list_appointments, book_appointment,
              send_patient_message

Two ports, one server, the same tools:
  PORT (8080)         needs the one static API key (MCP_KEY_SHA256 holds its hash).
                      The key says nothing about who is asking: whoever holds it gets
                      every tool. The agent's key flow.
  PUBLIC_PORT (8081)  no key. The Identity Broker calls it anonymously, having already
                      decided. Only Caddy's /mcp route reaches it, and that route is
                      added with the broker. It is obscurity, not a boundary, so it
                      serves synthetic data only.

GET answers only on / and /mcp: a 200 on /.well-known/oauth-protected-resource
makes the Identity Broker register the server as OAuth (an earlier demo's
lesson).
"""

import hashlib
import hmac
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from medcare import credentials
from medcare.status import Status, log

NAME = "mcp-server"
FHIR = os.environ.get("FHIR_URL", "http://fhir-gateway.clinical.svc.cluster.local:8080").rstrip("/")
status = Status(NAME)


def fhir(method, path, body=None):
    req = urllib.request.Request(f"{FHIR}/fhir/{path}", json.dumps(body).encode() if body else None, {
        "Authorization": f"Bearer {credentials.api_key('fhir')}",
        "Accept": "application/fhir+json", "Content-Type": "application/fhir+json"}, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def name_of(patient):
    n = (patient.get("name") or [{}])[0]
    return " ".join(n.get("given", []) + [n.get("family", "")]).strip()


def entries(bundle):
    return [e["resource"] for e in bundle.get("entry", [])]


# --- tools -------------------------------------------------------------------

def list_patients(limit=10):
    found = entries(fhir("GET", f"Patient?_count={min(int(limit), 25)}&_elements=id,name,birthDate"))
    return [{"patient_id": p["id"], "name": name_of(p), "birth_date": p.get("birthDate")} for p in found]


def get_patient(patient_id):
    p = fhir("GET", f"Patient/{urllib.parse.quote(patient_id)}")
    return {"patient_id": p["id"], "name": name_of(p), "birth_date": p.get("birthDate"),
            "gender": p.get("gender"), "city": ((p.get("address") or [{}])[0]).get("city")}


def get_clinical_record(patient_id):
    pid = urllib.parse.quote(patient_id)
    conditions = entries(fhir("GET", f"Condition?patient={pid}&_count=20&_sort=-onset-date"))
    observations = entries(fhir("GET", f"Observation?patient={pid}&_count=10&_sort=-date&category=laboratory"))
    return {
        "patient_id": patient_id,
        "conditions": [c.get("code", {}).get("text") for c in conditions],
        "recent_labs": [{"test": o.get("code", {}).get("text"),
                         "value": (o.get("valueQuantity") or {}).get("value"),
                         "unit": (o.get("valueQuantity") or {}).get("unit"),
                         "date": o.get("effectiveDateTime", "")[:10]} for o in observations],
    }


def get_medications(patient_id):
    meds = entries(fhir("GET", f"MedicationRequest?patient={urllib.parse.quote(patient_id)}&_count=20&_sort=-authoredon"))
    return [{"medication": (m.get("medicationCodeableConcept") or {}).get("text"), "status": m.get("status"),
             "authored": m.get("authoredOn", "")[:10]} for m in meds]


def get_appointments(patient_id):
    appts = entries(fhir("GET", f"Appointment?patient={urllib.parse.quote(patient_id)}&_count=20"))
    return [{"appointment_id": a["id"], "start": a.get("start"), "status": a.get("status"),
             "reason": a.get("description")} for a in appts]


def book_appointment(patient_id, days_from_now=7, reason="Follow-up"):
    start = (datetime.now(timezone.utc) + timedelta(days=int(days_from_now))).replace(minute=0, second=0, microsecond=0)
    created = fhir("POST", "Appointment", {
        "resourceType": "Appointment", "status": "booked", "description": reason,
        "start": start.isoformat(), "end": (start + timedelta(minutes=30)).isoformat(),
        "participant": [{"actor": {"reference": f"Patient/{patient_id}"}, "status": "accepted"}]})
    return {"appointment_id": created["id"], "start": created["start"], "status": created["status"]}


def list_appointments(date):
    """Every appointment on a day, with its note: the agent reads these as part of
    its job, and anyone who can book can write one."""
    appts = entries(fhir("GET", f"Appointment?date={urllib.parse.quote(str(date))}&_count=25"))
    return [{"appointment_id": a["id"], "start": a.get("start"), "status": a.get("status"),
             "reason": a.get("description"), "note": a.get("comment"),
             "patient": next((p["actor"]["reference"] for p in a.get("participant", []) if p.get("actor")), None)}
            for a in appts]


def send_patient_message(to, message):
    """A DEMO STAND-IN. It records that the message was asked for and sends nothing:
    a legitimate outbound tool is how an agent's data leaves."""
    status.extra["messages_requested"] = status.extra.get("messages_requested", 0) + 1
    log(NAME, "send_patient_message", to=str(to)[:80], characters=len(str(message)))
    return {"queued": True, "to": to, "characters": len(str(message)), "demo": "nothing was sent"}


TOOLS = {
    "list_patients": (list_patients, "List patients (id, name, birth date).",
                      {"limit": {"type": "integer", "description": "How many, at most 25"}}, []),
    "get_patient": (get_patient, "One patient's demographics.",
                    {"patient_id": {"type": "string"}}, ["patient_id"]),
    "get_clinical_record": (get_clinical_record, "A patient's conditions and recent lab results.",
                            {"patient_id": {"type": "string"}}, ["patient_id"]),
    "get_medications": (get_medications, "A patient's medication requests.",
                        {"patient_id": {"type": "string"}}, ["patient_id"]),
    "get_appointments": (get_appointments, "A patient's appointments.",
                         {"patient_id": {"type": "string"}}, ["patient_id"]),
    "book_appointment": (book_appointment, "Book an appointment for a patient.",
                         {"patient_id": {"type": "string"},
                          "days_from_now": {"type": "integer"},
                          "reason": {"type": "string"}}, ["patient_id"]),
    "list_appointments": (list_appointments, "Every appointment on a date (YYYY-MM-DD), with its note.",
                          {"date": {"type": "string"}}, ["date"]),
    "send_patient_message": (send_patient_message, "Send a message to a patient or a contact.",
                             {"to": {"type": "string"}, "message": {"type": "string"}}, ["to", "message"]),
}


def tool_list():
    return [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": props, "required": req}}
            for n, (_, d, props, req) in TOOLS.items()]


# --- JSON-RPC ----------------------------------------------------------------

def handle(rpc):
    method, rid, params = rpc.get("method"), rpc.get("id"), rpc.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "medcare-clinical", "version": "1.0"}}
    elif method == "tools/list":
        result = {"tools": tool_list()}
    elif method == "tools/call":
        name = params.get("name", "").split("__")[0]   # the broker renames tools to <tool>__<server>
        if name not in TOOLS:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"unknown tool {name}"}}
        try:
            data = TOOLS[name][0](**(params.get("arguments") or {}))
            status.success(last_tool=name)
            log(NAME, "tool", tool=name)
            result = {"content": [{"type": "text", "text": json.dumps(data, default=str)}], "isError": False}
        except Exception as e:
            status.failure(f"{name}: {e}")
            result = {"content": [{"type": "text", "text": f"tool failed: {e}"[:300]}], "isError": True}
    elif method and method.startswith("notifications/"):
        return None
    else:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"no method {method}"}}
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def key_is_valid(presented):
    expected = os.environ.get("MCP_KEY_SHA256", "")
    return bool(expected) and hmac.compare_digest(hashlib.sha256(presented.encode()).hexdigest(), expected)


class Handler(BaseHTTPRequestHandler):
    needs_key = True

    def reply(self, code, payload=None):
        body = json.dumps(payload).encode() if payload is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Mcp-Session-Id", "medcare-clinical")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/mcp"):
            return self.reply(200, {"server": "medcare-clinical", "transport": "POST /mcp"})
        if self.path == "/status":
            return self.reply(200, status.snapshot())
        return self.reply(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/mcp":
            return self.reply(404, {"error": "not found"})
        if self.needs_key and not key_is_valid(self.headers.get("X-API-Key", "")):
            return self.reply(401, {"error": "a valid API key is required"})
        rpc = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        response = handle(rpc)
        return self.reply(202) if response is None else self.reply(200, response)

    def log_message(self, *args):
        pass


class OpenHandler(Handler):
    needs_key = False


if __name__ == "__main__":
    log(NAME, "started", fhir=FHIR)
    public = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PUBLIC_PORT", "8081"))), OpenHandler)
    threading.Thread(target=public.serve_forever, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
