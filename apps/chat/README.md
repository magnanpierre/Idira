# chat: the agent demo's backend

**NON-IDIRA REFERENCE COMPONENT.** One agent, two flows, labelled on screen as a demo
agent, not an Idira product. The page is `apps/status/static/agent.html`.

| Flow | How the call proves who is asking | Who decides |
|---|---|---|
| With a key | one static API key to the MCP server. The person selected on the page is a label | nobody: whoever holds the key gets every tool |
| On behalf of a person | the person's token to the Identity Broker | the broker, per person and per tool, before the MCP server runs |

It runs as the ordinary user `medcare-chat`, separate from the read-only status page,
because it takes questions and sign-ins. `make chat` deploys it, and `make edge` adds its
route. Broker tokens stay in memory, per person, and never reach the browser or a log.

The on-behalf-of flow needs the operator to register the MCP server with the broker and
set `/medcare-week/broker/client`. Until then the page says it is not connected.
