#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host. A short report of everything the demo runs there,
#  sized to fit SSM's output limit:  scripts/host-run.sh status.sh
# ---------------------------------------------------------------------------
set -uo pipefail
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
SECRETS=/opt/medcare-week/secrets

echo "== memory";  free -m | awk 'NR<=2'
echo "== disk";    df -h / | awk 'NR==2 {print $3 " used of " $2}'

echo "== data centre (docker)"
docker ps --format '{{.Names}}\t{{.Status}}\t{{.Ports}}' | sed 's/^/  /'
docker stats --no-stream --format '  {{.Name}}\t{{.MemUsage}}' 2>/dev/null

if docker ps -q -f name=ehr-postgres | grep -q .; then
  echo "== ehr-postgres"
  docker exec -e PGPASSWORD="$(cat $SECRETS/postgres-superuser)" ehr-postgres \
    psql -h 127.0.0.1 -U postgres -d ehr -At -c \
    "SELECT 'roles: ' || string_agg(rolname, ', ' ORDER BY rolname) FROM pg_roles WHERE rolname NOT LIKE 'pg\_%' AND rolname <> 'postgres';
     SELECT 'patients: ' || count(*) FROM patients;
     SELECT 'medication_orders: ' || count(*) FROM medication_orders;
     SELECT 'lab_results: ' || count(*) FROM lab_results;" | sed 's/^/  /'
fi

if docker ps -q -f name=vault | grep -q .; then
  echo "== vault"
  docker exec -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN="$(cat $SECRETS/vault-root-token)" vault \
    vault kv list -format=json medcare/billing 2>&1 | tr -d '\n ' | sed 's/^/  medcare\/billing: /'; echo
fi
echo "  boot re-seed unit: $(systemctl is-enabled medcare-datacentre.service 2>/dev/null)"

echo "== k3s"
kubectl get pods -A --no-headers 2>/dev/null | awk '$1!="kube-system" {print "  " $1 "/" $2 "\t" $4}'
kubectl top pods -A --no-headers 2>/dev/null | awk '$1!="kube-system" {print "  mem " $1 "/" $2 "\t" $4}'
