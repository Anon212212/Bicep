// One domain controller (identity resource group): static NIC, NTDS data disk
// with host caching off, Trusted Launch VM, disk preparation, Azure Monitor
// Agent and a delete lock.
//
// Promotion is a deliberate, separate step: see docs/identity.md.

param location string
param tags object
param name string
@description('NetBIOS name, at most 15 characters.')
@maxLength(15)
param computerName string
param zone string
param subnetId string
@description('DCs must keep their IPs.')
param privateIp string

param vmSize string
param adminUsername string
@secure()
param adminPassword string
param imageSku string
param dataDiskSizeGb int
param hybridBenefit bool
param encryptionAtHost bool
param dataCollectionRuleId string
param enableResourceLock bool

// Prepare the data disk (F:) for NTDS/SYSVOL and install the AD DS + DNS role
// binaries. Stable text, so redeployments never re-run it.
var prepCommand = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Get-Disk | Where-Object PartitionStyle -eq \'RAW\' | Initialize-Disk -PartitionStyle GPT -PassThru | New-Partition -DriveLetter F -UseMaximumSize | Format-Volume -FileSystem NTFS -NewFileSystemLabel ADDS -Confirm:$false; Install-WindowsFeature AD-Domain-Services,DNS -IncludeManagementTools"'

resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = {
  name: 'nic-${name}'
  location: location
  tags: tags
  properties: {
    enableAcceleratedNetworking: true
    ipConfigurations: [
      {
        name: 'ipconfig'
        properties: {
          primary: true
          subnet: { id: subnetId }
          privateIPAllocationMethod: 'Static'
          privateIPAddress: privateIp
        }
      }
    ]
  }
}

// NTDS.dit, logs and SYSVOL live on a data disk with host caching OFF: a
// Microsoft requirement for AD DS on Azure, to avoid database corruption.
resource ntds 'Microsoft.Compute/disks@2024-03-02' = {
  name: 'disk-${name}-ntds'
  location: location
  tags: tags
  zones: [zone]
  sku: {
    name: 'Premium_LRS'
  }
  properties: {
    creationData: {
      createOption: 'Empty'
    }
    diskSizeGB: dataDiskSizeGb
  }
}

resource vm 'Microsoft.Compute/virtualMachines@2024-07-01' = {
  name: name
  location: location
  tags: tags
  zones: [zone]
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    hardwareProfile: {
      vmSize: vmSize
    }
    licenseType: hybridBenefit ? 'Windows_Server' : null
    // Trusted Launch.
    securityProfile: {
      securityType: 'TrustedLaunch'
      uefiSettings: {
        secureBootEnabled: true
        vTpmEnabled: true
      }
      encryptionAtHost: encryptionAtHost
    }
    osProfile: {
      computerName: computerName
      adminUsername: adminUsername
      adminPassword: adminPassword
      windowsConfiguration: {
        timeZone: 'UTC'
        provisionVMAgent: true
        enableAutomaticUpdates: true
        // Platform-orchestrated patching: zone and region aware, never both DCs at once.
        patchSettings: {
          patchMode: 'AutomaticByPlatform'
          assessmentMode: 'AutomaticByPlatform'
          automaticByPlatformSettings: {
            rebootSetting: 'IfRequired'
          }
        }
      }
    }
    storageProfile: {
      imageReference: {
        publisher: 'MicrosoftWindowsServer'
        offer: 'WindowsServer'
        sku: imageSku
        version: 'latest'
      }
      osDisk: {
        name: 'osdisk-${name}'
        createOption: 'FromImage'
        caching: 'ReadWrite'
        // Keep a DC's OS disk if the VM is ever deleted.
        deleteOption: 'Detach'
        managedDisk: {
          storageAccountType: 'Premium_LRS'
        }
      }
      dataDisks: [
        {
          lun: 0
          name: ntds.name
          createOption: 'Attach'
          caching: 'None'
          deleteOption: 'Detach'
          managedDisk: {
            id: ntds.id
          }
        }
      ]
    }
    networkProfile: {
      networkInterfaces: [
        {
          id: nic.id
          properties: { primary: true }
        }
      ]
    }
    diagnosticsProfile: {
      bootDiagnostics: {
        enabled: true
      }
    }
  }
}

resource prep 'Microsoft.Compute/virtualMachines/extensions@2024-07-01' = {
  parent: vm
  name: 'dc-prep'
  location: location
  tags: tags
  properties: {
    publisher: 'Microsoft.Compute'
    type: 'CustomScriptExtension'
    typeHandlerVersion: '1.10'
    autoUpgradeMinorVersion: true
    protectedSettings: {
      commandToExecute: prepCommand
    }
  }
}

resource ama 'Microsoft.Compute/virtualMachines/extensions@2024-07-01' = {
  parent: vm
  name: 'AzureMonitorWindowsAgent'
  location: location
  tags: tags
  properties: {
    publisher: 'Microsoft.Azure.Monitor'
    type: 'AzureMonitorWindowsAgent'
    typeHandlerVersion: '1.0'
    autoUpgradeMinorVersion: true
    enableAutomaticUpgrade: true
  }
  dependsOn: [prep]
}

resource dcra 'Microsoft.Insights/dataCollectionRuleAssociations@2023-03-11' = {
  name: 'dcra-${name}'
  scope: vm
  properties: {
    dataCollectionRuleId: dataCollectionRuleId
  }
}

resource lock 'Microsoft.Authorization/locks@2020-05-01' = if (enableResourceLock) {
  name: 'lock-${name}'
  scope: vm
  properties: {
    level: 'CanNotDelete'
    notes: 'Tier-0 domain controller. Demote before removal.'
  }
}

output vmId string = vm.id
