// [OpEx] Platform alerts (management resource group): firewall health and
// data path, firewall availability and CPU, NAT SNAT failures, Service Health
// and Resource Health.

param location string
param tags object
param alertPrefix string
param suffix string
@description('Region display name for Service Health, e.g. North Europe.')
param locationDisplayName string

param actionGroupIds string[]
@description('Internal load balancer (active-active), or empty.')
param ilbId string
param nvaVmIds string[]
param nvaCpuAlertThreshold int
@description('NAT Gateway, or empty.')
param natGatewayId string
param connectivityResourceGroupId string

var actions = [for id in actionGroupIds: { actionGroupId: id }]

// [Reliability] A firewall failed its health probe (capacity reduced).
resource ilbBackendHealth 'Microsoft.Insights/metricAlerts@2018-03-01' = if (!empty(ilbId)) {
  name: '${alertPrefix}-ilb-backend-health-${suffix}'
  location: 'global'
  tags: tags
  properties: {
    description: 'One or more firewalls are failing the ILB health probe.'
    severity: 1
    enabled: true
    scopes: [ilbId]
    evaluationFrequency: 'PT1M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'DipAvailability'
          metricNamespace: 'Microsoft.Network/loadBalancers'
          metricName: 'DipAvailability'
          timeAggregation: 'Average'
          operator: 'LessThan'
          threshold: 100
        }
      ]
    }
    actions: actions
  }
}

// [Reliability] ILB data path degraded: spoke traffic is affected.
resource ilbDatapath 'Microsoft.Insights/metricAlerts@2018-03-01' = if (!empty(ilbId)) {
  name: '${alertPrefix}-ilb-datapath-${suffix}'
  location: 'global'
  tags: tags
  properties: {
    description: 'ILB data path availability below 100%.'
    severity: 0
    enabled: true
    scopes: [ilbId]
    evaluationFrequency: 'PT1M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'VipAvailability'
          metricNamespace: 'Microsoft.Network/loadBalancers'
          metricName: 'VipAvailability'
          timeAggregation: 'Average'
          operator: 'LessThan'
          threshold: 100
        }
      ]
    }
    actions: actions
  }
}

// [Reliability] A firewall VM is unavailable.
resource nvaAvailability 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: '${alertPrefix}-nva-availability-${suffix}'
  location: 'global'
  tags: tags
  properties: {
    description: 'A firewall VM is reporting unavailable.'
    severity: 1
    enabled: true
    scopes: nvaVmIds
    targetResourceType: 'Microsoft.Compute/virtualMachines'
    targetResourceRegion: location
    evaluationFrequency: 'PT1M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.MultipleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'VmAvailabilityMetric'
          metricNamespace: 'Microsoft.Compute/virtualMachines'
          metricName: 'VmAvailabilityMetric'
          timeAggregation: 'Average'
          operator: 'LessThan'
          threshold: 1
        }
      ]
    }
    actions: actions
  }
}

// [Perf] Sustained firewall CPU: scale up (nvaSize) or out (nvaZones).
resource nvaCpu 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: '${alertPrefix}-nva-cpu-${suffix}'
  location: 'global'
  tags: tags
  properties: {
    description: 'Firewall CPU above ${nvaCpuAlertThreshold}% for 15 minutes: consider scaling.'
    severity: 2
    enabled: true
    scopes: nvaVmIds
    targetResourceType: 'Microsoft.Compute/virtualMachines'
    targetResourceRegion: location
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.MultipleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'PercentageCpu'
          metricNamespace: 'Microsoft.Compute/virtualMachines'
          metricName: 'Percentage CPU'
          timeAggregation: 'Average'
          operator: 'GreaterThan'
          threshold: nvaCpuAlertThreshold
        }
      ]
    }
    actions: actions
  }
}

// [Reliability/Perf] SNAT port exhaustion on the NAT Gateway.
resource natSnatFailures 'Microsoft.Insights/metricAlerts@2018-03-01' = if (!empty(natGatewayId)) {
  name: '${alertPrefix}-nat-snat-failures-${suffix}'
  location: 'global'
  tags: tags
  properties: {
    description: 'NAT Gateway is dropping connections (SNAT exhaustion): add public IPs.'
    severity: 2
    enabled: true
    scopes: [natGatewayId]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'SNATConnectionCount'
          metricNamespace: 'Microsoft.Network/natGateways'
          metricName: 'SNATConnectionCount'
          timeAggregation: 'Total'
          operator: 'GreaterThan'
          threshold: 0
          dimensions: [
            {
              name: 'ConnectionState'
              operator: 'Include'
              values: ['Failed']
            }
          ]
        }
      ]
    }
    actions: actions
  }
}

// [Reliability] Azure Service Health incidents and maintenance for this region.
resource serviceHealth 'Microsoft.Insights/activityLogAlerts@2020-10-01' = {
  name: '${alertPrefix}-service-health-${suffix}'
  location: 'global'
  tags: tags
  properties: {
    description: 'Service Health events affecting ${locationDisplayName}.'
    enabled: true
    scopes: [subscription().id]
    condition: {
      allOf: [
        {
          field: 'category'
          equals: 'ServiceHealth'
        }
        {
          anyOf: [
            {
              field: 'properties.impactedServices[*].ImpactedRegions[*].RegionName'
              containsAny: [locationDisplayName, 'Global']
            }
          ]
        }
      ]
    }
    actions: {
      actionGroups: actions
    }
  }
}

// [Reliability] Resource Health degradation of anything in the connectivity RG.
resource resourceHealth 'Microsoft.Insights/activityLogAlerts@2020-10-01' = {
  name: '${alertPrefix}-resource-health-${suffix}'
  location: 'global'
  tags: tags
  properties: {
    description: 'A connectivity resource became Degraded or Unavailable.'
    enabled: true
    scopes: [connectivityResourceGroupId]
    condition: {
      allOf: [
        {
          field: 'category'
          equals: 'ResourceHealth'
        }
        {
          anyOf: [
            { field: 'properties.currentHealthStatus', equals: 'Degraded' }
            { field: 'properties.currentHealthStatus', equals: 'Unavailable' }
          ]
        }
        {
          anyOf: [
            { field: 'properties.previousHealthStatus', equals: 'Available' }
          ]
        }
      ]
    }
    actions: {
      actionGroups: actions
    }
  }
}
