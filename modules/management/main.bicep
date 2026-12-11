// Management resource group (connectivity subscription): central Log Analytics,
// flow-log storage, the firewall guest-telemetry DCR and the platform action group.

param location string
param tags object
param names object

param logAnalyticsSku string
param logRetentionDays int
param logDailyQuotaGb int
param enableFlowLogs bool
param alertEmailAddresses string[]
param enableResourceLocks bool

resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: names.logAnalytics
  location: location
  tags: tags
  properties: {
    sku: {
      name: logAnalyticsSku
    }
    retentionInDays: logRetentionDays
    workspaceCapping: {
      dailyQuotaGb: logDailyQuotaGb
    }
    features: {
      // [Security] Entra ID-only ingestion and query (no workspace keys).
      disableLocalAuth: true
    }
  }
}

// [Reliability] Platform audit and security logs.
resource lawLock 'Microsoft.Authorization/locks@2020-05-01' = if (enableResourceLocks) {
  name: 'lock-law'
  scope: law
  properties: {
    level: 'CanNotDelete'
    notes: 'Platform audit and security logs. Set enableResourceLocks = false to tear down.'
  }
}

// [Security/OpEx] VNet flow logs land here (Network Watcher writes as a trusted
// Azure service). ZRS survives a zone outage.
resource flowLogStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = if (enableFlowLogs) {
  name: names.flowLogStorage
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_ZRS'
  }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowCrossTenantReplication: false
    defaultToOAuthAuthentication: true
    // Kept on for Network Watcher compatibility; nothing in this repo uses keys.
    allowSharedKeyAccess: true
    publicNetworkAccess: 'Enabled'
    networkAcls: {
      defaultAction: 'Deny'
      bypass: 'AzureServices, Logging, Metrics'
    }
  }
}

// [OpEx] Syslog and performance counters from the built-in Linux NVAs.
resource dcrNva 'Microsoft.Insights/dataCollectionRules@2023-03-11' = {
  name: names.dcrNva
  location: location
  tags: tags
  kind: 'Linux'
  properties: {
    description: 'Syslog and performance counters from the NVAs.'
    destinations: {
      logAnalytics: [
        {
          name: 'law'
          workspaceResourceId: law.id
        }
      ]
    }
    dataFlows: [
      {
        streams: ['Microsoft-Syslog', 'Microsoft-Perf']
        destinations: ['law']
      }
    ]
    dataSources: {
      syslog: [
        {
          // Sign-ins and sudo at Info and above, for audit.
          name: 'syslog-auth'
          streams: ['Microsoft-Syslog']
          facilityNames: ['auth', 'authpriv']
          logLevels: ['Info', 'Notice', 'Warning', 'Error', 'Critical', 'Alert', 'Emergency']
        }
        {
          name: 'syslog-system'
          streams: ['Microsoft-Syslog']
          facilityNames: ['daemon', 'kern', 'syslog', 'user']
          logLevels: ['Warning', 'Error', 'Critical', 'Alert', 'Emergency']
        }
      ]
      performanceCounters: [
        {
          name: 'perf-core'
          streams: ['Microsoft-Perf']
          samplingFrequencyInSeconds: 60
          counterSpecifiers: [
            'Processor(*)\\% Processor Time'
            'Memory(*)\\% Used Memory'
            'Network(*)\\Total Bytes Transmitted'
            'Network(*)\\Total Bytes Received'
            'Logical Disk(*)\\% Used Space'
          ]
        }
      ]
    }
  }
}

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = if (!empty(alertEmailAddresses)) {
  name: names.actionGroup
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'lz-platform'
    enabled: true
    emailReceivers: [
      for (email, i) in alertEmailAddresses: {
        name: 'email-${i}'
        emailAddress: email
        useCommonAlertSchema: true
      }
    ]
  }
}

output logAnalyticsWorkspaceId string = law.id
output logAnalyticsCustomerId string = law.properties.customerId
output flowLogStorageId string = enableFlowLogs ? flowLogStorage.id : ''
output dcrNvaId string = dcrNva.id
output actionGroupIds string[] = empty(alertEmailAddresses) ? [] : [actionGroup.id]
