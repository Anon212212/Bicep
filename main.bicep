// Azure landing zone: hub & spoke with a highly available firewall, tier-0
// identity in its own subscription and workloads in their own subscriptions,
// with Well-Architected, NIS2 and DORA guardrails in code.
//
// Deploy to the CONNECTIVITY subscription at subscription scope. The template
// reaches the identity, shared-services, production and AVD subscriptions
// through module scopes, so the deploying identity needs Owner (or
// Contributor + User Access Administrator) on all five.
//
//   az deployment sub create --location <region> \
//     --template-file main.bicep --parameters environments/production.bicepparam
//
// Run scripts/pre-deploy.sh first: it creates the Key Vaults and seeds the
// generated admin passwords this template reads.

targetScope = 'subscription'

import { spoke, identityRegion, nvaVendor as nvaVendorType, haMode, paloAltoBootstrap, dnsForwardingRule } from 'lib/types.bicep'
import { region, platformNames, nvaVmName, nvaAdminSecretName } from 'lib/naming.bicep'
import * as naming from 'lib/naming.bicep'
import { hostIp, identityPlan, hubSubnets, nvaCount, nvaFrontendIp, nvaNextHopIp, nvaProbePort, linuxNvaIps, hubFirewallInstances, dnsResolverInboundIp } from 'lib/network.bicep'
import { vendorProfile } from 'lib/firewall.bicep'
import { landingZoneErrors } from 'lib/validation.bicep'

// ── General / governance ────────────────────────────────────────────────────

@description('Short org/workload prefix used in every resource name, e.g. contoso. 2-15 lowercase letters, digits or hyphens.')
@minLength(2)
@maxLength(15)
param orgPrefix string

@description('Environment name, used in resource names and the mandatory environment tag.')
@allowed(['prod', 'nonprod', 'uat', 'test', 'dev', 'sandbox'])
param environment string = 'prod'

@description('Azure region for the hub and the platform services. Must support Availability Zones.')
param location string = 'northeurope'

@description('[Cost/OpEx] Accountable owner (team or email). Applied as the mandatory owner tag.')
@minLength(1)
param owner string

@description('[Cost] Cost center for chargeback. Applied as the mandatory cost-center tag.')
@minLength(1)
param costCenter string

@description('Additional tags merged onto every taggable resource.')
param tags object = {}

// ── Subscriptions ───────────────────────────────────────────────────────────

@description('Connectivity subscription: hub, firewall, Bastion, platform monitoring. Must be the subscription this template is deployed to.')
param connectivitySubscriptionId string

@description('[Security] Dedicated tier-0 subscription for domain controllers, their vaults, Key Vault and Log Analytics.')
param identitySubscriptionId string

@description('[Security] Landing-zone subscription for spokes with subscription = shared. Required when a spoke uses it.')
param sharedServicesSubscriptionId string = ''

@description('[Security] Landing-zone subscription for spokes with subscription = prod. Required when a spoke uses it.')
param productionSubscriptionId string = ''

@description('[Security] Landing-zone subscription for Azure Virtual Desktop spokes (subscription = avd). Required when a spoke uses it.')
param avdSubscriptionId string = ''

// ── Addressing ──────────────────────────────────────────────────────────────

@description('Hub VNet CIDR, /24 or larger. Split into equal subnets (firewall external, firewall internal, mgmt, Bastion, HA sync); firewall IPs and the next hop are derived from it.')
param hubAddressSpace string = '10.145.0.0/24'

@description('Workload spokes, keyed by a short name used in resource names (2-16 lowercase letters/digits). Each gets a resource group, VNet, NSG, route table to the firewall and hub peering in the subscription it names.')
param spokes { *: spoke } = {
  shared: { addressSpace: '10.145.1.0/24', subscription: 'shared', subnetName: 'snet-shared-app' }
  prod: { addressSpace: '10.145.2.0/24', subscription: 'prod', subnetName: 'snet-prod-app' }
  avd: { addressSpace: '10.145.3.0/24', subscription: 'avd', subnetName: 'snet-avd-sessionhosts' }
}

// ── Identity (tier-0) ───────────────────────────────────────────────────────

@description('[Reliability] Identity deployments, one per region (at least two, in different regions). Each gets its own VNet, one DC per zone and a Recovery Services vault.')
param identityRegions { *: identityRegion } = {
  primary: { location: 'northeurope', addressSpace: '10.145.4.0/24' }
  secondary: { location: 'westeurope', addressSpace: '10.146.4.0/24' }
}

@description('Domain controller VM size (Trusted Launch and accelerated networking capable).')
param dcSize string = 'Standard_D2s_v5'

@description('Local admin on the DC build. The generated password is in the tier-0 Key Vault.')
param dcAdminUsername string = 'dcadmin'

@description('WindowsServer Gen2 image SKU for the DCs.')
param dcImageSku string = '2025-datacenter-azure-edition'

@description('Size of the NTDS/SYSVOL data disk.')
param dcDataDiskSizeGb int = 64

@description('[Cost] Azure Hybrid Benefit for the DCs (needs eligible Windows Server licences).')
param dcHybridBenefit bool = false

@description('[Security] Extra networks allowed to RDP to DCs, e.g. a PAW subnet.')
param identityAdminSourceCidrs string[] = []

