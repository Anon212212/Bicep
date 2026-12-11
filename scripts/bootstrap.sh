#!/usr/bin/env bash
# Create the passwordless (OIDC) GitHub Actions identities for the landing zone
# pipeline. Idempotent: safe to re-run. Bicep keeps no state file, so there is
# no state storage to create.
#
# Creates two Entra ID applications with GitHub federated credentials:
#   <prefix>-plan   pull requests: Reader + "Landing zone what-if" (a custom role
#                   that can only validate and what-if deployments) on every
#                   subscription. It can't read Key Vault secrets or change anything.
#   <prefix>-apply  the protected GitHub environment, after approval:
#                   Contributor + User Access Administrator on every subscription
# "Every subscription" = connectivity, identity and the landing-zone
# subscriptions (shared services, production, AVD).
#
# Requires: az CLI signed in as someone who can create app registrations and
# assign roles on every subscription. Use --dry-run to print what would run.

set -euo pipefail

usage() {
  cat <<USAGE
Usage: $0 --connectivity-sub GUID --identity-sub GUID --github-repo OWNER/REPO
          [--shared-sub GUID] [--prod-sub GUID] [--avd-sub GUID]
          [--environment production] [--location northeurope]
          [--name-prefix lz-pipeline] [--dry-run]
USAGE
  exit 1
}

CONN_SUB="" ID_SUB="" SHARED_SUB="" PROD_SUB="" AVD_SUB="" REPO=""
GH_ENV="production" LOCATION="northeurope" PREFIX="lz-pipeline" DRY_RUN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --connectivity-sub) CONN_SUB="$2"; shift 2 ;;
    --identity-sub) ID_SUB="$2"; shift 2 ;;
    --shared-sub) SHARED_SUB="$2"; shift 2 ;;
    --prod-sub) PROD_SUB="$2"; shift 2 ;;
    --avd-sub) AVD_SUB="$2"; shift 2 ;;
    --github-repo) REPO="$2"; shift 2 ;;
    --environment) GH_ENV="$2"; shift 2 ;;
    --location) LOCATION="$2"; shift 2 ;;
    --name-prefix) PREFIX="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage ;;
    *) echo "Unknown option: $1" >&2; usage ;;
  esac
done
[[ -n "$CONN_SUB" && -n "$ID_SUB" && -n "$REPO" ]] || usage
[[ "$REPO" == */* ]] || { echo "--github-repo must be OWNER/REPO" >&2; exit 1; }

# Unique, non-empty subscriptions.
mapfile -t ALL_SUBS < <(printf '%s\n' "$CONN_SUB" "$ID_SUB" "$SHARED_SUB" "$PROD_SUB" "$AVD_SUB" | awk 'NF && !seen[$0]++')

trace() { echo "+ $(printf '%q ' "$@")" >&2; }
run() { if [[ $DRY_RUN -eq 1 ]]; then trace "$@"; else "$@"; fi; }
# q CMD... – runs a query and prints its output; placeholder in --dry-run mode.
q() { if [[ $DRY_RUN -eq 1 ]]; then trace "$@"; echo "dry-run-${2:-id}"; else "$@"; fi; }

TENANT=$(q az account show --query tenantId -o tsv)

echo "== Custom role: Landing zone what-if" >&2
ROLE_NAME="Landing zone what-if ($PREFIX)"
SCOPES_JSON=$(printf '"/subscriptions/%s",' "${ALL_SUBS[@]}")
ROLE_JSON=$(cat <<JSON
{
  "Name": "$ROLE_NAME",
  "Description": "Validate and preview (what-if) subscription deployments. Cannot deploy, change resources or read Key Vault secrets.",
  "Actions": [
    "Microsoft.Resources/deployments/validate/action",
    "Microsoft.Resources/deployments/whatIf/action"
  ],
  "NotActions": [],
  "AssignableScopes": [${SCOPES_JSON%,}]
}
JSON
)
if [[ $DRY_RUN -eq 1 ]] || [[ -z "$(az role definition list --name "$ROLE_NAME" --custom-role-only true --query '[0].id' -o tsv)" ]]; then
  run az role definition create --role-definition "$ROLE_JSON" -o none
else
  run az role definition update --role-definition "$ROLE_JSON" -o none
fi

ensure_identity() {  # name credential-name subject
  local name="$1" fic_name="$2" subject="$3" app sp
  app=$(q az ad app list --display-name "$name" --query "[0].appId" -o tsv)
  if [[ -z "$app" ]]; then app=$(q az ad app create --display-name "$name" --query appId -o tsv); fi
  sp=$(q az ad sp list --filter "appId eq '$app'" --query "[0].id" -o tsv)
  if [[ -z "$sp" ]]; then sp=$(q az ad sp create --id "$app" --query id -o tsv); fi
  if [[ $DRY_RUN -eq 1 ]] || [[ -z "$(az ad app federated-credential list --id "$app" --query "[?name=='$fic_name'].name" -o tsv)" ]]; then
    run az ad app federated-credential create --id "$app" --parameters \
      "{\"name\":\"$fic_name\",\"issuer\":\"https://token.actions.githubusercontent.com\",\"subject\":\"$subject\",\"audiences\":[\"api://AzureADTokenExchange\"]}" -o none
  fi
  echo "$app $sp"
}

assign() {  # sp-object-id role scope
  run az role assignment create --assignee-object-id "$1" --assignee-principal-type ServicePrincipal \
    --role "$2" --scope "$3" -o none
}

echo "== Plan identity (pull requests, read-only)" >&2
read -r PLAN_APP PLAN_SP < <(ensure_identity "$PREFIX-plan" "github-pr" "repo:$REPO:pull_request")
for sub in "${ALL_SUBS[@]}"; do
  assign "$PLAN_SP" "Reader" "/subscriptions/$sub"
  assign "$PLAN_SP" "$ROLE_NAME" "/subscriptions/$sub"
done

echo "== Apply identity (environment '$GH_ENV', after approval)" >&2
read -r APPLY_APP APPLY_SP < <(ensure_identity "$PREFIX-apply" "github-env-$GH_ENV" "repo:$REPO:environment:$GH_ENV")
for sub in "${ALL_SUBS[@]}"; do
  assign "$APPLY_SP" "Contributor" "/subscriptions/$sub"
  assign "$APPLY_SP" "User Access Administrator" "/subscriptions/$sub"
done

cat <<OUT

== Done. Set these GitHub repository variables (Settings → Secrets and variables → Actions → Variables):

  AZURE_TENANT_ID                     $TENANT
  AZURE_PLAN_CLIENT_ID                $PLAN_APP
  AZURE_APPLY_CLIENT_ID               $APPLY_APP
  AZURE_CONNECTIVITY_SUBSCRIPTION_ID  $CONN_SUB
  AZURE_IDENTITY_SUBSCRIPTION_ID      $ID_SUB
  AZURE_SHARED_SUBSCRIPTION_ID        ${SHARED_SUB:-<unused>}
  AZURE_PROD_SUBSCRIPTION_ID          ${PROD_SUB:-<unused>}
  AZURE_AVD_SUBSCRIPTION_ID           ${AVD_SUB:-<unused>}
  NVA_ADMIN_SSH_PUBLIC_KEY            <your NVA admin public key>
  LZ_ENVIRONMENT                      $GH_ENV
  LZ_LOCATION                         $LOCATION

Then create the GitHub environment '$GH_ENV' with required reviewers
(Settings → Environments) so every deployment needs an approval.
No secrets are needed: the workflows sign in with OIDC.
OUT
