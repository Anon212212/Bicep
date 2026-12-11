"""Brownfield import: rebuild a design from a deployment, compare, inventory, free space."""

import copy
import io
import json
import os
import subprocess
import sys

import pytest

from conftest import ROOT, needs_bicep
from lzdesigner import azure, bicepparam, brownfield, compliance
from lzdesigner.brownfield import HIGH, INFO, WARN, Vnet
from lzdesigner.demo import CONN, DEPLOYED, DemoTenant
from lzdesigner.model import DnsRule, NsgRule


def deployed_from(cfg) -> dict:
    """The parameters Azure would record for deploying `cfg`: omitted ones at the template default."""
    return {p: (brownfield.OMITTED.get(p) if v is None else v) for p, v in bicepparam.param_values(cfg).items()}


def changes(cfg, deployed):
    return {(c.area, c.what): c for c in brownfield.compare(deployed, cfg)}


# ---------------------------------------------------------------- deployment → design
@pytest.mark.parametrize("setup", [
    lambda c: None,
    lambda c: (c.set_nva_vendor("fortigate"), setattr(c, "nva_ha_mode", "active-standby"),
               setattr(c, "nva_license_type", "payg"), setattr(c, "nva_accept_marketplace_terms", True)),
    lambda c: (c.apply_resilience("maximum"), c.add_identity_region(), c.add_spoke("web"),
               setattr(c.spokes[-1], "nsg_rules", [NsgRule("Allow-HTTPS", 300, ["10.145.0.0/24"], ["443"])])),
    lambda c: (setattr(c, "ad_domain_name", "corp.contoso.com"),
               setattr(c, "dns_forwarding_rules", [DnsRule("onprem", "corp.example.com.", ["192.168.10.4"])]),
               setattr(c, "private_dns_zones", ["privatelink.vaultcore.azure.net"])),
    lambda c: (setattr(c, "monthly_budget_amount", 1500), setattr(c, "budget_start_date", "2026-01-01"),
               setattr(c, "tags", {"data-class": "internal"}), setattr(c, "alert_email_addresses", ["soc@contoso.com"])),
])
def test_round_trip_reproduces_every_parameter(cfg, setup):
    setup(cfg)
    rebuilt, notes = brownfield.config_from_parameters(deployed_from(cfg), base=cfg)
    assert bicepparam.param_values(rebuilt) == bicepparam.param_values(cfg)
    assert rebuilt.auto_addressing and rebuilt.network_base == cfg.network_base
    assert rebuilt.resilience == cfg.matching_preset()
    assert notes == []
    assert brownfield.compare(deployed_from(cfg), rebuilt) == []


def test_manual_address_plan_switches_manual_addressing_on(cfg):
    deployed = deployed_from(cfg)
    deployed["spokes"]["prod"]["addressSpace"] = "10.145.20.0/24"
    rebuilt, notes = brownfield.config_from_parameters(deployed)
    assert not rebuilt.auto_addressing
    assert rebuilt.spokes[1].address_space == "10.145.20.0/24"
    assert any("manual addressing" in n for n in notes)


def test_designer_only_settings_come_from_the_current_design(cfg):
    cfg.frameworks = ["WAF", "DORA"]
    cfg.github_repo, cfg.github_environment = "contoso/lz", "prod-eu"
    cfg.spokes[0].description = "Shared platform"
    rebuilt, notes = brownfield.config_from_parameters(deployed_from(cfg), base=cfg)
    assert (rebuilt.frameworks, rebuilt.github_repo, rebuilt.github_environment) == (["WAF", "DORA"], "contoso/lz", "prod-eu")
    assert rebuilt.spokes[0].description == "Shared platform"
    _, notes = brownfield.config_from_parameters(deployed_from(cfg))
    assert any("Compliance frameworks aren't stored" in n for n in notes)


def test_settings_the_designer_cannot_carry_are_reported(cfg):
    deployed = {**deployed_from(cfg), "nvaCustomData": "#cloud-config", "futureParam": 1,
                "useKeyVaultSecrets": True, "nvaVipNodeIndex": 1}
    deployed["identityRegions"]["primary"]["nextHopIp"] = "10.145.0.40"
    _, notes = brownfield.config_from_parameters(deployed, base=cfg)
    text = " ".join(notes)
    assert "nvaCustomData" in text and "futureParam" in text and "nextHopIp" in text
    assert "useKeyVaultSecrets" not in text and "nvaVipNodeIndex" not in text
    assert changes(cfg, deployed)[("Not managed by the designer", "nvaCustomData")].risk == WARN