@description('[Security] Allow RDP to DCs from the shared hub Bastion. Disable when tier-0 admins use dedicated PAWs.')
param identityAllowHubBastion bool = true

@description('DNS servers for the identity VNets. [] for the build, then the DC IPs (output identityDcIps) after promotion.')
param identityDnsServers string[] = []

@description('[Security] Public IPs/CIDRs (e.g. the deployment agent) allowed to the tier-0 Key Vault. Empty = public access allowed (RBAC still required).')
param identityKeyVaultAllowedIps string[] = []

@description('[Reliability] Recovery Services vault redundancy. ZoneRedundant protects against zone loss (each region has its own vault for regional loss); GeoRedundant adds Cross Region Restore.')
@allowed(['ZoneRedundant', 'GeoRedundant'])
param identityBackupStorageMode string = 'ZoneRedundant'

// ── Reliability ─────────────────────────────────────────────────────────────

@description('[Reliability] Zones for zone-redundant resources (ILB frontend, Bastion and its public IP). [] only in regions without zones.')
param zones string[] = ['1', '2', '3']

@description('[Reliability/Perf] Firewall zones. Active-active deploys one firewall per entry: add zones to scale out.')
param nvaZones string[] = ['1', '2']

@description('[Reliability] CanNotDelete locks on the hub VNet, Log Analytics, Key Vaults, DCs and vaults. Disable before a deliberate teardown.')
param enableResourceLocks bool = true

// ── Firewall ────────────────────────────────────────────────────────────────

@description('Hub firewall: linux (built-in Ubuntu router/SNAT) | fortigate | paloalto | sonicwall | pfsense.')
param nvaVendor nvaVendorType = 'linux'

@description('single | active-standby (Azure API failover, no LB) | active-active (internal LB, HA Ports). The built-in Linux NVA is active-active only; pfSense has no active-standby.')
param nvaHaMode haMode = 'active-active'

@description('Third-party firewalls: empty = vendor default (byol; payg for pfSense). FortiGate/SonicWall byol|payg · Palo Alto byol|bundle1|bundle2|bundle3 · pfSense payg|byol.')
param nvaLicenseType string = ''

@description('Third-party firewalls: scripts/pre-deploy.sh accepts the image\'s Marketplace terms in the connectivity subscription.')
param nvaAcceptMarketplaceTerms bool = false

@description('Third-party firewalls: override the Marketplace offer.')
param nvaMarketplaceOffer string = ''

@description('Third-party firewalls: override the Marketplace SKU/plan.')
param nvaMarketplaceSku string = ''

@description('Third-party firewalls, active-standby: the node that holds the floating VIPs. scripts/pre-deploy.sh sets it from Azure, so a redeployment after a failover never moves them back.')
param nvaVipNodeIndex int = 0

@description('FortiGate BYOL: name of a secret in the connectivity Key Vault holding the FortiFlex tokens, comma-separated, one per firewall. Empty = no token.')
param nvaFortigateLicenseTokensSecretName string = ''

@description('FortiGate: networks routed out of port2 (trust). Part of the day-0 config, which Azure fixes at VM creation: keep it a stable summary rather than a list of spokes.')
param nvaFortigateInternalCidrs string[] = ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16']

@description('Palo Alto: bootstrap Azure Files share. Its access key is read from the connectivity Key Vault secret named by nvaPaloAltoBootstrapAccessKeySecretName.')
param nvaPaloAltoBootstrap paloAltoBootstrap?

@description('Palo Alto: name of the connectivity Key Vault secret holding the bootstrap share access key.')
param nvaPaloAltoBootstrapAccessKeySecretName string = ''

@description('Palo Alto: swap the management and untrust interfaces (untrust becomes the primary NIC).')
param nvaPaloAltoMgmtInterfaceSwap bool = false

@description('SonicWall / pfSense: optional custom data for the image.')
param nvaCustomData string = ''

// ── Security ────────────────────────────────────────────────────────────────

@description('Admin username for the firewalls.')
param nvaAdminUsername string = 'nvaadmin'

@description('SSH public key for the firewall admin account.')
@minLength(1)
param nvaAdminSshPublicKey string

@description('Additional CIDRs allowed to SSH to the firewalls. The Bastion and mgmt subnets are always allowed.')
param nvaMgmtSourceCidrs string[] = []

@description('[Security] Encrypt temp disks and caches on the host (firewalls and DCs). Requires the Microsoft.Compute/EncryptionAtHost feature on the subscriptions.')
param nvaEncryptionAtHost bool = false

@description('[Security] Existing DDoS Network Protection plan to attach to every VNet. Empty = DDoS Infrastructure Protection only (cost trade-off).')
param ddosProtectionPlanId string = ''

@description('Azure Bastion SKU. Standard adds native-client SSH/RDP, IP-based connect and scale units.')
@allowed(['Basic', 'Standard', 'Premium'])
param bastionSku string = 'Standard'

@description('false only for what-if previews (the pull-request pipeline): passes placeholder passwords instead of reading Key Vault, so the read-only identity never touches secrets. A real deployment with false cannot create VMs.')
param useKeyVaultSecrets bool = true

