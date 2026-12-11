// Tier-0 Log Analytics workspace and the DC data collection rule
// (identity management resource group). Security event collection belongs to
// Defender for Identity / Sentinel.

param location string
param tags object
param name string
param sku string
param retentionDays int
param dcrName string
param enableResourceLock bool

resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    sku: {
      name: sku
    }
    retentionInDays: retentionDays
    features: {
      disableLocalAuth: true
    }
  }
}

resource lock 'Microsoft.Authorization/locks@2020-05-01' = if (enableResourceLock) {
  name: 'lock-law'
  scope: law
  properties: {
    level: 'CanNotDelete'
    notes: 'Tier-0 audit logs.'
  }
}

resource dcr 'Microsoft.Insights/dataCollectionRules@2023-03-11' = {
  name: dcrName
  location: location
  tags: tags
  kind: 'Windows'
  properties: {
    description: 'AD DS, DNS, DFSR and system events plus core performance counters from domain controllers.'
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
        streams: ['Microsoft-Event', 'Microsoft-Perf']
        destinations: ['law']
      }
    ]
    dataSources: {
      windowsEventLogs: [
        {
          name: 'ad-events'
          streams: ['Microsoft-Event']
          xPathQueries: [
            'Directory Service!*[System[(Level=1 or Level=2 or Level=3)]]'
            'DNS Server!*[System[(Level=1 or Level=2 or Level=3)]]'
            'DFS Replication!*[System[(Level=1 or Level=2 or Level=3)]]'
            'System!*[System[(Level=1 or Level=2 or Level=3)]]'
            'Application!*[System[(Level=1 or Level=2)]]'
          ]
        }
      ]
      performanceCounters: [
        {
          name: 'perf-core'
          streams: ['Microsoft-Perf']
          samplingFrequencyInSeconds: 60
          counterSpecifiers: [
            '\\Processor Information(_Total)\\% Processor Time'
            '\\Memory\\Available MBytes'
            '\\LogicalDisk(*)\\% Free Space'
            '\\NTDS\\LDAP Searches/sec'
            '\\NTDS\\DRA Pending Replication Synchronizations'
          ]
        }
      ]
    }
  }
}

output id string = law.id
output customerId string = law.properties.customerId
output dcrId string = dcr.id
