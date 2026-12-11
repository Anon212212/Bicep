// Address plan. Everything in the hub is derived from one CIDR, so changing
// hubAddressSpace re-addresses subnets, firewall IPs and the next hop together.
//
// Azure reserves the first four addresses of a subnet (network, gateway and
// two for DNS), so host 4 is the first assignable address.

@export()
@description('The n-th address of a CIDR, counted from the network address (host 0 = network, 1 = Azure gateway, 4 = first assignable). Bicep\'s cidrHost() counts from the first usable host, hence n - 1.')
func hostIp(cidr string, n int) string => cidrHost(cidr, n - 1)

@export()
@description('Prefix length of a CIDR, e.g. 24 for 10.145.0.0/24.')
func prefixLength(cidr string) int => parseCidr(cidr).cidr

@export()
@description('The index-th subnet of a CIDR, newBits longer (Terraform cidrsubnet semantics).')
func subnetOf(cidr string, newBits int, index int) string => cidrSubnet(cidr, prefixLength(cidr) + newBits, index)

@export()
@description('Hub subnets: equal subnets, newBits = 3 (a /24 gives /27s). hasync only in third-party active-standby; dnsInbound / dnsOutbound only with the DNS Private Resolver.')
func hubSubnets(hubAddressSpace string) object => {
  nvaExternal: subnetOf(hubAddressSpace, 3, 0)
  nvaInternal: subnetOf(hubAddressSpace, 3, 1)
  mgmt: subnetOf(hubAddressSpace, 3, 2)
  bastion: subnetOf(hubAddressSpace, 3, 3)
  hasync: subnetOf(hubAddressSpace, 3, 4)
  dnsInbound: subnetOf(hubAddressSpace, 3, 5)
  dnsOutbound: subnetOf(hubAddressSpace, 3, 6)
}

@export()
@description('DNS Private Resolver inbound endpoint: host 4 of the inbound subnet (10.145.0.164 for a 10.145.0.0/24 hub). Spokes use it as their DNS server; point on-premises conditional forwarders and the DCs\' forwarders at it.')
func dnsResolverInboundIp(hubAddressSpace string) string => hostIp(hubSubnets(hubAddressSpace).dnsInbound, 4)


@export()
@description('How many firewalls the hub runs: 1 (single), 2 (active-standby) or one per zone (active-active).')
func nvaCount(haMode string, nvaZones string[]) int =>
  haMode == 'single' ? 1 : (haMode == 'active-standby' ? 2 : length(nvaZones))

@export()
@description('Internal LB frontend (active-active) or floating trust VIP (active-standby): host 4 of the internal subnet.')
func nvaFrontendIp(hubAddressSpace string) string => hostIp(hubSubnets(hubAddressSpace).nvaInternal, 4)

@export()
@description('Where spokes and identity send 0.0.0.0/0: the ILB (active-active), the trust VIP (active-standby, same address) or the single firewall (host 5).')
func nvaNextHopIp(hubAddressSpace string, haMode string) string =>
  haMode == 'single' ? hostIp(hubSubnets(hubAddressSpace).nvaInternal, 5) : nvaFrontendIp(hubAddressSpace)

@export()
@description('Port the load balancer probes on each appliance.')
func nvaProbePort(vendor string) int => {
  linux: 22
  fortigate: 8008
  sonicwall: 443
  paloalto: 443
  pfsense: 443
}[vendor]

@export()
@description('Built-in Linux NVA addressing: external NIC host 4+i, internal NIC host 5+i.')
func linuxNvaIps(hubAddressSpace string, count int) object[] => map(range(0, count), i => {
  external: hostIp(hubSubnets(hubAddressSpace).nvaExternal, 4 + i)
  internal: hostIp(hubSubnets(hubAddressSpace).nvaInternal, 5 + i)
})

@export()
@description('Vendor firewalls in the hub (same shape as the client framework): untrust/trust host 5+i (host 4 is the VIP), mgmt host 20+i (hosts 4-19 are left for management VMs), hasync host 4+i.')
func hubFirewallInstances(hubAddressSpace string, vmNames string[], nvaZones string[]) object[] => map(range(0, length(vmNames)), i => {
  index: i
  name: vmNames[i]
  zone: nvaZones[i % length(nvaZones)]
  untrustIp: hostIp(hubSubnets(hubAddressSpace).nvaExternal, 5 + i)
  trustIp: hostIp(hubSubnets(hubAddressSpace).nvaInternal, 5 + i)
  mgmtIp: hostIp(hubSubnets(hubAddressSpace).mgmt, 20 + i)
  hasyncIp: hostIp(hubSubnets(hubAddressSpace).hasync, 4 + i)
  priority: 255 - i * 55
  untrustPublicIpId: null
  mgmtPublicIpId: null
})

@export()
@description('Domain controller subnet (first /27 of a /24) and static DC addresses (host 4+i).')
func identityPlan(addressSpace string, dcCount int) object => {
  dcSubnet: subnetOf(addressSpace, 3, 0)
  dcIps: map(range(0, dcCount), i => hostIp(subnetOf(addressSpace, 3, 0), 4 + i))
}

@export()
@description('Client firewall framework plan (modules/nva-firewall). single: node at host 4 · active-standby: VIP host 4, nodes 5/6 · active-active: ILB host 4, nodes 5+.')
func clientFirewallPlan(addressSpace string, haMode string, instanceCount int, zones string[], namePrefix string) object => {
  subnets: {
    untrust: subnetOf(addressSpace, 3, 0)
    trust: subnetOf(addressSpace, 3, 1)
    mgmt: subnetOf(addressSpace, 3, 2)
    hasync: subnetOf(addressSpace, 3, 3)
  }
  gateways: {
    untrust: hostIp(subnetOf(addressSpace, 3, 0), 1)
    trust: hostIp(subnetOf(addressSpace, 3, 1), 1)
    mgmt: hostIp(subnetOf(addressSpace, 3, 2), 1)
    hasync: hostIp(subnetOf(addressSpace, 3, 3), 1)
  }
  vip: {
    trust: hostIp(subnetOf(addressSpace, 3, 1), 4)
    untrust: hostIp(subnetOf(addressSpace, 3, 0), 4)
  }
  nextHopIp: hostIp(subnetOf(addressSpace, 3, 1), 4)
  instances: map(range(0, haMode == 'single' ? 1 : (haMode == 'active-standby' ? 2 : instanceCount)), i => {
    index: i
    name: format('{0}-fw{1:D2}', namePrefix, i + 1)
    zone: empty(zones) ? null : zones[i % length(zones)]
    untrustIp: hostIp(subnetOf(addressSpace, 3, 0), (haMode == 'single' ? 4 : 5) + i)
    trustIp: hostIp(subnetOf(addressSpace, 3, 1), (haMode == 'single' ? 4 : 5) + i)
    mgmtIp: hostIp(subnetOf(addressSpace, 3, 2), 4 + i)
    hasyncIp: hostIp(subnetOf(addressSpace, 3, 3), 4 + i)
    priority: 255 - i * 55
  })
}