// ── DNS ─────────────────────────────────────────────────────────────────────

@description('Azure DNS Private Resolver in the hub. Spokes use its inbound endpoint (output dnsResolverInboundIp) as their DNS server.')
param enableDnsResolver bool = true

@description('Active Directory domain, e.g. corp.contoso.com. The resolver forwards it to every DC (rule ad-domain). Empty until the forest exists.')
param adDomainName string = ''

@description('More conditional forwarding rules by name, e.g. { onprem: { domain: \'corp.example.com.\', targets: [\'192.168.10.4\'] } }. Targets outside Azure need a route there (VPN or ExpressRoute).')
param dnsForwardingRules { *: dnsForwardingRule } = {}

@description('Private DNS zones for private endpoints, linked to the hub. Built from az.environment() so they suit every Azure cloud.')
param privateDnsZones string[] = [
  'privatelink.blob.${az.environment().suffixes.storage}'
  'privatelink.file.${az.environment().suffixes.storage}'
  'privatelink.queue.${az.environment().suffixes.storage}'
  'privatelink.table.${az.environment().suffixes.storage}'
  'privatelink.dfs.${az.environment().suffixes.storage}'
  'privatelink.vaultcore.azure.net'
  'privatelink${az.environment().suffixes.sqlServerHostname}'
  'privatelink.azurewebsites.net'
  'privatelink${az.environment().suffixes.acrLoginServer}'
  'privatelink.monitor.azure.com'
  'privatelink.oms.opinsights.azure.com'
  'privatelink.ods.opinsights.azure.com'
  'privatelink.agentsvc.azure-automation.net'
]

// ── Operational excellence ──────────────────────────────────────────────────

param logAnalyticsSku string = 'PerGB2018'

@description('Log Analytics interactive retention in days. The tier-0 workspace keeps at least 365.')
@minValue(30)
@maxValue(730)
param logRetentionDays int = 90

@description('[Cost] Daily ingestion cap for Log Analytics in GB. -1 = unlimited.')
param logDailyQuotaGb int = -1

@description('[Security/OpEx] VNet flow logs + Traffic Analytics for the hub, every spoke and every identity VNet. Needs Network Watcher in each subscription and region.')
param enableFlowLogs bool = true

@description('Days to keep raw flow logs in storage.')
param flowLogRetentionDays int = 30

@description('Network Watcher of the hub region. Empty = the one Azure creates (NetworkWatcher_<location>).')
param networkWatcherName string = ''

@description('Resource group of the Network Watchers.')
param networkWatcherResourceGroup string = 'NetworkWatcherRG'

@description('[OpEx] Recipients for platform alerts and budget notifications. Empty = alerts fire in the portal only and no budget is created.')
param alertEmailAddresses string[] = []

// ── Cost ────────────────────────────────────────────────────────────────────

@description('[Cost] Monthly budget (billing currency) across the connectivity and management resource groups. 0 disables. Needs alertEmailAddresses and budgetStartDate.')
param monthlyBudgetAmount int = 0

@description('[Cost] First day of the budget\'s first month, YYYY-MM-01.')
param budgetStartDate string = ''

@description('NAT Gateway on the firewall external subnet for deterministic Internet egress (default outbound access is retired).')
param enableNatGateway bool = true

// ── Performance ─────────────────────────────────────────────────────────────

@description('[Perf/Cost] Firewall VM size: 2+ NICs and accelerated networking. Third-party firewalls need >= 4 vCPUs (e.g. Standard_D4s_v5).')
param nvaSize string = 'Standard_D2s_v5'

@description('[Perf] Average firewall CPU % that raises a scale-up/out alert.')
param nvaCpuAlertThreshold int = 75

// ════════════════════════════════════════════════════════════════════════════
// Validation: every broken rule stops the deployment before anything is created.
// ════════════════════════════════════════════════════════════════════════════

var validationErrors = landingZoneErrors({
  orgPrefix: orgPrefix
  connectivitySubscriptionId: connectivitySubscriptionId
  deploymentSubscriptionId: subscription().subscriptionId
  identitySubscriptionId: identitySubscriptionId
  sharedServicesSubscriptionId: sharedServicesSubscriptionId
  productionSubscriptionId: productionSubscriptionId
  avdSubscriptionId: avdSubscriptionId
  spokes: spokes
  hubAddressSpace: hubAddressSpace
  identityRegions: identityRegions
  dcAdminUsername: dcAdminUsername
  nvaZones: nvaZones
  nvaVendor: nvaVendor
  nvaHaMode: nvaHaMode
  nvaLicenseType: nvaLicenseType
  nvaSize: nvaSize
  nvaAdminUsername: nvaAdminUsername
  nvaVipNodeIndex: nvaVipNodeIndex
  monthlyBudgetAmount: monthlyBudgetAmount
  alertEmailAddresses: alertEmailAddresses
  budgetStartDate: budgetStartDate
  enableDnsResolver: enableDnsResolver
  adDomainName: adDomainName
  dnsForwardingRules: dnsForwardingRules
  privateDnsZones: privateDnsZones
})

var validated = empty(validationErrors) ? true : fail('Invalid landing zone parameters: ${join(validationErrors, ' | ')}')

