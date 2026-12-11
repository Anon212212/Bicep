"""A fictional tenant for demos, screenshots and UI tests (LZDESIGNER_DEMO=1).

Mimics the ArmClient methods used by the pre-flight and brownfield import
with plausible data: an existing VNet that overlaps the default production
spoke, no Network Watcher in West Europe, EncryptionAtHost not registered,
and a deployed landing zone (FortiGate active/standby, four spokes) whose
earlier `sandbox` spoke was removed from the design but is still in Azure.
"""

CONN = "00000000-0000-0000-0000-000000000000"
IDENT = "11111111-1111-1111-1111-111111111111"
OWNER = "/providers/Microsoft.Authorization/roleDefinitions/8e3af657-a8ff-443c-a75c-2fe8c4bcb635"


SHARED = "44444444-4444-4444-4444-444444444444"
PROD = "55555555-5555-5555-5555-555555555555"
AVD = "66666666-6666-6666-6666-666666666666"
SANDBOX = "22222222-2222-2222-2222-222222222222"
SSH_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAABAgMEBQYHCAkKCwwNDg8QERITFBUWFxgZGhscHR4f nvaadmin@contoso"


def _typed(params: dict) -> dict:
    """Parameters as Azure returns them on a deployment: {"name": {"type": ..., "value": ...}}."""
    kinds = {bool: "Bool", int: "Int", float: "Int", str: "String", list: "Array", dict: "Object"}
    return {k: {"type": kinds.get(type(v), "Object"), "value": v} for k, v in params.items()}


DEPLOYED = {
    "orgPrefix": "contoso", "environment": "prod", "location": "northeurope",
    "owner": "platform-team@contoso.com", "costCenter": "CC-1234", "tags": {"workload-tier": "platform"},
    "connectivitySubscriptionId": CONN, "identitySubscriptionId": IDENT,
    "sharedServicesSubscriptionId": SHARED, "productionSubscriptionId": PROD, "avdSubscriptionId": AVD,
    "hubAddressSpace": "10.145.0.0/24", "enableNatGateway": True, "nvaMgmtSourceCidrs": [],
    "spokes": {
        "shared": {"addressSpace": "10.145.1.0/24", "subscription": "shared", "subnetName": "snet-shared-app"},
        "prod": {"addressSpace": "10.145.2.0/24", "subscription": "prod", "subnetName": "snet-prod-app",
                 "nsgRules": [{"name": "allow-https-from-hub", "priority": 300, "direction": "Inbound",
                               "access": "Allow", "protocol": "Tcp", "sourceAddressPrefixes": ["10.145.0.0/24"],
                               "destinationPortRanges": ["443"]}]},
        "avd": {"addressSpace": "10.145.3.0/24", "subscription": "avd", "subnetName": "snet-avd-sessionhosts"},
        "web": {"addressSpace": "10.145.5.0/24", "subscription": "connectivity"},
    },
    "zones": ["1", "2", "3"], "nvaZones": ["1", "2"], "enableResourceLocks": True,
    "nvaVendor": "fortigate", "nvaHaMode": "active-standby", "nvaLicenseType": "",
    "nvaAcceptMarketplaceTerms": True, "nvaAdminUsername": "nvaadmin", "nvaAdminSshPublicKey": SSH_KEY,
    "nvaSize": "Standard_D4s_v5", "nvaCpuAlertThreshold": 75, "nvaEncryptionAtHost": False,
    "ddosProtectionPlanId": "", "bastionSku": "Standard",
    "identityRegions": {
        "primary": {"location": "northeurope", "addressSpace": "10.145.4.0/24", "dcZones": ["1", "2"]},
        "secondary": {"location": "westeurope", "addressSpace": "10.146.4.0/24", "dcZones": ["1", "2"]},
    },
    "dcSize": "Standard_D2s_v5", "dcAdminUsername": "dcadmin", "dcImageSku": "2025-datacenter-azure-edition",
    "dcDataDiskSizeGb": 64, "dcHybridBenefit": True, "identityAdminSourceCidrs": [],
    "identityAllowHubBastion": True, "identityDnsServers": [], "identityKeyVaultAllowedIps": [],
    "identityBackupStorageMode": "ZoneRedundant",
    "logRetentionDays": 365, "logDailyQuotaGb": -1, "enableFlowLogs": True, "flowLogRetentionDays": 90,
    "alertEmailAddresses": ["soc@contoso.com"], "monthlyBudgetAmount": 2500, "budgetStartDate": "2026-01-01",
    # pipeline values and template defaults Azure records with every deployment
    "useKeyVaultSecrets": True, "nvaVipNodeIndex": 1,
    "logAnalyticsSku": "PerGB2018", "networkWatcherName": "", "networkWatcherResourceGroup": "NetworkWatcherRG",
    "nvaFortigateLicenseTokensSecretName": "fortiflex-tokens",
    "nvaFortigateInternalCidrs": ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"],
    "nvaPaloAltoBootstrapAccessKeySecretName": "", "nvaPaloAltoMgmtInterfaceSwap": False, "nvaCustomData": "",
    "nvaMarketplaceOffer": "", "nvaMarketplaceSku": "",
}
# The design before the sandbox spoke was removed (the deployment that created it).
EARLIER = {**DEPLOYED, "spokes": {**DEPLOYED["spokes"],
                                  "sandbox": {"addressSpace": "10.145.6.0/24", "subscription": "connectivity"}}}

