"""The designer's output must satisfy main.bicep.

Each scenario is rendered to a parameter file, built against main.bicep
(`bicep build-params`: names and types) and checked with landingZoneErrors()
from lib/validation.bicep: the rules main.bicep enforces with fail(). The
designer's own validation must agree: what it accepts, Bicep accepts, and the
invalid cases below are rejected by both.
"""

import subprocess
import sys

import pytest

from conftest import ROOT, needs_bicep
from lzdesigner import bicepparam, compliance
from lzdesigner.model import DnsRule, NsgRule
from lzdesigner.validation import validate

pytestmark = needs_bicep
sys.path.insert(0, str(ROOT / "scripts"))
import lz_plan  # noqa: E402


def build(path):
    bicep = ["bicep", "build-params", str(path), "--stdout"]
    proc = subprocess.run(bicep, capture_output=True, text=True, timeout=180)
    diagnostics = [line for line in proc.stderr.splitlines() if ": Error " in line or ": Warning " in line]
    assert proc.returncode == 0 and not diagnostics, proc.stderr


@pytest.mark.parametrize("preset,frameworks,extra_region,custom_spokes,firewall", [
    ("standard", ["WAF"], False, False, None),
    ("maximum", ["WAF", "NIS2", "DORA"], True, False, None),
    ("high", ["WAF", "DORA"], False, True, None),
    ("standard", ["WAF", "NIS2"], False, False, ("fortigate", "active-standby")),
    ("high", ["WAF"], False, False, ("paloalto", "active-active")),
    ("standard", ["WAF"], False, False, ("pfsense", "single")),
    ("standard", ["WAF"], False, False, ("sonicwall", "active-standby")),
])
def test_designer_output_passes_bicep_validation(cfg, param_file, preset, frameworks, extra_region,
                                                 custom_spokes, firewall):
    cfg.apply_resilience(preset)
    for fw in frameworks:
        cfg.frameworks = sorted(set(cfg.frameworks) | {fw})
    compliance.enforce(cfg)
    cfg.alert_email_addresses = ["ops@contoso.com"]
    cfg.monthly_budget_amount = 1500
    if extra_region:
        cfg.add_identity_region()
    if custom_spokes:
        cfg.add_spoke("web")
        cfg.spokes[-1].nsg_rules = [NsgRule("Allow-HTTPS", 300, ["10.145.0.0/24"], ["443"])]
    if firewall:
        cfg.set_nva_vendor(firewall[0])
        cfg.nva_ha_mode = firewall[1]
        cfg.nva_accept_marketplace_terms = True
    assert validate(cfg) == []
    path = param_file(bicepparam.render(cfg))
    build(path)
    assert lz_plan.landing_zone_errors(str(path)) == []


@pytest.mark.parametrize("mutate,bicep_says", [
    (lambda c: setattr(c, "org_prefix", "Contoso_Corp"), "orgPrefix must be"),
    (lambda c: setattr(c, "identity_subscription_id", c.subscription_id), "Tier-0 identity must live"),
    (lambda c: setattr(c, "nva_zones", ["1"]), "nvaZones needs at least two distinct zones"),
    (lambda c: setattr(c, "nva_ha_mode", "active-standby"), "built-in Linux NVA runs active-active"),
    (lambda c: (c.set_nva_vendor("paloalto"), setattr(c, "nva_size", "Standard_D2s_v5")), "at least 4 vCPUs"),
    (lambda c: setattr(c, "dc_admin_username", "Administrator"), "dcAdminUsername cannot be a reserved"),
    (lambda c: setattr(c.identity_regions[0], "dc_zones", ["1"]), "at least two DCs in distinct zones"),
    (lambda c: setattr(c.spokes[0], "address_space", c.hub_address_space), "Address spaces overlap"),
    (lambda c: (setattr(c, "monthly_budget_amount", 100), setattr(c, "alert_email_addresses", ["a@b.co"]),
                setattr(c, "budget_start_date", "2027-01-15")), "budgetStartDate must be the first day"),
    (lambda c: c.spokes[0].nsg_rules.append(NsgRule("Allow-RDP", 300, ["Internet"], ["3389"])),
     "must not allow inbound traffic from the Internet"),
])
def test_designer_and_bicep_reject_the_same_mistakes(cfg, param_file, mutate, bicep_says):
    mutate(cfg)
    assert validate(cfg), "the designer should flag this"
    path = param_file(bicepparam.render(cfg))
    errors = lz_plan.landing_zone_errors(str(path))
    assert any(bicep_says in e for e in errors), errors


@pytest.mark.parametrize("setup", [
    lambda c: (setattr(c, "ad_domain_name", "corp.contoso.com"),
               setattr(c, "dns_forwarding_rules", [DnsRule("onprem", "corp.example.com.", ["192.168.10.4", "192.168.10.5"])]),
               setattr(c, "private_dns_zones", ["privatelink.vaultcore.azure.net", "privatelink.postgres.database.azure.com"])),
    lambda c: (setattr(c, "enable_dns_resolver", False), setattr(c, "private_dns_zones", [])),
])
def test_dns_designs_pass_bicep_validation(cfg, param_file, setup):
    setup(cfg)
    assert validate(cfg) == []
    path = param_file(bicepparam.render(cfg))
    build(path)
    assert lz_plan.landing_zone_errors(str(path)) == []


@pytest.mark.parametrize("mutate,bicep_says", [
    (lambda c: (setattr(c, "enable_dns_resolver", False), setattr(c, "ad_domain_name", "corp.contoso.com")),
     "need the DNS Private Resolver"),
    (lambda c: setattr(c, "ad_domain_name", "corp"), "adDomainName must be a DNS domain"),
    (lambda c: c.dns_forwarding_rules.append(DnsRule("onprem", "corp.example.com", ["192.168.10.4"])),
     "needs a domain ending in a dot"),
    (lambda c: c.dns_forwarding_rules.append(DnsRule("onprem", "corp.example.com.", ["192.168.10.400"])),
     "1-6 IPv4 targets"),
    (lambda c: (setattr(c, "ad_domain_name", "corp.contoso.com"),
                c.dns_forwarding_rules.append(DnsRule("corp", "corp.contoso.com.", ["192.168.10.4"]))),
     "only one DNS forwarding rule"),
    (lambda c: setattr(c, "private_dns_zones", ["privatelink.vaultcore.azure.net"] * 2),
     "privateDnsZones must be unique"),
])
def test_designer_and_bicep_reject_the_same_dns_mistakes(cfg, param_file, mutate, bicep_says):
    mutate(cfg)
    assert validate(cfg), "the designer should flag this"
    path = param_file(bicepparam.render(cfg))
    errors = lz_plan.landing_zone_errors(str(path))
    assert any(bicep_says in e for e in errors), errors