// ════════════════════════════════════════════════════════════════════════════
// Derived values
// ════════════════════════════════════════════════════════════════════════════

var names = platformNames(orgPrefix, environment, location, connectivitySubscriptionId, identitySubscriptionId)
var regionInfo = region(location)

// Mandatory tags for cost allocation and ownership. Every resource evaluates
// them, so validation runs before anything is deployed.
var commonTags = union(tags, validated ? {
  environment: environment
  owner: owner
  'cost-center': costCenter
  workload: 'landing-zone'
  'managed-by': 'bicep'
} : {})
var identityTags = union(commonTags, { tier: '0', workload: 'identity' })

var subnets = hubSubnets(hubAddressSpace)
var nvaLinux = nvaVendor == 'linux'
var count = nvaCount(nvaHaMode, nvaZones)
var nvaNames = map(range(0, count), i => nvaVmName(orgPrefix, environment, location, i))
var activeActive = nvaHaMode == 'active-active'
var vendorActiveStandby = !nvaLinux && nvaHaMode == 'active-standby'
var nextHopIp = nvaNextHopIp(hubAddressSpace, nvaHaMode)
var watcherName = empty(networkWatcherName) ? 'NetworkWatcher_${location}' : networkWatcherName

var spokeSubscriptionIds = {
  connectivity: connectivitySubscriptionId
  shared: sharedServicesSubscriptionId
  prod: productionSubscriptionId
  avd: avdSubscriptionId
}
var spokeLandingZoneTag = {
  connectivity: 'connectivity'
  shared: 'shared-services'
  prod: 'production'
  avd: 'avd'
}
var spokeList = map(items(spokes), s => {
  name: s.key
  addressSpace: s.value.addressSpace
  subscription: s.value.?subscription ?? 'connectivity'
  subnetName: s.value.?subnetName ?? 'snet-${s.key}'
  nsgRules: s.value.?nsgRules ?? []
})
var identityList = map(items(identityRegions), r => {
  key: r.key
  location: r.value.location
  addressSpace: r.value.addressSpace
  dcZones: r.value.?dcZones ?? ['1', '2']
  nextHopIp: r.value.?nextHopIp ?? nextHopIp
  resourceGroup: naming.identityRegionNames(orgPrefix, environment, r.value.location, identitySubscriptionId, 0).rgIdentity
  vnet: naming.identityRegionNames(orgPrefix, environment, r.value.location, identitySubscriptionId, 0).vnet
})

// Everything the firewalls must route back through their internal NIC.
var returnPrefixes = concat(map(spokeList, s => s.addressSpace), map(identityList, r => r.addressSpace))

// All landing-zone networks that may talk to AD DS.
var adClientCidrs = union([hubAddressSpace], map(spokeList, s => s.addressSpace), map(identityList, r => r.addressSpace))
var identityAdminCidrs = concat(identityAllowHubBastion ? [subnets.bastion] : [], identityAdminSourceCidrs)

// DNS: spokes ask the resolver; the resolver forwards the AD domain to every DC.
var dnsInboundIp = dnsResolverInboundIp(hubAddressSpace)
var allDcIps = flatten(map(identityList, r => identityPlan(r.addressSpace, length(r.dcZones)).dcIps))
var resolverRules = union(
  empty(adDomainName) ? {} : { 'ad-domain': { domain: '${adDomainName}.', targets: take(allDcIps, 6) } },
  dnsForwardingRules
)

// Full mesh between identity VNets for direct DC-to-DC replication (survives a firewall outage).
var identityPeerings = flatten(map(identityList, src => map(filter(identityList, dst => dst.key != src.key), dst => {
  src: src
  dst: dst
})))

// ════════════════════════════════════════════════════════════════════════════
// Connectivity subscription
// ════════════════════════════════════════════════════════════════════════════

resource rgConnectivity 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: names.rgConnectivity
  location: location
  tags: commonTags
}

resource rgManagement 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: names.rgManagement
  location: location
  tags: commonTags
}

module management 'modules/management/main.bicep' = {
  name: 'lz-management'
  scope: rgManagement
  params: {
    location: location
    tags: commonTags
    names: names
    logAnalyticsSku: logAnalyticsSku
    logRetentionDays: logRetentionDays
    logDailyQuotaGb: logDailyQuotaGb
    enableFlowLogs: enableFlowLogs
    alertEmailAddresses: alertEmailAddresses
    enableResourceLocks: enableResourceLocks
  }
}

module hubNetwork 'modules/hub/network.bicep' = {
  name: 'lz-hub-network'
  scope: rgConnectivity
  params: {
    location: location
    tags: commonTags
    names: names
    hubAddressSpace: hubAddressSpace
    nvaProbePort: nvaProbePort(nvaVendor)
    nvaMgmtSourceCidrs: nvaMgmtSourceCidrs
    enableHaSyncSubnet: vendorActiveStandby
    enableNatGateway: enableNatGateway
    enableDnsResolver: enableDnsResolver
    ddosProtectionPlanId: ddosProtectionPlanId
    enableResourceLocks: enableResourceLocks
    logAnalyticsWorkspaceId: management.outputs.logAnalyticsWorkspaceId
  }
}

// ── DNS ─────────────────────────────────────────────────────────────────────

