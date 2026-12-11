// Example landing zone parameters. Copy it per environment and change the values.
// Subscription IDs and the SSH key come from environment variables so the same
// file works locally and in the pipeline (deploy.yml sets them from repository
// variables). Run scripts/pre-deploy.sh before deploying: it creates the Key
// Vaults, seeds the generated passwords and prints the parameters it decided.

using '../main.bicep'

// ── Required ────────────────────────────────────────────────────────────────
param orgPrefix = 'contoso'
param owner = 'platform-team@contoso.com'
param costCenter = 'CC-1234'
param nvaAdminSshPublicKey = readEnvironmentVariable('NVA_ADMIN_SSH_PUBLIC_KEY', 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleKeyReplaceMe0000000000000000000000 example')

param connectivitySubscriptionId = readEnvironmentVariable('AZURE_CONNECTIVITY_SUBSCRIPTION_ID', '00000000-0000-0000-0000-000000000000')
param identitySubscriptionId = readEnvironmentVariable('AZURE_IDENTITY_SUBSCRIPTION_ID', '11111111-1111-1111-1111-111111111111')
param sharedServicesSubscriptionId = readEnvironmentVariable('AZURE_SHARED_SUBSCRIPTION_ID', '44444444-4444-4444-4444-444444444444')
param productionSubscriptionId = readEnvironmentVariable('AZURE_PROD_SUBSCRIPTION_ID', '55555555-5555-5555-5555-555555555555')
param avdSubscriptionId = readEnvironmentVariable('AZURE_AVD_SUBSCRIPTION_ID', '66666666-6666-6666-6666-666666666666')

// false only for PR what-if runs: the plan identity can't read Key Vault secrets.
param useKeyVaultSecrets = bool(readEnvironmentVariable('USE_KEY_VAULT_SECRETS', 'true'))

// active-standby: the node that holds the floating VIP. pre-deploy.sh reads the
// live owner and exports NVA_VIP_NODE_INDEX so a redeploy never moves it back.
param nvaVipNodeIndex = int(readEnvironmentVariable('NVA_VIP_NODE_INDEX', '0'))

// ── Common ──────────────────────────────────────────────────────────────────
param environment = 'prod'
param location = 'northeurope'
param alertEmailAddresses = ['platform-oncall@contoso.com']
param monthlyBudgetAmount = 1500
param budgetStartDate = '2027-01-01'

// ── Firewall appliance ──────────────────────────────────────────────────────
// param nvaVendor = 'fortigate'      // linux | fortigate | paloalto | sonicwall | pfsense
// param nvaHaMode = 'active-standby' // active-active | active-standby | single
// param nvaLicenseType = 'byol'
// param nvaSize = 'Standard_D4s_v5'  // >= 4 vCPUs for vendor images
// param nvaAcceptMarketplaceTerms = true
// param nvaFortigateLicenseTokensSecretName = 'nva-fortigate-license-tokens'

// ── Spokes ──────────────────────────────────────────────────────────────────
param spokes = {
  shared: { addressSpace: '10.145.1.0/24', subscription: 'shared', subnetName: 'snet-shared-app' }
  prod: {
    addressSpace: '10.145.2.0/24'
    subscription: 'prod'
    subnetName: 'snet-prod-app'
    nsgRules: [
      { name: 'Allow-HTTPS-From-Hub', priority: 300, sourceAddressPrefixes: ['10.145.0.0/24'], destinationPortRanges: ['443'] }
    ]
  }
  avd: { addressSpace: '10.145.3.0/24', subscription: 'avd', subnetName: 'snet-avd-sessionhosts' }
}

// ── Identity (tier-0) ───────────────────────────────────────────────────────
param identityRegions = {
  primary: { location: 'northeurope', addressSpace: '10.145.4.0/24', dcZones: ['1', '2'] }
  secondary: { location: 'westeurope', addressSpace: '10.146.4.0/24', dcZones: ['1', '2'] }
}
// param identityDnsServers = ['10.145.4.4', '10.145.4.5', '10.146.4.4', '10.146.4.5'] // after promotion
// param identityAdminSourceCidrs = []   // PAW subnet
// param identityKeyVaultAllowedIps = [] // deployment agent IP

// ── DNS ─────────────────────────────────────────────────────────────────────
// The DNS Private Resolver is on by default: spokes use 10.145.0.164 and the
// private DNS zones for private endpoints live in rg-contoso-dns-prod-neu.
// param adDomainName = 'corp.contoso.com'   // after promotion: forwarded to every DC
// param dnsForwardingRules = {
//   onprem: { domain: 'corp.example.com.', targets: ['192.168.10.4', '192.168.10.5'] } // needs VPN/ExpressRoute
// }
// param enableDnsResolver = false           // Azure DNS only (saves the resolver endpoints)

// ── Reliability / security / cost trade-offs ────────────────────────────────
// param nvaZones = ['1', '2', '3']
// param nvaEncryptionAtHost = true      // register Microsoft.Compute/EncryptionAtHost first
// param ddosProtectionPlanId = '/subscriptions/.../ddosProtectionPlans/ddos-plan'
// param bastionSku = 'Basic'
// param logRetentionDays = 30
// param logDailyQuotaGb = 5

param tags = {
  'business-unit': 'it'
}
