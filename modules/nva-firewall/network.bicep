// Azure plumbing for a client's third-party firewall cluster (client resource
// group).
//
//   single          1 firewall, public IP on untrust, UDR → firewall trust IP
//   active-standby  2 firewalls (zones / availability set), no data-plane LB.
//                   Floating trust VIP + cluster public IP start on one node;
//                   the firewalls move them through the Azure API with a
//                   managed identity and a narrowly scoped custom role. UDR → trust VIP.
//   active-active   2+ firewalls behind an internal Standard LB (HA Ports) and
//                   an external Standard LB (ingress + outbound SNAT).
//                   UDR → internal LB frontend.

import { inboundRule } from '../../lib/types.bicep'
import { clientFirewallPlan } from '../../lib/network.bicep'

param namePrefix string
param location string
param tags object

@allowed(['single', 'active-standby', 'active-active'])
param haMode string
param instanceCount int
param addressSpace string
@description('[] in regions without zones: the firewalls then use an availability set.')
param zones string[]
param enableMgmtSubnet bool
param enableHaSync bool
param mgmtSourceCidrs string[]
param mgmtPorts string[] = ['22', '443']
@allowed(['nat_gateway', 'public_ip', 'none'])
param managementEgress string
param inboundRules inboundRule[]
param healthProbePort int
@description('Log Analytics workspace for NSG and load balancer diagnostics. Empty = no diagnostics.')
param logAnalyticsWorkspaceId string = ''
param outboundPortsPerInstance int = 10000

var plan = clientFirewallPlan(addressSpace, haMode, instanceCount, zones, namePrefix)
var count = length(plan.instances)
var useZones = !empty(zones)
var activeActive = haMode == 'active-active'
var hasync = haMode == 'active-standby' && enableHaSync
var natForMgmt = enableMgmtSubnet && managementEgress == 'nat_gateway'
var pipForMgmt = enableMgmtSubnet && managementEgress == 'public_ip'
var zoneList = useZones ? zones : null

// ── NSGs: the firewalls do the inspection; NSGs keep the Azure edge tight ──