def test_demo_deployment_imports_cleanly():
    cfg, notes = brownfield.config_from_parameters(DEPLOYED)
    compliance.enforce(cfg)
    assert (cfg.nva_vendor, cfg.nva_ha_mode, len(cfg.spokes)) == ("fortigate", "active-standby", 4)
    assert cfg.auto_addressing and cfg.budget_start_date == "2026-01-01"
    assert [(c.what, c.risk) for c in brownfield.compare(DEPLOYED, cfg)] == [("nvaFortigateLicenseTokensSecretName", WARN)]


@needs_bicep
def test_imports_what_bicep_build_params_produces(cfg, param_file):
    """Deployments record the parameters exactly as build-params resolves them."""
    cfg.set_nva_vendor("paloalto")
    cfg.add_spoke("web")
    path = param_file(bicepparam.render(cfg))
    env = {k: v for k, v in os.environ.items() if k not in bicepparam.FROM_ENVIRONMENT.values()}
    proc = subprocess.run(["bicep", "build-params", str(path), "--stdout"], capture_output=True, text=True,
                          timeout=180, env=env)
    assert proc.returncode == 0, proc.stderr
    raw = json.loads(json.loads(proc.stdout)["parametersJson"])["parameters"]
    rebuilt, _ = brownfield.config_from_parameters(brownfield.plain_parameters(raw), base=cfg)
    assert bicepparam.param_values(rebuilt) == bicepparam.param_values(cfg)


@needs_bicep
def test_defaults_match_main_bicep():
    proc = subprocess.run(["bicep", "build", str(ROOT / "main.bicep"), "--stdout"], capture_output=True, text=True,
                          timeout=180)
    assert proc.returncode == 0, proc.stderr
    params = json.loads(proc.stdout)["parameters"]
    sys.path.insert(0, str(ROOT / "scripts"))
    import lz_plan   # evaluates az.environment() defaults for Azure public cloud
    for name, default in {**brownfield.UNMANAGED_DEFAULTS, **brownfield.OMITTED}.items():
        assert lz_plan.evaluate_default(params[name].get("defaultValue")) == default, name
    exposed = set(brownfield.FIELD_FOR) | set(brownfield.UNMANAGED_DEFAULTS) | brownfield.PIPELINE
    assert exposed == set(params), "a main.bicep parameter isn't handled by the import"


# ---------------------------------------------------------------- deployments
def test_find_deployments_keeps_landing_zones_newest_first():
    found = brownfield.find_deployments(DemoTenant(), CONN)
    assert [d.name for d in found] == ["lz-3f9c2a7d41b0", "lz-a81e5c09d2f4"]
    assert "fortigate active-standby · 4 spokes" in found[0].summary
    assert brownfield.find_deployments(DemoTenant(), "11111111-1111-1111-1111-111111111111") == []


def test_secure_parameters_have_no_value_and_are_dropped():
    raw = {"orgPrefix": {"type": "String", "value": "contoso"}, "secret": {"type": "SecureString"}}
    assert brownfield.plain_parameters(raw) == {"orgPrefix": "contoso"}


