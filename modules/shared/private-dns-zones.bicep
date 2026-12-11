// Central private DNS zones for private endpoints (DNS resource group in the
// connectivity subscription), linked to the hub VNet. Spokes resolve them
// through the DNS Private Resolver's inbound endpoint, so no spoke needs its own
// link, and a private endpoint anywhere in the landing zone registers its record
// in one place (Azure Policy can do that automatically).

param tags object
@description('Zone names, e.g. privatelink.vaultcore.azure.net.')
param zones string[]
param hubVnetId string
param enableResourceLocks bool

resource zone 'Microsoft.Network/privateDnsZones@2024-06-01' = [
  for z in zones: {
    name: z
    location: 'global'
    tags: tags
  }
]

resource hubLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [
  for (z, i) in zones: {
    parent: zone[i]
    name: 'vnetlink-hub'
    location: 'global'
    tags: tags
    properties: {
      registrationEnabled: false
      virtualNetwork: { id: hubVnetId }
    }
  }
]

// [Reliability] Deleting a zone breaks name resolution for every private endpoint in it.
resource lock 'Microsoft.Authorization/locks@2020-05-01' = if (enableResourceLocks) {
  name: 'lock-private-dns'
  properties: {
    level: 'CanNotDelete'
    notes: 'Private DNS zones for every private endpoint in the landing zone. Set enableResourceLocks = false to tear down.'
  }
}

output zoneIds object = toObject(zones, z => z, z => resourceId('Microsoft.Network/privateDnsZones', z))
