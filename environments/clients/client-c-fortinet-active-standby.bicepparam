// Client C: a FortiGate active-passive pair (FGCP unicast HA) in zones 1 and 2.
// The firewalls move the floating trust VIP and cluster public IP themselves
// through the Azure SDN connector, using the failover managed identity.
//   az deployment sub create --subscription <client-sub> --location northeurope \
//     --template-file modules/nva-firewall/main.bicep \
//     --parameters environments/clients/client-c-fortinet-active-standby.bicepparam
// After a failover, keep the VIP where it is on the next deployment:
//   export VIP_NODE_INDEX=$(scripts/vip-owner.sh --resource-group rg-clientc-fw-prod --ip 10.130.0.36 --subscription <client-sub>)

using '../../modules/nva-firewall/main.bicep'

param clientName = 'clientc'
param environment = 'prod'
param location = 'northeurope'
param addressSpace = '10.130.0.0/24'

param vendor = 'fortigate'
param haMode = 'active-standby'
param zones = ['1', '2']
param vmSize = 'Standard_D4s_v5'
param licenseType = 'byol'
param vipNodeIndex = int(readEnvironmentVariable('VIP_NODE_INDEX', '0'))

param adminPassword = az.getSecret(
  readEnvironmentVariable('SECRETS_SUBSCRIPTION_ID', '00000000-0000-0000-0000-000000000000'),
  'rg-clients-secrets',
  'kv-clients-secrets',
  'clientc-fw-admin'
)
// FortiFlex tokens, comma-separated, one per firewall.
param fortigateLicenseTokens = az.getSecret(
  readEnvironmentVariable('SECRETS_SUBSCRIPTION_ID', '00000000-0000-0000-0000-000000000000'),
  'rg-clients-secrets',
  'kv-clients-secrets',
  'clientc-fortiflex-tokens'
)

param mgmtSourceCidrs = ['10.200.0.0/16']
param managementEgress = 'nat_gateway'
param inboundRules = [
  { name: 'https', protocol: 'Tcp', port: 443 }
]
param fortigateInternalCidrs = ['10.0.0.0/8']

param tags = {
  owner: 'clientc-it'
  'cost-center': 'clientc-network'
}
