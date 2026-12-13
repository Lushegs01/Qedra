// One Ubuntu 24.04 x86 VM for QEDRA (docs/DEPLOY_AZURE.md): Docker from Ubuntu's packages, a static public IP with
// an Azure DNS name (<dnsLabel>.<region>.cloudapp.azure.com) for Let's Encrypt, SSH limited to one address range,
// and only HTTP/HTTPS open to the internet. Deploying it creates billable resources in your subscription.

@description('Azure region. southafricanorth is the closest to Nigeria; any region works.')
param location string = resourceGroup().location

@description('Name prefix for every resource.')
@minLength(3)
@maxLength(20)
param name string = 'qedra'

@description('DNS label: the VM becomes <dnsLabel>.<region>.cloudapp.azure.com. Must be unique in the region.')
@minLength(3)
@maxLength(63)
param dnsLabel string

@description('VM size. Standard_B2ms (2 vCPU, 8 GiB) runs Guard and Verify scans; Guard alone fits Standard_B2s.')
param vmSize string = 'Standard_B2ms'

@description('Admin user name for SSH.')
param adminUsername string = 'qedra'

@description('SSH public key (contents of ~/.ssh/id_ed25519.pub). Password sign-in is disabled.')
@secure()
param sshPublicKey string

@description('Address range allowed to reach SSH, e.g. 203.0.113.7/32 (your own public IP). Never 0.0.0.0/0.')
param sshSourceCidr string

@description('OS disk size in GiB (images and scan work need room).')
@minValue(32)
param osDiskSizeGB int = 64

@description('Optional daily automatic shutdown time in UTC, e.g. 2200, to save money; empty disables it.')
param autoShutdownUtc string = ''

var cloudInit = '''
#cloud-config
package_update: true
package_upgrade: true
packages:
  - docker.io
  - docker-compose-v2
  - docker-buildx
  - git
  - python3
runcmd:
  - systemctl enable --now docker
  - usermod -aG docker ${ADMIN}
'''

resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: '${name}-nsg'
  location: location
  properties: {
    securityRules: [
      {
        name: 'ssh-admin-only'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: sshSourceCidr
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '22'
        }
      }
      {
        name: 'https'
        properties: {
          priority: 110
          direction: 'Inbound'
          access: 'Allow'
          protocol: '*'
          sourceAddressPrefix: 'Internet'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '443'
        }
      }
      {
        // Needed for the Let's Encrypt HTTP challenge and the redirect to HTTPS; Caddy serves nothing else on it.
        name: 'http-acme-redirect'
        properties: {
          priority: 120
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: 'Internet'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '80'
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${name}-vnet'
  location: location
  properties: {
    addressSpace: { addressPrefixes: [ '10.40.0.0/24' ] }
    subnets: [
      {
        name: 'default'
        properties: {
          addressPrefix: '10.40.0.0/26'
          networkSecurityGroup: { id: nsg.id }
        }
      }
    ]
  }
}

resource pip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: '${name}-ip'
  location: location
  sku: { name: 'Standard' }
  properties: {
    publicIPAllocationMethod: 'Static'
    dnsSettings: { domainNameLabel: dnsLabel }
  }
}

resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = {
  name: '${name}-nic'
  location: location
  properties: {
    ipConfigurations: [
      {
        name: 'ipconfig1'
        properties: {
          subnet: { id: vnet.properties.subnets[0].id }
          privateIPAllocationMethod: 'Dynamic'
          publicIPAddress: { id: pip.id }
        }
      }
    ]
  }
}

resource vm 'Microsoft.Compute/virtualMachines@2024-07-01' = {
  name: '${name}-vm'
  location: location
  properties: {
    hardwareProfile: { vmSize: vmSize }
    osProfile: {
      computerName: '${name}-vm'
      adminUsername: adminUsername
      customData: base64(replace(cloudInit, '\${ADMIN}', adminUsername))
      linuxConfiguration: {
        disablePasswordAuthentication: true
        ssh: {
          publicKeys: [
            {
              path: '/home/${adminUsername}/.ssh/authorized_keys'
              keyData: sshPublicKey
            }
          ]
        }
        patchSettings: { patchMode: 'ImageDefault' }
      }
    }
    storageProfile: {
      imageReference: {
        publisher: 'Canonical'
        offer: 'ubuntu-24_04-lts'
        sku: 'server'
        version: 'latest'
      }
      osDisk: {
        createOption: 'FromImage'
        diskSizeGB: osDiskSizeGB
        managedDisk: { storageAccountType: 'StandardSSD_LRS' }
        deleteOption: 'Delete'
      }
    }
    networkProfile: {
      networkInterfaces: [ { id: nic.id, properties: { deleteOption: 'Delete' } } ]
    }
    securityProfile: {
      securityType: 'TrustedLaunch'
      uefiSettings: { secureBootEnabled: true, vTpmEnabled: true }
    }
    diagnosticsProfile: { bootDiagnostics: { enabled: true } }
  }
}

resource shutdown 'Microsoft.DevTestLab/schedules@2018-09-15' = if (!empty(autoShutdownUtc)) {
  name: 'shutdown-computevm-${vm.name}'
  location: location
  properties: {
    status: 'Enabled'
    taskType: 'ComputeVmShutdownTask'
    dailyRecurrence: { time: empty(autoShutdownUtc) ? '2200' : autoShutdownUtc }
    timeZoneId: 'UTC'
    targetResourceId: vm.id
  }
}

output fqdn string = pip.properties.dnsSettings.fqdn
output publicIp string = pip.properties.ipAddress
output ssh string = 'ssh ${adminUsername}@${pip.properties.dnsSettings.fqdn}'
