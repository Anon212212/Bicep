// Hub VNet (connectivity resource group): subnets, NSGs on every subnet,
// NAT Gateway for Internet egress, delete lock and diagnostics. With the DNS
// Private Resolver, two more subnets delegated to it (inbound and outbound
// endpoints; the resolver itself is in modules/hub/dns.bicep).
//
// [Security] Every subnet but AzureBastionSubnet is private
// (defaultOutboundAccess = false): egress only through the firewall and the
// NAT Gateway, never implicit SNAT.

import { hubSubnets } from '../../lib/network.bicep'

param location string
param tags object
param names object

param hubAddressSpace string
@description('Port the firewall answers load balancer probes on.')
param nvaProbePort int
@description('Extra CIDRs allowed to SSH to the firewalls. The Bastion and mgmt subnets are always allowed.')
param nvaMgmtSourceCidrs string[]
@description('Add the HA sync subnet (third-party active-standby).')
param enableHaSyncSubnet bool
param enableNatGateway bool
@description('Add the DNS Private Resolver inbound and outbound endpoint subnets.')
param enableDnsResolver bool
param ddosProtectionPlanId string
param enableResourceLocks bool
param logAnalyticsWorkspaceId string

var subnets = hubSubnets(hubAddressSpace)
var ddosPip = empty(ddosProtectionPlanId)
  ? { protectionMode: 'VirtualNetworkInherited' }
  : { protectionMode: 'Enabled', ddosProtectionPlan: { id: ddosProtectionPlanId } }

// ── NSGs ────────────────────────────────────────────────────────────────────
// Default rules already deny Internet inbound; explicit rules document intent
// and make the policy auditable.

resource nsgNva 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: names.nsgNva
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'Allow-SSH-Management'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourcePortRange: '*'
          destinationPortRange: '22'
          sourceAddressPrefixes: concat([subnets.bastion, subnets.mgmt], nvaMgmtSourceCidrs)
          destinationAddressPrefix: '*'
        }
      }
      {
        name: 'Allow-AzureLoadBalancer-Probe'
        properties: {
          priority: 110
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourcePortRange: '*'
          destinationPortRange: string(nvaProbePort)
          sourceAddressPrefix: 'AzureLoadBalancer'
          destinationAddressPrefix: '*'
        }
      }
      {
        // Transit traffic from the spokes and the hub that the firewalls forward.
        name: 'Allow-VNet-Transit'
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
  }
}

resource nsgMgmt 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: names.nsgMgmt
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'Allow-SSH-RDP-From-Bastion'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourcePortRange: '*'
          destinationPortRanges: ['22', '3389']
          sourceAddressPrefix: subnets.bastion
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
  }
}

// DNS Private Resolver endpoints: the inbound endpoint answers DNS from the
// landing zone's networks (VirtualNetwork includes peered spokes, identity and,
// later, networks learned from a gateway). The outbound endpoint only sends
// queries, so nothing else may come in.
resource nsgDns 'Microsoft.Network/networkSecurityGroups@2024-05-01' = if (enableDnsResolver) {
  name: names.nsgDns
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'Allow-DNS-From-VNet'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: '*'
          sourcePortRange: '*'
          destinationPortRange: '53'
          sourceAddressPrefix: 'VirtualNetwork'
          destinationAddressPrefix: subnets.dnsInbound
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
  }
}

