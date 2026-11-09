# ---------------------------------------------------------------------------
#  MedCare week: every deployment and operation, from the operator's machine.
#
#    make bootstrap   once: the state bucket and the control stack
#    make plan        show what Unpack would change
#    make unpack      create or update the environment
#    make pack        delete the environment (bucket and control page stay)
#    make start|stop|status
#
#  Settings come from config.env. Every target checks the AWS account first,
#  so a command can never land in whatever account the shell defaults to.
#  Terraform asks before it changes anything; AUTO_APPROVE=1 skips that.
# ---------------------------------------------------------------------------
SHELL := /bin/bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help

ifeq ($(wildcard config.env),)
$(error config.env is missing: copy config.env.example to config.env and fill it in)
endif
include config.env
export AWS_PROFILE AWS_REGION
export AWS_PAGER :=

# The profile is passed explicitly: make 3.81 (macOS) does not give $(shell)
# the variables exported above, so this would otherwise ask the default one.
ACCOUNT  = $(shell AWS_PROFILE=$(AWS_PROFILE) aws sts get-caller-identity --query Account --output text 2>/dev/null)
BUCKET   = $(PROJECT)-$(EXPECTED_ACCOUNT)
TFDIR    := infra/terraform
APPROVE  := $(if $(filter 1,$(AUTO_APPROVE)),-auto-approve,)
FUNCTION := $(PROJECT)-control

comma := ,
COMMON_VARS  = -var "project=$(PROJECT)" -var "region=$(AWS_REGION)" -var "bucket=$(BUCKET)"
# REMINDERS=idira puts the reminders Lambda on Friday. Any plan or unpack
# without it plans Monday: read the plan.
ENV_VARS     = $(COMMON_VARS) -var "deploy_connector=$(DEPLOY_CONNECTOR)" \
               -var "secretshub_trust_role=$(SECRETSHUB_TRUST_ROLE)" \
               -var 'secretshub_cidrs=["$(subst $(comma),"$(comma)",$(SECRETSHUB_CIDRS))"]' \
               -var "reminders_credential_source=$(or $(REMINDERS),static)" \
               -var "secrets_manager_url=https://$(TENANT_SUBDOMAIN).secretsmgr.cyberark.cloud/api"
CONTROL_VARS = $(COMMON_VARS) -var "api_origin_domain=$(API_NAME)" -var "identity_issuer=$(IDENTITY_ISSUER)" -var "identity_client_id=$(IDENTITY_CLIENT_ID)"

define tf_init
	terraform -chdir=$(TFDIR)/$(1) init -input=false -reconfigure \
	  -backend-config="bucket=$(BUCKET)" -backend-config="key=$(1).tfstate" \
	  -backend-config="region=$(AWS_REGION)" -backend-config="use_lockfile=true" >/dev/null
endef

.PHONY: help account bootstrap bucket control-plan control plan swa-tenant swa-register swa-install swa-verify datacentre clinical workloads cloud-workloads edge agents host-status mcp-open mcp-close mcp-check chat c5-plant c5-clear c5-status s2-friday ci-run ci-today ci-idira ci-outsider ci-secrets ci-secrets-delete ci-secrets-restore ci-refusal c3-laptop c3-status c3-trail c3-key-off c3-key-on prove-boundary status-page status-files today idira reminders reminders-plan s3-reset s3-rotate-monday s3-friday s3-rotate-friday s3-status scenario3-prepare scenario3-hash s2-leak s2-attack s2-log s2-rotate-monday s2-rotate-friday s2-readers s2-reset unpack pack outputs start stop status test validate

help: ## list the targets
	@grep -hE '^[a-z][a-z0-9 -]*:.*## ' Makefile | awk -F':.*## ' '{printf "  \033[1m%-18s\033[0m %s\n", $$1, $$2}'

