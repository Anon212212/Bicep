// Landing zone validation: the rules Terraform expressed as `validation` blocks.
//
// landingZoneErrors() returns every broken rule as a message. main.bicep turns a
// non-empty list into fail(), so a bad parameter file stops the deployment
// during template validation, before anything is created. The tests in
// tests/ call the function directly.

import { prefixLength } from 'network.bicep'

@export()
@description('True when every condition is true (lets long conditions span lines).')
func allOf(conditions bool[]) bool => empty(filter(conditions, c => !c))

@description('The characters of a string.')
func chars(s string) string[] => map(range(0, length(s)), i => substring(s, i, 1))

@description('True when every character of s appears in allowed.')
func onlyChars(s string, allowed string) bool => empty(filter(chars(s), c => !contains(allowed, c)))

@export()
@description('Lowercase letters, digits (and hyphens when allowHyphen), starting with a letter, minLength-maxLength long.')
func isName(s string, minLength int, maxLength int, allowHyphen bool) bool => allOf([
  length(s) >= minLength
  length(s) <= maxLength
  contains('abcdefghijklmnopqrstuvwxyz', take(s, 1))
  onlyChars(s, allowHyphen ? 'abcdefghijklmnopqrstuvwxyz0123456789-' : 'abcdefghijklmnopqrstuvwxyz0123456789')
])

@export()
@description('Subscription GUID shape: 8-4-4-4-12 hexadecimal characters.')
func isGuid(s string) bool => length(s) == 36 && allOf([
  substring(s, 8, 1) == '-'
  substring(s, 13, 1) == '-'
  substring(s, 18, 1) == '-'
  substring(s, 23, 1) == '-'
  onlyChars(toLower(replace(s, '-', '')), '0123456789abcdef')
])

@description('IPv4 address as a number.')
func ipToInt(ip string) int =>
  int(split(ip, '.')[0]) * 16777216 + int(split(ip, '.')[1]) * 65536 + int(split(ip, '.')[2]) * 256 + int(split(ip, '.')[3])

@export()
@description('True when two CIDRs share at least one address.')
func cidrsOverlap(a string, b string) bool => allOf([
  ipToInt(parseCidr(a).network) <= ipToInt(parseCidr(b).broadcast)
  ipToInt(parseCidr(b).network) <= ipToInt(parseCidr(a).broadcast)
])

@description('The first run of digits in a string, or an empty string.')
func firstDigits(s string) string => reduce(
  chars(s),
  { digits: '', state: 'before' },
  (acc, c) => acc.state == 'done'
    ? acc
    : contains('0123456789', c)
        ? { digits: '${acc.digits}${c}', state: 'in' }
        : (acc.state == 'in' ? { digits: acc.digits, state: 'done' } : acc)
).digits

@export()
@description('vCPU count encoded in an Azure VM size name, e.g. 4 for Standard_D4s_v5 (0 if it cannot be read).')
func vmSizeVcpus(size string) int =>
  !startsWith(size, 'Standard_') || empty(firstDigits(substring(size, 9)))
    ? 0
    : int(firstDigits(substring(size, 9)))

@export()
@description('Dotted IPv4 address, e.g. 10.0.0.4.')
func isIpv4(s string) bool => length(split(s, '.')) == 4 && empty(filter(split(s, '.'), part =>
  !(length(part) >= 1 && length(part) <= 3 && onlyChars(part, '0123456789') ? int(part) <= 255 : false)
))

@export()
@description('DNS name without a trailing dot: dot-separated labels of 1-63 lowercase letters, digits and hyphens, not starting or ending with a hyphen.')
func isDnsName(s string) bool => length(s) >= 1 && length(s) <= 253 && empty(filter(split(s, '.'), label =>
  !(length(label) >= 1 && length(label) <= 63 && onlyChars(label, 'abcdefghijklmnopqrstuvwxyz0123456789-') && !startsWith(label, '-') && !endsWith(label, '-'))
))

@description('Forwarding rules as {name, domain, targets}.')
func forwardingRules(p object) object[] => map(items(p.dnsForwardingRules), r => { name: r.key, domain: r.value.domain, targets: r.value.targets })

