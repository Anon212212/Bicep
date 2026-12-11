// CAF names: identical to the Terraform landing zone, so both manage the same resources.
import * as naming from '../../lib/naming.bicep'

var conn = '00000000-0000-0000-0000-000000000000'
var ident = '11111111-1111-1111-1111-111111111111'
var names = naming.platformNames('contoso', 'prod', 'northeurope', conn, ident)
var region = naming.identityRegionNames('contoso', 'prod', 'westeurope', ident, 2)
var spoke = naming.spokeNames('contoso', 'prod', 'northeurope', 'shared')

assert regionShortNames = naming.region('northeurope').short == 'neu' && naming.region('westeurope').short == 'weu'
assert platformNames = names.rgConnectivity == 'rg-contoso-connectivity-prod-neu' && names.hubVnet == 'vnet-contoso-hub-prod-neu' && names.ilb == 'lbi-contoso-nva-prod-neu' && names.logAnalytics == 'log-contoso-prod-neu'
assert keyVaultNamesFit = length(names.nvaKeyVault) <= 24 && length(names.identityKeyVault) <= 24 && startsWith(names.identityKeyVault, 'kvcontosoid')
assert storageNamesFit = length(names.flowLogStorage) <= 24 && length(region.flowLogStorage) <= 24 && toLower(names.flowLogStorage) == names.flowLogStorage
assert longPrefixStillFits = length(naming.platformNames('averylongprefix', 'prod', 'northeurope', conn, ident).nvaKeyVault) <= 24
assert nvaVmNames = naming.nvaVmName('contoso', 'prod', 'northeurope', 0) == 'vm-contoso-nva1-prod-neu'
assert dcNames = region.dcs[1].name == 'vm-contoso-dc02-prod-weu' && region.dcs[1].adminSecret == 'vm-contoso-dc02-prod-weu-admin'
assert dcComputerNamesFitNetbios = length(region.dcs[0].computerName) <= 15 && region.dcs[0].computerName == 'CONTOSOWEUDC01'
assert hyphenatedPrefixNetbios = length(naming.identityRegionNames('my-long-org', 'prod', 'northeurope', ident, 1).dcs[0].computerName) <= 15
assert identityRegionNames = region.rgIdentity == 'rg-contoso-identity-prod-weu' && region.vault == 'rsv-contoso-identity-prod-weu'
assert spokeNames = spoke.resourceGroup == 'rg-contoso-shared-network-prod-neu' && spoke.vnet == 'vnet-contoso-shared-prod-neu'
assert secretNames = naming.nvaAdminSecretName('fortigate') == 'nva-fortigate-admin'
