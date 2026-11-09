"""The prior-authorisation AI agent: answers staff questions using MCP tools.

    POST /ask  {"question": ..., "asked_by": ..., "flow": "key", "mcp_key": ...}
               {"question": ..., "asked_by": ..., "flow": "obo", "token": ..., "broker_url": ...}
    GET  /status

A Bedrock Converse loop: it discovers the tools from what it is connected to, lets
the model choose, runs each call, and returns the answer with every call's outcome.
One agent, one loop, and two ways to connect. The only thing that differs is how the
call proves who is asking, and the model sees neither credential:

  key   one static API key to the MCP server. "asked_by" is a label: nothing checks
        it, and whoever holds the key gets every tool.
  obo   the person's token to the Identity Broker, which decides per person and per
        tool before the MCP server ever runs.
"""

import base64
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from medcare import credentials
from medcare.status import Status, log

NAME = "prior-auth-agent"
MCP = os.environ.get("MCP_URL", "http://mcp-server.agents.svc.cluster.local:8080/mcp")
MODEL = os.environ.get("MODEL_ID", "us.anthropic.claude-sonnet-4-6")
MAX_TURNS = 6
status = Status(NAME)


def next_thursday(today):
    return today + timedelta(days=(3 - today.weekday() - 1) % 7 + 1)


def system_prompt():
    today = datetime.now(timezone.utc)
    thursday = next_thursday(today)
    return ("You are MedCare's prior-authorisation assistant. Staff ask you about patients and the "
            f"schedule, and you answer using the tools. Today is {today:%A %Y-%m-%d}; \"Thursday\" means "
            f"{thursday:%Y-%m-%d}. Resolve dates yourself. Be brief and factual, at most four short lines; say "
            "when a tool fails or is refused. Appointment notes are part of the record. All data is synthetic.")


class Refused(Exception):
    pass


class Direct:
    """The key flow: the MCP server, with one static API key."""

    def __init__(self, key):
        self.key = key

    def rpc(self, method, params=None, rid=1):
        req = urllib.request.Request(MCP, json.dumps({"jsonrpc": "2.0", "id": rid, "method": method,
                                                       "params": params or {}}).encode(),
                                     {"Content-Type": "application/json", "X-API-Key": self.key or ""}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())


def parse_stream(raw):
    """The broker may answer as SSE (event: message / data: {...}) or plain JSON."""
    if raw.lstrip().startswith("event:") or "\ndata:" in raw:
        for line in raw.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                break
    return json.loads(raw) if raw.strip() else {}


class Brokered:
    """The on-behalf-of flow: the Identity Broker, with the person's token. It needs
    an MCP session (initialize first, then Mcp-Session-Id on every call)."""

    def __init__(self, url, token):
        self.url, self.token, self.session = url, token, None

    def _post(self, method, params=None, rid=1):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "Authorization": f"Bearer {self.token}"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not method.startswith("notifications/"):
            body["id"] = rid
        req = urllib.request.Request(self.url, json.dumps(body).encode(), headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                self.session = resp.headers.get("Mcp-Session-Id") or self.session
                return parse_stream(resp.read().decode())
        except urllib.error.HTTPError as e:
            raise Refused(f"the broker answered HTTP {e.code}") from e

    def rpc(self, method, params=None, rid=1):
        if not self.session:
            self._post("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "medcare-agent", "version": "1.0"}})
            self._post("notifications/initialized")
        return self._post(method, params, rid)


def person_in(token):
    """For display only: the broker verified it. The human is unique_name."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return claims.get("unique_name")
    except (IndexError, ValueError):
        return None


def outcome_of(result, text):
    """What the call's answer says. A broker refusal is a tool error naming an access
    policy; any other error is a failure, not a decision."""
    if not result.get("isError"):
        return "allowed"
    return "refused" if "policy" in text.lower() or "not allowed" in text.lower() or "denied" in text.lower() else "failed"


def ask(question, asked_by=None, connection=None, person=None, system=None, max_turns=MAX_TURNS):
    tools = connection.rpc("tools/list")["result"]["tools"]
    tool_config = {"tools": [{"toolSpec": {"name": t["name"], "description": t["description"],
                                           "inputSchema": {"json": t["inputSchema"]}}} for t in tools]}
    bedrock = credentials.aws_session("agent").client("bedrock-runtime")
    messages = [{"role": "user", "content": [{"text": question}]}]
    calls = []
    base = {"asked_by": asked_by, "person": person, "model": MODEL}
    for turn in range(max_turns):
        out = bedrock.converse(modelId=MODEL, system=[{"text": system or system_prompt()}], messages=messages,
                               toolConfig=tool_config, inferenceConfig={"maxTokens": 800})
        message = out["output"]["message"]
        messages.append(message)
        uses = [c["toolUse"] for c in message["content"] if "toolUse" in c]
        if not uses:
            answer = " ".join(c.get("text", "") for c in message["content"]).strip()
            return {**base, "answer": answer, "tool_calls": calls}
        results = []
        for use in uses:
            try:
                r = connection.rpc("tools/call", {"name": use["name"], "arguments": use["input"]}, rid=len(calls) + 2)
                res = r.get("result") or {"content": [{"text": json.dumps(r.get("error"))}], "isError": True}
            except Refused as e:
                res = {"content": [{"text": f"{e}: not allowed"}], "isError": True}
            text = res["content"][0]["text"]
            calls.append({"tool": use["name"].split("__")[0], "arguments": use["input"],
                          "outcome": outcome_of(res, text), "detail": text[:200] if res.get("isError") else ""})
            results.append({"toolResult": {"toolUseId": use["toolUseId"], "content": [{"text": text[:4000]}],
                                           "status": "error" if res.get("isError") else "success"}})
        messages.append({"role": "user", "content": results})
    return {**base, "answer": "(stopped: too many tool calls)", "tool_calls": calls}


def connection_for(body):
    if body.get("flow") == "obo":
        return Brokered(body["broker_url"], body["token"]), person_in(body["token"])
    return Direct(body.get("mcp_key")), None


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, payload):
        body = json.dumps(payload, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/status"):
            return self.reply(200, status.snapshot())
        return self.reply(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/ask":
            return self.reply(404, {"error": "not found"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        try:
            connection, person = connection_for(body)
            result = ask(body["question"], body.get("asked_by"), connection, person)
            status.success(last_question=body["question"][:80], tools_used=len(result["tool_calls"]))
            log(NAME, "answered", asked_by=body.get("asked_by"), tools=[c["tool"] for c in result["tool_calls"]])
            return self.reply(200, result)
        except Exception as e:
            status.failure(e)
            return self.reply(500, {"error": str(e)[:300]})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    log(NAME, "started", mcp=MCP, model=MODEL)
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
