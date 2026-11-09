# status: the one page of our own in the room

**NON-IDIRA REFERENCE COMPONENT.** Demo scaffolding written for this repository,
labelled on screen as "MedCare demo status, not an Idira product". It shows what
exists nowhere else: each workload's state and health, live counters, and the
three incident questions. The Idira half is shown in Idira's own screens.

It replaces the old console. It is read-only: it has no buttons, runs no
commands, and calls no Idira API except sign-in.

| | |
|---|---|
| Page | static, in the control site's S3 bucket behind CloudFront: `https://<control site>/console/` (`make status-files`, seconds) |
| Backend | `api.py` on the Linux host, systemd `medcare-status`, as the ordinary user `medcare-status`, on the Docker network's gateway:8088; reached only through CloudFront -> Caddy `/console-api/*` (`make status-page`) |
| Sign-in | Idira Identity, the `medcare_week` OIDC app, authorization code with PKCE. `POST /auth/token` is the only POST route. The app's Permissions list is who may sign in |
| Timeline | a background thread in the backend reads the same sources every 5 s and keeps what changed, in memory, so it starts empty after a restart. It only reports what it can see, and names no caller |
| Front end | plain JS and CSS, no build step. `estate.js` draws the migration: a progress bar, cards by team and the Idira products in use. It holds fixed facts about each workload and takes their state from the live read, or all on today in the mock. It reads nothing itself |

| On the page | Read from |
|---|---|
| Data centre's workloads | `127.0.0.1:9101`–`9104/status` |
| Portal, telehealth, agent, MCP server | their `/status`, at the addresses root writes to `services.json` at deploy |
| Reminders mode | the Lambda's `credential_source` tag (`lambda:ListTags`). Never its configuration, which holds the secret on the today path |
| Portal deploy pipeline | `deploys/latest.json`, which each run that deploys writes. A failed run writes nothing |
| The clearinghouse's log | `127.0.0.1:9180/calls`, grouped by address and key. A demo stand-in, labelled so. It holds fingerprints, and names no caller, because it cannot tell them apart |
| Password fingerprints | `fingerprints.json`, written every 10 s by the root timer `medcare-fingerprints`. Hashes only |
| The three questions | *cannot answer*, with no way to change that by hand, until a check backs it. `make questions` collects what Secrets Hub and Secrets Manager say, as metadata, and the page shows when. A card says *completely* only when all its checks pass, and otherwise names what is open. Control also needs every workload to measure Idira and the old keys off |

**`home/` is the landing page:** static, and the way into both demos. `/console/` opens
on it until you sign in.

**`today.html` is a mock, by decision:** a static picture of the estate before any
workload moves, for the cold open. It is labelled
"Illustration, not live data", reads nothing and works with the hosts off. It has
no sign-in, so it must only ever hold what is on it now: no addresses, no values.
Its **Sign in with
Idira** button is a plain form that opens `./?signin=1`: the status page starts the
Identity sign-in, and the presenter lands on the live estate. It needs the host
running.

**What "ordinary user" limits.** It cannot read the host's secrets, the k3s
kubeconfig or the Docker socket (`status-up.sh` checks this at each deploy). Like
any process on the host, it can still reach the instance metadata service, so it
can use the host's AWS role.