@description('Forwarding rules whose domain or targets are malformed.')
func badForwardingRules(p object) object[] => filter(forwardingRules(p), r =>
  !(endsWith(r.domain, '.') && isDnsName(take(r.domain, length(r.domain) - 1))) || empty(r.targets) || length(r.targets) > 6 || !empty(filter(r.targets, t => !isIpv4(t)))
)

@description('The landing-zone subscriptions that are set, keyed by role.')
func setSubscriptions(p object) object[] => filter([
  { role: 'connectivity', id: toLower(p.connectivitySubscriptionId) }
  { role: 'identity', id: toLower(p.identitySubscriptionId) }
  { role: 'shared', id: toLower(p.sharedServicesSubscriptionId) }
  { role: 'prod', id: toLower(p.productionSubscriptionId) }
  { role: 'avd', id: toLower(p.avdSubscriptionId) }
], s => !empty(s.id))

@description('Spoke entries as {name, spoke}.')
func spokeList(p object) object[] => map(items(p.spokes), s => { name: s.key, spoke: s.value })

@description('Every NSG rule of every spoke, with defaults applied.')
func spokeRules(p object) object[] => flatten(map(spokeList(p), s => map(s.spoke.?nsgRules ?? [], r => {
  spoke: s.name
  name: r.name
  priority: r.priority
  direction: r.?direction ?? 'Inbound'
  access: r.?access ?? 'Allow'
  sources: r.sourceAddressPrefixes
})))

@description('Every landing-zone network, for the overlap check.')
func allNetworks(p object) object[] => concat(
  [{ name: 'hub', cidr: p.hubAddressSpace }],
  map(spokeList(p), s => { name: 'spoke ${s.name}', cidr: s.spoke.addressSpace }),
  map(items(p.identityRegions), r => { name: 'identity ${r.key}', cidr: r.value.addressSpace })
)

