// Third-party firewall vendor profiles: Marketplace image, NIC order, probe
// port and day-0 configuration. Used by the hub (main.bicep) and by the client
// framework (modules/nva-firewall) through modules/firewall/appliance.bicep.

@export()
@description('Vendor defaults. List current SKUs with: az vm image list --publisher <publisher> --offer <offer> --all -o table')
func vendorProfile(vendor string) object => {
  fortigate: {
    displayName: 'Fortinet FortiGate-VM'
    publisher: 'fortinet'
    offer: 'fortinet_fortigate-vm_v5'
    // Gen2 images.
    skus: { byol: 'fortinet_fg-vm_g2', payg: 'fortinet_fg-vm_payg_2023_g2' }
    defaultLicense: 'byol'
    defaultAdmin: 'fgtadmin'
    probePort: 8008
    mgmtNic: true
    hasync: true
    supportsActiveStandby: true
  }
  paloalto: {
    displayName: 'Palo Alto Networks VM-Series'
    publisher: 'paloaltonetworks'
    offer: 'vmseries-flex'
    skus: { byol: 'byol', bundle1: 'bundle1', bundle2: 'bundle2', bundle3: 'bundle3' }
    defaultLicense: 'byol'
    defaultAdmin: 'panadmin'
    probePort: 443
    mgmtNic: true
    hasync: true
    supportsActiveStandby: true
  }
  sonicwall: {
    displayName: 'SonicWall NSv'
    publisher: 'sonicwall-inc'
    // Offer/SKU names differ by NSv generation: confirm for your region.
    offer: 'sonicwall-nsz-azure'
    skus: { byol: 'snwl-nsz-byol', payg: 'snwl-nsz-payg' }
    defaultLicense: 'byol'
    defaultAdmin: 'nsvadmin'
    probePort: 443
    mgmtNic: false
    hasync: true
    supportsActiveStandby: true
  }
  pfsense: {
    displayName: 'Netgate pfSense Plus'
    publisher: 'netgate'
    // Netgate publishes several pfSense Plus offers/plans: confirm for your region.
    offer: 'pfsense-plus-public-cloud-fw-vpn-router'
    skus: { payg: 'pfsense-plus-public-tac-lite', byol: 'pfsense-plus-public-tac-lite' }
    defaultLicense: 'payg'
    defaultAdmin: 'pfsenseadmin'
    probePort: 443
    mgmtNic: false
    // CARP needs multicast, which Azure VNets don't carry.
    hasync: false
    supportsActiveStandby: false
  }
}[vendor]

@export()
@description('NIC roles in attachment order: the first NIC is the VM\'s primary NIC, and the firewall OS numbers its ports in this order.')
func nicRoles(vendor string, haMode string, paloAltoMgmtInterfaceSwap bool) string[] => {
  // port1 untrust · port2 trust · (port3 hasync) · port3/4 mgmt
  fortigate: haMode == 'active-standby' ? ['untrust', 'trust', 'hasync', 'mgmt'] : ['untrust', 'trust', 'mgmt']
  // NIC0 mgmt · NIC1 ethernet1/1 untrust · NIC2 ethernet1/2 trust · NIC3 ethernet1/3 HA2.
  // mgmt-interface-swap puts untrust first.
  paloalto: concat(
    paloAltoMgmtInterfaceSwap ? ['untrust', 'mgmt', 'trust'] : ['mgmt', 'untrust', 'trust'],
    haMode == 'active-standby' ? ['hasync'] : []
  )
  // X0 LAN (managed here) · X1 WAN · X2 HA sync
  sonicwall: haMode == 'active-standby' ? ['trust', 'untrust', 'hasync'] : ['trust', 'untrust']
  // hn0 WAN must be the primary NIC · hn1 LAN
  pfsense: ['untrust', 'trust']
}[vendor]

