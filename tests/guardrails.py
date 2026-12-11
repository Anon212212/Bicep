#!/usr/bin/env python3
"""Static Well-Architected / NIS2 / DORA guardrails over the compiled templates.

    python3 tests/guardrails.py            # builds main.bicep and modules/nva-firewall
    python3 tests/guardrails.py a.json ... # or checks compiled ARM JSON you give it

Each check looks at every matching resource in the template and in all nested
module deployments. Each check must match at least one resource, so it can't
pass by finding nothing. Values that are ARM expressions (decided at deploy
time) are covered by the lib unit tests and parameter validation instead.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATES = ["main.bicep", "modules/nva-firewall/main.bicep"]

# NSG rules that must accept traffic from the Internet, by design.
INTERNET_INBOUND_ALLOWED = {
    "AllowHttpsInbound",           # Azure Bastion public endpoint
    "AllowGatewayManagerInbound",  # Azure Bastion control plane
}


def compile_bicep(path, out_dir):
    out = os.path.join(out_dir, os.path.basename(os.path.dirname(path)) + "-" + os.path.basename(path) + ".json")
    if shutil.which("bicep"):
        cmd = ["bicep", "build", path, "--outfile", out]
    else:
        cmd = ["az", "bicep", "build", "--file", path, "--outfile", out]
    subprocess.run(cmd, check=True, capture_output=True)
    return out


def iter_resources(template, module="(root)"):
    """(module, template, resource) for every resource, nested deployments included."""
    res = template.get("resources", [])
    for r in res.values() if isinstance(res, dict) else res:
        yield module, template, r
        if r.get("type") == "Microsoft.Resources/deployments" and "template" in r.get("properties", {}):
            name = r.get("name", "?")
            yield from iter_resources(r["properties"]["template"], f"{module} > {name}")


def is_expr(v):
    return isinstance(v, str) and v.startswith("[") and v.endswith("]")


class Checker:
    def __init__(self):
        self.failures = []
        self.passed = 0

    def check(self, title, resources, predicate, reason):
        """predicate(resource) -> None if ok, else a message."""
        if not resources:
            self.failures.append(f"{title}: no matching resources (guardrail would pass vacuously)")
            return
        bad = []
        for module, r in resources:
            msg = predicate(r)
            if msg:
                bad.append(f"  {module}: {r.get('type')} {r.get('name')}: {msg}")
        if bad:
            self.failures.append(f"{title} ({reason})\n" + "\n".join(bad))
        else:
            self.passed += 1
            print(f"  ok  {title} ({len(resources)} resources)")


def props(r):
    return r.get("properties", {}) or {}


def expect(r, path, wanted):
    v = props(r)
    for key in path.split("."):
        if not isinstance(v, dict) or key not in v:
            return f"{path} is not set"
        v = v[key]
    if is_expr(v):
        return None  # deploy-time value
    if v != wanted:
        return f"{path} = {v!r}, expected {wanted!r}"
    return None


def all_of(*checks):
    def run(r):
        for c in checks:
            msg = c(r)
            if msg:
                return msg
        return None
    return run


def run_checks(templates):
    c = Checker()
    every = [(m, t, r) for tpl in templates for m, t, r in iter_resources(tpl)]
    real = [(m, t, r) for m, t, r in every if not r.get("existing")]

    def of(*types):
        return [(m, r) for m, _, r in real if r.get("type") in types]

    # ── Security ────────────────────────────────────────────────────────────
    c.check("Key Vaults: RBAC, purge protection, 90-day soft delete", of("Microsoft.KeyVault/vaults"), all_of(
        lambda r: expect(r, "enableRbacAuthorization", True),
        lambda r: expect(r, "enablePurgeProtection", True),
        lambda r: expect(r, "softDeleteRetentionInDays", 90),
    ), "NIS2 Art. 21(2)(h)(j): protect secrets and keys")

    c.check("Storage: TLS 1.2, HTTPS only, no public blobs, Entra ID by default, firewall on",
            of("Microsoft.Storage/storageAccounts"), all_of(
                lambda r: expect(r, "minimumTlsVersion", "TLS1_2"),
                lambda r: expect(r, "supportsHttpsTrafficOnly", True),
                lambda r: expect(r, "allowBlobPublicAccess", False),
                lambda r: expect(r, "allowCrossTenantReplication", False),
                lambda r: expect(r, "defaultToOAuthAuthentication", True),
                lambda r: expect(r, "networkAcls.defaultAction", "Deny"),
            ), "WAF Security: data in transit and at rest")

    first_party_vms = [(m, r) for m, r in of("Microsoft.Compute/virtualMachines") if "plan" not in r]
    c.check("First-party VMs: Trusted Launch with Secure Boot and vTPM", first_party_vms, all_of(
        lambda r: expect(r, "securityProfile.securityType", "TrustedLaunch"),
        lambda r: expect(r, "securityProfile.uefiSettings.secureBootEnabled", True),
        lambda r: expect(r, "securityProfile.uefiSettings.vTpmEnabled", True),
    ), "WAF Security: boot integrity")

    linux_vms = [(m, r) for m, r in first_party_vms if "linuxConfiguration" in props(r).get("osProfile", {})]
    c.check("Linux VMs: SSH keys only", linux_vms,
            lambda r: expect(r, "osProfile.linuxConfiguration.disablePasswordAuthentication", True),
            "NIS2 Art. 21(2)(j): strong authentication")

    c.check("Log Analytics: Entra ID auth only", of("Microsoft.OperationalInsights/workspaces"),
            lambda r: expect(r, "features.disableLocalAuth", True), "NIS2 Art. 21(2)(i): access control")

    def no_internet_inbound(r):
        rules = props(r).get("securityRules", [])
        if is_expr(rules):
            return None
        for rule in rules:
            p = rule.get("properties", {})
            sources = [p.get("sourceAddressPrefix")] + list(p.get("sourceAddressPrefixes", []) or [])
            if (p.get("direction") == "Inbound" and p.get("access") == "Allow"
                    and any(s in ("*", "Internet", "0.0.0.0/0", "Any") for s in sources)
                    and rule.get("name") not in INTERNET_INBOUND_ALLOWED):
                return f"rule {rule.get('name')} allows inbound from {sources}"
        return None
    c.check("NSGs: no inbound Allow from the Internet (except Bastion)", of("Microsoft.Network/networkSecurityGroups"),
            no_internet_inbound, "WAF Security: minimal exposure")

    def ends_with_deny(r):
        rules = props(r).get("securityRules", [])
        if is_expr(rules):
            text = json.dumps(rules)
            return None if "4096" in text and "Deny" in text else "no explicit deny-all at 4096"
        inbound = [x["properties"] for x in rules if x["properties"].get("direction") == "Inbound"]
        if not inbound:
            return None
        last = max(inbound, key=lambda p: p.get("priority", 0) if not is_expr(p.get("priority")) else 0)
        return None if last.get("access") == "Deny" else "inbound rules don't end in an explicit deny-all"
    c.check("NSGs: inbound ends in an explicit deny-all", of("Microsoft.Network/networkSecurityGroups"),
            ends_with_deny, "WAF Security: explicit deny, logged by flow logs")

    def no_default_outbound(r):
        subnets = props(r).get("subnets", [])
        if is_expr(subnets):
            # Expression-built subnets: every subnet object except Bastion sets it.
            text = subnets
            # One addressPrefix per subnet ('name' also appears in nested objects such as delegations).
            created = text.count("'addressPrefix', ")
            disabled = text.count("'defaultOutboundAccess', false()")
            bastion = text.count("'AzureBastionSubnet'")
            return None if disabled >= created - bastion else f"{created - bastion - disabled} subnet(s) keep default outbound access"
        for s in subnets:
            if s.get("name") != "AzureBastionSubnet" and s.get("properties", {}).get("defaultOutboundAccess") is not False:
                return f"subnet {s.get('name')} keeps default outbound access"
        return None
    c.check("Subnets: no implicit default outbound access", of("Microsoft.Network/virtualNetworks"),
            no_default_outbound, "WAF Security: egress only through the firewall/NAT")

    c.check("Public IPs and load balancers: Standard SKU",
            of("Microsoft.Network/publicIPAddresses", "Microsoft.Network/loadBalancers"),
            lambda r: None if is_expr(r.get("sku", {}).get("name")) or r.get("sku", {}).get("name") == "Standard"
            else f"sku {r.get('sku')}", "WAF Reliability/Security: zone-redundant, closed by default")

    def narrow_role(r):
        perms = props(r).get("permissions", [])
        if is_expr(perms):
            return None
        for p in perms:
            actions = p.get("actions", [])
            if is_expr(actions):
                continue
            if any(a == "*" or a.endswith("/*") for a in actions):
                return f"wildcard action in {actions}"
        return None
    c.check("Custom roles: no wildcard actions", of("Microsoft.Authorization/roleDefinitions"), narrow_role,
            "NIS2 Art. 21(2)(i): least privilege")

    def secret_params_secure(t):
        bad = []
        for name, spec in t.get("parameters", {}).items():
            lowered = name.lower()
            if (any(w in lowered for w in ("password", "token", "accesskey")) and not lowered.endswith("secretname")
                    and spec.get("type") != "securestring"):
                bad.append(name)
        return bad
    templates_with_secrets = []
    seen = set()
    for m, t, _ in every:
        if id(t) not in seen:
            seen.add(id(t))
            templates_with_secrets.append((m, t))
    bad = [f"  {m}: {p}" for m, t in templates_with_secrets for p in secret_params_secure(t)]
    if bad:
        c.failures.append("Secret parameters must be @secure() (never logged in deployment history)\n" + "\n".join(bad))
    else:
        c.passed += 1
        print("  ok  Secret parameters are @secure()")

    leaks = []
    for m, t in templates_with_secrets:
        secure = [n for n, s in t.get("parameters", {}).items() if s.get("type") in ("securestring", "secureObject")]
        for oname, o in t.get("outputs", {}).items():
            if any(f"parameters('{s}')" in json.dumps(o) for s in secure):
                leaks.append(f"  {m}: output {oname}")
    if leaks:
        c.failures.append("Outputs must not expose secure parameters\n" + "\n".join(leaks))
    else:
        c.passed += 1
        print("  ok  No output exposes a secure parameter")

    # ── Reliability (DORA Art. 11/12) ───────────────────────────────────────
    c.check("Recovery Services vaults: soft delete on, immutability on", of("Microsoft.RecoveryServices/vaults"), all_of(
        lambda r: expect(r, "securitySettings.softDeleteSettings.softDeleteState", "Enabled"),
        lambda r: None if props(r).get("securitySettings", {}).get("immutabilitySettings", {}).get("state") in ("Unlocked", "Locked")
        else "immutability is off",
    ), "DORA Art. 12: backups protected from deletion and tampering")

    def has_extension(types, ext_type, title, reason, kinds=None):
        # Extension resources (locks, diagnostic settings) sit in the same template as their target.
        targets = []
        for m, t, r in real:
            if r.get("type") in types:
                siblings = [x for _, tt, x in real if tt is t and x.get("type") == ext_type]
                targets.append((m, r, siblings))
        def pred_for(entry):
            _, r, siblings = entry
            type_name = r["type"]
            hit = [s for s in siblings if type_name in json.dumps(s.get("scope", "")) or type_name.split("/")[-1] in json.dumps(s.get("scope", ""))]
            return None if hit else f"no {ext_type.split('/')[-1]} on it"
        entries = [(m, {**r, "_entry": (m, r, s)}) for m, r, s in targets]
        c.check(title, entries, lambda r: pred_for(r["_entry"]), reason)

    has_extension(["Microsoft.KeyVault/vaults", "Microsoft.RecoveryServices/vaults", "Microsoft.Network/loadBalancers",
                   "Microsoft.Network/bastionHosts", "Microsoft.Network/networkSecurityGroups"],
                  "Microsoft.Insights/diagnosticSettings",
                  "Diagnostics: Key Vault, backup vault, load balancers, Bastion and NSGs log to Log Analytics",
                  "NIS2 Art. 23 / DORA Art. 10: detection and incident reporting")
    has_extension(["Microsoft.KeyVault/vaults", "Microsoft.RecoveryServices/vaults", "Microsoft.OperationalInsights/workspaces"],
                  "Microsoft.Authorization/locks",
                  "Locks: Key Vaults, backup vault and workspaces can't be deleted",
                  "DORA Art. 9: protect critical assets")

    patched = [(m, r) for m, r in first_party_vms]
    def platform_patching(r):
        os_profile = props(r).get("osProfile", {})
        cfg = os_profile.get("linuxConfiguration") or os_profile.get("windowsConfiguration") or {}
        mode = cfg.get("patchSettings", {}).get("patchMode")
        return None if is_expr(mode) or mode == "AutomaticByPlatform" else f"patchMode {mode!r}"
    c.check("First-party VMs: platform-managed patching", patched, platform_patching,
            "NIS2 Art. 21(2)(e): vulnerability handling")

    # ── Operational excellence / cost ───────────────────────────────────────
    c.check("Resource groups are tagged", of("Microsoft.Resources/resourceGroups"),
            lambda r: None if r.get("tags") else "no tags", "WAF Cost/OpEx: ownership and cost allocation")
    c.check("Platform alerts and a budget exist",
            of("Microsoft.Insights/metricAlerts", "Microsoft.Insights/activityLogAlerts", "Microsoft.Consumption/budgets"),
            lambda r: None, "WAF OpEx/Cost")
    return c


def main(args):
    with tempfile.TemporaryDirectory() as tmp:
        paths = args or [compile_bicep(os.path.join(REPO_ROOT, t), tmp) for t in TEMPLATES]
        templates = [json.load(open(p)) for p in paths]
        print(f"Guardrails over {', '.join(args or TEMPLATES)}")
        result = run_checks(templates)
    if result.failures:
        print(f"\n{len(result.failures)} guardrail(s) failed:\n")
        print("\n\n".join(result.failures))
        return 1
    print(f"\nAll {result.passed} guardrails passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