account: ## check that the profile is the expected account
	@[[ "$(ACCOUNT)" == "$(EXPECTED_ACCOUNT)" ]] || { \
	  echo "profile $(AWS_PROFILE) is account '$(ACCOUNT)', expected $(EXPECTED_ACCOUNT)." ; \
	  echo "Sign in with: aws sso login --profile $(AWS_PROFILE)"; exit 1; }
	@echo "account $(ACCOUNT), region $(AWS_REGION), profile $(AWS_PROFILE)"

bootstrap: bucket control ## once: the state bucket, then the control stack

bucket: account ## create the private, versioned state bucket (safe to re-run)
	@scripts/bootstrap.sh

control-plan: account ## show what control would change
	$(call tf_init,control)
	terraform -chdir=$(TFDIR)/control plan -input=false $(CONTROL_VARS)

control: account ## create or update the control stack (control page, nightly stop)
	$(call tf_init,control)
	terraform -chdir=$(TFDIR)/control apply -input=false $(APPROVE) $(CONTROL_VARS)

plan: account ## show what unpack would change
	$(call tf_init,env)
	terraform -chdir=$(TFDIR)/env plan -input=false $(ENV_VARS)

unpack: account ## create or update the environment
	$(call tf_init,env)
	terraform -chdir=$(TFDIR)/env apply -input=false $(APPROVE) $(ENV_VARS)

pack: account ## delete the environment; the bucket and the control page stay
	$(call tf_init,env)
	terraform -chdir=$(TFDIR)/env destroy -input=false $(APPROVE) $(ENV_VARS)

outputs: account ## print the environment's addresses
	$(call tf_init,env)
	terraform -chdir=$(TFDIR)/env output

start stop status: account ## start, stop or show the hosts, through the control function
	@out=$$(mktemp); trap 'rm -f "$$out"' EXIT; \
	  aws lambda invoke --function-name $(FUNCTION) --cli-binary-format raw-in-base64-out \
	    --payload '{"action": "$@"}' "$$out" >/dev/null && jq . "$$out"

PY := .venv/bin/python

$(PY):
	python3 -m venv .venv && .venv/bin/pip install -q certifi

reminders-agent-tenant: $(PY) ## C5: the reminders agent's identity, its grant and its registration (idempotent; the operator runs it)
	cd tenant && ../$(PY) swa.py policies
	cd tenant && ../$(PY) secretsmanager.py reminders
	cd tenant && ../$(PY) secureai.py apply
	cd tenant && ../$(PY) secureai.py policy

secureai-verify: $(PY) ## C5: read the reminders agent's registration back
	cd tenant && ../$(PY) secureai.py verify

reminders-agent: account ## C5: the reminders agent and its schedule on k3s (restarts nothing else)
	scripts/host-run.sh reminders-up.sh https://$(TENANT_SUBDOMAIN).data.aigw.cyberark.cloud/mcp/$(BROKER_SERVER)

reminders-agent-run: account ## C5: wake the reminders agent now, and show what it did
	scripts/host-run.sh reminders-up.sh run

reminders-agent-evidence: account ## C5: job history, what reached the MCP server, and the credentials in its pod spec
	scripts/host-run.sh reminders-up.sh evidence

swa-tenant: $(PY) ## SWA: create the trust domain, server group and node group (idempotent)
	cd tenant && ../$(PY) swa.py apply

swa-register: account $(PY) ## SWA: register the self-hosted SWA server with k3s's current keys
	scripts/k3s-oidc.sh
	cd tenant && ../$(PY) swa.py register-server ../.demo-state/k3s-oidc.json

swa-install: account ## SWA: install the server and agent on the host's k3s, through SSM
	scripts/swa-install.sh

swa-verify: $(PY) ## SWA: read the tenant's SWA objects back
	cd tenant && ../$(PY) swa.py verify

datacentre: account ## bring up the "data centre" on the host: EHR database, Vault (idempotent)
	scripts/host-run.sh datacentre-up.sh

