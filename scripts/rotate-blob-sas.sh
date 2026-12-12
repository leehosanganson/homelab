#!/usr/bin/env bash
# Rotate the CNPG backup SAS tokens in Azure Key Vault without touching the cluster.
# External Secrets syncs each `<container>-blob-sas` Key Vault secret within its refresh interval.
# Run by .github/workflows/rotate-blob-sas.yml; also works locally after `az login`.
set -euo pipefail

storage_account=${STORAGE_ACCOUNT:-lhshomelabbackup}
resource_group=${RESOURCE_GROUP:-homelab-kubernetes}
key_vault=${KEY_VAULT:-lhs-kubernetes-keyvault}
expiry_days=${EXPIRY_DAYS:-30}
default_containers=(authentik coder commafeed immich langfuse life-in-the-uk-quiz litellm n8n paperless)

fail() { echo "ERROR: $*" >&2; exit 1; }
# Hide a value from GitHub Actions logs; a no-op elsewhere.
mask() { [[ -z ${GITHUB_ACTIONS:-} ]] || echo "::add-mask::$1"; }

if ! [[ $expiry_days =~ ^[0-9]+$ ]] || ((expiry_days < 1 || expiry_days > 90)); then fail 'EXPIRY_DAYS must be from 1 to 90'; fi
containers=("$@")
((${#containers[@]})) || containers=("${default_containers[@]}")

secret_file=$(mktemp)
trap 'rm -f "$secret_file"' EXIT
chmod 600 "$secret_file"

# The resource group lets az call listKeys directly; the rotator cannot search the subscription.
account_key=$(az storage account keys list --resource-group "$resource_group" --account-name "$storage_account" --query '[0].value' -o tsv 2>/dev/null) || \
  fail 'Could not fetch the storage account key'
[[ -n $account_key && $account_key != None ]] || fail 'Azure returned an empty storage account key'
mask "$account_key"

start=$(date -u -d '15 minutes ago' '+%Y-%m-%dT%H:%MZ')
expiry=$(date -u -d "+${expiry_days} days" '+%Y-%m-%dT%H:%MZ')
failed=()

for container in "${containers[@]}"; do
  secret="${container}-blob-sas"
  # AZURE_STORAGE_KEY keeps the account key out of the az process arguments.
  if ! sas=$(AZURE_STORAGE_KEY="$account_key" az storage container generate-sas --account-name "$storage_account" \
    --name "$container" --permissions racwdl --start "$start" --expiry "$expiry" --https-only --auth-mode key -o tsv 2>/dev/null) \
    || [[ -z $sas ]]; then
    echo "FAIL $container: SAS generation failed; Key Vault not changed" >&2; failed+=("$container"); continue
  fi
  mask "$sas"

  # Prove the new token can reach the container before it replaces the old one.
  if ! AZURE_STORAGE_SAS_TOKEN="$sas" az storage blob list --account-name "$storage_account" \
    --container-name "$container" --num-results 1 -o none 2>/dev/null; then
    echo "FAIL $container: new SAS could not list the container; Key Vault not changed" >&2; failed+=("$container"); continue
  fi

  printf '%s' "$sas" >"$secret_file"
  unset sas
  # --file keeps the SAS out of the az process arguments.
  if ! az keyvault secret set --vault-name "$key_vault" --name "$secret" --file "$secret_file" \
    --expires "$expiry" -o none >/dev/null 2>&1; then
    echo "FAIL $container: Key Vault rejected the update" >&2; failed+=("$container"); continue
  fi
  : >"$secret_file"
  echo "OK   $container: $secret valid until $expiry"
done
unset account_key

((${#failed[@]} == 0)) || fail "rotation failed for: ${failed[*]}"
