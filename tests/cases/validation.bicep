// landingZoneErrors: a valid landing zone has no errors, and each broken rule
// produces its message. `overrides` replaces top-level keys of a valid baseline.
import { landingZoneErrors } from '../../lib/validation.bicep'

param overrides object = {}
@description('Empty: expect no errors. Otherwise a substring of the expected message.')
param expectedError string = ''
@description('Some mistakes break more than one rule.')
param maxErrors int = 1

var baseline = {
  orgPrefix: 'contoso'
  connectivitySubscriptionId: '00000000-0000-0000-0000-000000000000'
  deploymentSubscriptionId: '00000000-0000-0000-0000-000000000000'
  identitySubscriptionId: '11111111-1111-1111-1111-111111111111'
  sharedServicesSubscriptionId: '44444444-4444-4444-4444-444444444444'
  productionSubscriptionId: '55555555-5555-5555-5555-555555555555'
  avdSubscriptionId: '66666666-6666-6666-6666-666666666666'
  spokes: {
    shared: { addressSpace: '10.145.1.0/24', subscription: 'shared' }
    prod: { addressSpace: '10.145.2.0/24', subscription: 'prod' }
    avd: { addressSpace: '10.145.3.0/24', subscription: 'avd' }
  }
  hubAddressSpace: '10.145.0.0/24'
  identityRegions: {
    primary: { location: 'northeurope', addressSpace: '10.145.4.0/24' }
    secondary: { location: 'westeurope', addressSpace: '10.146.4.0/24' }
  }
  dcAdminUsername: 'dcadmin'
  nvaZones: ['1', '2']
  nvaVendor: 'linux'
  nvaHaMode: 'active-active'
  nvaLicenseType: ''
  nvaSize: 'Standard_D2s_v5'
  nvaAdminUsername: 'nvaadmin'
  nvaVipNodeIndex: 0
  monthlyBudgetAmount: 0
  alertEmailAddresses: []
  budgetStartDate: ''
  enableDnsResolver: true
  adDomainName: ''
  dnsForwardingRules: {}
  privateDnsZones: ['privatelink.vaultcore.azure.net', 'privatelink.azurewebsites.net']
}

var errors = landingZoneErrors(shallowMerge([baseline, overrides]))

assert outcome = empty(expectedError) ? empty(errors) : contains(join(errors, ' | '), expectedError)
assert noUnrelatedErrors = empty(expectedError) || length(errors) <= maxErrors
