// Third-party firewall appliances: FortiGate, Palo Alto VM-Series, SonicWall
// NSv or pfSense Plus. NICs in the vendor's order, Marketplace image and plan,
// day-0 custom data.
//
// Plugs into a `firewallNetwork` (lib/types.bicep), produced by the hub
// (main.bicep) or by modules/nva-firewall/network.bicep for a client.
//
//   active-active   trust NICs (and untrust NICs, for the client framework)
//                   join the load balancer backend pools
//   active-standby  the floating VIP ip-configs sit on node vipNodeIndex; the
//                   firewalls move them through the Azure API with the
//                   cluster's managed identity
//   single          one appliance
//
// Marketplace terms must be accepted once per subscription and plan before
// the first deployment (scripts/pre-deploy.sh does it for the hub):
//   az vm image terms accept --publisher <p> --offer <o> --plan <sku>

import { firewallNetwork, firewallVendor, haMode as haModeType, paloAltoBootstrap as paloAltoBootstrapType } from '../../lib/types.bicep'
import * as fw from '../../lib/firewall.bicep'

param location string
param tags object

param vendor firewallVendor
param haMode haModeType
@description('Prefix of cluster-level names (FortiGate HA group name).')
param namePrefix string
param network firewallNetwork

@description('Accelerated networking on the data-plane NICs needs at least 4 vCPUs.')
param vmSize string = 'Standard_D4s_v5'
param adminUsername string
@secure()
param adminPassword string
@description('Optional SSH public key for the admin account.')
param adminSshPublicKey string = ''

@description('Empty = vendor default (byol; payg for pfSense).')
param licenseType string = ''
param marketplacePublisher string = ''
param marketplaceOffer string = ''
param marketplaceSku string = ''
@description('Image version, or latest. Pin a version for repeatable builds.')
param imageVersion string = 'latest'
param osDiskType string = 'Premium_LRS'

@description('active-standby: the node that holds the floating VIPs. 0 on the first deployment; after a failover, the node that holds them now (scripts/vip-owner.sh finds it), so a redeployment never moves them back.')
@minValue(0)
@maxValue(1)
param vipNodeIndex int = 0

// FortiGate
@secure()
@description('FortiGate BYOL: FortiFlex tokens, comma-separated, one per firewall in index order.')
param fortigateLicenseTokens string = ''
@description('FortiGate BYOL: .lic file contents, one per firewall (used when no token is given for that index).')
param fortigateLicenseFiles string[] = []
@description('Networks routed out of port2 (trust): your spokes and on-premises ranges.')
param fortigateInternalCidrs string[] = ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16']
@description('Extra FortiOS CLI appended to the day-0 config (policies, VIPs, admin settings).')
param fortigateExtraConfig string = ''

// Palo Alto
param paloAltoMgmtInterfaceSwap bool = false
param paloAltoBootstrap paloAltoBootstrapType?
@secure()
param paloAltoBootstrapAccessKey string = ''

@description('SonicWall / pfSense: optional custom data for the image.')
param customData string = ''

var profile = fw.vendorProfile(vendor)
var roles = fw.nicRoles(vendor, haMode, paloAltoMgmtInterfaceSwap)
var activeStandby = haMode == 'active-standby'
var license = empty(licenseType) ? profile.defaultLicense : licenseType
var image = {
  publisher: empty(marketplacePublisher) ? profile.publisher : marketplacePublisher
  offer: empty(marketplaceOffer) ? profile.offer : marketplaceOffer
  sku: fw.marketplaceSku(vendor, license, marketplaceSku)
}
var cluster = network.?cluster
var vipIpConfigName = cluster.?vipIpConfigName ?? 'ipconfig-vip'
var tokens = empty(fortigateLicenseTokens) ? [] : split(fortigateLicenseTokens, ',')