# ---------------------------------------------------------------- compare
@pytest.mark.parametrize("mutate,key,risk", [
    (lambda c: c.set_nva_vendor("paloalto"), ("Firewall appliance", "nvaVendor"), HIGH),
    (lambda c: setattr(c, "org_prefix", "fabrikam"), ("Organisation", "orgPrefix"), HIGH),
    (lambda c: setattr(c, "nva_admin_username", "fwadmin"), ("Firewall VMs", "nvaAdminUsername"), HIGH),
    (lambda c: setattr(c, "zones", ["1", "2"]), ("Resilience", "zones"), HIGH),
    (lambda c: setattr(c, "identity_backup_storage_mode", "GeoRedundant"),
     ("Identity (tier-0)", "identityBackupStorageMode"), HIGH),
    (lambda c: setattr(c, "dc_data_disk_size_gb", 32), ("Identity (tier-0)", "dcDataDiskSizeGb"), HIGH),
    (lambda c: setattr(c, "dc_data_disk_size_gb", 128), ("Identity (tier-0)", "dcDataDiskSizeGb"), INFO),
    (lambda c: setattr(c, "bastion_sku", "Basic"), ("Security", "bastionSku"), HIGH),
    (lambda c: setattr(c, "bastion_sku", "Premium"), ("Security", "bastionSku"), INFO),
    (lambda c: setattr(c, "nva_size", "Standard_D4s_v5"), ("Firewall VMs", "nvaSize"), WARN),
    (lambda c: setattr(c, "log_retention_days", 365), ("Operations & cost", "logRetentionDays"), INFO),
    (lambda c: c.remove_spoke("avd"), ("Spoke avd", "removed"), WARN),
    (lambda c: c.add_spoke("web"), ("Spoke web", "added"), INFO),
    (lambda c: setattr(c.spokes[1], "subscription", "shared"), ("Spoke prod", "subscription"), HIGH),
    (lambda c: setattr(c.spokes[0], "subnet_name", "snet-apps"), ("Spoke shared", "subnetName"), HIGH),
    (lambda c: setattr(c.spokes[0], "nsg_rules", [NsgRule("Allow-HTTPS", 300, ["10.0.0.0/8"], ["443"])]),
     ("Spoke shared", "nsgRules"), INFO),
    (lambda c: setattr(c, "network_base", "10.150.0.0/16"), ("Network", "hubAddressSpace"), HIGH),
    (lambda c: setattr(c.identity_regions[0], "dc_zones", ["1", "2", "3"]), ("Identity region primary", "dcZones"), INFO),
    (lambda c: setattr(c.identity_regions[0], "dc_zones", ["2", "1"]), ("Identity region primary", "dcZones"), HIGH),
    (lambda c: setattr(c.identity_regions[1], "location", "swedencentral"),
     ("Identity region secondary", "location"), HIGH),
    (lambda c: setattr(c, "nva_zones", ["1", "2", "3"]), ("Resilience", "nvaZones"), INFO),
    (lambda c: setattr(c, "nva_zones", ["2", "1"]), ("Resilience", "nvaZones"), HIGH),
    (lambda c: setattr(c, "enable_dns_resolver", False), ("DNS", "enableDnsResolver"), WARN),
    (lambda c: setattr(c, "private_dns_zones", c.private_dns_zones[1:]), ("DNS", "privateDnsZones removed"), WARN),
    (lambda c: c.private_dns_zones.append("privatelink.postgres.database.azure.com"),
     ("DNS", "privateDnsZones added"), INFO),
    (lambda c: setattr(c, "ad_domain_name", "corp.contoso.com"), ("DNS", "adDomainName"), INFO),
])
def test_compare_marks_the_risk_of_each_change(cfg, mutate, key, risk):
    deployed = deployed_from(cfg)
    mutate(cfg)
    if cfg.auto_addressing:
        cfg.derive_addresses()
    found = changes(cfg, deployed)
    assert key in found, list(found)
    assert found[key].risk == risk
    assert risk == INFO or found[key].note


def test_compare_sorts_highest_risk_first_and_ignores_subscription_id_case(cfg):
    deployed = deployed_from(cfg)
    deployed["connectivitySubscriptionId"] = cfg.subscription_id.upper()
    cfg.log_retention_days = 365
    cfg.nva_size = "Standard_D4s_v5"
    cfg.set_nva_vendor("sonicwall")
    risks = [c.risk for c in brownfield.compare(deployed, cfg)]
    assert risks == sorted(risks, key=[HIGH, WARN, INFO].index) and risks[0] == HIGH
    assert ("Subscriptions", "connectivitySubscriptionId") not in changes(cfg, deployed)


def test_switching_dora_on_flags_the_backup_vault(cfg):
    deployed = deployed_from(cfg)
    cfg.frameworks = ["WAF", "DORA"]
    compliance.enforce(cfg)
    assert changes(cfg, deployed)[("Identity (tier-0)", "identityBackupStorageMode")].risk == HIGH


