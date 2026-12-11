// Client A: one SonicWall NSv (PAYG) with an SSL-VPN published on the untrust side.
//   az deployment sub create --subscription <client-sub> --location westeurope \
//     --template-file modules/nva-firewall/main.bicep \
//     --parameters environments/clients/client-a-sonicwall-single.bicepparam

using '../../modules/nva-firewall/main.bicep'

param clientName = 'clienta'
param environment = 'prod'
param location = 'westeurope'
param addressSpace = '10.110.0.0/24'

param vendor = 'sonicwall'
param haMode = 'single'
param vmSize = 'Standard_D4s_v5'
param licenseType = 'payg'

// Initial admin password from the operator Key Vault (subscription, resource group, vault, secret).
param adminPassword = az.getSecret(
  readEnvironmentVariable('SECRETS_SUBSCRIPTION_ID', '00000000-0000-0000-0000-000000000000'),
  'rg-clients-secrets',
  'kv-clients-secrets',
  'clienta-fw-admin'
)

param mgmtSourceCidrs = ['10.200.0.0/16']
param inboundRules = [
  { name: 'ssl-vpn', protocol: 'Tcp', port: 4433 }
]

param tags = {
  owner: 'clienta-it'
  'cost-center': 'clienta-network'
}