// One entry per firewall × NIC role, in the vendor's NIC order.
var nics = flatten(map(network.instances, inst => map(range(0, length(roles)), pos => {
  instance: inst
  role: roles[pos]
  position: pos
  name: 'nic-${inst.name}-${pos}-${roles[pos]}'
  dataPlane: contains(['untrust', 'trust'], roles[pos])
})))

var nicIndex = toObject(range(0, length(nics)), i => '${nics[i].instance.index}-${nics[i].role}', i => i)

var mgmtPort = vendor == 'fortigate' ? fw.interfaceNames(vendor, haMode).mgmt : ''

var instanceCustomData = map(network.instances, inst => vendor == 'fortigate'
  ? fw.fortigateCustomData(
      fw.fortigateConfig({
        hostname: inst.name
        ha: activeStandby
        mgmtPort: mgmtPort
        untrustIp: inst.untrustIp
        untrustMask: parseCidr(network.subnetPrefixes.untrust).netmask
        trustIp: inst.trustIp
        trustMask: parseCidr(network.subnetPrefixes.trust).netmask
        mgmtIp: inst.mgmtIp
        mgmtMask: parseCidr(network.subnetPrefixes.mgmt).netmask
        hasyncIp: inst.hasyncIp
        hasyncMask: parseCidr(network.subnetPrefixes.hasync).netmask
        untrustGw: network.gateways.untrust
        trustGw: network.gateways.trust
        mgmtGw: network.gateways.mgmt
        probePort: profile.probePort
        internalCidrs: fortigateInternalCidrs
        clusterName: '${namePrefix}-ha'
        priority: inst.priority
        peerHasyncIp: activeStandby ? filter(network.instances, o => o.index != inst.index)[0].hasyncIp : ''
        untrustNicName: 'nic-${inst.name}-${indexOf(roles, 'untrust')}-untrust'
        trustNicName: 'nic-${inst.name}-${indexOf(roles, 'trust')}-trust'
        vipIpConfigName: vipIpConfigName
        clusterPublicIpName: cluster.?publicIpName ?? ''
        trustVip: cluster.?trustVip ?? ''
        extraConfig: fortigateExtraConfig
      }),
      length(tokens) > inst.index
        ? 'LICENSE-TOKEN:${tokens[inst.index]}'
        : (length(fortigateLicenseFiles) > inst.index ? fortigateLicenseFiles[inst.index] : '')
    )
  : vendor == 'paloalto'
      ? fw.paloAltoCustomData(
          paloAltoBootstrap.?storageAccount ?? '',
          paloAltoBootstrapAccessKey,
          paloAltoBootstrap.?fileShare ?? '',
          paloAltoBootstrap.?shareDirectory ?? '',
          paloAltoMgmtInterfaceSwap
        )
      : customData)

resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = [
  for n in nics: {
    name: n.name
    location: location
    tags: tags
    properties: {
      enableIPForwarding: n.dataPlane
      enableAcceleratedNetworking: n.dataPlane
      ipConfigurations: concat(
        [
          {
            name: 'ipconfig1'
            properties: {
              primary: true
              subnet: { id: network.subnetIds[n.role] }
              privateIPAllocationMethod: 'Static'
              privateIPAddress: n.instance['${n.role}Ip']
              publicIPAddress: n.role == 'untrust' && !empty(n.instance.?untrustPublicIpId)
                ? { id: n.instance.?untrustPublicIpId }
                : (n.role == 'mgmt' && !empty(n.instance.?mgmtPublicIpId) ? { id: n.instance.?mgmtPublicIpId } : null)
              loadBalancerBackendAddressPools: haMode == 'active-active' && network.lbJoin[?n.role] == true
                ? [{ id: n.role == 'trust' ? network.?internalBackendPoolId : network.?externalBackendPoolId }]
                : []
            }
          }
        ],
        // active-standby: the floating VIPs live on node vipNodeIndex.
        activeStandby && n.dataPlane && n.instance.index == vipNodeIndex
          ? [
              {
                name: vipIpConfigName
                properties: {
                  primary: false
                  subnet: { id: network.subnetIds[n.role] }
                  privateIPAllocationMethod: 'Static'
                  privateIPAddress: n.role == 'trust' ? cluster!.trustVip : cluster!.untrustVip
                  publicIPAddress: n.role == 'untrust' && !empty(cluster.?publicIpId) ? { id: cluster.?publicIpId } : null
                }
              }
            ]
          : []
      )
    }
  }
]

