// Client firewall hub: a third-party firewall (FortiGate, Palo Alto VM-Series,
// SonicWall NSv or pfSense Plus) in a client's own subscription, separately
// from the landing zone. Azure plumbing (network.bicep) + the vendor appliance
// module the landing zone hub uses too.
//
// Deploy at subscription scope in the client's subscription:
//   az deployment sub create --location <region> \
//     --template-file modules/nva-firewall/main.bicep \
//     --parameters environments/clients/<client>.bicepparam
//
// Accept the image's Marketplace terms once per subscription first:
//   az vm image terms accept --publisher <p> --offer <o> --plan <sku>
//
// Protected subnets: set their route table to the routeTableId output in the
// template that owns them, so 0.0.0.0/0 goes to the firewall.

targetScope = 'subscription'

import { firewallVendor, haMode as haModeType, inboundRule, paloAltoBootstrap as paloAltoBootstrapType } from '../../lib/types.bicep'
import * as fw from '../../lib/firewall.bicep'
import { clientFirewallErrors } from '../../lib/validation.bicep'

@description('Short client name, used in every resource name.')
@minLength(2)
@maxLength(20)
param clientName string
param environment string = 'prod'
param location string
@description('Empty = rg-<client>-fw-<environment>.')
param resourceGroupName string = ''
param tags object = {}

param vendor firewallVendor
param haMode haModeType
@description('active-active only: firewalls behind the load balancers (at least 2).')
@minValue(2)
param instanceCount int = 2
@description('Accelerated networking on the data-plane NICs needs at least 4 vCPUs (e.g. Standard_F4s_v2, Standard_D4s_v5, Standard_D8s_v5).')
param vmSize string = 'Standard_D4s_v5'
@description('Empty = vendor default (byol; payg for pfSense). FortiGate/SonicWall: byol|payg · Palo Alto: byol|bundle1|bundle2|bundle3 · pfSense: payg|byol.')
param licenseType string = ''
param marketplacePublisher string = ''
param marketplaceOffer string = ''
param marketplaceSku string = ''
param imageVersion string = 'latest'

@description('Empty = vendor default (fgtadmin, panadmin, nsvadmin, pfsenseadmin).')
param adminUsername string = ''
@secure()
@description('Initial admin password. Read it from Key Vault in the parameter file with az.getSecret().')
param adminPassword string
param adminSshPublicKey string = ''

@description('Firewall VNet CIDR (/24 or larger), split into untrust, trust, mgmt and HA sync subnets.')
param addressSpace string
@description('[] in regions without zones: the firewalls then use an availability set.')
param zones string[] = ['1', '2', '3']
@description('Networks allowed to reach the management interfaces.')
param mgmtSourceCidrs string[] = []
@description('How the management interfaces reach the Internet (licensing, updates): nat_gateway, public_ip (one per firewall) or none.')
@allowed(['nat_gateway', 'public_ip', 'none'])
param managementEgress string = 'nat_gateway'
@description('Services published on the untrust side (external LB rules in active-active; NSG rules in every mode).')
param inboundRules inboundRule[] = []

@description('active-standby: the node that holds the floating VIPs. Run scripts/vip-owner.sh against the resource group before redeploying after a failover.')
@minValue(0)
@maxValue(1)
param vipNodeIndex int = 0

@secure()
@description('FortiGate BYOL: FortiFlex tokens, comma-separated, one per firewall.')
param fortigateLicenseTokens string = ''
param fortigateLicenseFiles string[] = []
param fortigateInternalCidrs string[] = ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16']
param fortigateExtraConfig string = ''

param paloAltoMgmtInterfaceSwap bool = false
param paloAltoBootstrap paloAltoBootstrapType?
@secure()
param paloAltoBootstrapAccessKey string = ''

@description('[NIS2/DORA] Log Analytics workspace (resource ID) for NSG and load balancer logs, e.g. the client\'s SIEM workspace. Empty = no diagnostics.')
param logAnalyticsWorkspaceId string = ''

@description('SonicWall / pfSense: optional custom data for the image.')
param customData string = ''

var profile = fw.vendorProfile(vendor)
var namePrefix = '${clientName}-fw-${environment}'
var rgName = empty(resourceGroupName) ? 'rg-${clientName}-fw-${environment}' : resourceGroupName
var license = empty(licenseType) ? profile.defaultLicense : licenseType

