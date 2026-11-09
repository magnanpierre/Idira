#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host, through SSM (see scripts/swa-install.sh).
#  Installs the self-hosted SWA server and agent on k3s.
#
#    host-install.sh <bucket> <swa-version> <authn-id> <tenant-subdomain> \
#                    <trust-domain> <cluster-key> <node-group>
#
#  There is no container registry: the images, shipped as tar files, are
#  imported straight into k3s's own image store, and the charts are told
#  never to pull. Idempotent: helm upgrade --install, and an import of an
#  image that is already present is a no-op.
# ---------------------------------------------------------------------------
set -euo pipefail
BUCKET="$1" SWA_VERSION="$2" AUTHN_ID="$3" SUBDOMAIN="$4" TRUST_DOMAIN="$5" CLUSTER_KEY="$6" NODE_GROUP="$7"

HELM_VERSION="v3.22.1"
WORK=/opt/medcare-week/swa/"$SWA_VERSION"
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
CONTROL_PLANE="https://${SUBDOMAIN}.secretsmgr.cyberark.cloud"

step() { printf '\n== %s\n' "$*"; }

step "Helm $HELM_VERSION"
if ! helm version --short 2>/dev/null | grep -q "^${HELM_VERSION}"; then
  cd /tmp
  curl -fsSLO "https://get.helm.sh/helm-${HELM_VERSION}-linux-amd64.tar.gz"
  curl -fsSLO "https://get.helm.sh/helm-${HELM_VERSION}-linux-amd64.tar.gz.sha256sum"
  sha256sum -c "helm-${HELM_VERSION}-linux-amd64.tar.gz.sha256sum"
  tar -xzf "helm-${HELM_VERSION}-linux-amd64.tar.gz" linux-amd64/helm
  install -m 0755 linux-amd64/helm /usr/local/bin/helm
  rm -rf linux-amd64 "helm-${HELM_VERSION}"-linux-amd64.tar.gz*
fi
helm version --short

step "Artifacts from s3://$BUCKET/artifacts/swa/$SWA_VERSION"
mkdir -p "$WORK"
aws s3 cp --only-show-errors --recursive "s3://$BUCKET/artifacts/swa/$SWA_VERSION/" "$WORK/"
find "$WORK" -type f | sort

step "Images into k3s"
for t in "$WORK"/container-images/*.tar; do
  k3s ctr images import "$t" >/dev/null
done
IMAGE_TAG="${SWA_VERSION#v}-amd64"
k3s ctr images ls -q | grep -E "swa-(server|agent):${IMAGE_TAG}$"

kubectl get namespace swa-system >/dev/null 2>&1 || kubectl create namespace swa-system

step "SWA server"
helm upgrade --install swa-server "$WORK"/helm/swa-server-*.tgz \
  --namespace swa-system \
  --set image.repository=docker.io/library/swa-server \
  --set image.tag="$IMAGE_TAG" \
  --set image.pullPolicy=Never \
  --set controlPlane.url="$CONTROL_PLANE" \
  --set controlPlane.auth.authnID="$AUTHN_ID" \
  --set rbac.createTokenReviewRole=true \
  --wait --timeout 5m

step "SWA agent"
helm upgrade --install swa-agent "$WORK"/helm/swa-agent-*.tgz \
  --namespace swa-system \
  --set image.repository=docker.io/library/swa-agent \
  --set image.tag="$IMAGE_TAG" \
  --set image.pullPolicy=Never \
  --set trustDomain.name="$TRUST_DOMAIN" \
  --set server.address=swa-server.swa-system.svc.cluster.local:8443 \
  --set nodeAttestor.type=k8s_psat \
  --set nodeAttestor.k8s_psat.cluster="$CLUSTER_KEY" \
  --set podLabels.swa_nodegroup="$NODE_GROUP" \
  --set bootstrap.bundleSourceUrl="${CONTROL_PLANE}/api/swa/trust-domains/${TRUST_DOMAIN}/.well-known/ca-bundles" \
  --wait --timeout 5m

step "State"
kubectl -n swa-system get pods -o wide
