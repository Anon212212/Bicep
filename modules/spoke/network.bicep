// Spoke network resources (spoke resource group).

import { nsgRule } from '../../lib/types.bicep'

param location string
param tags object
param names object
param spokeName string

param addressSpace string
param subnetName string
param nsgRules nsgRule[]
param hubVnetId string
param nextHopIp string
param bastionSubnetCidr string
param ddosProtectionPlanId string
param dnsServers string[]
param logAnalyticsWorkspaceId string

// Baseline: Bastion + VNet in, AzureLoadBalancer, deny-all. Per-spoke rules
// (priority 300-3900) slot in between.
resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: names.nsg
  location: location
  tags: tags
  properties: {
    securityRules: concat(
      [
        {
          name: 'Allow-SSH-RDP-From-Bastion'
          properties: {
            priority: 100
            direction: 'Inbound'
            access: 'Allow'
            protocol: 'Tcp'
            sourcePortRange: '*'
            destinationPortRanges: ['22', '3389']
            sourceAddressPrefix: bastionSubnetCidr
            destinationAddressPrefix: '*'
          }
        }
        {
          name: 'Allow-VNet-Inbound'
          properties: {
            priority: 200
            direction: 'Inbound'
            access: 'Allow'
            protocol: '*'
            sourcePortRange: '*'
            destinationPortRange: '*'
            sourceAddressPrefix: 'VirtualNetwork'
            destinationAddressPrefix: '*'
          }
        }
      ],
      map(nsgRules, r => {
        name: r.name
        properties: {
          priority: r.priority
          direction: r.?direction ?? 'Inbound'
          access: r.?access ?? 'Allow'
          protocol: r.?protocol ?? 'Tcp'
          sourcePortRange: '*'
          destinationPortRanges: r.destinationPortRanges
          sourceAddressPrefixes: r.sourceAddressPrefixes
          destinationAddressPrefix: '*'
        }
      }),
      [
        {
          // The default AllowAzureLoadBalancerInBound sits below Deny-All, so restate it.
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

// Every packet leaves through the hub firewall. BGP propagation is off, so
// gateway routes can't bypass it.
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
    enableDdosProtection: !empty(ddosProtectionPlanId)
    ddosProtectionPlan: empty(ddosProtectionPlanId) ? null : { id: ddosProtectionPlanId }
    // The hub's DNS Private Resolver (private DNS zones, AD and on-premises forwarding), or Azure DNS.
    dhcpOptions: { dnsServers: dnsServers }
    subnets: [
      {
        name: subnetName
        properties: {
          addressPrefix: addressSpace
          defaultOutboundAccess: false
          networkSecurityGroup: { id: nsg.id }
          routeTable: { id: routeTable.id }
        }
      }
    ]
  }
}

resource toHub 'Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2024-05-01' = {
  parent: vnet
  name: 'peer-${spokeName}-to-hub'
  properties: {
    remoteVirtualNetwork: { id: hubVnetId }
    allowVirtualNetworkAccess: true
    allowForwardedTraffic: true
    allowGatewayTransit: false
    useRemoteGateways: false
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

output vnetId string = vnet.id
output subnetId string = resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, subnetName)
