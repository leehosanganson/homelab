#!/usr/bin/env bash
# Replace the GitHub token that Flux uses to read this repository.
#
# GitHub cannot create a personal access token from a script, so first regenerate it at
# GitHub > Settings > Developer settings > Personal access tokens. This script then checks the
# new token, saves it in Azure Key Vault (read by fluxcd/bootstrap.sh), updates the Secret
# Flux reads, and confirms that Flux can fetch the repository.
#
# Usage (after `az login`):
#   bash tools/renew-flux-github-token.sh
#
# The token is read from a hidden prompt, or from stdin when piped. It is never printed.
set -euo pipefail
# Disable tracing before handling credentials, even if the caller used `bash -x`.
case $- in *x*) set +x ;; esac

REPO="leehosanganson/homelab"
KEY_VAULT="lhs-kubernetes-keyvault"
KEY_VAULT_SECRET="fluxcd-github-token"
NS="flux-system"
SECRET="flux-system"
SOURCE="flux-system"

fail() { echo "ERROR: $*" >&2; exit 1; }

(($# == 0)) || fail "this script takes no arguments; never pass the token on the command line"
for cmd in az curl flux kubectl; do
  command -v "$cmd" >/dev/null || fail "$cmd not found"
done
# Check both destinations first, so a missing login cannot leave only one of them updated.
az account show -o none 2>/dev/null || fail "not signed in to Azure; run 'az login'"
kubectl -n "$NS" get secret "$SECRET" -o name >/dev/null || fail "cannot read Secret $NS/$SECRET"

TOKEN=""
if [[ -t 0 ]]; then
  read -rsp "Paste the new GitHub token (input is hidden): " TOKEN
  echo
else
  read -r TOKEN || true
fi
[[ "$TOKEN" =~ ^[A-Za-z0-9_]+$ ]] || fail "the token is empty or has unexpected characters"

umask 077
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

echo "==> Checking that the token can read $REPO"
# Reading a commit needs the same Contents permission as a clone. The header goes through stdin
# to keep the token out of the process list.
STATUS="$(printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" |
  curl -sS -K - -o /dev/null -D "$WORK/headers" -w '%{http_code}' \
    "https://api.github.com/repos/$REPO/commits/main")" || fail "could not reach GitHub; nothing was changed"
[[ "$STATUS" == 200 ]] || fail "GitHub answered HTTP $STATUS; nothing was changed"
EXPIRES="$(tr -d '\r' <"$WORK/headers" |
  sed -n 's/^github-authentication-token-expiration: *\([0-9-]*\).*/\1/Ip')"

echo "==> Saving it in Key Vault secret $KEY_VAULT_SECRET"
printf '%s' "$TOKEN" >"$WORK/token"
az keyvault secret set --vault-name "$KEY_VAULT" --name "$KEY_VAULT_SECRET" \
  --file "$WORK/token" --encoding utf-8 -o none

echo "==> Updating Secret $NS/$SECRET"
# Server-side apply keeps the token out of the last-applied-configuration annotation.
kubectl -n "$NS" create secret generic "$SECRET" \
  --from-literal=username=git --from-file=password="$WORK/token" \
  --dry-run=client -o yaml |
  kubectl apply --server-side --force-conflicts -f -

echo "==> Asking Flux to fetch the repository"
flux -n "$NS" reconcile source git "$SOURCE" ||
  fail "the token was saved, but Flux could not fetch; run: flux get sources git"

echo "Done. The token expires on: ${EXPIRES:-unknown (GitHub sent no expiry date)}"
echo "Set this date for the Flux GitHub token in .github/expiring-credentials.toml."
