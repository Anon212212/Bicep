// Unit tests for lib/*.bicep: run with `bicep test tests/lib.tests.bicep`
// (experimental test framework, enabled in tests/bicepconfig.json).

test network 'cases/network.bicep' = {
  params: {}
}

test naming 'cases/naming.bicep' = {
  params: {}
}

test firewall 'cases/firewall.bicep' = {
  params: {}
}

// ── Validation: the baseline is valid ───────────────────────────────────────

test validBaseline 'cases/validation.bicep' = {
  params: {}
}

test validFortigateActiveStandby 'cases/validation.bicep' = {
  params: {
    overrides: { nvaVendor: 'fortigate', nvaHaMode: 'active-standby', nvaLicenseType: 'byol', nvaSize: 'Standard_D4s_v5', nvaVipNodeIndex: 1 }
  }
}

test validBudget 'cases/validation.bicep' = {
  params: {
    overrides: { monthlyBudgetAmount: 1500, alertEmailAddresses: ['ops@contoso.com'], budgetStartDate: '2027-01-01' }
  }
}

// ── Validation: each rule catches its mistake ───────────────────────────────

test badOrgPrefix 'cases/validation.bicep' = {
  params: {
    overrides: { orgPrefix: 'Contoso_Corp' }
    expectedError: 'orgPrefix must be'
  }
}

test wrongDeploymentSubscription 'cases/validation.bicep' = {
  params: {
    overrides: { deploymentSubscriptionId: '99999999-9999-9999-9999-999999999999' }
    expectedError: 'Deploy main.bicep to the connectivity subscription'
  }
}

test identitySharesConnectivity 'cases/validation.bicep' = {
  params: {
    overrides: { identitySubscriptionId: '00000000-0000-0000-0000-000000000000' }
    expectedError: 'Tier-0 identity must live in its own subscription'
    maxErrors: 2 // also: every landing-zone subscription must differ
  }
}

test missingProdSubscription 'cases/validation.bicep' = {
  params: {
    overrides: { productionSubscriptionId: '' }
    expectedError: 'set productionSubscriptionId'
  }
}

test smallHub 'cases/validation.bicep' = {
  params: {
    overrides: { hubAddressSpace: '10.145.0.0/25' }
    expectedError: 'hubAddressSpace must be /24 or larger'
  }
}

test overlappingSpoke 'cases/validation.bicep' = {
  params: {
    overrides: {
      spokes: {
        shared: { addressSpace: '10.145.0.128/25', subscription: 'shared' }
        prod: { addressSpace: '10.145.2.0/24', subscription: 'prod' }
        avd: { addressSpace: '10.145.3.0/24', subscription: 'avd' }
      }
    }
    expectedError: 'Address spaces overlap'
  }
}

test internetInboundRule 'cases/validation.bicep' = {
  params: {
    overrides: {
      spokes: {
        shared: { addressSpace: '10.145.1.0/24', subscription: 'shared' }
        prod: {
          addressSpace: '10.145.2.0/24'
          subscription: 'prod'
          nsgRules: [{ name: 'Allow-RDP', priority: 300, sourceAddressPrefixes: ['Internet'], destinationPortRanges: ['3389'] }]
        }
        avd: { addressSpace: '10.145.3.0/24', subscription: 'avd' }
      }
    }
    expectedError: 'must not allow inbound traffic from the Internet'
  }
}

test singleIdentityRegion 'cases/validation.bicep' = {
  params: {
    overrides: { identityRegions: { primary: { location: 'northeurope', addressSpace: '10.145.4.0/24' } } }
    expectedError: 'at least two identityRegions'
  }
}

test oneDcPerRegion 'cases/validation.bicep' = {
  params: {
    overrides: {
      identityRegions: {
        primary: { location: 'northeurope', addressSpace: '10.145.4.0/24', dcZones: ['1'] }
        secondary: { location: 'westeurope', addressSpace: '10.146.4.0/24' }
      }
    }
    expectedError: 'at least two DCs in distinct zones'
  }
}

test reservedDcAdmin 'cases/validation.bicep' = {
  params: {
    overrides: { dcAdminUsername: 'Administrator' }
    expectedError: 'dcAdminUsername cannot be a reserved'
  }
}

test oneNvaZone 'cases/validation.bicep' = {
  params: {
    overrides: { nvaZones: ['1'] }
    expectedError: 'nvaZones needs at least two distinct zones'
  }
}

test linuxActiveStandby 'cases/validation.bicep' = {
  params: {
    overrides: { nvaHaMode: 'active-standby' }
    expectedError: 'built-in Linux NVA runs active-active'
  }
}

test pfsenseActiveStandby 'cases/validation.bicep' = {
  params: {
    overrides: { nvaVendor: 'pfsense', nvaHaMode: 'active-standby', nvaSize: 'Standard_D4s_v5' }
    expectedError: 'pfSense active-standby needs CARP'
  }
}

test wrongLicence 'cases/validation.bicep' = {
  params: {
    overrides: { nvaVendor: 'paloalto', nvaLicenseType: 'payg', nvaSize: 'Standard_D4s_v5' }
    expectedError: 'is not offered for paloalto'
  }
}

test vendorTooSmall 'cases/validation.bicep' = {
  params: {
    overrides: { nvaVendor: 'fortigate', nvaSize: 'Standard_D2s_v5' }
    expectedError: 'at least 4 vCPUs'
  }
}