// The rule set Azure Bastion requires: https://learn.microsoft.com/azure/bastion/bastion-nsg
resource nsgBastion 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: names.nsgBastion
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'AllowHttpsInbound'
        properties: {
          priority: 120
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourcePortRange: '*'
          destinationPortRange: '443'
          sourceAddressPrefix: 'Internet'
          destinationAddressPrefix: '*'
        }
      }
      {
        name: 'AllowGatewayManagerInbound'
        properties: {
          priority: 130
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourcePortRange: '*'
          destinationPortRange: '443'
          sourceAddressPrefix: 'GatewayManager'
          destinationAddressPrefix: '*'
        }
      }
      {
        name: 'AllowAzureLoadBalancerInbound'
        properties: {
          priority: 140
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourcePortRange: '*'
          destinationPortRange: '443'
          sourceAddressPrefix: 'AzureLoadBalancer'
          destinationAddressPrefix: '*'
        }
      }
      {
        name: 'AllowBastionHostCommunication'
        properties: {
          priority: 150
          direction: 'Inbound'
          access: 'Allow'
          protocol: '*'
          sourcePortRange: '*'
          destinationPortRanges: ['8080', '5701']
          sourceAddressPrefix: 'VirtualNetwork'
          destinationAddressPrefix: 'VirtualNetwork'
        }
      }
      {
        name: 'DenyAllInbound'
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
      {
        name: 'AllowSshRdpOutbound'
        properties: {
          priority: 100
          direction: 'Outbound'
          access: 'Allow'
          protocol: '*'
          sourcePortRange: '*'
          destinationPortRanges: ['22', '3389']
          sourceAddressPrefix: '*'
          destinationAddressPrefix: 'VirtualNetwork'
        }
      }
      {
        name: 'AllowAzureCloudOutbound'
        properties: {
          priority: 110
          direction: 'Outbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourcePortRange: '*'
          destinationPortRange: '443'
          sourceAddressPrefix: '*'
          destinationAddressPrefix: 'AzureCloud'
        }
      }
      {
        name: 'AllowBastionCommunication'
        properties: {
          priority: 120
          direction: 'Outbound'
          access: 'Allow'
          protocol: '*'
          sourcePortRange: '*'
          destinationPortRanges: ['8080', '5701']
          sourceAddressPrefix: 'VirtualNetwork'
          destinationAddressPrefix: 'VirtualNetwork'
        }
      }
      {
        name: 'AllowHttpOutbound'
        properties: {
          priority: 130
          direction: 'Outbound'
          access: 'Allow'
          protocol: '*'
          sourcePortRange: '*'
          destinationPortRange: '80'
          sourceAddressPrefix: '*'
          destinationAddressPrefix: 'Internet'
        }
      }
      {
        name: 'DenyAllOutbound'
        properties: {
          priority: 4096
          direction: 'Outbound'
          access: 'Deny'
          protocol: '*'
          sourcePortRange: '*'
          destinationPortRange: '*'
          sourceAddressPrefix: '*'
          destinationAddressPrefix: '*'
        }
      }
    ]
  }
}

// ── NAT Gateway (firewall Internet egress) ──────────────────────────────────
// Standard NAT Gateway is zonal; left non-zonal so Azure places it. See
// docs/well-architected.md for the reliability trade-off.

resource natPip 'Microsoft.Network/publicIPAddresses@2024-05-01' = if (enableNatGateway) {
  name: names.natPublicIp
  location: location
  tags: tags
  sku: {
    name: 'Standard'
  }
  properties: {
    publicIPAllocationMethod: 'Static'
    ddosSettings: ddosPip
  }
}

resource nat 'Microsoft.Network/natGateways@2024-05-01' = if (enableNatGateway) {
  name: names.natGateway
  location: location
  tags: tags
  sku: {
    name: 'Standard'
  }
  properties: {
    idleTimeoutInMinutes: 4
    publicIpAddresses: [
      {
        id: natPip.id
      }
    ]
  }
}

// ── VNet ────────────────────────────────────────────────────────────────────