@export()
@description('How each NIC role appears inside the firewall OS.')
func interfaceNames(vendor string, haMode string) object => {
  fortigate: haMode == 'active-standby'
    ? { untrust: 'port1', trust: 'port2', hasync: 'port3', mgmt: 'port4' }
    : { untrust: 'port1', trust: 'port2', mgmt: 'port3' }
  paloalto: { mgmt: 'management', untrust: 'ethernet1/1', trust: 'ethernet1/2', hasync: 'ethernet1/3 (HA2)' }
  sonicwall: { trust: 'X0 (LAN, management)', untrust: 'X1 (WAN)', hasync: 'X2 (HA sync)' }
  pfsense: { untrust: 'hn0 (WAN)', trust: 'hn1 (LAN)' }
}[vendor]

@export()
@description('NIC role the admin UI is reached on.')
func managementRole(vendor string) string => contains(['fortigate', 'paloalto'], vendor) ? 'mgmt' : 'trust'

@export()
@description('Marketplace SKU for a licence type, unless overridden.')
func marketplaceSku(vendor string, licenseType string, override string) string =>
  empty(override) ? vendorProfile(vendor).skus[licenseType] : override

@export()
@description('Least-privilege actions for the managed identity that moves the floating IPs on an active-standby failover.')
func failoverRoleActions() string[] => [
  'Microsoft.Network/routeTables/routes/write'
  'Microsoft.Network/networkInterfaces/write'
  'Microsoft.Network/publicIPAddresses/write'
  // Needed to actually move an IP config / public IP between NICs.
  'Microsoft.Network/publicIPAddresses/join/action'
  'Microsoft.Network/virtualNetworks/subnets/join/action'
  'Microsoft.Network/networkSecurityGroups/join/action'
  // Read what is being moved.
  'Microsoft.Network/routeTables/read'
  'Microsoft.Network/routeTables/routes/read'
  'Microsoft.Network/networkInterfaces/read'
  'Microsoft.Network/publicIPAddresses/read'
  'Microsoft.Network/virtualNetworks/read'
  'Microsoft.Network/virtualNetworks/subnets/read'
  'Microsoft.Compute/virtualMachines/read'
]