test badVipIndex 'cases/validation.bicep' = {
  params: {
    overrides: { nvaVendor: 'fortigate', nvaHaMode: 'active-standby', nvaSize: 'Standard_D4s_v5', nvaVipNodeIndex: 2 }
    expectedError: 'nvaVipNodeIndex must be 0 or 1'
  }
}

test budgetMidMonth 'cases/validation.bicep' = {
  params: {
    overrides: { monthlyBudgetAmount: 1500, alertEmailAddresses: ['ops@contoso.com'], budgetStartDate: '2027-01-15' }
    expectedError: 'budgetStartDate must be the first day'
  }
}

// ── Validation: DNS ─────────────────────────────────────────────────────────

test validDns 'cases/validation.bicep' = {
  params: {
    overrides: {
      adDomainName: 'corp.contoso.com'
      dnsForwardingRules: { onprem: { domain: 'example.local.', targets: ['192.168.10.4', '192.168.10.5'] } }
    }
  }
}

test validWithoutResolver 'cases/validation.bicep' = {
  params: {
    overrides: { enableDnsResolver: false, privateDnsZones: [] }
  }
}

test dnsRulesWithoutResolver 'cases/validation.bicep' = {
  params: {
    overrides: { enableDnsResolver: false, adDomainName: 'corp.contoso.com' }
    expectedError: 'need the DNS Private Resolver'
  }
}

test badAdDomain 'cases/validation.bicep' = {
  params: {
    overrides: { adDomainName: 'Corp_Contoso' }
    expectedError: 'adDomainName must be a DNS domain'
  }
}

test badForwardingRuleName 'cases/validation.bicep' = {
  params: {
    overrides: { dnsForwardingRules: { On_Prem: { domain: 'example.local.', targets: ['192.168.10.4'] } } }
    expectedError: 'rule names must be'
  }
}

test reservedForwardingRuleName 'cases/validation.bicep' = {
  params: {
    overrides: { adDomainName: 'corp.contoso.com', dnsForwardingRules: { 'ad-domain': { domain: 'example.local.', targets: ['192.168.10.4'] } } }
    expectedError: 'ad-domain is reserved'
  }
}

test forwardingDomainWithoutDot 'cases/validation.bicep' = {
  params: {
    overrides: { dnsForwardingRules: { onprem: { domain: 'example.local', targets: ['192.168.10.4'] } } }
    expectedError: 'needs a domain ending in a dot'
  }
}

test forwardingTargetNotIpv4 'cases/validation.bicep' = {
  params: {
    overrides: { dnsForwardingRules: { onprem: { domain: 'example.local.', targets: ['192.168.10.300'] } } }
    expectedError: 'needs a domain ending in a dot (corp.contoso.com.) and 1-6 IPv4 targets: onprem'
  }
}

test forwardingWithoutTargets 'cases/validation.bicep' = {
  params: {
    overrides: { dnsForwardingRules: { onprem: { domain: 'example.local.', targets: [] } } }
    expectedError: '1-6 IPv4 targets: onprem'
  }
}

test duplicateForwardingDomain 'cases/validation.bicep' = {
  params: {
    overrides: { adDomainName: 'corp.contoso.com', dnsForwardingRules: { corp: { domain: 'corp.contoso.com.', targets: ['192.168.10.4'] } } }
    expectedError: 'only one DNS forwarding rule'
  }
}

test badPrivateDnsZone 'cases/validation.bicep' = {
  params: {
    overrides: { privateDnsZones: ['privatelink.vaultcore.azure.net', 'Not A Zone'] }
    expectedError: 'privateDnsZones must be unique DNS names'
  }
}

test duplicatePrivateDnsZone 'cases/validation.bicep' = {
  params: {
    overrides: { privateDnsZones: ['privatelink.vaultcore.azure.net', 'privatelink.vaultcore.azure.net'] }
    expectedError: 'privateDnsZones must be unique DNS names'
  }
}

// ── Client firewall framework (modules/nva-firewall) ────────────────────────

test clientValidFortigate 'cases/client-validation.bicep' = {
  params: {}
}

test clientValidPfsenseActiveActive 'cases/client-validation.bicep' = {
  params: {
    vendor: 'pfsense'
    overrides: { haMode: 'active-active' }
  }
}

test clientPfsenseActiveStandby 'cases/client-validation.bicep' = {
  params: {
    vendor: 'pfsense'
    expectedError: 'relies on CARP'
  }
}

test clientWrongLicence 'cases/client-validation.bicep' = {
  params: {
    vendor: 'paloalto'
    overrides: { licenseType: 'payg' }
    expectedError: 'is not a licence type for paloalto'
  }
}

test clientSmallVm 'cases/client-validation.bicep' = {
  params: {
    overrides: { vmSize: 'Standard_D2s_v5' }
    expectedError: 'at least 4 vCPUs'
  }
}

test clientReservedAdmin 'cases/client-validation.bicep' = {
  params: {
    vendor: 'sonicwall'
    overrides: { adminUsername: 'Admin' }
    expectedError: 'adminUsername can\'t be'
  }
}

test clientManagementOpenToInternet 'cases/client-validation.bicep' = {
  params: {
    overrides: { mgmtSourceCidrs: ['0.0.0.0/0'] }
    expectedError: 'mgmtSourceCidrs must not open'
  }
}

test clientSmallAddressSpace 'cases/client-validation.bicep' = {
  params: {
    overrides: { addressSpace: '10.130.0.0/25' }
    expectedError: 'addressSpace must be /24 or larger'
  }
}