resource nsgUntrust 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-${namePrefix}-untrust'
  location: location
  tags: tags
  properties: {
    securityRules: concat(
      map(range(0, length(inboundRules)), i => {
        name: 'Allow-${inboundRules[i].name}'
        properties: {
          priority: 100 + i * 10
          direction: 'Inbound'
          access: 'Allow'
          protocol: inboundRules[i].protocol
          sourcePortRange: '*'
          destinationPortRange: string(inboundRules[i].port)
          sourceAddressPrefix: 'Internet'
          destinationAddressPrefix: '*'
        }
      }),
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

resource nsgTrust 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-${namePrefix}-trust'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        // Everything the spokes route to the firewalls arrives here.
        name: 'Allow-VNet-Inbound'
        properties: {
          priority: 100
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
  }
}

resource nsgMgmt 'Microsoft.Network/networkSecurityGroups@2024-05-01' = if (enableMgmtSubnet) {
  name: 'nsg-${namePrefix}-mgmt'
  location: location
  tags: tags
  properties: {
    securityRules: concat(
      empty(mgmtSourceCidrs)
        ? []
        : [
            {
              name: 'Allow-Management'
              properties: {
                priority: 100
                direction: 'Inbound'
                access: 'Allow'
                protocol: 'Tcp'
                sourcePortRange: '*'
                destinationPortRanges: mgmtPorts
                sourceAddressPrefixes: mgmtSourceCidrs
                destinationAddressPrefix: '*'
              }
            }
          ],
      [
        {
          // HA peers exchange management/heartbeat traffic over mgmt in some vendors.
          name: 'Allow-Mgmt-Subnet'
          properties: {
            priority: 200
            direction: 'Inbound'
            access: 'Allow'
            protocol: '*'
            sourcePortRange: '*'
            destinationPortRange: '*'
            sourceAddressPrefix: plan.subnets.mgmt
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

resource nsgHaSync 'Microsoft.Network/networkSecurityGroups@2024-05-01' = if (hasync) {
  name: 'nsg-${namePrefix}-hasync'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'Allow-HA-Peers'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: '*'
          sourcePortRange: '*'
          destinationPortRange: '*'
          sourceAddressPrefix: plan.subnets.hasync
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

// ── Public IPs ──────────────────────────────────────────────────────────────

// single: the firewall's own untrust public IP.
resource pipSingle 'Microsoft.Network/publicIPAddresses@2024-05-01' = if (haMode == 'single') {
  name: 'pip-${namePrefix}-untrust'
  location: location
  tags: tags
  zones: zoneList
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

// active-standby: cluster public IP, moved between nodes on failover.
resource pipCluster 'Microsoft.Network/publicIPAddresses@2024-05-01' = if (haMode == 'active-standby') {
  name: 'pip-${namePrefix}-cluster'
  location: location
  tags: tags
  zones: zoneList
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

// active-active: external load balancer frontend.
resource pipElb 'Microsoft.Network/publicIPAddresses@2024-05-01' = if (activeActive) {
  name: 'pip-${namePrefix}-elb'
  location: location
  tags: tags
  zones: zoneList
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

resource pipMgmt 'Microsoft.Network/publicIPAddresses@2024-05-01' = [
  for i in range(0, pipForMgmt ? count : 0): {
    name: format('pip-{0}-fw{1:D2}-mgmt', namePrefix, i + 1)
    location: location
    tags: tags
    zones: zoneList
    sku: { name: 'Standard' }
    properties: { publicIPAllocationMethod: 'Static' }
  }
]

// ── Management egress through a NAT Gateway ─────────────────────────────────

resource pipMgmtNat 'Microsoft.Network/publicIPAddresses@2024-05-01' = if (natForMgmt) {
  name: 'pip-${namePrefix}-mgmt-nat'
  location: location
  tags: tags
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

resource natMgmt 'Microsoft.Network/natGateways@2024-05-01' = if (natForMgmt) {
  name: 'ng-${namePrefix}-mgmt'
  location: location
  tags: tags
  sku: { name: 'Standard' }
  properties: {
    publicIpAddresses: [{ id: pipMgmtNat.id }]
  }
}

// ── Trust route table: associate it with every protected (spoke) subnet ────

resource routeTable 'Microsoft.Network/routeTables@2024-05-01' = {
  name: 'rt-${namePrefix}-trust'
  location: location
  tags: tags
  properties: {
    disableBgpRoutePropagation: true
    routes: [
      {
        name: 'default-to-firewall'
        properties: {
          addressPrefix: '0.0.0.0/0'
          nextHopType: 'VirtualAppliance'
          nextHopIpAddress: plan.nextHopIp
        }
      }
    ]
  }
}

// ── VNet ────────────────────────────────────────────────────────────────────

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${namePrefix}'
  location: location
  tags: tags
  properties: {
    addressSpace: {
      addressPrefixes: [addressSpace]
    }
    subnets: concat(
      [
        {
          name: 'snet-untrust'
          properties: {
            addressPrefix: plan.subnets.untrust
            // Egress uses the firewall's public IP, the cluster IP or the external LB outbound rule.
            defaultOutboundAccess: false
            networkSecurityGroup: { id: nsgUntrust.id }
          }
        }
        {
          name: 'snet-trust'
          properties: {
            addressPrefix: plan.subnets.trust
            defaultOutboundAccess: false
            networkSecurityGroup: { id: nsgTrust.id }
          }
        }
      ],
      enableMgmtSubnet
        ? [
            {
              name: 'snet-mgmt'
              properties: {
                addressPrefix: plan.subnets.mgmt
                // Egress only as managementEgress says (NAT Gateway, public IPs or none).
                defaultOutboundAccess: false
                networkSecurityGroup: { id: nsgMgmt.id }
                natGateway: natForMgmt ? { id: natMgmt.id } : null
              }
            }
          ]
        : [],
      hasync
        ? [
            {
              name: 'snet-hasync'
              properties: {
                addressPrefix: plan.subnets.hasync
                defaultOutboundAccess: false
                networkSecurityGroup: { id: nsgHaSync.id }
              }
            }
          ]
        : []
    )
  }
}

// ── Availability set fallback (regions without zones) ───────────────────────

resource availabilitySet 'Microsoft.Compute/availabilitySets@2024-07-01' = if (!useZones && count > 1) {
  name: 'avail-${namePrefix}'
  location: location
  tags: tags
  sku: { name: 'Aligned' }
  properties: {
    platformFaultDomainCount: 2
    platformUpdateDomainCount: 5
  }
}

// ── active-active: internal LB (HA Ports) + external LB (ingress, SNAT) ────

var ilbName = 'lbi-${namePrefix}'
var elbName = 'lbe-${namePrefix}'

resource ilb 'Microsoft.Network/loadBalancers@2024-05-01' = if (activeActive) {
  name: ilbName
  location: location
  tags: tags
  sku: { name: 'Standard' }
  properties: {
    frontendIPConfigurations: [
      {
        name: 'fe-trust'
        zones: zoneList
        properties: {
          subnet: { id: resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, 'snet-trust') }
          privateIPAllocationMethod: 'Static'
          privateIPAddress: plan.vip.trust
        }
      }
    ]
    backendAddressPools: [{ name: 'be-trust' }]
    probes: [
      {
        name: 'probe-fw'
        properties: {
          protocol: 'Tcp'
          port: healthProbePort
          intervalInSeconds: 5
          probeThreshold: 2
        }
      }
    ]
    loadBalancingRules: [
      {
        name: 'ha-ports'
        properties: {
          protocol: 'All'
          frontendPort: 0
          backendPort: 0
          frontendIPConfiguration: { id: resourceId('Microsoft.Network/loadBalancers/frontendIPConfigurations', ilbName, 'fe-trust') }
          backendAddressPool: { id: resourceId('Microsoft.Network/loadBalancers/backendAddressPools', ilbName, 'be-trust') }
          probe: { id: resourceId('Microsoft.Network/loadBalancers/probes', ilbName, 'probe-fw') }
          loadDistribution: 'Default'
        }
      }
    ]
  }
}

resource elb 'Microsoft.Network/loadBalancers@2024-05-01' = if (activeActive) {
  name: elbName
  location: location
  tags: tags
  sku: { name: 'Standard' }
  properties: {
    frontendIPConfigurations: [
      {
        name: 'fe-public'
        properties: {
          publicIPAddress: { id: pipElb.id }
        }
      }
    ]
    backendAddressPools: [{ name: 'be-untrust' }]
    probes: [
      {
        name: 'probe-fw'
        properties: {
          protocol: 'Tcp'
          port: healthProbePort
          intervalInSeconds: 5
          probeThreshold: 2
        }
      }
    ]
    // Floating IP: the firewalls see the public frontend IP as destination and
    // DNAT it themselves (vendor-recommended for NVAs behind an external LB).
    loadBalancingRules: [
      for r in inboundRules: {
        name: r.name
        properties: {
          protocol: r.protocol
          frontendPort: r.port
          backendPort: r.port
          frontendIPConfiguration: { id: resourceId('Microsoft.Network/loadBalancers/frontendIPConfigurations', elbName, 'fe-public') }
          backendAddressPool: { id: resourceId('Microsoft.Network/loadBalancers/backendAddressPools', elbName, 'be-untrust') }
          probe: { id: resourceId('Microsoft.Network/loadBalancers/probes', elbName, 'probe-fw') }
          enableFloatingIP: true
          disableOutboundSnat: true
        }
      }
    ]
    // Egress SNAT through the external LB public IP keeps return traffic on
    // the firewall that sent it.
    outboundRules: [
      {
        name: 'egress'
        properties: {
          protocol: 'All'
          allocatedOutboundPorts: outboundPortsPerInstance
          idleTimeoutInMinutes: 4
          frontendIPConfigurations: [
            { id: resourceId('Microsoft.Network/loadBalancers/frontendIPConfigurations', elbName, 'fe-public') }
          ]
          backendAddressPool: { id: resourceId('Microsoft.Network/loadBalancers/backendAddressPools', elbName, 'be-untrust') }
        }
      }
    ]
  }
}

// ── Diagnostics ─────────────────────────────────────────────────────────────

var diagnostics = !empty(logAnalyticsWorkspaceId)

resource nsgUntrustDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (diagnostics) {
  name: 'diag-to-law'
  scope: nsgUntrust
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
  }
}

resource nsgTrustDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (diagnostics) {
  name: 'diag-to-law'
  scope: nsgTrust
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
  }
}

resource nsgMgmtDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (diagnostics && enableMgmtSubnet) {
  name: 'diag-to-law'
  scope: nsgMgmt
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
  }
}

resource nsgHaSyncDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (diagnostics && hasync) {
  name: 'diag-to-law'
  scope: nsgHaSync
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
  }
}

resource ilbDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (diagnostics && activeActive) {
  name: 'diag-to-law'
  scope: ilb
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

resource elbDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (diagnostics && activeActive) {
  name: 'diag-to-law'
  scope: elb
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

output vnetId string = vnet.id
output vnetName string = vnet.name
output subnetIds object = {
  untrust: resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, 'snet-untrust')
  trust: resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, 'snet-trust')
  mgmt: enableMgmtSubnet ? resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, 'snet-mgmt') : null
  hasync: hasync ? resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, 'snet-hasync') : null
}
output plan object = plan
output instances object[] = map(plan.instances, inst => union(inst, {
  untrustPublicIpId: haMode == 'single' ? resourceId('Microsoft.Network/publicIPAddresses', 'pip-${namePrefix}-untrust') : null
  mgmtPublicIpId: pipForMgmt ? resourceId('Microsoft.Network/publicIPAddresses', format('pip-{0}-fw{1:D2}-mgmt', namePrefix, inst.index + 1)) : null
}))
output clusterPublicIpId string = haMode == 'active-standby' ? pipCluster.id : ''
output clusterPublicIpName string = haMode == 'active-standby' ? pipCluster.name : ''
output internalBackendPoolId string = activeActive ? resourceId('Microsoft.Network/loadBalancers/backendAddressPools', ilbName, 'be-trust') : ''
output externalBackendPoolId string = activeActive ? resourceId('Microsoft.Network/loadBalancers/backendAddressPools', elbName, 'be-untrust') : ''
output availabilitySetId string = !useZones && count > 1 ? availabilitySet.id : ''
output routeTableId string = routeTable.id
output publicIp string = haMode == 'single' ? pipSingle!.properties.ipAddress : (haMode == 'active-standby' ? pipCluster!.properties.ipAddress : pipElb!.properties.ipAddress)
