// [Reliability] Domain controller availability, one alert per identity region
// (identity management resource group).

param tags object
param alertPrefix string
param environment string
@description('{key, location, vmIds} per identity region.')
param regions object[]
param actionGroupIds string[]

resource dcAvailability 'Microsoft.Insights/metricAlerts@2018-03-01' = [
  for r in regions: {
    name: '${alertPrefix}-dc-availability-${r.key}-${environment}'
    location: 'global'
    tags: tags
    properties: {
      description: 'A domain controller in ${r.location} is unavailable.'
      severity: 1
      enabled: true
      scopes: r.vmIds
      targetResourceType: 'Microsoft.Compute/virtualMachines'
      targetResourceRegion: r.location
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
      actions: [for id in actionGroupIds: { actionGroupId: id }]
    }
  }
]
