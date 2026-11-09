# C5: connect the agent's on-behalf-of flow

For whoever is deploying the demo, in Idira's console and a terminal. Registering an MCP server
has no known API, so these are console steps.

Do the steps in this order. The first sign-in connected the agent, and the policy form was held up
until then. The server-wide policy then lets the OAuth flow complete and the tools be discovered on
the first connection, so **sign in once more after the policy**.

| Value | |
|---|---|
| MCP server name | `medcare-clinical-mcp` |
| Category | `database` (a label; the options were communication, database, email, knowledge, files, devtools) |
| MCP server URL | `https://<api-cloudfront-domain>/mcp` |
| Origin authentication | **No authentication** (the broker then calls it anonymously) |
| Agent name | `medcare-clinical-assistant` |
| Agent type | **Custom** |
| Agent's redirect URL | `https://<api-cloudfront-domain>/chat-api/oauth/callback` |
| Broker URL, given by Idira | `https://<tenant-subdomain>.data.aigw.cyberark.cloud/mcp/medcare-clinical-mcp` |
| People | `dr.smith` and `a.novak`, at `@<user-suffix>` |

The MCP server has no redirect URL: that belongs to the agent.

## Open the route

**1. Run `make mcp-open`, then `make mcp-check`.** It should answer HTTP 200. The route answers
anyone who learns the URL, with synthetic data only, so it stays closed unless a session needs
it. `make mcp-close` closes it. The key flow is not affected either way.

## Register, in Secure AI

**2. Register the MCP server** with the name, category, URL and origin authentication above. If
you rename it later, delete and register it again, and change `BROKER_SERVER` in `config.env`.
The agent and its client id survive that.

**3. Register the agent** with the name, type and redirect URL above. Idira adds its own address
to the agent's callbacks as well. Keep the client secret, and do not paste it into a chat, a file
in this repository or a ticket.

**4. Connect the agent on the MCP server's page.** The screen lists four steps:

| Step on the screen | Here |
|---|---|
| Copy the Identity Broker URL into your agent | Nothing to do: `make chat` gives it to the page, from `BROKER_SERVER` |
| Select an AI agent to retrieve its credentials | Select `medcare-clinical-assistant`. The downloaded file holds the client id and URLs, **not the secret** |
| Configure the OAuth 2.1 URLs, if required | Nothing to do: the page reads them from the broker |
| Complete sign-in and consent in your agent | Step 6. "Your agent" means our page, so it does not start from the console |

## Store the client

**5. Store it in Parameter Store**, which the host can read. Only the secret is typed, at a hidden
prompt, so it reaches neither your screen nor your shell history. Nothing shows as you paste.

```bash
read -rs "SECRET?Client secret: "; echo; aws ssm put-parameter --profile <your-profile> --region <your-region> \
  --name /medcare-week/broker/client --type SecureString --overwrite \
  --value "$(jq -nc --arg s "$SECRET" '{client_id:"<client-id>",client_secret:$s}')"; unset SECRET
```

`make chat` is not needed afterwards: the page reads it when it is used. Replace
`<client-id>` above with the agent's client id.

## Sign in once, to connect

**6. Open a separate Chrome profile for the person**, or an incognito window for one person only,
with no other Idira session. Open the agent page:

```
https://<page-cloudfront-domain>/console/agent
```

**7. Click Sign in as A. Novak, and sign in as `a.novak@<user-suffix>`.** Idira may show no
consent screen, and that is fine. You come back to the agent page, signed in, and the agent's state
moves from `PENDING_CONNECTION` to `ACTIVE`. The sign-in also makes the first connection.

## Decide who may do what

**8. Create a server-wide access policy**, on behalf of, for agent `medcare-clinical-assistant`,
both people, and MCP server `medcare-clinical-mcp` with all its tools. Name it `MedCare server-wide`.

**9. Sign in again as `a.novak`, then as `dr.smith`** in a second separate profile, from the agent
page. The first connection discovers the tools. It also makes a few safe calls, and
`journalctl -u medcare-chat` shows what the broker decided.

A count of 8 tools means the broker reached our MCP server through CloudFront. It says
nothing about policy: **the broker lists every tool to everyone, and decides when one is called.**

**10. Replace the server-wide policy with per-tool rules:**

| Tool | `a.novak` | `dr.smith` |
|---|---|---|
| `list_patients` | allow | allow |
| `get_appointments`, `list_appointments` | allow | allow |
| `book_appointment` | allow | refuse |
| `get_patient`, `get_clinical_record`, `get_medications` | refuse | allow |
| `send_patient_message` | refuse | refuse |

## Traps

- **Separate browser profiles, one per person.** Incognito windows share one session with each
  other, and a live admin session makes Idira issue a token for the admin. The page refuses a token
  for anyone else and names both people.
- **A sign-in belongs to its window.** The page keeps it for that tab only, so the agent can act only
  as the person who signed in there. The key flow needs no sign-in, and this one needs the person's own.
- **Broker tokens are held in memory.** They last until they expire or `make chat` restarts the
  service, and then the person signs in again. A session should sign in shortly before the scene.
- **The registered agent is visible in Idira's console from now on**, during the today half too.
  Keep that screen closed until the agent's beat, or say it is registered for the later part.