module dnsResolver 'modules/hub/dns.bicep' = if (enableDnsResolver) {
  name: 'lz-dns-resolver'
  scope: rgConnectivity
  params: {
    location: location
    tags: commonTags
    names: names
    hubVnetId: hubNetwork.outputs.vnetId
    inboundSubnetId: hubNetwork.outputs.subnetIds.dnsInbound
    outboundSubnetId: hubNetwork.outputs.subnetIds.dnsOutbound
    inboundIp: dnsInboundIp
    forwardingRules: resolverRules
    enableResourceLocks: enableResourceLocks
  }
}

resource rgDns 'Microsoft.Resources/resourceGroups@2024-03-01' = if (!empty(privateDnsZones)) {
  name: names.rgDns
  location: location
  tags: commonTags
}

module privateDns 'modules/shared/private-dns-zones.bicep' = if (!empty(privateDnsZones)) {
  name: 'lz-private-dns'
  scope: rgDns
  params: {
    tags: commonTags
    zones: privateDnsZones
    hubVnetId: hubNetwork.outputs.vnetId
    enableResourceLocks: enableResourceLocks
  }
}

module bastion 'modules/hub/bastion.bicep' = {
  name: 'lz-bastion'
  scope: rgConnectivity
  params: {
    location: location
    tags: commonTags
    names: names
    sku: bastionSku
    zones: zones
    bastionSubnetId: hubNetwork.outputs.subnetIds.bastion
    ddosProtectionPlanId: ddosProtectionPlanId
    logAnalyticsWorkspaceId: management.outputs.logAnalyticsWorkspaceId
  }
}

module hubFlowLog 'modules/shared/flow-log.bicep' = if (enableFlowLogs) {
  name: 'lz-hub-flowlog'
  scope: resourceGroup(networkWatcherResourceGroup)
  params: {
    location: location
    tags: commonTags
    name: 'fl-${orgPrefix}-hub-${names.suffix}'
    networkWatcherName: watcherName
    targetVnetId: hubNetwork.outputs.vnetId
    storageAccountId: management.outputs.flowLogStorageId
    retentionDays: flowLogRetentionDays
    logAnalyticsWorkspaceId: management.outputs.logAnalyticsWorkspaceId
    logAnalyticsCustomerId: management.outputs.logAnalyticsCustomerId
    logAnalyticsLocation: location
  }
}

// ── Firewall ────────────────────────────────────────────────────────────────

module ilb 'modules/hub/ilb.bicep' = if (activeActive) {
  name: 'lz-ilb'
  scope: rgConnectivity
  params: {
    location: location
    tags: commonTags
    name: names.ilb
    internalSubnetId: hubNetwork.outputs.subnetIds.nvaInternal
    frontendIp: nvaFrontendIp(hubAddressSpace)
    probePort: nvaProbePort(nvaVendor)
    zones: zones
    logAnalyticsWorkspaceId: management.outputs.logAnalyticsWorkspaceId
  }
}

module nvaLinuxVms 'modules/hub/nva-linux.bicep' = if (nvaLinux) {
  name: 'lz-nva-linux'
  scope: rgConnectivity
  params: {
    location: location
    tags: commonTags
    vmNames: nvaNames
    zones: nvaZones
    ips: linuxNvaIps(hubAddressSpace, count)
    externalSubnetId: hubNetwork.outputs.subnetIds.nvaExternal
    internalSubnetId: hubNetwork.outputs.subnetIds.nvaInternal
    nsgId: hubNetwork.outputs.nsgNvaId
    backendPoolId: ilb!.outputs.backendPoolId
    internalGateway: hostIp(subnets.nvaInternal, 1)
    returnPrefixes: returnPrefixes
    vmSize: nvaSize
    adminUsername: nvaAdminUsername
    adminSshPublicKey: nvaAdminSshPublicKey
    encryptionAtHost: nvaEncryptionAtHost
    dataCollectionRuleId: management.outputs.dcrNvaId
  }
}

// Vendor admin password: generated by scripts/pre-deploy.sh, kept in this vault.
module nvaKeyVault 'modules/shared/key-vault.bicep' = if (!nvaLinux) {
  name: 'lz-nva-key-vault'
  scope: rgManagement
  params: {
    location: location
    tags: commonTags
    name: names.nvaKeyVault
    sku: 'standard'
    logAnalyticsWorkspaceId: management.outputs.logAnalyticsWorkspaceId
    enableResourceLock: enableResourceLocks
    lockNotes: 'Firewall admin password.'
  }
}

resource nvaKeyVaultRef 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: names.nvaKeyVault
  scope: rgManagement
}

module nvaFailover 'modules/firewall/failover-identity.bicep' = if (vendorActiveStandby) {
  name: 'lz-nva-failover-identity'
  scope: rgConnectivity
  params: {
    location: location
    tags: commonTags
    identityName: names.nvaFailoverIdentity
    roleName: '${orgPrefix}-${environment} NVA HA failover'
    roleDescription: 'Lets the hub firewall pair move the floating trust VIP between NICs and update UDRs on failover.'
  }
}

