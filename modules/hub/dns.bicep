// Azure DNS Private Resolver in the hub (connectivity resource group).
//
//   inbound endpoint   static IP in snet-dns-inbound. Spokes use it as their DNS
//                      server; point on-premises conditional forwarders and the
//                      DCs' forwarders for privatelink zones at it.
//   outbound endpoint  in snet-dns-outbound: sends the forwarded queries.
//   forwarding ruleset linked to the hub VNet, so queries arriving at the
//                      inbound endpoint follow it too: the AD domain goes to the
//                      DCs, other domains (on-premises, partners) to their servers.
//
// Everything else resolves with Azure DNS in the hub, including the private
// DNS zones linked to it (modules/shared/private-dns-zones.bicep).
//
// [Reliability] The resolver is a managed, zone-redundant service in regions
// with availability zones. It has no VMs to patch.

import { dnsForwardingRule } from '../../lib/types.bicep'

param location string
param tags object
param names object

param hubVnetId string
param inboundSubnetId string
param outboundSubnetId string
@description('Static IP of the inbound endpoint (lib/network.bicep dnsResolverInboundIp).')
param inboundIp string
@description('Forwarding rules by name, the AD domain rule included.')
param forwardingRules { *: dnsForwardingRule }
param enableResourceLocks bool

resource resolver 'Microsoft.Network/dnsResolvers@2022-07-01' = {
  name: names.dnsResolver
  location: location
  tags: tags
  properties: {
    virtualNetwork: { id: hubVnetId }
  }
}

resource inbound 'Microsoft.Network/dnsResolvers/inboundEndpoints@2022-07-01' = {
  parent: resolver
  name: names.dnsInboundEndpoint
  location: location
  tags: tags
  properties: {
    ipConfigurations: [
      {
        subnet: { id: inboundSubnetId }
        privateIpAllocationMethod: 'Static'
        privateIpAddress: inboundIp
      }
    ]
  }
}

resource outbound 'Microsoft.Network/dnsResolvers/outboundEndpoints@2022-07-01' = {
  parent: resolver
  name: names.dnsOutboundEndpoint
  location: location
  tags: tags
  properties: {
    subnet: { id: outboundSubnetId }
  }
}

resource ruleset 'Microsoft.Network/dnsForwardingRulesets@2022-07-01' = {
  name: names.dnsForwardingRuleset
  location: location
  tags: tags
  properties: {
    dnsResolverOutboundEndpoints: [{ id: outbound.id }]
  }
}

resource rules 'Microsoft.Network/dnsForwardingRulesets/forwardingRules@2022-07-01' = [
  for rule in items(forwardingRules): {
    parent: ruleset
    name: rule.key
    properties: {
      domainName: rule.value.domain
      forwardingRuleState: 'Enabled'
      targetDnsServers: map(rule.value.targets, ip => { ipAddress: ip, port: 53 })
    }
  }
]

resource hubLink 'Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks@2022-07-01' = {
  parent: ruleset
  name: 'vnetlink-hub'
  properties: {
    virtualNetwork: { id: hubVnetId }
  }
}

// [Reliability] Every spoke resolves through the resolver.
resource resolverLock 'Microsoft.Authorization/locks@2020-05-01' = if (enableResourceLocks) {
  name: 'lock-dns-resolver'
  scope: resolver
  properties: {
    level: 'CanNotDelete'
    notes: 'Spokes use this resolver as their DNS server. Set enableResourceLocks = false to tear down.'
  }
}

output resolverId string = resolver.id
output inboundIp string = inboundIp
output rulesetId string = ruleset.id