resource hub 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: names.hubVnet
  location: location
  tags: tags
  properties: {
    addressSpace: {
      addressPrefixes: [hubAddressSpace]
    }
    enableDdosProtection: !empty(ddosProtectionPlanId)
    ddosProtectionPlan: empty(ddosProtectionPlanId) ? null : { id: ddosProtectionPlanId }
    subnets: concat(
      [
        {
          name: 'snet-nva-external'
          properties: {
            addressPrefix: subnets.nvaExternal
            defaultOutboundAccess: false
            networkSecurityGroup: { id: nsgNva.id }
            natGateway: enableNatGateway ? { id: nat.id } : null
          }
        }
        {
          name: 'snet-nva-internal'
          properties: {
            addressPrefix: subnets.nvaInternal
            defaultOutboundAccess: false
            networkSecurityGroup: { id: nsgNva.id }
          }
        }
        {
          name: 'snet-mgmt'
          properties: {
            addressPrefix: subnets.mgmt
            defaultOutboundAccess: false
            networkSecurityGroup: { id: nsgMgmt.id }
          }
        }
        {
          name: 'AzureBastionSubnet' // name mandated by Azure
          properties: {
            addressPrefix: subnets.bastion
            networkSecurityGroup: { id: nsgBastion.id }
          }
        }
      ],
      enableHaSyncSubnet
        ? [
            {
              name: 'snet-nva-hasync'
              properties: {
                addressPrefix: subnets.hasync
                defaultOutboundAccess: false
                networkSecurityGroup: { id: nsgNva.id }
              }
            }
          ]
        : [],
      enableDnsResolver
        ? [
            {
              name: 'snet-dns-inbound'
              properties: {
                addressPrefix: subnets.dnsInbound
                defaultOutboundAccess: false
                networkSecurityGroup: { id: nsgDns.id }
                delegations: [{ name: 'dnsResolvers', properties: { serviceName: 'Microsoft.Network/dnsResolvers' } }]
              }
            }
            {
              name: 'snet-dns-outbound'
              properties: {
                addressPrefix: subnets.dnsOutbound
                defaultOutboundAccess: false
                networkSecurityGroup: { id: nsgDns.id }
                delegations: [{ name: 'dnsResolvers', properties: { serviceName: 'Microsoft.Network/dnsResolvers' } }]
              }
            }
          ]
        : []
    )
  }
}

// [Reliability] The hub VNet carries all spoke connectivity.
resource hubLock 'Microsoft.Authorization/locks@2020-05-01' = if (enableResourceLocks) {
  name: 'lock-hub-vnet'
  scope: hub
  properties: {
    level: 'CanNotDelete'
    notes: 'Hub VNet carries all spoke connectivity. Set enableResourceLocks = false to tear down.'
  }
}

// ── Diagnostics ─────────────────────────────────────────────────────────────

resource diagHub 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: hub
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

resource diagNsgNva 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: nsgNva
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
  }
}

resource diagNsgMgmt 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: nsgMgmt
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
  }
}

resource diagNsgBastion 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: nsgBastion
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
  }
}

resource diagNsgDns 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (enableDnsResolver) {
  name: 'diag-to-law'
  scope: nsgDns
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
  }
}

resource diagNat 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (enableNatGateway) {
  name: 'diag-to-law'
  scope: nat
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

resource diagNatPip 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (enableNatGateway) {
  name: 'diag-to-law'
  scope: natPip
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

output vnetId string = hub.id
output vnetName string = hub.name
output subnetIds object = {
  nvaExternal: resourceId('Microsoft.Network/virtualNetworks/subnets', hub.name, 'snet-nva-external')
  nvaInternal: resourceId('Microsoft.Network/virtualNetworks/subnets', hub.name, 'snet-nva-internal')
  mgmt: resourceId('Microsoft.Network/virtualNetworks/subnets', hub.name, 'snet-mgmt')
  bastion: resourceId('Microsoft.Network/virtualNetworks/subnets', hub.name, 'AzureBastionSubnet')
  hasync: enableHaSyncSubnet ? resourceId('Microsoft.Network/virtualNetworks/subnets', hub.name, 'snet-nva-hasync') : ''
  dnsInbound: enableDnsResolver ? resourceId('Microsoft.Network/virtualNetworks/subnets', hub.name, 'snet-dns-inbound') : ''
  dnsOutbound: enableDnsResolver ? resourceId('Microsoft.Network/virtualNetworks/subnets', hub.name, 'snet-dns-outbound') : ''
}
output nsgNvaId string = nsgNva.id
output natGatewayId string = enableNatGateway ? nat.id : ''
output natPublicIp string = enableNatGateway ? natPip!.properties.ipAddress : ''