module nvaAppliance 'modules/firewall/appliance.bicep' = if (!nvaLinux) {
  name: 'lz-nva-${nvaVendor}'
  scope: rgConnectivity
  params: {
    location: location
    tags: commonTags
    vendor: any(nvaVendor) // only deployed for third-party vendors
    haMode: nvaHaMode
    namePrefix: names.nvaNamePrefix
    network: {
      subnetIds: {
        untrust: hubNetwork.outputs.subnetIds.nvaExternal
        trust: hubNetwork.outputs.subnetIds.nvaInternal
        mgmt: hubNetwork.outputs.subnetIds.mgmt
        hasync: vendorActiveStandby ? hubNetwork.outputs.subnetIds.hasync : null
      }
      subnetPrefixes: {
        untrust: subnets.nvaExternal
        trust: subnets.nvaInternal
        mgmt: subnets.mgmt
        hasync: subnets.hasync
      }
      gateways: {
        untrust: hostIp(subnets.nvaExternal, 1)
        trust: hostIp(subnets.nvaInternal, 1)
        mgmt: hostIp(subnets.mgmt, 1)
        hasync: hostIp(subnets.hasync, 1)
      }
      instances: hubFirewallInstances(hubAddressSpace, nvaNames, nvaZones)
      cluster: vendorActiveStandby
        ? {
            trustVip: nvaFrontendIp(hubAddressSpace)
            untrustVip: hostIp(subnets.nvaExternal, 4)
            publicIpName: '' // egress uses the NAT Gateway
            vipIpConfigName: 'ipconfig-vip'
            managedIdentityId: nvaFailover!.outputs.id
          }
        : null
      internalBackendPoolId: activeActive ? ilb!.outputs.backendPoolId : null
      // Only the trust NICs join a pool: the hub has no external LB.
      lbJoin: { trust: activeActive, untrust: false }
    }
    vmSize: nvaSize
    adminUsername: nvaAdminUsername
    adminPassword: useKeyVaultSecrets ? nvaKeyVaultRef.getSecret(nvaAdminSecretName(nvaVendor)) : 'what-if-only'
    adminSshPublicKey: nvaAdminSshPublicKey
    licenseType: nvaLicenseType
    marketplaceOffer: nvaMarketplaceOffer
    marketplaceSku: nvaMarketplaceSku
    vipNodeIndex: nvaVipNodeIndex
    fortigateLicenseTokens: useKeyVaultSecrets && !empty(nvaFortigateLicenseTokensSecretName)
      ? nvaKeyVaultRef.getSecret(nvaFortigateLicenseTokensSecretName)
      : ''
    fortigateInternalCidrs: nvaFortigateInternalCidrs
    paloAltoMgmtInterfaceSwap: nvaPaloAltoMgmtInterfaceSwap
    paloAltoBootstrap: nvaPaloAltoBootstrap
    paloAltoBootstrapAccessKey: useKeyVaultSecrets && !empty(nvaPaloAltoBootstrapAccessKeySecretName)
      ? nvaKeyVaultRef.getSecret(nvaPaloAltoBootstrapAccessKeySecretName)
      : ''
    customData: nvaCustomData
  }
  dependsOn: [nvaKeyVault]
}

var nvaVmIds = map(nvaNames, n => resourceId(connectivitySubscriptionId, rgConnectivity.name, 'Microsoft.Compute/virtualMachines', n))

// ── Workload spokes (each in the subscription it names) ────────────────────

module spokeDeployments 'modules/spoke/main.bicep' = [
  for s in spokeList: {
    name: 'lz-spoke-${s.name}-${names.suffix}'
    scope: subscription(spokeSubscriptionIds[s.subscription])
    params: {
      name: s.name
      orgPrefix: orgPrefix
      environment: environment
      location: location
      tags: union(commonTags, { 'landing-zone': spokeLandingZoneTag[s.subscription], spoke: s.name })
      addressSpace: s.addressSpace
      subnetName: s.subnetName
      nsgRules: s.nsgRules
      hubVnetId: hubNetwork.outputs.vnetId
      nextHopIp: nextHopIp
      bastionSubnetCidr: subnets.bastion
      ddosProtectionPlanId: ddosProtectionPlanId
      dnsServers: enableDnsResolver ? [dnsInboundIp] : []
      logAnalyticsWorkspaceId: management.outputs.logAnalyticsWorkspaceId
      logAnalyticsCustomerId: management.outputs.logAnalyticsCustomerId
      logAnalyticsLocation: location
      enableFlowLogs: enableFlowLogs
      flowLogStorageAccountId: management.outputs.flowLogStorageId
      flowLogRetentionDays: flowLogRetentionDays
      networkWatcherResourceGroup: networkWatcherResourceGroup
      networkWatcherName: 'NetworkWatcher_${location}'
    }
  }
]

// Hub → spoke peerings (connectivity side).
module hubToSpoke 'modules/shared/peering.bicep' = [
  for (s, i) in spokeList: {
    name: 'lz-peer-hub-to-${s.name}'
    scope: rgConnectivity
    params: {
      localVnetName: names.hubVnet
      remoteVnetId: spokeDeployments[i].outputs.vnetId
      name: 'peer-hub-to-${s.name}'
    }
  }
]

// ════════════════════════════════════════════════════════════════════════════
// Identity subscription (tier-0)
// ════════════════════════════════════════════════════════════════════════════

