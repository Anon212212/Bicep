// Shared, exported types. Imported by main.bicep, the modules and the tests.

@export()
@description('Which subscription a workload spoke is deployed to.')
type spokeSubscription = 'connectivity' | 'shared' | 'prod' | 'avd'

@export()
@description('Hub firewall appliance. linux = built-in Ubuntu router with SNAT (routes, does not inspect).')
type nvaVendor = 'linux' | 'fortigate' | 'paloalto' | 'sonicwall' | 'pfsense'

@export()
@description('Third-party firewall vendors (hub and client framework).')
type firewallVendor = 'fortigate' | 'paloalto' | 'sonicwall' | 'pfsense'

@export()
@description('single = one appliance · active-standby = two appliances, floating VIP moved through the Azure API · active-active = appliances behind an HA Ports internal load balancer.')
type haMode = 'single' | 'active-standby' | 'active-active'

@export()
@description('An extra NSG rule for a workload spoke. Priorities 300-3900 slot between the baseline rules.')
type nsgRule = {
  name: string
  @minValue(300)
  @maxValue(3900)
  priority: int
  direction: ('Inbound' | 'Outbound')?
  access: ('Allow' | 'Deny')?
  protocol: ('Tcp' | 'Udp' | 'Icmp' | '*')?
  sourceAddressPrefixes: string[]
  destinationPortRanges: string[]
}

@export()
@description('A workload spoke: resource group, VNet with one subnet spanning it, NSG, route table to the firewall and hub peering.')
type spoke = {
  @description('Spoke VNet CIDR. The single workload subnet spans it.')
  addressSpace: string
  @description('Subscription the spoke is deployed to. Default: connectivity.')
  subscription: spokeSubscription?
  @description('Subnet name. Default: snet-<spoke>.')
  subnetName: string?
  @description('Extra NSG rules (priority 300-3900, no Internet inbound).')
  nsgRules: nsgRule[]?
}

@export()
@description('One identity (tier-0) region: VNet, one DC per zone and a Recovery Services vault.')
type identityRegion = {
  location: string
  addressSpace: string
  @description('One domain controller per zone. At least two distinct zones. Default ["1", "2"].')
  dcZones: string[]?
  @description('Where the region sends 0.0.0.0/0. Default: the hub firewall next hop.')
  nextHopIp: string?
}

@export()
@description('Palo Alto VM-Series bootstrap Azure Files share. The access key is a secret and is passed separately.')
type paloAltoBootstrap = {
  storageAccount: string
  fileShare: string
  shareDirectory: string?
}

@export()
@description('One firewall appliance as the vendor module sees it.')
type firewallInstance = {
  index: int
  name: string
  zone: string?
  untrustIp: string
  trustIp: string
  mgmtIp: string
  hasyncIp: string
  @description('HA priority (higher wins) for vendors that use one.')
  priority: int
  untrustPublicIpId: string?
  mgmtPublicIpId: string?
}

@export()
@description('Active-standby cluster: floating VIPs that start on one node and are moved by the firewalls through the Azure API.')
type firewallCluster = {
  trustVip: string
  untrustVip: string
  publicIpId: string?
  publicIpName: string
  vipIpConfigName: string
  managedIdentityId: string
}

@export()
@description('The Azure plumbing a vendor appliance plugs into: produced by the hub (main.bicep) or by modules/nva-firewall/network.bicep.')
type firewallNetwork = {
  subnetIds: {
    untrust: string
    trust: string
    mgmt: string?
    hasync: string?
  }
  subnetPrefixes: {
    untrust: string
    trust: string
    mgmt: string
    hasync: string
  }
  gateways: {
    untrust: string
    trust: string
    mgmt: string
    hasync: string
  }
  instances: firewallInstance[]
  cluster: firewallCluster?
  internalBackendPoolId: string?
  externalBackendPoolId: string?
  @description('Which NIC roles join a load balancer backend pool in active-active.')
  lbJoin: {
    trust: bool
    untrust: bool
  }
  availabilitySetId: string?
}

@export()
@description('A rule published through the client firewall\'s external load balancer (active-active) and allowed on the untrust NSG.')
type inboundRule = {
  name: string
  protocol: ('Tcp' | 'Udp')
  port: int
}

@export()
@description('Conditional forwarding through the DNS Private Resolver: queries for domain (ending in a dot, e.g. corp.contoso.com.) go to targets (IPv4 addresses, port 53).')
type dnsForwardingRule = {
  domain: string
  targets: string[]
}