@export()
@description('Every broken rule, as a message. Empty = valid. p carries the main.bicep parameters (see main.bicep for the shape).')
func landingZoneErrors(p object) string[] => filter([
  // Governance
  isName(p.orgPrefix, 2, 15, true) ? '' : 'orgPrefix must be 2-15 chars, lowercase letters, digits or hyphens, starting with a letter.'
  toLower(p.connectivitySubscriptionId) == toLower(p.deploymentSubscriptionId)
    ? ''
    : 'Deploy main.bicep to the connectivity subscription: connectivitySubscriptionId (${p.connectivitySubscriptionId}) is not the deployment subscription (${p.deploymentSubscriptionId}).'

  // Subscriptions
  isGuid(p.identitySubscriptionId) ? '' : 'identitySubscriptionId must be a subscription GUID.'
  empty(p.sharedServicesSubscriptionId) || isGuid(p.sharedServicesSubscriptionId) ? '' : 'sharedServicesSubscriptionId must be a subscription GUID.'
  empty(p.productionSubscriptionId) || isGuid(p.productionSubscriptionId) ? '' : 'productionSubscriptionId must be a subscription GUID.'
  empty(p.avdSubscriptionId) || isGuid(p.avdSubscriptionId) ? '' : 'avdSubscriptionId must be a subscription GUID.'
  toLower(p.identitySubscriptionId) != toLower(p.connectivitySubscriptionId)
    ? ''
    : 'Tier-0 identity must live in its own subscription, separate from connectivity.'
  length(setSubscriptions(p)) == length(union(map(setSubscriptions(p), s => s.id), []))
    ? ''
    : 'Each landing-zone subscription must be its own subscription: connectivity, identity, shared services, production and AVD must all differ.'
  !empty(p.sharedServicesSubscriptionId) || empty(filter(spokeList(p), s => (s.spoke.?subscription ?? 'connectivity') == 'shared'))
    ? ''
    : 'A spoke uses subscription "shared": set sharedServicesSubscriptionId.'
  !empty(p.productionSubscriptionId) || empty(filter(spokeList(p), s => (s.spoke.?subscription ?? 'connectivity') == 'prod'))
    ? ''
    : 'A spoke uses subscription "prod": set productionSubscriptionId.'
  !empty(p.avdSubscriptionId) || empty(filter(spokeList(p), s => (s.spoke.?subscription ?? 'connectivity') == 'avd'))
    ? ''
    : 'A spoke uses subscription "avd": set avdSubscriptionId.'

  // Addressing
  prefixLength(p.hubAddressSpace) <= 24 ? '' : 'hubAddressSpace must be /24 or larger (AzureBastionSubnet needs at least /27).'
  empty(filter(spokeList(p), s => !isName(s.name, 2, 16, false)))
    ? ''
    : 'Spoke names must be 2-16 lowercase letters/digits, starting with a letter: ${join(map(filter(spokeList(p), s => !isName(s.name, 2, 16, false)), s => s.name), ', ')}.'
  join(flatten(map(range(0, length(allNetworks(p))), i => map(
    filter(range(i + 1, length(allNetworks(p)) - i - 1), j => cidrsOverlap(allNetworks(p)[i].cidr, allNetworks(p)[j].cidr)),
    j => 'Address spaces overlap: ${allNetworks(p)[i].name} (${allNetworks(p)[i].cidr}) and ${allNetworks(p)[j].name} (${allNetworks(p)[j].cidr}).'
  ))), ' ')

  // Spoke NSG rules
  length(spokeRules(p)) == length(union(map(spokeRules(p), r => '${r.spoke}/${r.direction}/${r.priority}'), []))
    ? ''
    : 'NSG rule priorities must be unique per direction within a spoke.'
  empty(filter(spokeRules(p), r => r.direction == 'Inbound' && r.access == 'Allow' && !empty(intersection(r.sources, ['*', '0.0.0.0/0', 'Internet', 'Any']))))
    ? ''
    : '[Security] Spoke NSG rules must not allow inbound traffic from the Internet: ${join(map(filter(spokeRules(p), r => r.direction == 'Inbound' && r.access == 'Allow' && !empty(intersection(r.sources, ['*', '0.0.0.0/0', 'Internet', 'Any']))), r => '${r.spoke}/${r.name}'), ', ')}.'

  // Identity
  length(items(p.identityRegions)) >= 2 && length(union(map(items(p.identityRegions), r => r.value.location), [])) == length(items(p.identityRegions))
    ? ''
    : 'Identity needs at least two identityRegions in different Azure regions for regional redundancy.'
  empty(filter(items(p.identityRegions), r => length(r.value.?dcZones ?? ['1', '2']) < 2 || length(union(r.value.?dcZones ?? ['1', '2'], [])) != length(r.value.?dcZones ?? ['1', '2'])))
    ? ''
    : 'Each identity region needs at least two DCs in distinct zones (dcZones).'
  !contains(['administrator', 'admin', 'user', 'guest', 'root'], toLower(p.dcAdminUsername)) ? '' : 'dcAdminUsername cannot be a reserved Windows name.'

  // Firewall
  length(p.nvaZones) >= 2 && length(union(p.nvaZones, [])) == length(p.nvaZones) ? '' : 'nvaZones needs at least two distinct zones for an HA firewall pair.'
  p.nvaVendor != 'linux' || p.nvaHaMode == 'active-active' ? '' : 'The built-in Linux NVA runs active-active behind the internal load balancer only.'
  !(p.nvaVendor == 'pfsense' && p.nvaHaMode == 'active-standby')
    ? ''
    : 'pfSense active-standby needs CARP multicast, which Azure doesn\'t carry. Use active-active or single.'
  p.nvaVendor == 'linux' || empty(p.nvaLicenseType) || contains(objectKeys({
    fortigate: { byol: 0, payg: 0 }
    paloalto: { byol: 0, bundle1: 0, bundle2: 0, bundle3: 0 }
    sonicwall: { byol: 0, payg: 0 }
    pfsense: { byol: 0, payg: 0 }
  }[p.nvaVendor]), p.nvaLicenseType)
    ? ''
    : 'nvaLicenseType ${p.nvaLicenseType} is not offered for ${p.nvaVendor}. FortiGate/SonicWall: byol|payg · Palo Alto: byol|bundle1|bundle2|bundle3 · pfSense: payg|byol.'
  p.nvaVendor == 'linux' || vmSizeVcpus(p.nvaSize) >= 4
    ? ''
    : 'Third-party firewall NVAs need at least 4 vCPUs (e.g. Standard_D4s_v5 or Standard_F4s_v2) for accelerated networking.'
  !contains(['admin', 'root', 'administrator'], toLower(p.nvaAdminUsername))
    ? ''
    : 'nvaAdminUsername can\'t be admin, root or administrator (Marketplace firewall images reject them).'
  p.nvaVipNodeIndex >= 0 && p.nvaVipNodeIndex < 2 ? '' : 'nvaVipNodeIndex must be 0 or 1.'

  // DNS
  p.enableDnsResolver || (empty(p.adDomainName) && empty(p.dnsForwardingRules))
    ? ''
    : 'adDomainName and dnsForwardingRules need the DNS Private Resolver (enableDnsResolver = true).'
  empty(p.adDomainName) || (isDnsName(p.adDomainName) && contains(p.adDomainName, '.'))
    ? ''
    : 'adDomainName must be a DNS domain such as corp.contoso.com (lowercase, no trailing dot).'
  empty(filter(objectKeys(p.dnsForwardingRules), n => !isName(n, 1, 80, true)))
    ? ''
    : 'DNS forwarding rule names must be 1-80 lowercase letters, digits or hyphens, starting with a letter: ${join(filter(objectKeys(p.dnsForwardingRules), n => !isName(n, 1, 80, true)), ', ')}.'
  empty(p.adDomainName) || !contains(objectKeys(p.dnsForwardingRules), 'ad-domain')
    ? ''
    : 'The DNS forwarding rule name ad-domain is reserved for adDomainName.'
  empty(badForwardingRules(p))
    ? ''
    : 'Each DNS forwarding rule needs a domain ending in a dot (corp.contoso.com.) and 1-6 IPv4 targets: ${join(map(badForwardingRules(p), r => r.name), ', ')}.'
  length(union(map(forwardingRules(p), r => r.domain), empty(p.adDomainName) ? [] : ['${p.adDomainName}.'])) == length(forwardingRules(p)) + (empty(p.adDomainName) ? 0 : 1)
    ? ''
    : 'Each domain can have only one DNS forwarding rule (adDomainName already forwards ${p.adDomainName}.).'
  empty(filter(p.privateDnsZones, z => !isDnsName(z))) && length(union(p.privateDnsZones, [])) == length(p.privateDnsZones)
    ? ''
    : 'privateDnsZones must be unique DNS names such as privatelink.vaultcore.azure.net.'

  // Cost
  p.monthlyBudgetAmount <= 0 || empty(p.alertEmailAddresses) || (length(p.budgetStartDate) == 10 && endsWith(p.budgetStartDate, '-01'))
    ? ''
    : 'budgetStartDate must be the first day of a month (YYYY-MM-01) when a budget is set.'
], m => !empty(m))

