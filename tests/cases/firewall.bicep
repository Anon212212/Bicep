// Vendor profiles, NIC order and day-0 configuration.
import * as fw from '../../lib/firewall.bicep'

var fgtConfig = fw.fortigateConfig({
  hostname: 'fw01'
  ha: true
  mgmtPort: 'port4'
  untrustIp: '10.145.0.5'
  untrustMask: '255.255.255.224'
  trustIp: '10.145.0.37'
  trustMask: '255.255.255.224'
  mgmtIp: '10.145.0.84'
  mgmtMask: '255.255.255.224'
  hasyncIp: '10.145.0.132'
  hasyncMask: '255.255.255.224'
  untrustGw: '10.145.0.1'
  trustGw: '10.145.0.33'
  mgmtGw: '10.145.0.65'
  probePort: 8008
  internalCidrs: ['10.0.0.0/8']
  clusterName: 'lz-ha'
  priority: 255
  peerHasyncIp: '10.145.0.133'
  untrustNicName: 'nic-fw01-0-untrust'
  trustNicName: 'nic-fw01-1-trust'
  vipIpConfigName: 'ipconfig-vip'
  clusterPublicIpName: ''
  trustVip: '10.145.0.36'
  extraConfig: ''
})

assert everyVendorHasAProfile = !empty(fw.vendorProfile('fortigate').publisher) && !empty(fw.vendorProfile('paloalto').publisher) && !empty(fw.vendorProfile('sonicwall').publisher) && !empty(fw.vendorProfile('pfsense').publisher)
assert pfsenseHasNoActiveStandby = !fw.vendorProfile('pfsense').supportsActiveStandby && fw.vendorProfile('fortigate').supportsActiveStandby
assert fortigateNicOrder = fw.nicRoles('fortigate', 'active-standby', false) == ['untrust', 'trust', 'hasync', 'mgmt'] && fw.nicRoles('fortigate', 'active-active', false) == ['untrust', 'trust', 'mgmt']
assert paloAltoNicOrder = fw.nicRoles('paloalto', 'single', false)[0] == 'mgmt' && fw.nicRoles('paloalto', 'single', true)[0] == 'untrust'
assert pfsenseWanFirst = fw.nicRoles('pfsense', 'active-active', false)[0] == 'untrust'
assert sonicwallLanFirst = fw.nicRoles('sonicwall', 'single', false)[0] == 'trust'
assert marketplaceSkus = fw.marketplaceSku('fortigate', 'payg', '') == 'fortinet_fg-vm_payg_2023_g2' && fw.marketplaceSku('paloalto', 'bundle2', '') == 'bundle2' && fw.marketplaceSku('sonicwall', 'byol', 'custom') == 'custom'
assert managementInterfaces = fw.managementRole('fortigate') == 'mgmt' && fw.managementRole('sonicwall') == 'trust'
assert failoverRoleIsNarrow = !contains(fw.failoverRoleActions(), '*') && contains(fw.failoverRoleActions(), 'Microsoft.Network/networkInterfaces/write')
assert fortigateHaConfig = contains(fgtConfig, 'config system ha') && contains(fgtConfig, 'set mode a-p') && contains(fgtConfig, 'set unicast-hb enable') && contains(fgtConfig, '10.145.0.133')
assert fortigateProbe = contains(fgtConfig, '8008') && contains(fgtConfig, '10.0.0.0')
