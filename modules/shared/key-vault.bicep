// Key Vault for generated admin passwords: RBAC, purge protection, 90-day soft
// delete, audit logs to Log Analytics.
//
// scripts/pre-deploy.sh creates the vault (with these settings) and seeds the
// secrets before the first deployment, because templates read the secrets
// with getSecret(). This module then keeps its configuration in code.

param location string
param tags object
param name string
@allowed(['standard', 'premium'])
param sku string
@description('Public IPs/CIDRs allowed through the vault firewall. Empty = public access allowed (RBAC still required).')
param allowedIps string[] = []
param logAnalyticsWorkspaceId string
param enableResourceLock bool
param lockNotes string = 'Holds generated admin passwords.'

resource kv 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: {
      family: 'A'
      name: sku
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 90
    enablePurgeProtection: true
    // Deployments read the admin passwords as Key Vault references.
    enabledForTemplateDeployment: true
    publicNetworkAccess: 'Enabled'
    networkAcls: {
      bypass: 'AzureServices'
      defaultAction: empty(allowedIps) ? 'Allow' : 'Deny'
      ipRules: [for ip in allowedIps: { value: ip }]
    }
  }
}

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: kv
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'audit', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

resource lock 'Microsoft.Authorization/locks@2020-05-01' = if (enableResourceLock) {
  name: 'lock-kv'
  scope: kv
  properties: {
    level: 'CanNotDelete'
    notes: lockNotes
  }
}

output id string = kv.id
output name string = kv.name
