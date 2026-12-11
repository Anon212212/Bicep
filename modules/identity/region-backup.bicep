// Recovery Services vault for one identity region (backup resource group):
// zone- or geo-redundant, immutable, soft delete, Enhanced daily policy, every
// DC protected.

param location string
param tags object
param vaultName string
@allowed(['ZoneRedundant', 'GeoRedundant'])
param storageMode string
@description('Daily backup time (UTC), HH:mm.')
param backupTimeUtc string
@description('{name, id, resourceGroup} of each DC.')
param dcVms object[]
param logAnalyticsWorkspaceId string
param enableResourceLock bool

var runTime = '2024-01-01T${backupTimeUtc}:00Z'

resource vault 'Microsoft.RecoveryServices/vaults@2024-04-01' = {
  name: vaultName
  location: location
  tags: tags
  sku: {
    name: 'RS0'
    tier: 'Standard'
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    publicNetworkAccess: 'Enabled'
    redundancySettings: {
      // Can't be changed once items are protected.
      standardTierStorageRedundancy: storageMode
      crossRegionRestore: storageMode == 'GeoRedundant' ? 'Enabled' : 'Disabled'
    }
    securitySettings: {
      // Immutability blocks reducing retention or deleting recovery points
      // early. Lock it ("Locked") once the retention policy is final: that
      // step is irreversible.
      immutabilitySettings: {
        state: 'Unlocked'
      }
      softDeleteSettings: {
        softDeleteState: 'Enabled'
        softDeleteRetentionPeriodInDays: 14
      }
    }
    monitoringSettings: {
      azureMonitorAlertSettings: {
        alertsForAllJobFailures: 'Enabled'
      }
      classicAlertSettings: {
        alertsForCriticalOperations: 'Enabled'
      }
    }
  }
}

// Enhanced (V2) policy: required for Trusted Launch VMs. Retention stays inside
// the AD tombstone lifetime (180 days): older system-state backups can't be
// restored into a live forest.
resource policy 'Microsoft.RecoveryServices/vaults/backupPolicies@2024-04-01' = {
  parent: vault
  name: 'bkpol-dc-daily'
  properties: {
    backupManagementType: 'AzureIaasVM'
    policyType: 'V2'
    instantRpRetentionRangeInDays: 7
    timeZone: 'UTC'
    schedulePolicy: {
      schedulePolicyType: 'SimpleSchedulePolicyV2'
      scheduleRunFrequency: 'Daily'
      dailySchedule: {
        scheduleRunTimes: [runTime]
      }
    }
    retentionPolicy: {
      retentionPolicyType: 'LongTermRetentionPolicy'
      dailySchedule: {
        retentionTimes: [runTime]
        retentionDuration: {
          count: 30
          durationType: 'Days'
        }
      }
      weeklySchedule: {
        daysOfTheWeek: ['Sunday']
        retentionTimes: [runTime]
        retentionDuration: {
          count: 12
          durationType: 'Weeks'
        }
      }
      monthlySchedule: {
        retentionScheduleFormatType: 'Weekly'
        retentionScheduleWeekly: {
          daysOfTheWeek: ['Sunday']
          weeksOfTheMonth: ['First']
        }
        retentionTimes: [runTime]
        retentionDuration: {
          count: 5
          durationType: 'Months'
        }
      }
    }
  }
}

resource protectedDc 'Microsoft.RecoveryServices/vaults/backupFabrics/protectionContainers/protectedItems@2024-04-01' = [
  for dc in dcVms: {
    name: '${vault.name}/Azure/iaasvmcontainer;iaasvmcontainerv2;${dc.resourceGroup};${dc.name}/vm;iaasvmcontainerv2;${dc.resourceGroup};${dc.name}'
    properties: {
      protectedItemType: 'Microsoft.Compute/virtualMachines'
      policyId: policy.id
      sourceResourceId: dc.id
    }
  }
]

resource lock 'Microsoft.Authorization/locks@2020-05-01' = if (enableResourceLock) {
  name: 'lock-rsv'
  scope: vault
  properties: {
    level: 'CanNotDelete'
    notes: 'Tier-0 backups.'
  }
}

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'diag-to-law'
  scope: vault
  properties: {
    workspaceId: logAnalyticsWorkspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

output vaultId string = vault.id