VNETS = [  # name, subscription, resource group, location, address prefixes
    ("vnet-contoso-hub-prod-neu", CONN, "rg-contoso-connectivity-prod-neu", "northeurope", ["10.145.0.0/24"]),
    ("vnet-contoso-web-prod-neu", CONN, "rg-contoso-web-prod-neu", "northeurope", ["10.145.5.0/24"]),
    ("vnet-contoso-sandbox-prod-neu", CONN, "rg-contoso-sandbox-prod-neu", "northeurope", ["10.145.6.0/24"]),
    ("vnet-legacy-apps", CONN, "rg-legacy-apps", "northeurope", ["10.145.2.0/24"]),
    ("vnet-contoso-shared-prod-neu", SHARED, "rg-contoso-shared-prod-neu", "northeurope", ["10.145.1.0/24"]),
    ("vnet-contoso-prod-prod-neu", PROD, "rg-contoso-prod-prod-neu", "northeurope", ["10.145.2.0/24"]),
    ("vnet-contoso-avd-prod-neu", AVD, "rg-contoso-avd-prod-neu", "northeurope", ["10.145.3.0/24"]),
    ("vnet-contoso-identity-prod-neu", IDENT, "rg-contoso-identity-prod-neu", "northeurope", ["10.145.4.0/24"]),
    ("vnet-contoso-identity-prod-weu", IDENT, "rg-contoso-identity-prod-weu", "westeurope", ["10.146.4.0/24"]),
    ("vnet-sandbox-dev", SANDBOX, "rg-sandbox", "westeurope", ["10.146.0.0/16"]),
]


class DemoTenant:
    def principal(self):
        return {"object_id": "demo-user", "tenant_id": "contoso.onmicrosoft.com", "name": "platform.admin@contoso.com"}

    def subscriptions(self):
        return [
            {"subscriptionId": CONN, "displayName": "sub-connectivity-prod", "state": "Enabled"},
            {"subscriptionId": IDENT, "displayName": "sub-identity-prod", "state": "Enabled"},
            {"subscriptionId": "44444444-4444-4444-4444-444444444444", "displayName": "sub-shared-services-prod", "state": "Enabled"},
            {"subscriptionId": "55555555-5555-5555-5555-555555555555", "displayName": "sub-production-workloads", "state": "Enabled"},
            {"subscriptionId": "66666666-6666-6666-6666-666666666666", "displayName": "sub-avd-prod", "state": "Enabled"},
            {"subscriptionId": "22222222-2222-2222-2222-222222222222", "displayName": "sub-sandbox", "state": "Enabled"},
        ]

    def role_assignments(self, sub, principal_id):
        return [{"properties": {"scope": f"/subscriptions/{sub}", "roleDefinitionId": f"/subscriptions/{sub}{OWNER}"}}]

    def vnets(self, sub):
        return [{"name": n, "location": loc, "properties": {"addressSpace": {"addressPrefixes": list(p)}}}
                for n, s, _, loc, p in VNETS if s == sub]

    def resource_graph(self, query):
        return [{"name": n, "subscriptionId": s, "resourceGroup": rg, "location": loc, "addressPrefixes": list(p)}
                for n, s, rg, loc, p in VNETS]

    def deployments(self, sub):
        if sub != CONN:
            return []
        def dep(name, when, params, state="Succeeded"):
            return {"name": name, "properties": {"timestamp": when, "provisioningState": state,
                                                 "parameters": _typed(params)}}
        return [
            dep("lz-3f9c2a7d41b0", "2026-11-28T14:02:11Z", DEPLOYED),
            dep("lz-a81e5c09d2f4", "2026-10-02T09:15:40Z", EARLIER),
            dep("NetworkWatcher-northeurope", "2026-09-30T08:00:00Z", {"location": "northeurope"}),
        ]

    def network_watchers(self, sub):
        return [{"name": "NetworkWatcher_northeurope", "location": "northeurope",
                 "id": f"/subscriptions/{sub}/resourceGroups/NetworkWatcherRG/providers/Microsoft.Network/networkWatchers/NetworkWatcher_northeurope"}]

    def feature_state(self, sub, namespace, feature):
        return "NotRegistered"

    def marketplace_terms_accepted(self, sub, publisher, offer, plan):
        return publisher in ("fortinet", "paloaltonetworks")   # SonicWall / pfSense not yet accepted

    def vm_skus(self, sub, location):
        def sku(name, vcpus):
            return {"resourceType": "virtualMachines", "name": name, "family": "standardDSv5Family",
                    "locationInfo": [{"zones": ["1", "2", "3"]}], "restrictions": [],
                    "capabilities": [{"name": "vCPUs", "value": str(vcpus)}]}
        return [sku("Standard_D2s_v5", 2), sku("Standard_D4s_v5", 4), sku("Standard_D8s_v5", 8)]

    def usages(self, sub, location):
        return [{"name": {"value": "standardDSv5Family"}, "currentValue": 4, "limit": 50},
                {"name": {"value": "cores"}, "currentValue": 10, "limit": 100}]
