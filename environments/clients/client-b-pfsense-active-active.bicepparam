// Client B: two pfSense Plus firewalls, active-active behind internal and
// external Standard Load Balancers across three zones.
//   az deployment sub create --subscription <client-sub> --location northeurope \
//     --template-file modules/nva-firewall/main.bicep \
//     --parameters environments/clients/client-b-pfsense-active-active.bicepparam

using '../../modules/nva-firewall/main.bicep'

param clientName = 'clientb'
param environment = 'prod'
param location = 'northeurope'
param addressSpace = '10.120.0.0/24'

param vendor = 'pfsense'
param haMode = 'active-active'
param instanceCount = 2
param zones = ['1', '2', '3']
param vmSize = 'Standard_D4s_v5'

param adminPassword = az.getSecret(
  readEnvironmentVariable('SECRETS_SUBSCRIPTION_ID', '00000000-0000-0000-0000-000000000000'),
  'rg-clients-secrets',
  'kv-clients-secrets',
  'clientb-fw-admin'
)

param inboundRules = [
  { name: 'https', protocol: 'Tcp', port: 443 }
  { name: 'wireguard', protocol: 'Udp', port: 51820 }
]

param tags = {
  owner: 'clientb-it'
  'cost-center': 'clientb-network'
}
