// Azure Bastion: the only management entry point (no public IPs on VMs).

param location string
param tags object
param names object

@allowed(['Basic', 'Standard', 'Premium'])
param sku string
@description('Zones for the Bastion host and its public IP ([] in regions without zones).')
param zones string[]
param bastionSubnetId string
param ddosProtectionPlanId string
param logAnalyticsWorkspaceId string

resource pip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: names.bastionPublicIp
  location: location
  tags: tags
  zones: zones // [Reliability] zone-redundant
  sku: {
    name: 'Standard'
  }
  properties: {
    publicIPAllocationMethod: 'Static'
    ddosSettings: empty(ddosProtectionPlanId)
      ? { protectionMode: 'VirtualNetworkInherited' }
      : { protectionMode: 'Enabled', ddosProtectionPlan: { id: ddosProtectionPlanId } }
  }
}

resource bastion 'Microsoft.Network/bastionHosts@2024-05-01' = {
  name: names.bastion
  location: location
  tags: tags
  zones: zones // [Reliability] zone-redundant
  sku: {
    name: sku
  }
  properties: union(
    {
      // [Security] Shareable links stay off.
      enableShareableLink: false
      ipConfigurations: [
        {
          name: 'ipconfig'
          properties: {
            subnet: { id: bastionSubnetId }
            publicIPAddress: { id: pip.id }
          }
        }
      ]
    },
    sku == 'Basic'
      ? {}
      : {
          // Native-client SSH/RDP and IP-based connect. Scale to 50 units for more sessions.
          enableTunneling: true
          enableIpConnect: true
          scaleUnits: 2
        }
  )
}

resource diagBastion 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: bastion
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

resource diagPip 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: pip
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

output bastionName string = bastion.name
output bastionId string = bastion.id