module identityPlatform 'modules/identity/platform.bicep' = {
  name: 'lz-identity-platform-${names.suffix}'
  scope: subscription(identitySubscriptionId)
  params: {
    location: location
    tags: identityTags
    names: names
    logAnalyticsSku: logAnalyticsSku
    logRetentionDays: max(logRetentionDays, 365)
    keyVaultAllowedIps: identityKeyVaultAllowedIps
    enableResourceLocks: enableResourceLocks
  }
}

module identity 'modules/identity/region.bicep' = [
  for r in identityList: {
    name: 'lz-identity-${r.key}-${names.suffix}'
    scope: subscription(identitySubscriptionId)
    params: {
      regionKey: r.key
      orgPrefix: orgPrefix
      environment: environment
      location: r.location
      tags: union(identityTags, { 'identity-region': r.key })
      addressSpace: r.addressSpace
      dnsServers: identityDnsServers
      hubVnetId: hubNetwork.outputs.vnetId
      nextHopIp: r.nextHopIp
      adClientCidrs: adClientCidrs
      adminSourceCidrs: identityAdminCidrs
      ddosProtectionPlanId: ddosProtectionPlanId
      dcZones: r.dcZones
      dcSize: dcSize
      dcAdminUsername: dcAdminUsername
      dcImageSku: dcImageSku
      dcDataDiskSizeGb: dcDataDiskSizeGb
      dcHybridBenefit: dcHybridBenefit
      encryptionAtHost: nvaEncryptionAtHost
      keyVaultName: identityPlatform.outputs.keyVaultName
      keyVaultResourceGroup: identityPlatform.outputs.resourceGroupName
      useKeyVaultSecrets: useKeyVaultSecrets
      dataCollectionRuleId: identityPlatform.outputs.dataCollectionRuleId
      backupStorageMode: identityBackupStorageMode
      logAnalyticsWorkspaceId: identityPlatform.outputs.logAnalyticsWorkspaceId
      logAnalyticsCustomerId: identityPlatform.outputs.logAnalyticsCustomerId
      logAnalyticsLocation: location
      enableFlowLogs: enableFlowLogs
      flowLogRetentionDays: flowLogRetentionDays
      networkWatcherResourceGroup: networkWatcherResourceGroup
      enableResourceLocks: enableResourceLocks
    }
  }
]

// Hub → identity peerings (connectivity side).
module hubToIdentity 'modules/shared/peering.bicep' = [
  for (r, i) in identityList: {
    name: 'lz-peer-hub-to-identity-${r.key}'
    scope: rgConnectivity
    params: {
      localVnetName: names.hubVnet
      remoteVnetId: identity[i].outputs.vnetId
      name: 'peer-hub-to-identity-${r.key}'
    }
  }
]

// Identity ↔ identity: direct DC replication.
module identityMesh 'modules/shared/peering.bicep' = [
  for p in identityPeerings: {
    name: 'lz-peer-identity-${p.src.key}-to-${p.dst.key}'
    scope: resourceGroup(identitySubscriptionId, p.src.resourceGroup)
    params: {
      localVnetName: p.src.vnet
      remoteVnetId: resourceId(identitySubscriptionId, p.dst.resourceGroup, 'Microsoft.Network/virtualNetworks', p.dst.vnet)
      name: 'peer-identity-${p.src.key}-to-${p.dst.key}'
      allowForwardedTraffic: false
    }
    dependsOn: [identity]
  }
]

// ════════════════════════════════════════════════════════════════════════════
// Alerts and budget
// ════════════════════════════════════════════════════════════════════════════

module alerts 'modules/monitoring/alerts.bicep' = {
  name: 'lz-alerts'
  scope: rgManagement
  params: {
    location: location
    tags: commonTags
    alertPrefix: names.alertPrefix
    suffix: names.suffix
    locationDisplayName: regionInfo.display
    actionGroupIds: management.outputs.actionGroupIds
    ilbId: activeActive ? ilb!.outputs.id : ''
    nvaVmIds: nvaVmIds
    nvaCpuAlertThreshold: nvaCpuAlertThreshold
    natGatewayId: hubNetwork.outputs.natGatewayId
    connectivityResourceGroupId: rgConnectivity.id
  }
  dependsOn: [nvaLinuxVms, nvaAppliance]
}

module dcAlerts 'modules/monitoring/dc-alerts.bicep' = {
  name: 'lz-dc-alerts-${names.suffix}'
  scope: resourceGroup(identitySubscriptionId, names.rgIdentityMgmt)
  params: {
    tags: identityTags
    alertPrefix: names.alertPrefix
    environment: environment
    regions: [for (r, i) in identityList: { key: r.key, location: r.location, vmIds: identity[i].outputs.dcVmIds }]
    actionGroupIds: management.outputs.actionGroupIds
  }
}

module budget 'modules/monitoring/budget.bicep' = if (monthlyBudgetAmount > 0 && !empty(alertEmailAddresses)) {
  name: 'lz-budget'
  params: {
    name: names.budget
    amount: monthlyBudgetAmount
    startDate: budgetStartDate
    resourceGroupNames: [rgConnectivity.name, rgManagement.name]
    contactEmails: alertEmailAddresses
    actionGroupIds: management.outputs.actionGroupIds
  }
}