@export()
@description('''FortiOS day-0 CLI for one FortiGate. c: hostname, ha, mgmtPort, untrustIp/Mask, trustIp/Mask, mgmtIp/Mask,
hasyncIp/Mask, untrustGw, trustGw, mgmtGw, probePort, internalCidrs, clusterName, priority, peerHasyncIp,
untrustNicName, trustNicName, vipIpConfigName, clusterPublicIpName, trustVip, extraConfig.''')
func fortigateConfig(c object) string => join(flatten([
  [
    'config system global'
    '    set hostname "${c.hostname}"'
    '    set admintimeout 30'
    'end'
    'config system interface'
    '    edit "port1"'
    '        set alias "untrust"'
    '        set mode static'
    '        set ip ${c.untrustIp} ${c.untrustMask}'
    '        set allowaccess ping probe-response'
    '    next'
    '    edit "port2"'
    '        set alias "trust"'
    '        set mode static'
    '        set ip ${c.trustIp} ${c.trustMask}'
    '        set allowaccess ping probe-response'
    '    next'
  ]
  c.ha
    ? [
        '    edit "port3"'
        '        set alias "hasync"'
        '        set mode static'
        '        set ip ${c.hasyncIp} ${c.hasyncMask}'
        '        set allowaccess ping'
        '    next'
      ]
    : []
  [
    '    edit "${c.mgmtPort}"'
    '        set alias "mgmt"'
    '        set mode static'
    '        set ip ${c.mgmtIp} ${c.mgmtMask}'
    '        set allowaccess ping https ssh'
    '    next'
    'end'
    'config system probe-response'
    '    set mode http-probe'
    '    set http-probe-value "OK"'
    '    set port ${c.probePort}'
    'end'
    'config router static'
    '    edit 1'
    '        set device "port1"'
    '        set gateway ${c.untrustGw}'
    '    next'
    // Azure's load balancer probes come from 168.63.129.16 and must be answered on trust.
    '    edit 2'
    '        set dst 168.63.129.16 255.255.255.255'
    '        set device "port2"'
    '        set gateway ${c.trustGw}'
    '    next'
  ]
  flatten(map(range(0, length(c.internalCidrs)), i => [
    '    edit ${i + 10}'
    '        set dst ${c.internalCidrs[i]}'
    '        set device "port2"'
    '        set gateway ${c.trustGw}'
    '    next'
  ]))
  ['end']
  c.ha
    ? flatten([
        [
          'config system ha'
          '    set group-name "${c.clusterName}"'
          '    set mode a-p'
          '    set hbdev "port3" 100'
          '    set session-pickup enable'
          '    set session-pickup-connectionless enable'
          '    set ha-mgmt-status enable'
          '    config ha-mgmt-interfaces'
          '        edit 1'
          '            set interface "${c.mgmtPort}"'
          '            set gateway ${c.mgmtGw}'
          '        next'
          '    end'
          '    set override disable'
          '    set priority ${c.priority}'
          '    set unicast-hb enable'
          '    set unicast-hb-peerip ${c.peerHasyncIp}'
          'end'
          'config system sdn-connector'
          '    edit "azure-ha"'
          '        set type azure'
          '        set ha-status enable'
          '        set use-metadata-iam enable'
          '        config nic'
        ]
        empty(c.clusterPublicIpName)
          ? []
          : [
              '            edit "${c.untrustNicName}"'
              '                config ip'
              '                    edit "${c.vipIpConfigName}"'
              '                        set public-ip "${c.clusterPublicIpName}"'
              '                    next'
              '                end'
              '            next'
            ]
        [
          '            edit "${c.trustNicName}"'
          '                config ip'
          '                    edit "${c.vipIpConfigName}"'
          '                        set private-ip ${c.trustVip}'
          '                    next'
          '                end'
          '            next'
          '        end'
          '    next'
          'end'
        ]
      ])
    : []
  empty(c.extraConfig) ? [] : [c.extraConfig]
]), '\n')

@export()
@description('FortiGate custom data: MIME multipart with the CLI config and, when given, the licence (FortiFlex token or .lic content).')
func fortigateCustomData(config string, license string) string => join(flatten([
  [
    'Content-Type: multipart/mixed; boundary="==FGTBOOT=="'
    'MIME-Version: 1.0'
    ''
    '--==FGTBOOT=='
    'Content-Type: text/plain; charset="us-ascii"'
    'MIME-Version: 1.0'
    'Content-Transfer-Encoding: 7bit'
    'Content-Disposition: attachment; filename="config"'
    ''
    config
    ''
  ]
  empty(license)
    ? []
    : [
        '--==FGTBOOT=='
        'Content-Type: text/plain; charset="us-ascii"'
        'MIME-Version: 1.0'
        'Content-Transfer-Encoding: 7bit'
        'Content-Disposition: attachment; filename="license"'
        ''
        license
        ''
      ]
  ['--==FGTBOOT==--']
]), '\n')

@export()
@description('Palo Alto VM-Series bootstrap custom data: key=value pairs separated by ";".')
func paloAltoCustomData(storageAccount string, accessKey string, fileShare string, shareDirectory string, mgmtInterfaceSwap bool) string =>
  join(filter([
    empty(storageAccount) ? '' : 'storage-account=${storageAccount}'
    empty(accessKey) ? '' : 'access-key=${accessKey}'
    empty(fileShare) ? '' : 'file-share=${fileShare}'
    empty(shareDirectory) ? '' : 'share-directory=${shareDirectory}'
    mgmtInterfaceSwap ? 'mgmt-interface-swap=enable' : ''
  ], p => !empty(p)), ';')