@export()
@description('Every broken rule of a client firewall deployment (modules/nva-firewall). p: vendor, haMode, licenseType (resolved), supportsActiveStandby, skus (vendor licence → SKU), addressSpace, vmSize, adminUsername, mgmtSourceCidrs, displayName.')
func clientFirewallErrors(p object) string[] => filter([
  p.supportsActiveStandby || p.haMode != 'active-standby'
    ? ''
    : '${p.displayName} active-standby relies on CARP, which needs multicast: Azure VNets don\'t carry multicast. Use active-active (standalone instances behind the internal/external Standard LBs with outbound SNAT) or single.'
  contains(objectKeys(p.skus), p.licenseType) ? '' : '${p.licenseType} is not a licence type for ${p.vendor}: ${join(objectKeys(p.skus), ', ')}.'
  prefixLength(p.addressSpace) <= 24 ? '' : 'addressSpace must be /24 or larger.'
  vmSizeVcpus(p.vmSize) >= 4
    ? ''
    : 'Firewall VMs need at least 4 vCPUs (e.g. Standard_D4s_v5 or Standard_F4s_v2) for accelerated networking on several NICs.'
  !contains(['admin', 'root', 'administrator'], toLower(p.adminUsername))
    ? ''
    : 'adminUsername can\'t be admin, root or administrator (Marketplace firewall images reject them).'
  empty(intersection(p.mgmtSourceCidrs, ['0.0.0.0/0', '*', 'Internet', 'Any']))
    ? ''
    : 'mgmtSourceCidrs must not open the management interfaces to the Internet: list your admin networks.'
], e => !empty(e))
