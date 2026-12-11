// VNet flow log + Traffic Analytics (NSG flow logs are retired; VNet flow logs
// replace them). Deploy into the Network Watcher resource group of the
// subscription that holds the VNet.

param location string
param tags object
param name string
param networkWatcherName string
param targetVnetId string
@description('Flow-log storage account (same region; may be in another subscription of the tenant).')
param storageAccountId string
param retentionDays int
param logAnalyticsWorkspaceId string
@description('Log Analytics workspace GUID (customerId).')
param logAnalyticsCustomerId string
param logAnalyticsLocation string

resource watcher 'Microsoft.Network/networkWatchers@2024-05-01' existing = {
  name: networkWatcherName
}

resource flowLog 'Microsoft.Network/networkWatchers/flowLogs@2024-05-01' = {
  parent: watcher
  name: name
  location: location
  tags: tags
  properties: {
    targetResourceId: targetVnetId
    storageId: storageAccountId
    enabled: true
    format: {
      type: 'JSON'
      version: 2
    }
    retentionPolicy: {
      enabled: true
      days: retentionDays
    }
    flowAnalyticsConfiguration: {
      networkWatcherFlowAnalyticsConfiguration: {
        enabled: true
        workspaceId: logAnalyticsCustomerId
        workspaceRegion: logAnalyticsLocation
        workspaceResourceId: logAnalyticsWorkspaceId
        trafficAnalyticsInterval: 10
      }
    }
  }
}