resource vm 'Microsoft.Compute/virtualMachines@2024-07-01' = [
  for inst in network.instances: {
    name: inst.name
    location: location
    tags: union(tags, { 'firewall-vendor': vendor, 'ha-mode': haMode })
    zones: empty(inst.?zone) ? null : [inst.?zone!]
    plan: {
      name: image.sku
      product: image.offer
      publisher: image.publisher
    }
    identity: activeStandby && !empty(cluster)
      ? {
          type: 'UserAssigned'
          userAssignedIdentities: { '${cluster!.managedIdentityId}': {} }
        }
      : null
    properties: {
      hardwareProfile: {
        vmSize: vmSize
      }
      availabilitySet: empty(inst.?zone) && !empty(network.?availabilitySetId) ? { id: network.?availabilitySetId! } : null
      osProfile: {
        computerName: inst.name
        adminUsername: adminUsername
        adminPassword: adminPassword
        customData: empty(instanceCustomData[inst.index]) ? null : base64(instanceCustomData[inst.index])
        linuxConfiguration: {
          disablePasswordAuthentication: false
          ssh: empty(adminSshPublicKey)
            ? null
            : {
                publicKeys: [
                  {
                    path: '/home/${adminUsername}/.ssh/authorized_keys'
                    keyData: adminSshPublicKey
                  }
                ]
              }
        }
      }
      storageProfile: {
        imageReference: {
          publisher: image.publisher
          offer: image.offer
          sku: image.sku
          version: imageVersion
        }
        osDisk: {
          createOption: 'FromImage'
          caching: 'ReadWrite'
          managedDisk: {
            storageAccountType: osDiskType
          }
        }
      }
      // Order matters: the first NIC is the VM's primary NIC.
      networkProfile: {
        networkInterfaces: [
          for (role, pos) in roles: {
            id: nic[nicIndex['${inst.index}-${role}']].id
            properties: { primary: pos == 0 }
          }
        ]
      }
      diagnosticsProfile: {
        bootDiagnostics: {
          enabled: true
        }
      }
    }
  }
]

@description('Per firewall: name, VM id, zone and every interface (NIC id + private IP) by role.')
output instances object[] = [
  for inst in network.instances: {
    name: inst.name
    vmId: resourceId('Microsoft.Compute/virtualMachines', inst.name)
    zone: inst.?zone
    interfaces: toObject(roles, role => role, role => {
      nicId: resourceId('Microsoft.Network/networkInterfaces', 'nic-${inst.name}-${indexOf(roles, role)}-${role}')
      nicName: 'nic-${inst.name}-${indexOf(roles, role)}-${role}'
      privateIp: inst['${role}Ip']
    })
  }
]
output vmIds string[] = [for inst in network.instances: resourceId('Microsoft.Compute/virtualMachines', inst.name)]
@description('NIC roles in attachment order (first = primary NIC).')
output nicOrder string[] = roles
@description('How each NIC role appears inside the firewall OS.')
output interfaceNames object = fw.interfaceNames(vendor, haMode)
output marketplace object = union(image, { licenseType: license })
@description('Port the firewall answers load balancer probes on.')
output healthProbePort int = profile.probePort
output adminUsername string = adminUsername
@description('Where to reach each firewall\'s admin UI.')
output managementIps string[] = [for inst in network.instances: inst['${fw.managementRole(vendor)}Ip']]
