// Cloud Adoption Framework naming: <resource-abbr>-<org>-<component>-<env>-<region>
//
// Pure functions, so main.bicep, the modules, the tests and
// scripts/pre-deploy.sh (through `bicep build-params` with `using none`)
// all derive exactly the same names.

@export()
@description('Short code and display name of an Azure region. Unknown regions fall back to the region name.')
func region(location string) object => {
  northeurope: { short: 'neu', display: 'North Europe' }
  westeurope: { short: 'weu', display: 'West Europe' }
  uksouth: { short: 'uks', display: 'UK South' }
  ukwest: { short: 'ukw', display: 'UK West' }
  swedencentral: { short: 'sdc', display: 'Sweden Central' }
  germanywestcentral: { short: 'gwc', display: 'Germany West Central' }
  francecentral: { short: 'frc', display: 'France Central' }
  eastus: { short: 'eus', display: 'East US' }
  eastus2: { short: 'eus2', display: 'East US 2' }
  westus2: { short: 'wus2', display: 'West US 2' }
  westus3: { short: 'wus3', display: 'West US 3' }
  centralus: { short: 'cus', display: 'Central US' }
  australiaeast: { short: 'aue', display: 'Australia East' }
  southeastasia: { short: 'sea', display: 'Southeast Asia' }
}[?location] ?? { short: location, display: location }

@description('Org prefix without hyphens, for names that only allow alphanumerics.')
func compact(orgPrefix string) string => replace(orgPrefix, '-', '')

@export()
@description('Names of the connectivity, management and tier-0 shared resources.')
func platformNames(orgPrefix string, environment string, location string, connectivitySubscriptionId string, identitySubscriptionId string) object => {
  suffix: '${environment}-${region(location).short}'
  rgConnectivity: 'rg-${orgPrefix}-connectivity-${environment}-${region(location).short}'
  rgManagement: 'rg-${orgPrefix}-management-${environment}-${region(location).short}'
  logAnalytics: 'log-${orgPrefix}-${environment}-${region(location).short}'
  hubVnet: 'vnet-${orgPrefix}-hub-${environment}-${region(location).short}'
  ilb: 'lbi-${orgPrefix}-nva-${environment}-${region(location).short}'
  natGateway: 'ng-${orgPrefix}-${environment}-${region(location).short}'
  natPublicIp: 'pip-${orgPrefix}-ng-${environment}-${region(location).short}'
  bastion: 'bas-${orgPrefix}-${environment}-${region(location).short}'
  bastionPublicIp: 'pip-${orgPrefix}-bas-${environment}-${region(location).short}'
  actionGroup: 'ag-${orgPrefix}-platform-${environment}-${region(location).short}'
  dcrNva: 'dcr-${orgPrefix}-nva-${environment}-${region(location).short}'
  nsgNva: 'nsg-${orgPrefix}-nva-${environment}-${region(location).short}'
  nsgMgmt: 'nsg-${orgPrefix}-mgmt-${environment}-${region(location).short}'
  nsgBastion: 'nsg-${orgPrefix}-bastion-${environment}-${region(location).short}'
  nvaFailoverIdentity: 'id-${orgPrefix}-nva-failover-${environment}-${region(location).short}'
  // DNS: Private Resolver in the hub, central private DNS zones in their own resource group.
  rgDns: 'rg-${orgPrefix}-dns-${environment}-${region(location).short}'
  nsgDns: 'nsg-${orgPrefix}-dns-${environment}-${region(location).short}'
  dnsResolver: 'dnspr-${orgPrefix}-${environment}-${region(location).short}'
  dnsInboundEndpoint: 'in-${orgPrefix}-${environment}-${region(location).short}'
  dnsOutboundEndpoint: 'out-${orgPrefix}-${environment}-${region(location).short}'
  dnsForwardingRuleset: 'dnsfrs-${orgPrefix}-${environment}-${region(location).short}'
  nvaNamePrefix: '${orgPrefix}-nva-${environment}-${region(location).short}'
  budget: 'budget-${orgPrefix}-lz-${environment}-${region(location).short}'
  alertPrefix: 'alert-${orgPrefix}'
  // Storage and Key Vault names: globally unique, lowercase alphanumerics.
  flowLogStorage: take('stfl${compact(orgPrefix)}${take(uniqueString(connectivitySubscriptionId), 5)}', 24)
  nvaKeyVault: '${take('kv${compact(orgPrefix)}nva', 17)}${take(uniqueString(connectivitySubscriptionId), 7)}'
  // Tier-0 identity (dedicated subscription).
  rgIdentityMgmt: 'rg-${orgPrefix}-identity-mgmt-${environment}-${region(location).short}'
  identityLogAnalytics: 'log-${orgPrefix}-identity-${environment}-${region(location).short}'
  dcrDc: 'dcr-${orgPrefix}-dc-${environment}-${region(location).short}'
  identityKeyVault: '${take('kv${compact(orgPrefix)}id', 17)}${take(uniqueString(identitySubscriptionId), 7)}'
}

@export()
@description('Name of the n-th (0-based) built-in or vendor firewall VM in the hub.')
func nvaVmName(orgPrefix string, environment string, location string, index int) string =>
  'vm-${orgPrefix}-nva${index + 1}-${environment}-${region(location).short}'

@export()
@description('Key Vault secret holding the vendor firewall admin password.')
func nvaAdminSecretName(vendor string) string => 'nva-${vendor}-admin'

@export()
@description('Names for one identity region (dcCount domain controllers).')
func identityRegionNames(orgPrefix string, environment string, location string, identitySubscriptionId string, dcCount int) object => {
  short: region(location).short
  rgIdentity: 'rg-${orgPrefix}-identity-${environment}-${region(location).short}'
  rgBackup: 'rg-${orgPrefix}-identity-backup-${environment}-${region(location).short}'
  vnet: 'vnet-${orgPrefix}-identity-${environment}-${region(location).short}'
  nsg: 'nsg-${orgPrefix}-dc-${environment}-${region(location).short}'
  routeTable: 'rt-${orgPrefix}-dc-${environment}-${region(location).short}'
  vault: 'rsv-${orgPrefix}-identity-${environment}-${region(location).short}'
  flowLog: 'fl-${orgPrefix}-identity-${environment}-${region(location).short}'
  flowLogStorage: '${take('stid${compact(orgPrefix)}', 17)}${take(uniqueString('${identitySubscriptionId}-${location}'), 7)}'
  dcs: map(range(0, dcCount), i => {
    name: format('vm-{0}-dc{1:D2}-{2}-{3}', orgPrefix, i + 1, environment, region(location).short)
    // NetBIOS limit: 15 characters → <org(7)><region(4)>DC<nn>
    computerName: toUpper(format('{0}{1}dc{2:D2}', take(compact(orgPrefix), 7), take(region(location).short, 4), i + 1))
    adminSecret: format('vm-{0}-dc{1:D2}-{2}-{3}-admin', orgPrefix, i + 1, environment, region(location).short)
  })
}

@export()
@description('Names for one workload spoke.')
func spokeNames(orgPrefix string, environment string, location string, spokeName string) object => {
  resourceGroup: 'rg-${orgPrefix}-${spokeName}-network-${environment}-${region(location).short}'
  vnet: 'vnet-${orgPrefix}-${spokeName}-${environment}-${region(location).short}'
  nsg: 'nsg-${orgPrefix}-${spokeName}-${environment}-${region(location).short}'
  routeTable: 'rt-${orgPrefix}-${spokeName}-${environment}-${region(location).short}'
  flowLog: 'fl-${orgPrefix}-${spokeName}-${environment}-${region(location).short}'
}
