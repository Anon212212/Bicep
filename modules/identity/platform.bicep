// Tier-0 shared services in the dedicated identity subscription: management
// resource group, tier-0 Log Analytics, the subscription activity log, the
// tier-0 Key Vault (DC admin passwords) and the DC data collection rule.
//
// Kept separate from the platform workspace so lower-tier admins can't read
// or tamper with tier-0 security logs.

targetScope = 'subscription'

param location string
param tags object
param names object

param logAnalyticsSku string
@description('At least 365 days for tier-0 audit.')
param logRetentionDays int
param keyVaultAllowedIps string[]
param enableResourceLocks bool

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: names.rgIdentityMgmt
  location: location
  tags: tags
}

module workspace 'workspace.bicep' = {
  name: 'identity-workspace'
  scope: rg
  params: {
    location: location
    tags: tags
    name: names.identityLogAnalytics
    sku: logAnalyticsSku
    retentionDays: logRetentionDays
    dcrName: names.dcrDc
    enableResourceLock: enableResourceLocks
  }
}

// Identity subscription activity log → tier-0 workspace.
resource activityLog 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-activitylog-to-law'
  properties: {
    workspaceId: workspace.outputs.id
    logs: [
      for category in ['Administrative', 'Security', 'ServiceHealth', 'Alert', 'Recommendation', 'Policy', 'Autoscale', 'ResourceHealth']: {
        category: category
        enabled: true
      }
    ]
  }
}

module keyVault '../shared/key-vault.bicep' = {
  name: 'identity-key-vault'
  scope: rg
  params: {
    location: location
    tags: tags
    name: names.identityKeyVault
    sku: 'premium'
    allowedIps: keyVaultAllowedIps
    logAnalyticsWorkspaceId: workspace.outputs.id
    enableResourceLock: enableResourceLocks
    lockNotes: 'Tier-0 secrets.'
  }
}

output resourceGroupName string = rg.name
output logAnalyticsWorkspaceId string = workspace.outputs.id
output logAnalyticsCustomerId string = workspace.outputs.customerId
output dataCollectionRuleId string = workspace.outputs.dcrId
output keyVaultName string = keyVault.outputs.name
output keyVaultId string = keyVault.outputs.id
