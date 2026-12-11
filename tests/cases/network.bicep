// Addressing plan for the hub, identity and the client firewall framework.
// Values match the Terraform landing zone, so both deploy the same networks.
import * as net from '../../lib/network.bicep'

param hub string = '10.145.0.0/24'

var subnets = net.hubSubnets(hub)
var vendors = net.hubFirewallInstances(hub, ['fw-a', 'fw-b'], ['1', '2'])
var linux = net.linuxNvaIps(hub, 2)
var client = net.clientFirewallPlan('10.130.0.0/24', 'active-standby', 2, ['1', '2'], 'clientc-fw-prod')
var clientAa = net.clientFirewallPlan('10.120.0.0/24', 'active-active', 3, ['1', '2', '3'], 'clientb-fw-prod')
var clientSingle = net.clientFirewallPlan('10.110.0.0/24', 'single', 2, [], 'clienta-fw-prod')

assert hostIpIsTerraformCidrhost = net.hostIp('10.0.0.0/27', 1) == '10.0.0.1' && net.hostIp('10.0.0.32/27', 4) == '10.0.0.36'
assert hubSubnetsAreSlash27 = subnets.nvaExternal == '10.145.0.0/27' && subnets.nvaInternal == '10.145.0.32/27' && subnets.mgmt == '10.145.0.64/27' && subnets.bastion == '10.145.0.96/27' && subnets.hasync == '10.145.0.128/27'
assert dnsSubnetsFollowTheHasyncSubnet = subnets.dnsInbound == '10.145.0.160/27' && subnets.dnsOutbound == '10.145.0.192/27'
assert dnsResolverInboundIpIsHost4 = net.dnsResolverInboundIp(hub) == '10.145.0.164' && net.dnsResolverInboundIp('10.20.0.0/23') == '10.20.1.68'
assert nextHopActiveActiveIsIlb = net.nvaNextHopIp(hub, 'active-active') == '10.145.0.36'
assert nextHopActiveStandbyIsVip = net.nvaNextHopIp(hub, 'active-standby') == '10.145.0.36'
assert nextHopSingleIsFirewall = net.nvaNextHopIp(hub, 'single') == '10.145.0.37'
assert nvaCounts = net.nvaCount('single', ['1', '2']) == 1 && net.nvaCount('active-standby', ['1', '2', '3']) == 2 && net.nvaCount('active-active', ['1', '2', '3']) == 3
assert linuxIps = linux[0].external == '10.145.0.4' && linux[1].external == '10.145.0.5' && linux[0].internal == '10.145.0.37' && linux[1].internal == '10.145.0.38'
assert vendorIps = vendors[0].untrustIp == '10.145.0.5' && vendors[0].trustIp == '10.145.0.37' && vendors[0].mgmtIp == '10.145.0.84' && vendors[0].hasyncIp == '10.145.0.132' && vendors[1].trustIp == '10.145.0.38'
assert vendorZonesAlternate = vendors[0].zone == '1' && vendors[1].zone == '2'
assert identityDcIps = net.identityPlan('10.145.4.0/24', 2).dcIps == ['10.145.4.4', '10.145.4.5'] && net.identityPlan('10.145.4.0/24', 2).dcSubnet == '10.145.4.0/27'
assert probePorts = net.nvaProbePort('linux') == 22 && net.nvaProbePort('fortigate') == 8008 && net.nvaProbePort('paloalto') == 443
assert clientActiveStandby = length(client.instances) == 2 && client.vip.trust == '10.130.0.36' && client.nextHopIp == '10.130.0.36' && client.instances[0].trustIp == '10.130.0.37' && client.instances[1].untrustIp == '10.130.0.6'
assert clientActiveActive = length(clientAa.instances) == 3 && clientAa.instances[2].zone == '3' && clientAa.instances[2].trustIp == '10.120.0.39'
assert clientSingleIsOneNode = length(clientSingle.instances) == 1 && clientSingle.instances[0].trustIp == '10.110.0.36' && clientSingle.instances[0].zone == null