// ════════════════════════════════════════════════════════════════════════════
// Outputs
// ════════════════════════════════════════════════════════════════════════════

// Names, addresses and IDs below are derived with the same functions the
// modules use (module collections can't be read inside lambdas).
var spokeOutputs = map(spokeList, s => {
  name: s.name
  names: naming.spokeNames(orgPrefix, environment, location, s.name)
  subscriptionId: spokeSubscriptionIds[s.subscription]
  subnetName: s.subnetName
})
var identityOutputs = map(identityList, r => {
  key: r.key
  names: naming.identityRegionNames(orgPrefix, environment, r.location, identitySubscriptionId, length(r.dcZones))
  dcZones: r.dcZones
  dcIps: identityPlan(r.addressSpace, length(r.dcZones)).dcIps
})

output resourceGroupNames object = {
  connectivity: rgConnectivity.name
  management: rgManagement.name
}

output hubVnetId string = hubNetwork.outputs.vnetId

@description('Spoke VNet IDs keyed by spoke name.')
output spokeVnetIds object = toObject(spokeOutputs, s => s.name, s => resourceId(s.subscriptionId, s.names.resourceGroup, 'Microsoft.Network/virtualNetworks', s.names.vnet))

@description('Workload subnet IDs keyed by spoke name.')
output spokeSubnetIds object = toObject(spokeOutputs, s => s.name, s => resourceId(s.subscriptionId, s.names.resourceGroup, 'Microsoft.Network/virtualNetworks/subnets', s.names.vnet, s.subnetName))

@description('Which subscription each spoke is deployed to.')
output spokeSubscriptions object = toObject(spokeList, s => s.name, s => s.subscription)

output hubSubnetIds object = hubNetwork.outputs.subnetIds

@description('Where spokes and identity send 0.0.0.0/0: ILB frontend (active-active), floating trust VIP (active-standby) or the firewall (single).')
output nvaNextHopIp string = nextHopIp

output nva object = {
  vendor: nvaVendor
  haMode: nvaHaMode
  count: count
  acceptMarketplaceTerms: nvaAcceptMarketplaceTerms
  marketplace: nvaLinux ? null : nvaAppliance!.outputs.marketplace
  displayName: nvaLinux ? 'Built-in Linux router' : vendorProfile(nvaVendor).displayName
}

@description('Key Vault holding the third-party firewall admin password (empty for the built-in Linux NVA).')
output nvaKeyVaultName string = nvaLinux ? '' : names.nvaKeyVault

output nvaPrivateIps object[] = nvaLinux
  ? map(range(0, count), i => {
      name: nvaNames[i]
      zone: nvaZones[i]
      external: linuxNvaIps(hubAddressSpace, count)[i].external
      internal: linuxNvaIps(hubAddressSpace, count)[i].internal
    })
  : map(hubFirewallInstances(hubAddressSpace, nvaNames, nvaZones), inst => {
      name: inst.name
      zone: inst.zone
      external: inst.untrustIp
      internal: inst.trustIp
      mgmt: inst.mgmtIp
    })

@description('Egress IP for Internet-bound traffic (empty if the NAT Gateway is disabled).')
output natGatewayPublicIp string = hubNetwork.outputs.natPublicIp

output bastionName string = bastion.outputs.bastionName

output logAnalyticsWorkspaceId string = management.outputs.logAnalyticsWorkspaceId

@description('Platform alert action group (empty when there are no alertEmailAddresses).')
output actionGroupId string = empty(management.outputs.actionGroupIds) ? '' : management.outputs.actionGroupIds[0]

@description('Domain controllers per identity region (name, NetBIOS name, zone, static IP, Key Vault secret).')
output identityDomainControllers object = toObject(identityOutputs, r => r.key, r => map(range(0, length(r.dcZones)), i => {
  name: r.names.dcs[i].name
  computerName: r.names.dcs[i].computerName
  zone: r.dcZones[i]
  privateIp: r.dcIps[i]
  keyVaultSecret: r.names.dcs[i].adminSecret
}))

@description('Use as DNS servers for the identity VNets and spokes once the DCs are promoted.')
output identityDcIps string[] = flatten(map(identityOutputs, r => r.dcIps))

@description('DNS Private Resolver inbound endpoint: the spokes\' DNS server. Point on-premises conditional forwarders, and the DCs\' forwarders for privatelink zones, at it. Empty without the resolver.')
output dnsResolverInboundIp string = enableDnsResolver ? dnsInboundIp : ''

@description('Private DNS zone IDs by zone name, for private endpoint DNS zone groups and Azure Policy.')
output privateDnsZoneIds object = toObject(privateDnsZones, z => z, z => resourceId(connectivitySubscriptionId, names.rgDns, 'Microsoft.Network/privateDnsZones', z))

output identityRecoveryServicesVaultIds object = toObject(identityOutputs, r => r.key, r => resourceId(identitySubscriptionId, r.names.rgBackup, 'Microsoft.RecoveryServices/vaults', r.names.vault))

output identityKeyVaultName string = identityPlatform.outputs.keyVaultName

output identityLogAnalyticsWorkspaceId string = identityPlatform.outputs.logAnalyticsWorkspaceId
