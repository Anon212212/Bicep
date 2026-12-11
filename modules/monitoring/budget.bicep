// [Cost] Monthly budget across the landing-zone resource groups of the
// connectivity subscription.

targetScope = 'subscription'

param name string
param amount int
@description('First day of a month, YYYY-MM-01. Fixed in the parameter file: a budget\'s start date is set once.')
param startDate string
param resourceGroupNames string[]
param contactEmails string[]
param actionGroupIds string[]

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: name
  properties: {
    category: 'Cost'
    amount: amount
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: '${startDate}T00:00:00Z'
    }
    filter: {
      dimensions: {
        name: 'ResourceGroupName'
        operator: 'In'
        values: resourceGroupNames
      }
    }
    notifications: {
      actual80: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: contactEmails
        contactGroups: actionGroupIds
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: contactEmails
        contactGroups: actionGroupIds
      }
      actual100: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 100
        thresholdType: 'Actual'
        contactEmails: contactEmails
        contactGroups: actionGroupIds
      }
    }
  }
}
