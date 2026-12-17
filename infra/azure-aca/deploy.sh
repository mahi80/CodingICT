#!/usr/bin/env bash
# Build both images in Azure (no local Docker needed) and roll them out. Run from anywhere; needs `az login`.
set -euo pipefail
cd "$(dirname "$0")"
REPO_ROOT="$(cd ../.. && pwd)"
TAG="${1:-$(git -C "$REPO_ROOT" rev-parse --short HEAD)}"

terraform init -input=false
# 1. the registry must exist before images can be pushed
terraform apply -input=false -auto-approve -var "image_tag=$TAG" \
  -target=azurerm_resource_group.rg -target=azurerm_container_registry.acr
ACR="$(terraform output -raw acr_name)"
# 2. build in ACR
az acr build -r "$ACR" -t "codingict-api:$TAG" -f "$REPO_ROOT/ml/Dockerfile" "$REPO_ROOT"
az acr build -r "$ACR" -t "codingict-web:$TAG" -f "$REPO_ROOT/web/Dockerfile" "$REPO_ROOT"
# 3. everything else
terraform apply -input=false -auto-approve -var "image_tag=$TAG"
echo "Site: $(terraform output -raw site_url)"