# ---------------------------------------------------------------- inventory
def test_inventory_finds_left_behind_and_missing_vnets():
    cfg, _ = brownfield.config_from_parameters(DEPLOYED)
    cfg.add_spoke("data")
    found = {f.name: f.status for f in brownfield.inventory(cfg, brownfield.vnet_inventory(DemoTenant()))}
    assert found["vnet-contoso-sandbox-prod-neu"] == "orphan"
    assert found["vnet-contoso-data-prod-neu"] == "missing"
    assert found["vnet-contoso-hub-prod-neu"] == "ok"
    assert "vnet-legacy-apps" not in found and "vnet-sandbox-dev" not in found


def test_inventory_reports_address_and_subscription_differences(cfg):
    planned = brownfield.planned_vnets(cfg)
    vnets = [Vnet(n, sub, "rg", "northeurope", [space]) for n, sub, space in planned]
    vnets[0].address_prefixes = ["10.99.0.0/24"]
    vnets[1].subscription_id = "99999999-9999-9999-9999-999999999999"
    found = {f.name: f for f in brownfield.inventory(cfg, vnets)}
    assert found[planned[0][0]].status == "different" and "10.99.0.0/24" in found[planned[0][0]].detail
    assert found[planned[1][0]].status == "different" and "99999999" in found[planned[1][0]].detail
    assert {f.status for f in found.values()} == {"ok", "different"}


def test_vnet_inventory_falls_back_to_listing_subscriptions():
    class NoGraph(DemoTenant):
        def resource_graph(self, query):
            raise RuntimeError("Resource Graph unavailable")
    graph = {(v.name, v.subscription_id) for v in brownfield.vnet_inventory(DemoTenant())}
    listed = {(v.name, v.subscription_id) for v in brownfield.vnet_inventory(NoGraph())}
    assert graph == listed


# ---------------------------------------------------------------- free address space
def test_free_space_avoids_every_vnet_in_the_tenant(cfg):
    cfg.org_prefix = "fabrikam"
    vnets = brownfield.vnet_inventory(DemoTenant())     # 10.145.x and 10.146.0.0/16 are taken
    base = brownfield.suggest_network_base(cfg, vnets)
    assert base == "10.147.0.0/16"
    trial = copy.deepcopy(cfg)
    trial.network_base = base
    trial.derive_addresses()
    assert trial.identity_regions[1].address_space == "10.148.4.0/24"


def test_free_space_ignores_the_designs_own_vnets(cfg):
    own = [Vnet(n, sub, "", "", [space]) for n, sub, space in brownfield.planned_vnets(cfg)]
    assert brownfield.suggest_network_base(cfg, own) == cfg.network_base


def test_free_space_gives_up_when_everything_is_taken(cfg):
    taken = [Vnet("big10", "x", "", "", ["10.0.0.0/8"]), Vnet("big172", "x", "", "", ["172.16.0.0/12"])]
    assert brownfield.suggest_network_base(cfg, taken) is None


# ---------------------------------------------------------------- ARM client
def test_resource_graph_follows_skip_tokens():
    pages = [{"data": [{"name": "a"}], "$skipToken": "t1"}, {"data": [{"name": "b"}]}]
    sent = []

    class Token:
        token, expires_on = "x.e30.y", 10 ** 12

    class Cred:
        def get_token(self, scope):
            return Token()

    def opener(req, timeout):
        sent.append(json.loads(req.data))
        assert req.get_method() == "POST" and "Microsoft.ResourceGraph" in req.full_url
        return io.BytesIO(json.dumps(pages[len(sent) - 1]).encode())

    rows = azure.ArmClient(Cred(), opener=opener).resource_graph("resources | take 2")
    assert [r["name"] for r in rows] == ["a", "b"]
    assert "$skipToken" not in sent[0]["options"] and sent[1]["options"]["$skipToken"] == "t1"


def test_deployments_from_before_the_resolver_import_with_it_off(cfg):
    deployed = {k: v for k, v in deployed_from(cfg).items()
                if k not in ("enableDnsResolver", "adDomainName", "dnsForwardingRules", "privateDnsZones")}
    rebuilt, notes = brownfield.config_from_parameters(deployed, base=cfg)
    assert not rebuilt.enable_dns_resolver and rebuilt.private_dns_zones == []
    assert any("predates the DNS Private Resolver" in n for n in notes)
    assert brownfield.compare(deployed, rebuilt) == []
    found = changes(cfg, deployed)          # the current design has it on
    assert found[("DNS", "enableDnsResolver")].risk == INFO
    assert found[("DNS", "privateDnsZones added")].risk == INFO
