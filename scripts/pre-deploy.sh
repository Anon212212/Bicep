#!/usr/bin/env bash
# Prepare the subscriptions for a landing-zone deployment. Idempotent: run it
# before every `az deployment sub create`.
#
#   scripts/pre-deploy.sh environments/production.bicepparam [--read-only] [--dry-run]
#
# Bicep has no state and no random provider, so anything that must be created
# once and then kept happens here:
#   * Key Vaults: created with the same settings the templates enforce (RBAC,
#     purge protection, 90-day soft delete, template deployment), or recovered
#     from soft delete
#   * admin passwords: generated and stored only when the secret is missing,
#     so redeploys never rotate them. The signed-in identity gets Key Vault
#     Secrets Officer on the vault to do this.
#   * Marketplace terms for the firewall image (nvaAcceptMarketplaceTerms)
#   * Network Watcher in every subscription/region that gets flow logs
#   * active-standby: which firewall holds the floating VIP now. Exported as
#     NVA_VIP_NODE_INDEX (to $GITHUB_ENV in Actions), which the parameter file reads.
#
# --read-only does only the VIP lookup (for pull-request what-if runs).
# --dry-run prints the changes instead of making them.
# Names come from scripts/lz_plan.py, which evaluates the templates' own
# naming functions.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARAM_FILE="" READ_ONLY=0 DRY_RUN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --read-only) READ_ONLY=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    -*) echo "pre-deploy: unknown option $1" >&2; exit 1 ;;
    *) PARAM_FILE="$1"; shift ;;
  esac
done
[[ -n "$PARAM_FILE" ]] || { echo "usage: $0 <file.bicepparam> [--read-only] [--dry-run]" >&2; exit 1; }

# Fail before touching Azure if main.bicep would reject the parameters anyway.
if ! ERRORS="$(python3 "$SCRIPT_DIR/lz_plan.py" --validate "$PARAM_FILE")"; then
  echo "pre-deploy: $PARAM_FILE breaks these landing zone rules:" >&2
  while IFS= read -r line; do echo "  - $line"; done <<<"$ERRORS" >&2
  exit 1
fi
PLAN="$(python3 "$SCRIPT_DIR/lz_plan.py" "$PARAM_FILE")"
WORK="$(umask 077; mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
# field EXPR – read a value from the plan with a Python expression over `p`.
field() { python3 -c "import json,sys; p=json.loads(sys.stdin.read()); r=$1; print('\n'.join(map(str, r)) if isinstance(r, list) else ('' if r is None else r))" <<<"$PLAN"; }

trace() { echo "+ $(printf '%q ' "$@")" >&2; }
run() { if [[ $DRY_RUN -eq 1 ]]; then trace "$@"; else "$@"; fi; }
retry() {  # role assignments take a few minutes to reach Key Vault
  local n=0
  until "$@"; do n=$((n + 1)); [[ $n -ge 12 ]] && return 1; echo "  waiting for permissions (retry $n)…" >&2; sleep 15; done
}

export_var() {  # NAME VALUE – for this shell's caller and for later workflow steps
  echo "export $1=$2"
  if [[ -n "${GITHUB_ENV:-}" ]]; then echo "$1=$2" >>"$GITHUB_ENV"; fi
}

# ── Active-standby: keep the VIP where it is ─────────────────────────────────
if [[ -n "$(field "p['vip']")" ]]; then
  VIP_SUB="$(field "p['vip']['subscriptionId']")"
  VIP_RG="$(field "p['vip']['resourceGroup']")"
  VIP_IP="$(field "p['vip']['ip']")"
  OWNER="$("$SCRIPT_DIR/vip-owner.sh" --resource-group "$VIP_RG" --ip "$VIP_IP" --subscription "$VIP_SUB")"
  echo "== Floating VIP $VIP_IP is on node $OWNER" >&2
  export_var NVA_VIP_NODE_INDEX "$OWNER"
fi
[[ $READ_ONLY -eq 1 ]] && exit 0

# ── Who am I (for the Key Vault role assignment) ─────────────────────────────
principal_id() {
  local type name
  type="$(az account show --query user.type -o tsv)"
  name="$(az account show --query user.name -o tsv)"
  if [[ "$type" == "user" ]]; then
    echo "User $(az ad signed-in-user show --query id -o tsv)"
  else
    echo "ServicePrincipal $(az ad sp show --id "$name" --query id -o tsv)"
  fi
}
if [[ $DRY_RUN -eq 1 ]]; then ME_TYPE="User" ME_ID="<signed-in-object-id>"; else read -r ME_TYPE ME_ID < <(principal_id); fi

new_password() {  # LENGTH – letters, digits and symbols that are safe in every vendor's CLI and in customData
  python3 - "$1" <<'PY'
import secrets, string, sys
n = int(sys.argv[1])
sets = [string.ascii_lowercase, string.ascii_uppercase, string.digits, "!#%*-_=+.:"]
alphabet = "".join(sets)
while True:
    pw = "".join(secrets.choice(alphabet) for _ in range(n))
    if all(any(c in s for c in pw) for s in sets) and pw[0].isalpha():
        print(pw, end="")
        break
PY
}