var admin = empty(adminUsername) ? profile.defaultAdmin : adminUsername
var errors = clientFirewallErrors({
  vendor: vendor
  haMode: haMode
  licenseType: license
  supportsActiveStandby: profile.supportsActiveStandby
  skus: profile.skus
  displayName: profile.displayName
  addressSpace: addressSpace
  vmSize: vmSize
  adminUsername: admin
  mgmtSourceCidrs: mgmtSourceCidrs
})
var validated = empty(errors) ? true : fail('Invalid client firewall parameters: ${join(errors, ' | ')}')

var allTags = union(tags, validated ? {
  client: clientName
  environment: environment
  'firewall-vendor': vendor
  'ha-mode': haMode
  'managed-by': 'bicep'
} : {})

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: rgName
  location: location
  tags: allTags
}

module network 'network.bicep' = {
  name: '${namePrefix}-network'
  scope: rg
  params: {
    namePrefix: namePrefix
    location: location
    tags: allTags
    haMode: haMode
    instanceCount: instanceCount
    addressSpace: addressSpace
    zones: zones
    enableMgmtSubnet: profile.mgmtNic
    enableHaSync: profile.hasync
    mgmtSourceCidrs: mgmtSourceCidrs
    managementEgress: managementEgress
    inboundRules: inboundRules
    healthProbePort: profile.probePort
    logAnalyticsWorkspaceId: logAnalyticsWorkspaceId
  }
}

module failover '../firewall/failover-identity.bicep' = if (haMode == 'active-standby') {
  name: '${namePrefix}-failover-identity'
  scope: rg
  params: {
    location: location
    tags: allTags
    identityName: 'id-${namePrefix}-failover'
    roleName: '${namePrefix} firewall HA failover'
    roleDescription: 'Lets the ${namePrefix} firewall pair move floating IPs / public IPs and update UDRs on failover.'
  }
}

module appliance '../firewall/appliance.bicep' = {
  name: '${namePrefix}-${vendor}'
  scope: rg
  params: {
    location: location
    tags: allTags
    vendor: vendor
    haMode: haMode
    namePrefix: namePrefix
    network: {
      subnetIds: network.outputs.subnetIds
      subnetPrefixes: network.outputs.plan.subnets
      gateways: network.outputs.plan.gateways
      instances: network.outputs.instances
      cluster: haMode == 'active-standby'
        ? {
            trustVip: network.outputs.plan.vip.trust
            untrustVip: network.outputs.plan.vip.untrust
            publicIpId: network.outputs.clusterPublicIpId
            publicIpName: network.outputs.clusterPublicIpName
            vipIpConfigName: 'ipconfig-vip'
            managedIdentityId: failover!.outputs.id
          }
        : null
      internalBackendPoolId: network.outputs.internalBackendPoolId
      externalBackendPoolId: network.outputs.externalBackendPoolId
      lbJoin: { trust: true, untrust: true }
      availabilitySetId: network.outputs.availabilitySetId
    }
    vmSize: vmSize
    adminUsername: admin
    adminPassword: adminPassword
    adminSshPublicKey: adminSshPublicKey
    licenseType: license
    marketplacePublisher: marketplacePublisher
    marketplaceOffer: marketplaceOffer
    marketplaceSku: marketplaceSku
    imageVersion: imageVersion
    vipNodeIndex: vipNodeIndex
    fortigateLicenseTokens: fortigateLicenseTokens
    fortigateLicenseFiles: fortigateLicenseFiles
    fortigateInternalCidrs: fortigateInternalCidrs
    fortigateExtraConfig: fortigateExtraConfig
    paloAltoMgmtInterfaceSwap: paloAltoMgmtInterfaceSwap
    paloAltoBootstrap: paloAltoBootstrap
    paloAltoBootstrapAccessKey: paloAltoBootstrapAccessKey
    customData: customData
  }
}

output resourceGroupName string = rg.name
output vnetId string = network.outputs.vnetId
@description('Associate this route table with every protected subnet.')
output routeTableId string = network.outputs.routeTableId
@description('Where protected subnets send 0.0.0.0/0.')
output nextHopIp string = network.outputs.plan.nextHopIp
@description('Untrust public IP (single), cluster public IP (active-standby) or external LB IP (active-active).')
output publicIp string = network.outputs.publicIp
output instances object[] = appliance.outputs.instances
output nicOrder string[] = appliance.outputs.nicOrder
output interfaceNames object = appliance.outputs.interfaceNames
output managementIps string[] = appliance.outputs.managementIps
output marketplace object = appliance.outputs.marketplace
output adminUsername string = appliance.outputs.adminUsername
output failoverIdentityClientId string = haMode == 'active-standby' ? failover!.outputs.clientId : ''
