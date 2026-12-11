// Internal Standard Load Balancer with HA Ports in front of the hub firewalls
// (active-active). Spokes route 0.0.0.0/0 to its frontend.

param location string
param tags object
param name string

param internalSubnetId string
param frontendIp string
param probePort int
@description('Zones for the frontend ([] in regions without zones).')
param zones string[]
param logAnalyticsWorkspaceId string

resource ilb 'Microsoft.Network/loadBalancers@2024-05-01' = {
  name: name
  location: location
  tags: tags
  sku: {
    name: 'Standard'
  }
  properties: {
    frontendIPConfigurations: [
      {
        name: 'fe-internal'
        zones: zones // [Reliability] zone-redundant frontend
        properties: {
          subnet: { id: internalSubnetId }
          privateIPAllocationMethod: 'Static'
          privateIPAddress: frontendIp
        }
      }
    ]
    backendAddressPools: [
      {
        name: 'be-nva'
      }
    ]
    probes: [
      {
        name: 'probe-nva'
        properties: {
          protocol: 'Tcp'
          port: probePort
          intervalInSeconds: 5
          probeThreshold: 2
        }
      }
    ]
    loadBalancingRules: [
      {
        name: 'rule-ha-ports'
        properties: {
          protocol: 'All'
          frontendPort: 0
          backendPort: 0
          frontendIPConfiguration: { id: resourceId('Microsoft.Network/loadBalancers/frontendIPConfigurations', name, 'fe-internal') }
          backendAddressPool: { id: resourceId('Microsoft.Network/loadBalancers/backendAddressPools', name, 'be-nva') }
          probe: { id: resourceId('Microsoft.Network/loadBalancers/probes', name, 'probe-nva') }
          enableFloatingIP: true
          // 5-tuple; HA Ports keeps flows symmetric.
          loadDistribution: 'Default'
        }
      }
    ]
  }
}

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: ilb
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

output id string = ilb.id
output backendPoolId string = resourceId('Microsoft.Network/loadBalancers/backendAddressPools', name, 'be-nva')
