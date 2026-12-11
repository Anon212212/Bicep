// Identity region network (identity resource group): VNet, DC subnet, NSG,
// route table to the hub firewall, identity → hub peering, flow-log storage.

param location string
param tags object
param names object
param regionShort string

param addressSpace string
param dcSubnet string
param dnsServers string[]
param hubVnetId string
param nextHopIp string
param adClientCidrs string[]
param adminSourceCidrs string[]
param ddosProtectionPlanId string
param logAnalyticsWorkspaceId string
param enableFlowLogStorage bool
param enableResourceLock bool

// Explicit landing-zone CIDRs rather than the VirtualNetwork tag: that tag also
// includes UDR prefixes (0.0.0.0/0 here), which would open AD DS to anything
// routed through the firewall.
resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: names.nsg
  location: location
  tags: tags
  properties: {
    securityRules: concat(
      [
        {
          name: 'Allow-AD-TCP'
          properties: {
            priority: 100
            direction: 'Inbound'
            access: 'Allow'
            protocol: 'Tcp'
            sourcePortRange: '*'
            destinationPortRanges: ['53', '88', '135', '389', '445', '464', '636', '3268-3269', '9389', '49152-65535']
            sourceAddressPrefixes: adClientCidrs
            destinationAddressPrefix: '*'
          }
        }
        {
          name: 'Allow-AD-UDP'
          properties: {
            priority: 110
            direction: 'Inbound'
            access: 'Allow'
            protocol: 'Udp'
            sourcePortRange: '*'
            destinationPortRanges: ['53', '88', '123', '389', '464']
            sourceAddressPrefixes: adClientCidrs
            destinationAddressPrefix: '*'
          }
        }
      ],
      empty(adminSourceCidrs)
        ? []
        : [
            {
              name: 'Allow-RDP-Admin'
              properties: {
                priority: 200
                direction: 'Inbound'
                access: 'Allow'
                protocol: 'Tcp'
                sourcePortRange: '*'
                destinationPortRange: '3389'
                sourceAddressPrefixes: adminSourceCidrs
                destinationAddressPrefix: '*'
              }
            }
          ],
      [
        {
          name: 'Allow-AzureLoadBalancer'
          properties: {
            priority: 4000
            direction: 'Inbound'
            access: 'Allow'
            protocol: '*'
            sourcePortRange: '*'
            destinationPortRange: '*'
            sourceAddressPrefix: 'AzureLoadBalancer'
            destinationAddressPrefix: '*'
          }
        }
        {
          name: 'Deny-All-Inbound'
          properties: {
            priority: 4096
            direction: 'Inbound'
            access: 'Deny'
            protocol: '*'
            sourcePortRange: '*'
            destinationPortRange: '*'
            sourceAddressPrefix: '*'
            destinationAddressPrefix: '*'
          }
        }
      ]
    )
  }
}

resource routeTable 'Microsoft.Network/routeTables@2024-05-01' = {
  name: names.routeTable
  location: location
  tags: tags
  properties: {
    disableBgpRoutePropagation: true
    routes: [
      {
        name: 'default-to-nva'
        properties: {
          addressPrefix: '0.0.0.0/0'
          nextHopType: 'VirtualAppliance'
          nextHopIpAddress: nextHopIp
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: names.vnet
  location: location
  tags: tags
  properties: {
    addressSpace: {
      addressPrefixes: [addressSpace]
    }
    dhcpOptions: {
      dnsServers: dnsServers
    }
    enableDdosProtection: !empty(ddosProtectionPlanId)
    ddosProtectionPlan: empty(ddosProtectionPlanId) ? null : { id: ddosProtectionPlanId }
    subnets: [
      {
        name: 'snet-dc'
        properties: {
          addressPrefix: dcSubnet
          defaultOutboundAccess: false
          networkSecurityGroup: { id: nsg.id }
          routeTable: { id: routeTable.id }
        }
      }
    ]
  }
}

// Identity → hub (the hub → identity side lives in the connectivity subscription).
resource toHub 'Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2024-05-01' = {
  parent: vnet
  name: 'peer-identity-${regionShort}-to-hub'
  properties: {
    remoteVirtualNetwork: { id: hubVnetId }
    allowVirtualNetworkAccess: true
    allowForwardedTraffic: true
    allowGatewayTransit: false
    useRemoteGateways: false
  }
}

resource lock 'Microsoft.Authorization/locks@2020-05-01' = if (enableResourceLock) {
  name: 'lock-identity-vnet'
  scope: vnet
  properties: {
    level: 'CanNotDelete'
    notes: 'Tier-0 network.'
  }
}

resource diagVnet 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: vnet
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

resource diagNsg 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: nsg
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
  }
}

resource flowLogStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = if (enableFlowLogStorage) {
  name: names.flowLogStorage
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_ZRS'
  }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowCrossTenantReplication: false
    defaultToOAuthAuthentication: true
    allowSharedKeyAccess: true
    publicNetworkAccess: 'Enabled'
    networkAcls: {
      defaultAction: 'Deny'
      bypass: 'AzureServices, Logging, Metrics'
    }
  }
}

output vnetId string = vnet.id
output dcSubnetId string = resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, 'snet-dc')
output flowLogStorageId string = enableFlowLogStorage ? flowLogStorage.id : ''
