import re
from pathlib import Path

from lzdesigner import bicepparam
from lzdesigner.model import NsgRule

ROOT = Path(__file__).resolve().parents[2]
MAIN_PARAMS = set(re.findall(r"^param (\w+) ", (ROOT / "main.bicep").read_text(), re.M))

# main.bicep parameters the designer deliberately leaves at their defaults.
NOT_EXPOSED = {
    "logAnalyticsSku", "networkWatcherName", "networkWatcherResourceGroup",
    # Vendor bootstrap: secret names, custom data and Marketplace overrides are set by hand when needed.
    "nvaFortigateLicenseTokensSecretName", "nvaFortigateInternalCidrs", "nvaPaloAltoBootstrap",
    "nvaPaloAltoBootstrapAccessKeySecretName", "nvaPaloAltoMgmtInterfaceSwap", "nvaCustomData",
    "nvaMarketplaceOffer", "nvaMarketplaceSku",
}
# Written from the environment for the pipeline (always present).
PIPELINE = {"useKeyVaultSecrets", "nvaVipNodeIndex"}


def written_params(text: str) -> set[str]:
    return set(re.findall(r"^param (\w+) =", text, re.M))


def test_every_designer_value_is_a_bicep_parameter(cfg):
    assert set(bicepparam.param_values(cfg)) <= MAIN_PARAMS
    assert written_params(bicepparam.render(cfg)) <= MAIN_PARAMS


def test_every_bicep_parameter_is_covered(cfg):
    covered = set(bicepparam.param_values(cfg)) | PIPELINE
    assert MAIN_PARAMS - covered == NOT_EXPOSED


def test_uses_main_bicep_and_pipeline_variables(cfg):
    text = bicepparam.render(cfg)
    assert "\nusing '../main.bicep'\n" in text
    assert ("param identitySubscriptionId = readEnvironmentVariable('AZURE_IDENTITY_SUBSCRIPTION_ID', "
            "'11111111-1111-1111-1111-111111111111')") in text
    assert "param useKeyVaultSecrets = bool(readEnvironmentVariable('USE_KEY_VAULT_SECRETS', 'true'))" in text
    assert "param nvaVipNodeIndex = int(readEnvironmentVariable('NVA_VIP_NODE_INDEX', '0'))" in text
    assert "ddosProtectionPlanId" not in text     # empty → template default


def test_strings_are_escaped(cfg):
    cfg.owner = "it's ${team}\\x"
    assert "param owner = 'it\\'s \\${team}\\\\x'" in bicepparam.render(cfg)


def test_tags_with_hyphens_are_quoted(cfg):
    cfg.tags = {"business-unit": "it", "app": "lz"}
    text = bicepparam.render(cfg)
    assert "  'business-unit': 'it'\n" in text and "  app: 'lz'\n" in text


def test_shapes(cfg):
    cfg.spokes[0].nsg_rules = [NsgRule("Allow-HTTPS", 300, ["10.145.0.0/24"], ["443"])]
    v = bicepparam.param_values(cfg)
    assert v["spokes"]["shared"]["nsgRules"][0] == {
        "name": "Allow-HTTPS", "priority": 300, "direction": "Inbound", "access": "Allow", "protocol": "Tcp",
        "sourceAddressPrefixes": ["10.145.0.0/24"], "destinationPortRanges": ["443"]}
    assert "nsgRules" not in v["spokes"]["prod"]
    assert v["identityRegions"]["primary"] == {"location": "northeurope", "addressSpace": "10.145.4.0/24",
                                               "dcZones": ["1", "2"]}
    assert isinstance(v["logDailyQuotaGb"], int) and isinstance(v["monthlyBudgetAmount"], int)


def test_budget_start_only_with_a_budget(cfg):
    assert "budgetStartDate" not in bicepparam.render(cfg)
    cfg.monthly_budget_amount = 1500
    assert re.search(r"^param budgetStartDate = '\d{4}-\d{2}-01'$", bicepparam.render(cfg), re.M)


def test_firewall_vendor(cfg):
    cfg.set_nva_vendor("fortigate")
    cfg.nva_ha_mode = "active-standby"
    v = bicepparam.param_values(cfg)
    assert (v["nvaVendor"], v["nvaHaMode"], v["nvaSize"]) == ("fortigate", "active-standby", "Standard_D4s_v5")
    assert v["nvaLicenseType"] is None               # vendor default
    cfg.set_nva_vendor("linux")
    assert "nvaAcceptMarketplaceTerms" not in bicepparam.render(cfg)


def test_unused_landing_zone_subscriptions_are_omitted(cfg):
    for sp in cfg.spokes:
        sp.subscription = "connectivity"
    cfg.shared_services_subscription_id = ""
    assert "sharedServicesSubscriptionId" not in bicepparam.render(cfg)


def test_dns_defaults_are_left_to_the_template(cfg):
    text = bicepparam.render(cfg)
    assert "param enableDnsResolver = true" in text
    assert "privateDnsZones" not in text and "adDomainName" not in text and "dnsForwardingRules" not in text


def test_dns_choices_are_written(cfg):
    from lzdesigner.model import DnsRule
    cfg.ad_domain_name = "corp.contoso.com"
    cfg.dns_forwarding_rules = [DnsRule("onprem", "corp.example.com.", ["192.168.10.4"])]
    cfg.private_dns_zones = ["privatelink.vaultcore.azure.net"]
    values = bicepparam.param_values(cfg)
    assert values["adDomainName"] == "corp.contoso.com"
    assert values["dnsForwardingRules"] == {"onprem": {"domain": "corp.example.com.", "targets": ["192.168.10.4"]}}
    assert values["privateDnsZones"] == ["privatelink.vaultcore.azure.net"]
    cfg.private_dns_zones = []
    assert bicepparam.param_values(cfg)["privateDnsZones"] == []


def test_matches_ignores_the_generation_time_but_not_the_design(cfg):
    text = bicepparam.render(cfg)
    later = re.sub(r"on \d{4}-\d\d-\d\d \d\d:\d\d UTC", "on 2099-01-01 00:00 UTC", text)
    assert later != text and bicepparam.matches(later, cfg)
    cfg.log_retention_days += 1
    assert not bicepparam.matches(text, cfg)
    assert not bicepparam.matches(None, cfg)