seed_secret() {  # VAULT SUBSCRIPTION NAME LENGTH
  local vault="$1" sub="$2" name="$3" length="$4" tmp="$WORK/secret"
  if [[ $DRY_RUN -eq 0 ]] && az keyvault secret show --vault-name "$vault" --name "$name" --subscription "$sub" --query id -o tsv >/dev/null 2>&1; then
    echo "   $name: exists, kept" >&2
    return
  fi
  if [[ $DRY_RUN -eq 0 ]] && [[ -n "$(az keyvault secret list-deleted --vault-name "$vault" --subscription "$sub" --query "[?name=='$name'].name" -o tsv 2>/dev/null)" ]]; then
    echo "   $name: recovering from soft delete" >&2
    az keyvault secret recover --vault-name "$vault" --name "$name" --subscription "$sub" -o none
    return
  fi
  echo "   $name: generating" >&2
  # The password goes through a private temp file, never the command line.
  new_password "$length" >"$tmp"
  if [[ $DRY_RUN -eq 1 ]]; then
    trace az keyvault secret set --vault-name "$vault" --name "$name" --file "<generated>" --subscription "$sub"
  else
    retry az keyvault secret set --vault-name "$vault" --name "$name" --subscription "$sub" \
      --file "$tmp" --encoding utf-8 --content-type password -o none
  fi
  rm -f "$tmp"
}

# ── Key Vaults and secrets ───────────────────────────────────────────────────
VAULT_COUNT="$(field "len(p['keyVaults'])")"
for ((v = 0; v < VAULT_COUNT; v++)); do
  kv() { field "p['keyVaults'][$v]['$1']"; }
  NAME="$(kv name)" SUB="$(kv subscriptionId)" RG="$(kv resourceGroup)" LOC="$(kv location)" SKU="$(kv sku)"
  mapfile -t IPS < <(kv allowedIps)
  echo "== Key Vault $NAME ($(kv purpose)) in $RG, subscription $SUB" >&2

  if [[ $DRY_RUN -eq 0 ]] && az keyvault show --name "$NAME" --subscription "$SUB" -o none 2>/dev/null; then
    echo "   exists" >&2
  elif [[ $DRY_RUN -eq 0 ]] && [[ -n "$(az keyvault list-deleted --subscription "$SUB" --query "[?name=='$NAME'].name" -o tsv)" ]]; then
    echo "   recovering from soft delete" >&2
    az keyvault recover --name "$NAME" --subscription "$SUB" -o none
  else
    run az group create --name "$RG" --location "$LOC" --subscription "$SUB" --tags managed-by=bicep -o none
    ACL=(--default-action Allow)
    if [[ ${#IPS[@]} -gt 0 && -n "${IPS[0]}" ]]; then ACL=(--default-action Deny --network-acls-ips "${IPS[@]}"); fi
    run az keyvault create --name "$NAME" --resource-group "$RG" --location "$LOC" --subscription "$SUB" \
      --sku "$SKU" --enable-rbac-authorization true --enable-purge-protection true --retention-days 90 \
      --enabled-for-template-deployment true --public-network-access Enabled --bypass AzureServices "${ACL[@]}" -o none
  fi

  VAULT_ID="/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.KeyVault/vaults/$NAME"
  run az role assignment create --assignee-object-id "$ME_ID" --assignee-principal-type "$ME_TYPE" \
    --role "Key Vault Secrets Officer" --scope "$VAULT_ID" -o none

  SECRET_COUNT="$(field "len(p['keyVaults'][$v]['generate'])")"
  for ((s = 0; s < SECRET_COUNT; s++)); do
    seed_secret "$NAME" "$SUB" "$(field "p['keyVaults'][$v]['generate'][$s]['name']")" "$(field "p['keyVaults'][$v]['generate'][$s]['length']")"
  done
  while read -r EXT; do
    [[ -z "$EXT" ]] && continue
    if [[ $DRY_RUN -eq 0 ]] && ! az keyvault secret show --vault-name "$NAME" --name "$EXT" --subscription "$SUB" -o none 2>/dev/null; then
      echo "pre-deploy: secret $EXT is missing from $NAME. Store it first (licence token / access key), e.g." >&2
      echo "  az keyvault secret set --vault-name $NAME --name $EXT --file <file>" >&2
      exit 1
    fi
  done < <(kv external)
done

# ── Marketplace terms ────────────────────────────────────────────────────────
if [[ -n "$(field "p['marketplace']")" ]]; then
  m() { field "p['marketplace']['$1']"; }
  echo "== Marketplace terms: $(m publisher) / $(m offer) / $(m plan)" >&2
  run az vm image terms accept --publisher "$(m publisher)" --offer "$(m offer)" --plan "$(m plan)" \
    --subscription "$(m subscriptionId)" -o none
fi

# ── Network Watcher (flow logs) ──────────────────────────────────────────────
WATCHER_COUNT="$(field "len(p['networkWatchers'])")"
for ((w = 0; w < WATCHER_COUNT; w++)); do
  nw() { field "p['networkWatchers'][$w]['$1']"; }
  SUB="$(nw subscriptionId)" LOC="$(nw location)" RG="$(nw resourceGroup)"
  echo "== Network Watcher: $LOC in subscription $SUB" >&2
  if [[ $DRY_RUN -eq 1 ]] || [[ -z "$(az network watcher list --subscription "$SUB" --query "[?location=='$LOC'].id" -o tsv)" ]]; then
    run az group create --name "$RG" --location "$LOC" --subscription "$SUB" -o none
    run az network watcher configure --resource-group "$RG" --locations "$LOC" --enabled true --subscription "$SUB" -o none
  fi
done

echo "== Ready to deploy" >&2
