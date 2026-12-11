// active-standby: the managed identity the firewall pair uses to move the
// floating IPs through the Azure API, with a least-privilege custom role on
// the firewall resource group.

import { failoverRoleActions } from '../../lib/firewall.bicep'

param location string
param tags object
param identityName string
@description('Custom role name, unique in the tenant.')
param roleName string
param roleDescription string = 'Lets a firewall pair move floating private/public IPs between NICs and update UDRs on failover.'

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: identityName
  location: location
  tags: tags
}

resource role 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: guid(resourceGroup().id, roleName)
  properties: {
    roleName: roleName
    description: roleDescription
    type: 'CustomRole'
    permissions: [
      {
        actions: failoverRoleActions()
        notActions: []
      }
    ]
    assignableScopes: [resourceGroup().id]
  }
}

resource assignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(resourceGroup().id, identity.id, role.id)
  properties: {
    roleDefinitionId: role.id
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

output id string = identity.id
output name string = identity.name
output principalId string = identity.properties.principalId
output clientId string = identity.properties.clientId