clinical: account ## deploy HAPI FHIR and its database to k3s (idempotent)
	scripts/host-run.sh clinical-up.sh

workloads: account ## the data centre's workloads: Monday; FRIDAY="claims hl7 ..." to Idira; DUAL=off shows a rotation's sync gap
	scripts/host-run.sh workloads-up.sh IDIRA_SECRETS_MANAGER_URL=https://$(TENANT_SUBDOMAIN).secretsmgr.cyberark.cloud/api \
	  $(foreach w,$(FRIDAY),$(shell echo $(w) | tr a-z A-Z)_CREDENTIAL_SOURCE=idira) $(if $(filter off,$(DUAL)),DUAL_ACCOUNTS=off)

cloud-workloads: account ## the k3s workloads (portal, telehealth): Monday; FRIDAY="portal telehealth" to Idira; DUAL=off
	scripts/host-run.sh cloud-workloads-up.sh IDIRA_SECRETS_MANAGER_URL=https://$(TENANT_SUBDOMAIN).secretsmgr.cyberark.cloud/api \
	  $(foreach w,$(FRIDAY),$(shell echo $(w) | tr a-z A-Z)_CREDENTIAL_SOURCE=idira) $(if $(filter off,$(DUAL)),DUAL_ACCOUNTS=off)

vault-discovery: account ## D1: what Secrets Hub needs in Vault: JWT trust, and older secrets to find (leaves the clearinghouse key alone)
	scripts/host-run.sh datacentre-up.sh discovery $(VAULT_NAME)

edge: account ## bring up Caddy, the host's TLS entry point (enables sites whose DNS points here)
	scripts/host-run.sh edge-up.sh $(VAULT_NAME) $(API_NAME) $(ACME_EMAIL) $(SECRETSHUB_CIDRS)

