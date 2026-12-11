// Workload spoke, deployed into the subscription the spoke names (connectivity,
// shared services, production or AVD): resource group, VNet, NSG, route table
// to the hub firewall, spoke → hub peering, diagnostics and VNet flow log.
// The hub → spoke side of the peering lives in the connectivity subscription.

targetScope = 'subscription'

import { nsgRule } from '../../lib/types.bicep'
import { spokeNames } from '../../lib/naming.bicep'

param name string
param orgPrefix string
param environment string
param location string
param tags object

param addressSpace string
param subnetName string
param nsgRules nsgRule[]

param hubVnetId string
@description('Firewall next hop for 0.0.0.0/0.')
param nextHopIp string
param bastionSubnetCidr string
param ddosProtectionPlanId string
@description('DNS servers for the spoke VNet: the DNS Private Resolver inbound endpoint, or [] for Azure DNS.')
param dnsServers string[]

param logAnalyticsWorkspaceId string
param logAnalyticsCustomerId string
param logAnalyticsLocation string
param enableFlowLogs bool
param flowLogStorageAccountId string
param flowLogRetentionDays int
param networkWatcherResourceGroup string
param networkWatcherName string

var names = spokeNames(orgPrefix, environment, location, name)

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: names.resourceGroup
  location: location
  tags: tags
}

module network 'network.bicep' = {
  name: 'spoke-${name}-network'
  scope: rg
  params: {
    location: location
    tags: tags
    names: names
    spokeName: name
    addressSpace: addressSpace
    subnetName: subnetName
    nsgRules: nsgRules
    hubVnetId: hubVnetId
    nextHopIp: nextHopIp
    bastionSubnetCidr: bastionSubnetCidr
    ddosProtectionPlanId: ddosProtectionPlanId
    dnsServers: dnsServers
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
  }
}

module flowLog '../shared/flow-log.bicep' = if (enableFlowLogs) {
  name: 'spoke-${name}-flowlog'
  scope: resourceGroup(networkWatcherResourceGroup)
  params: {
    location: location
    tags: tags
    name: names.flowLog
    networkWatcherName: networkWatcherName
    targetVnetId: network.outputs.vnetId
    storageAccountId: flowLogStorageAccountId
    retentionDays: flowLogRetentionDays
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
    logAnalyticsCustomerId: logAnalyticsCustomerId
    logAnalyticsLocation: logAnalyticsLocation
  }
}

output vnetId string = network.outputs.vnetId
output subnetId string = network.outputs.subnetId
output resourceGroupName string = rg.name
