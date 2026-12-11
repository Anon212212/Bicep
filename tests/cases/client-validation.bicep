// clientFirewallErrors: the client firewall framework's input rules.
import { clientFirewallErrors } from '../../lib/validation.bicep'
import * as fw from '../../lib/firewall.bicep'

param vendor string = 'fortigate'
param overrides object = {}
@description('Empty: expect no errors. Otherwise a substring of the expected message.')
param expectedError string = ''

var profile = fw.vendorProfile(vendor)
var baseline = {
  vendor: vendor
  haMode: 'active-standby'
  licenseType: profile.defaultLicense
  supportsActiveStandby: profile.supportsActiveStandby
  skus: profile.skus
  displayName: profile.displayName
  addressSpace: '10.130.0.0/24'
  vmSize: 'Standard_D4s_v5'
  adminUsername: profile.defaultAdmin
  mgmtSourceCidrs: ['10.200.0.0/16']
}
var errors = clientFirewallErrors(shallowMerge([baseline, overrides]))

assert outcome = empty(expectedError) ? empty(errors) : contains(join(errors, ' | '), expectedError)
assert noUnrelatedErrors = empty(expectedError) || length(errors) == 1