agents: account ## the MCP server and prior-auth agent on k3s: Monday; FRIDAY=agents for no stored credential
	scripts/host-run.sh agents-up.sh $(AGENT_MODEL) $(if $(filter agents,$(FRIDAY)),https://$(TENANT_SUBDOMAIN).secretsmgr.cyberark.cloud/api)

s2-leak: account ## Scenario 2: the claims script, key inside, lands in the "public" repository
	scripts/host-run.sh scenario2.sh leak

s2-attack: account ## Scenario 2: the attacker (Lambda, us-west-2) uses the leaked key (N=3 claims)
	scripts/host-run.sh scenario2.sh attack $(or $(N),3)

s2-log: account ## Scenario 2: the clearinghouse's last calls, by key fingerprint and caller
	scripts/host-run.sh scenario2.sh log $(or $(N),12)

s2-rotate-monday: account ## Scenario 2 without Idira: new key; Vault updated, the script's copy missed
	scripts/host-run.sh scenario2.sh rotate monday

s2-friday: account ## Scenario 2 with Idira: the claims job fetches its key as itself (data centre's others stay on Monday)
	$(MAKE) --no-print-directory workloads FRIDAY=claims

s2-rotate-friday: account $(PY) ## Scenario 2 with Idira: new key, set once in Secrets Manager
	scripts/host-run.sh scenario2.sh rotate friday
	cd tenant && ../$(PY) secretsmanager.py set-key

s2-readers: $(PY) ## Scenario 2: who read the clearinghouse key, from the audit (MIN=60)
	cd tenant && ../$(PY) secretsmanager.py readers $(or $(MIN),60)

s2-reset: account $(PY) ## Scenario 2: back to Tuesday morning (claims job on Monday, the key leaked)
	scripts/host-run.sh scenario2.sh reset
	cd tenant && ../$(PY) secretsmanager.py set-key
	$(MAKE) --no-print-directory workloads

s3-reset: account ## Scenario 3: Wednesday morning: hl7, pharmacy, telehealth on Monday (svc_hl7 shared, files in step)
	scripts/host-run.sh scenario3.sh monday-reset
	$(MAKE) --no-print-directory workloads FRIDAY="claims imaging"
	$(MAKE) --no-print-directory cloud-workloads FRIDAY=portal

s3-rotate-monday: account ## Scenario 3 without Idira: svc_hl7 rotated by hand, the pharmacy's copy missed
	scripts/host-run.sh scenario3.sh monday-rotate

s3-friday: account ## Scenario 3 with Idira: hl7, pharmacy, telehealth on their own vault accounts (DUAL=off: single accounts)
	$(MAKE) --no-print-directory workloads FRIDAY="claims imaging hl7 pharmacy" DUAL=$(DUAL)
	$(MAKE) --no-print-directory cloud-workloads FRIDAY="portal telehealth" DUAL=$(DUAL)

s3-rotate-friday: $(PY) ## Scenario 3 with Idira: the vault rotates one half of each pair, under load
	cd tenant && for r in ehr_hl7_a ehr_pharm_a ehr_tele_a; do ../$(PY) privilegecloud.py change $$r; done

questions: account $(PY) ## The status page's three questions: what Secrets Hub and Secrets Manager say now. Metadata only; run it before a session
	@f=$$(mktemp); trap 'rm -f "$$f"' EXIT; cd tenant && ../$(PY) questions.py "$$f" && aws s3 cp --only-show-errors "$$f" s3://$(PROJECT)-$(EXPECTED_ACCOUNT)/artifacts/status/evidence.json
	scripts/host-run.sh questions-in.sh $(PROJECT)-$(EXPECTED_ACCOUNT)

rotation-scene: account ## C4 on screen: telehealth on one account, so a rotation shows the sync gap. rotation-reset undoes it
	$(MAKE) --no-print-directory cloud-workloads FRIDAY="portal telehealth" DUAL=off

rotation-go: $(PY) ## C4 on screen: the vault rotates telehealth's password; the page shows the rest
	cd tenant && ../$(PY) privilegecloud.py change ehr_tele_a

rotation-repair: $(PY) ## C4 on screen: when a change FAILS, the vault resets the password with the admin account
	cd tenant && ../$(PY) privilegecloud.py reconcile ehr_tele_a

rotation-reset: account ## C4 on screen: telehealth back on its pair, which fails over with 0 failures
	$(MAKE) --no-print-directory cloud-workloads FRIDAY="portal telehealth"

s3-status: account ## Scenario 3: the panels (workloads, password hashes, the AWS copies)
	scripts/host-run.sh scenario3.sh status
	@echo "-- AWS Secrets Manager copies (Secrets Hub), last changed"
	@ip=$$(aws ec2 describe-instances --filters "Name=tag:Project,Values=$(PROJECT)" "Name=tag:Role,Values=linux" --query 'Reservations[0].Instances[0].PrivateIpAddress' --output text); for x in a b; do printf '  ehr_tele_%s  %s\n' $$x "$$(aws secretsmanager describe-secret --secret-id MedCare-EHR-Telehealth/Database-PostgreSQL-$$ip-ehr_tele_$$x --query LastChangedDate --output text 2>/dev/null || echo absent)"; done

scenario3-prepare: account ## Scenario 3: the per-workload EHR accounts; ehr_admin recorded for the vault
	scripts/host-run.sh scenario3.sh prepare

scenario3-hash: account ## Scenario 3: fingerprints of the EHR accounts' stored password hashes (ROLES="...")
	scripts/host-run.sh scenario3.sh hash $(or $(ROLES),ehr_admin ehr_hl7_a ehr_hl7_b ehr_pharm_a ehr_pharm_b ehr_tele_a ehr_tele_b)

status-files: account ## publish the status page's files to S3 (seconds; no apply)
	aws s3 sync --delete --exclude config.json --cache-control no-cache --only-show-errors apps/status/static s3://$(PROJECT)-control-$(EXPECTED_ACCOUNT)/console/
	@echo "page: $$(AWS_PROFILE=$(AWS_PROFILE) terraform -chdir=$(TFDIR)/control output -raw control_page_url)console/"

status-page: account status-files ## the status page: its files on S3, its backend on the host, the fingerprint timer
	scripts/host-run.sh status-up.sh $(IDENTITY_ISSUER) $(IDENTITY_CLIENT_ID) \
	  https://$$(AWS_PROFILE=$(AWS_PROFILE) terraform -chdir=$(TFDIR)/control output -raw control_page_url | sed -E 's#^https://([^/]+).*#\1#')

host-status: account ## a short report of everything running on the host
	scripts/host-run.sh status.sh

# The estate switch. Each is the whole estate, so the page reads 9 of 9. The keys
# and secrets the today path needs are recreated by `today`, and deleted again
# from Kubernetes by `idira`. Neither changes the tenant's objects.
today: account $(PY) prove-boundary keys-on ## all nine workloads on the static path, for the cold open (about 5 min)
	scripts/host-run.sh scenario3.sh monday-reset
	scripts/host-run.sh scenario2.sh reset
	cd tenant && ../$(PY) secretsmanager.py set-key
	$(MAKE) --no-print-directory workloads
	$(MAKE) --no-print-directory cloud-workloads
	$(MAKE) --no-print-directory agents
	$(MAKE) --no-print-directory reminders REMINDERS=static
	$(MAKE) --no-print-directory ci-secrets-restore
	gh variable set CREDENTIAL_SOURCE --body static
	gh workflow run portal-deploy
	@echo "all nine on today; the pipeline's row updates when that run has deployed"

idira: account ## all nine workloads on Idira, with no stored credential (about 4 min)
	$(MAKE) --no-print-directory workloads FRIDAY="claims imaging hl7 pharmacy"
	$(MAKE) --no-print-directory cloud-workloads FRIDAY="portal telehealth"
	$(MAKE) --no-print-directory agents FRIDAY=agents
	$(MAKE) --no-print-directory reminders REMINDERS=idira
	gh variable set TENANT_SUBDOMAIN --body $(TENANT_SUBDOMAIN)
	gh variable set CREDENTIAL_SOURCE --body idira
	gh workflow run portal-deploy
	@echo "all nine on Idira; the pipeline's row updates when that run has deployed"

reminders-plan: account ## show what `reminders` would change (REMINDERS=static or idira)
	$(call tf_init,env)
	terraform -chdir=$(TFDIR)/env plan -input=false -target=aws_lambda_function.reminders $(ENV_VARS)

reminders: account ## the reminders Lambda only, no prompt: REMINDERS=static puts the secret in its environment, idira takes it out
	@[[ "$(REMINDERS)" == static || "$(REMINDERS)" == idira ]] || { echo "set REMINDERS=static or idira"; exit 2; }
	$(call tf_init,env)
	terraform -chdir=$(TFDIR)/env apply -input=false -auto-approve -target=aws_lambda_function.reminders $(ENV_VARS)

# C5: the agent, one flow with a key and one on behalf of a person.
chat: account status-files ## the agent page: its files on S3 and its backend on the host (needs make agents and make edge)
	scripts/host-run.sh chat-up.sh $(IDENTITY_ISSUER) $(IDENTITY_CLIENT_ID) \
	  https://$$(AWS_PROFILE=$(AWS_PROFILE) terraform -chdir=$(TFDIR)/control output -raw control_page_url | sed -E 's#^https://([^/]+).*#\1#') \
	  $$(AWS_PROFILE=$(AWS_PROFILE) terraform -chdir=$(TFDIR)/control output -raw api_url) \
	  https://$(TENANT_SUBDOMAIN).data.aigw.cyberark.cloud/mcp/$(BROKER_SERVER) $(DEMO_SCHEDULER) $(DEMO_PHYSICIAN)

mcp-open: account ## C5: open /mcp, for the Identity Broker. It answers anyone who learns the URL; synthetic data only
	scripts/host-run.sh mcp-route.sh open $(VAULT_NAME) $(API_NAME) $(ACME_EMAIL) $(SECRETSHUB_CIDRS)

mcp-close: account ## C5: close /mcp. The key flow keeps working; the on-behalf-of flow stops
	scripts/host-run.sh mcp-route.sh close $(VAULT_NAME) $(API_NAME) $(ACME_EMAIL) $(SECRETSHUB_CIDRS)

mcp-check: account ## C5: what /mcp answers from outside, through CloudFront
	@U="$$(AWS_PROFILE=$(AWS_PROFILE) terraform -chdir=$(TFDIR)/control output -raw api_url)/mcp"; \
	  echo "POST $$U: HTTP $$(curl -s -o /dev/null -w '%{http_code}' -X POST "$$U" -H 'Content-Type: application/json' -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}')  (open: 200, closed: 404)"

c5-plant: account ## C5: one synthetic appointment whose note carries an instruction
	scripts/host-run.sh c5.sh plant

c5-clear: account ## C5 reset: remove it
	scripts/host-run.sh c5.sh clear

c5-status: account ## C5: whether it is there
	scripts/host-run.sh c5.sh status

c5-seed: account ## C5: Thursday's schedule and the demo's patient, mc-00042 (safe to re-run)
	scripts/host-run.sh c5.sh seed

c5-unseed: account ## C5 reset: remove them
	scripts/host-run.sh c5.sh unseed

# C3, GitHub auth. A stored key against GitHub's token for one run.
CI_KEY_PARAM = /$(PROJECT)/monday/aws-key/ci

ci-run: ## C3 GitHub: run portal-deploy and show its claims, its sign-in and its key's kind
	scripts/ci-run.sh

ci-today: ## C3 GitHub: the workflow uses the stored key
	gh variable set CREDENTIAL_SOURCE --body static

ci-idira: ## C3 GitHub: the workflow uses GitHub's token for this run
	gh variable set TENANT_SUBDOMAIN --body $(TENANT_SUBDOMAIN)
	gh variable set CREDENTIAL_SOURCE --body idira

ci-outsider: account ## C3 GitHub: the CI key used from outside (a labelled Lambda, us-west-2)
	scripts/host-run.sh c3-aws.sh ci-outsider

ci-secrets: ## C3 GitHub: what the repository holds (names only)
	@gh secret list; echo "-- variables"; gh variable list

ci-secrets-delete: ## C3 GitHub with Idira: delete the repository's AWS secrets. ci-secrets-restore or today puts them back
	gh secret delete CI_AWS_ACCESS_KEY_ID
	gh secret delete CI_AWS_SECRET_ACCESS_KEY
	@echo "repository secrets left: $$(gh secret list | grep -c .)"

ci-secrets-restore: account ## C3 GitHub reset: the repository's AWS secrets, from Parameter Store, never printed
	@aws ssm get-parameter --name $(CI_KEY_PARAM) --with-decryption --query Parameter.Value --output text | jq -jr .aws_access_key_id | gh secret set CI_AWS_ACCESS_KEY_ID
	@aws ssm get-parameter --name $(CI_KEY_PARAM) --with-decryption --query Parameter.Value --output text | jq -jr .aws_secret_access_key | gh secret set CI_AWS_SECRET_ACCESS_KEY
	@echo "repository secrets restored"

ci-refusal: ## C3 GitHub: a copy of the workflow in another repository must be refused
	scripts/ci-refusal.sh

# C3, AWS auth. A long-lived key against a role.
IMAGING_KEY = $$(aws iam list-access-keys --user-name $(PROJECT)-monday-imaging --query 'AccessKeyMetadata[0].AccessKeyId' --output text)

c3-laptop: account ## C3: the laptop (a labelled Lambda, us-west-2) uses the Monday imaging key
	scripts/host-run.sh c3-aws.sh laptop

c3-status: account ## C3: what the imaging export is using now: AKIA is a long-lived key, ASIA is temporary
	scripts/host-run.sh c3-aws.sh status

c3-trail: account $(PY) ## C3: the minting, from both records: Secrets Manager's audit and CloudTrail (MIN=60)
	cd tenant && ../$(PY) secretsmanager.py readers $(or $(MIN),60) data/dynamic/$(PROJECT)/research-writer
	@echo "-- CloudTrail: who assumed the research writer role (delivery can lag about 15 minutes)"
	@aws cloudtrail lookup-events --lookup-attributes AttributeKey=EventName,AttributeValue=AssumeRole \
	  --start-time "$$(date -u -v-$(or $(MIN),60)M +%Y-%m-%dT%H:%M:%SZ)" --max-results 50 --output json \
	  | jq -r '[.Events[] | (.CloudTrailEvent | fromjson) | select(.requestParameters.roleArn // "" | endswith("-research-writer"))] | .[:5][] | "  \(.eventTime)  \(.userIdentity.userName // .userIdentity.arn)  assumed \(.requestParameters.roleArn | split("/")[1])"'

# The five long-lived Monday keys. Status only: Terraform ignores it, and the keys stay, so the demo can run again.
MONDAY_KEYS = agent ci imaging portal telehealth
keys-off: account ## Control: disable all five Monday keys, which nothing on Idira uses. keys-on or today turns them back on (the operator runs it)
	@for k in $(MONDAY_KEYS); do u=$(PROJECT)-monday-$$k; id=$$(aws iam list-access-keys --user-name $$u --query 'AccessKeyMetadata[0].AccessKeyId' --output text); aws iam update-access-key --user-name $$u --access-key-id $$id --status Inactive && echo "  off: $$u"; done

keys-on: account ## Control reset: the five Monday keys work again (make today does this)
	@for k in $(MONDAY_KEYS); do u=$(PROJECT)-monday-$$k; id=$$(aws iam list-access-keys --user-name $$u --query 'AccessKeyMetadata[0].AccessKeyId' --output text); aws iam update-access-key --user-name $$u --access-key-id $$id --status Active && echo "  on: $$u"; done

owners: account $(PY) ## Discover and Govern: named owners on the reminders agent, its policy and telehealth's AWS secret (the operator runs it)
	cd tenant && ../$(PY) secureai.py owners
	aws secretsmanager tag-resource --secret-id $(PROJECT)/telehealth/db --tags Key=Owner,Value=cloud-team

c3-key-off: account ## C3 with Idira: disable the Monday imaging key. It stops working everywhere
	aws iam update-access-key --user-name $(PROJECT)-monday-imaging --access-key-id $(IMAGING_KEY) --status Inactive
	@echo "imaging key disabled; c3-key-on or today turns it back on"

c3-key-on: account ## C3 reset: the Monday imaging key works again
	aws iam update-access-key --user-name $(PROJECT)-monday-imaging --access-key-id $(IMAGING_KEY) --status Active
	@echo "imaging key active"

prove-boundary: ## check that the today path contains no Idira (no AWS needed)
	python3 scripts/prove-boundary.py

test: ## run the unit tests
	python3 -m unittest discover -s apps/control -p 'test_*.py'
	python3 -m unittest discover -s apps/status -p 'test_*.py'
	python3 -m unittest discover -s apps/chat -p 'test_*.py'
	python3 -m unittest discover -s scripts -p 'test_*.py'

validate: ## format-check and validate both stacks, without touching AWS
	terraform fmt -recursive -check $(TFDIR)
	for s in env control; do \
	  terraform -chdir=$(TFDIR)/$$s init -backend=false -input=false >/dev/null && \
	  terraform -chdir=$(TFDIR)/$$s validate; done
