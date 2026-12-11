#!/usr/bin/env bash
# Print the index (0 or 1) of the active-standby firewall that holds the
# floating trust VIP now.
#
#   scripts/vip-owner.sh --resource-group RG --ip VIP [--subscription SUB]
#
# Active-standby firewalls move the VIP between their NICs themselves on
# failover. The templates place it on node vipNodeIndex, so pass the live
# owner back in (NVA_VIP_NODE_INDEX for the hub, VIP_NODE_INDEX for client
# firewalls). Then a redeploy never moves the VIP back to a failed node.
# Prints 0 when nothing is deployed yet. scripts/pre-deploy.sh calls this for
# the hub.
set -euo pipefail

RG="" IP="" SUB=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --resource-group|-g) RG="$2"; shift 2 ;;
    --ip) IP="$2"; shift 2 ;;
    --subscription) SUB=(--subscription "$2"); shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "vip-owner: unknown option $1" >&2; exit 1 ;;
  esac
done
[[ -n "$RG" && -n "$IP" ]] || { echo "usage: $0 --resource-group RG --ip VIP [--subscription SUB]" >&2; exit 1; }

if [[ "$(az group exists --name "$RG" "${SUB[@]}")" != "true" ]]; then
  echo 0
  exit 0
fi

vm_id="$(az network nic list --resource-group "$RG" "${SUB[@]}" \
  --query "[?ipConfigurations[?privateIPAddress=='$IP']].virtualMachine.id | [0]" -o tsv)"
if [[ -z "$vm_id" ]]; then
  echo "vip-owner: no NIC in $RG holds $IP yet; using node 0" >&2
  echo 0
  exit 0
fi

# Hub firewalls are named vm-<org>-nva<N>-…, client firewalls <prefix>-fw<NN>.
vm_name="${vm_id##*/}"
if [[ "$vm_name" =~ (nva|fw)0*([0-9]+) ]]; then
  echo $((BASH_REMATCH[2] - 1))
else
  echo "vip-owner: cannot read a node number from $vm_name" >&2
  exit 1
fi
