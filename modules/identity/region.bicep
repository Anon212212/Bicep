// Identity (tier-0), one region, in the identity subscription: domain
// controllers spread across Availability Zones, protected by a Recovery
// Services vault in the same region. Deployed once per identityRegions entry
// for regional redundancy.
//
// DCs and their backups are in separate resource groups, so backup operators
// can be granted the vault only.

targetScope = 'subscription'

import { identityRegionNames } from '../../lib/naming.bicep'
import { identityPlan } from '../../lib/network.bicep'

param regionKey string
param orgPrefix string
param environment string
param location string
param tags object

param addressSpace string
param dnsServers string[]
param hubVnetId string
param nextHopIp string
@description('Landing-zone networks allowed to reach AD DS.')
param adClientCidrs string[]
@description('Networks allowed to RDP to the DCs.')
param adminSourceCidrs string[]
param ddosProtectionPlanId string

param dcZones string[]
param dcSize string
param dcAdminUsername string
param dcImageSku string
param dcDataDiskSizeGb int
param dcHybridBenefit bool
param encryptionAtHost bool

@description('Tier-0 Key Vault holding the DC admin passwords (in the identity management resource group).')
param keyVaultName string
param keyVaultResourceGroup string
@description('false only for what-if previews: passes a placeholder instead of reading Key Vault.')
param useKeyVaultSecrets bool
param dataCollectionRuleId string

param backupStorageMode string
param backupTimeUtc string = '22:00'

param logAnalyticsWorkspaceId string
param logAnalyticsCustomerId string
param logAnalyticsLocation string
param enableFlowLogs bool
param flowLogRetentionDays int
param networkWatcherResourceGroup string
param enableResourceLocks bool

var names = identityRegionNames(orgPrefix, environment, location, subscription().subscriptionId, length(dcZones))
var plan = identityPlan(addressSpace, length(dcZones))

resource rgIdentity 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: names.rgIdentity
  location: location
  tags: tags
}

resource rgBackup 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: names.rgBackup
  location: location
  tags: tags
}

module network 'region-network.bicep' = {
  name: 'identity-${regionKey}-network'
  scope: rgIdentity
  params: {
    location: location
    tags: tags
    names: names
    regionShort: names.short
    addressSpace: addressSpace
    dcSubnet: plan.dcSubnet
    dnsServers: dnsServers
    hubVnetId: hubVnetId
    nextHopIp: nextHopIp
    adClientCidrs: adClientCidrs
    adminSourceCidrs: adminSourceCidrs
    ddosProtectionPlanId: ddosProtectionPlanId
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
    enableFlowLogStorage: enableFlowLogs
    enableResourceLock: enableResourceLocks
  }
}

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: keyVaultName
  scope: resourceGroup(keyVaultResourceGroup)
}

module dc 'dc.bicep' = [
  for (zone, i) in dcZones: {
    name: 'identity-${regionKey}-dc${i + 1}'
    scope: rgIdentity
    params: {
      location: location
      tags: union(tags, { tier: '0', role: 'domain-controller' })
      name: names.dcs[i].name
      computerName: names.dcs[i].computerName
      zone: zone
      subnetId: network.outputs.dcSubnetId
      privateIp: plan.dcIps[i]
      vmSize: dcSize
      adminUsername: dcAdminUsername
      // A placeholder that fails Azure's password rules, so a real deployment
      // can never create a DC with it.
      adminPassword: useKeyVaultSecrets ? keyVault.getSecret(names.dcs[i].adminSecret) : 'what-if-only'
      imageSku: dcImageSku
      dataDiskSizeGb: dcDataDiskSizeGb
      hybridBenefit: dcHybridBenefit
      encryptionAtHost: encryptionAtHost
      dataCollectionRuleId: dataCollectionRuleId
      enableResourceLock: enableResourceLocks
    }
  }
]

module backup 'region-backup.bicep' = {
  name: 'identity-${regionKey}-backup'
  scope: rgBackup
  params: {
    location: location
    tags: tags
    vaultName: names.vault
    storageMode: backupStorageMode
    backupTimeUtc: backupTimeUtc
    dcVms: [for (zone, i) in dcZones: { name: names.dcs[i].name, id: dc[i].outputs.vmId, resourceGroup: rgIdentity.name }]
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
    enableResourceLock: enableResourceLocks
  }
}

module flowLog '../shared/flow-log.bicep' = if (enableFlowLogs) {
  name: 'identity-${regionKey}-flowlog'
  scope: resourceGroup(networkWatcherResourceGroup)
  params: {
    location: location
    tags: tags
    name: names.flowLog
    networkWatcherName: 'NetworkWatcher_${location}'
    targetVnetId: network.outputs.vnetId
    storageAccountId: network.outputs.flowLogStorageId
    retentionDays: flowLogRetentionDays
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
    logAnalyticsCustomerId: logAnalyticsCustomerId
    logAnalyticsLocation: logAnalyticsLocation
  }
}

output vnetId string = network.outputs.vnetId
output vnetName string = names.vnet
output resourceGroupName string = rgIdentity.name
output recoveryServicesVaultId string = backup.outputs.vaultId
output dcVmIds string[] = [for (zone, i) in dcZones: dc[i].outputs.vmId]
output dcIps string[] = plan.dcIps
output domainControllers object[] = [
  for (zone, i) in dcZones: {
    name: names.dcs[i].name
    computerName: names.dcs[i].computerName
    zone: zone
    privateIp: plan.dcIps[i]
    keyVaultSecret: names.dcs[i].adminSecret
  }
]
