#!/usr/bin/env python3
"""Work out what a landing-zone deployment needs before it runs.

    python3 scripts/lz_plan.py environments/production.bicepparam
    python3 scripts/lz_plan.py --validate environments/production.bicepparam

Resolves the parameters (the .bicepparam values over main.bicep's defaults),
derives every name with the same Bicep functions the templates use (lib/*.bicep,
evaluated offline by scripts/bicep-eval.sh) and prints a JSON plan:

  keyVaults        vaults to create and the secrets to seed in them
  marketplace      image whose terms to accept (third-party firewalls)
  vip              where the active-standby floating VIP lives (to keep it there)
  networkWatchers  subscription/region pairs that need Network Watcher

--validate prints the parameter errors lib/validation.bicep finds (the same
check main.bicep runs with fail()), one per line, and exits 1 if there are any.

No Azure sign-in is needed: scripts/pre-deploy.sh acts on the plan.
"""
import json
import os
import re
import shutil
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Generated password lengths: Windows allows up to 123, Linux/appliances 72.
DC_PASSWORD_LENGTH = 32
NVA_PASSWORD_LENGTH = 24


def bicep_build_params(path):
    if shutil.which("bicep"):
        cmd = ["bicep", "build-params", path, "--stdout"]
    elif shutil.which("az"):
        cmd = ["az", "bicep", "build-params", "--file", path, "--stdout"]
    else:
        sys.exit("lz_plan: install the Bicep CLI (or the Azure CLI with 'az bicep install')")
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(out.stderr)
    return json.loads(out.stdout)


# environment().suffixes in Azure public cloud, for template defaults built from them
# (main.bicep's privateDnsZones). Other clouds: set privateDnsZones in the parameter file.
CLOUD_SUFFIXES = {
    "storage": "core.windows.net",
    "sqlServerHostname": ".database.windows.net",
    "acrLoginServer": ".azurecr.io",
    "keyvaultDns": ".vault.azure.net",
}
CLOUD_FORMAT = re.compile(r"^\[format\('([^']*)', environment\(\)\.suffixes\.(\w+)\)\]$")


def evaluate_default(value):
    """A defaultValue with the [format('…{0}…', environment().suffixes.x)] expressions resolved."""
    if isinstance(value, list):
        return [evaluate_default(v) for v in value]
    if isinstance(value, str):
        m = CLOUD_FORMAT.match(value)
        if m and m.group(2) in CLOUD_SUFFIXES:
            return m.group(1).replace("{0}", CLOUD_SUFFIXES[m.group(2)])
    return value


def resolve_params(path):
    built = bicep_build_params(path)
    template = json.loads(built["templateJson"])
    given = json.loads(built["parametersJson"])["parameters"]
    params = {}
    for name, spec in template["parameters"].items():
        if name in given:
            if "reference" in given[name]:
                params[name] = None  # Key Vault reference: never needed here
            else:
                params[name] = given[name].get("value")
        elif "defaultValue" in spec:
            params[name] = evaluate_default(spec["defaultValue"])
        else:
            params[name] = None
    return params


def lit(value):
    """A Bicep literal for a JSON value."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace("'", "\\'").replace("${", "\\${")
        return f"'{escaped}'"
    if isinstance(value, list):
        return "[" + " ".join(lit(v) for v in value) + "]"
    raise TypeError(value)


def bicep_eval(lines):
    script = os.path.join(REPO_ROOT, "scripts", "bicep-eval.sh")
    out = subprocess.run([script], input="\n".join(lines) + "\n", capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(out.stderr)
    return json.loads(out.stdout)


VALIDATION_KEYS = [
    "orgPrefix", "connectivitySubscriptionId", "identitySubscriptionId", "sharedServicesSubscriptionId",
    "productionSubscriptionId", "avdSubscriptionId", "spokes", "hubAddressSpace", "identityRegions",
    "dcAdminUsername", "nvaZones", "nvaVendor", "nvaHaMode", "nvaLicenseType", "nvaSize", "nvaAdminUsername",
    "nvaVipNodeIndex", "monthlyBudgetAmount", "alertEmailAddresses", "budgetStartDate",
    "enableDnsResolver", "adDomainName", "dnsForwardingRules", "privateDnsZones",
]


def landing_zone_errors(path):
    """landingZoneErrors() from lib/validation.bicep over the resolved parameters.

    Assumes the deployment targets the connectivity subscription, as it must.
    """
    p = resolve_params(path)
    p = {k: p[k] for k in VALIDATION_KEYS}
    p["deploymentSubscriptionId"] = p["connectivitySubscriptionId"]
    ev = bicep_eval([
        "import { landingZoneErrors } from 'lib/validation.bicep'",
        f"param errors = landingZoneErrors(json({lit(json.dumps(p))}))",
    ])
    return ev["errors"]


def plan(path):
    p = resolve_params(path)
    org, env, loc = p["orgPrefix"], p["environment"], p["location"]
    conn, ident = p["connectivitySubscriptionId"], p["identitySubscriptionId"]
    vendor, ha = p["nvaVendor"], p["nvaHaMode"]
    regions = [
        {"key": k, "location": v["location"], "dcZones": v.get("dcZones", ["1", "2"])}
        for k, v in p["identityRegions"].items()
    ]

    lines = [
        "import * as naming from 'lib/naming.bicep'",
        "import * as net from 'lib/network.bicep'",
        "import * as fw from 'lib/firewall.bicep'",
        f"param names = naming.platformNames({lit(org)}, {lit(env)}, {lit(loc)}, {lit(conn)}, {lit(ident)})",
        f"param nvaSecret = naming.nvaAdminSecretName({lit(vendor)})",
        f"param vip = net.nvaFrontendIp({lit(p['hubAddressSpace'])})",
    ]
    for i, r in enumerate(regions):
        lines.append(
            f"param region{i} = naming.identityRegionNames({lit(org)}, {lit(env)}, {lit(r['location'])}, "
            f"{lit(ident)}, {len(r['dcZones'])})"
        )
    if vendor != "linux":
        lines += [
            f"param profile = fw.vendorProfile({lit(vendor)})",
            f"param license = empty({lit(p['nvaLicenseType'])}) ? fw.vendorProfile({lit(vendor)}).defaultLicense : {lit(p['nvaLicenseType'])}",
        ]
    ev = bicep_eval(lines)
    names = ev["names"]

    key_vaults = []
    if vendor != "linux":
        external = [s for s in (p["nvaFortigateLicenseTokensSecretName"], p["nvaPaloAltoBootstrapAccessKeySecretName"]) if s]
        key_vaults.append({
            "purpose": "third-party firewall admin password",
            "subscriptionId": conn,
            "resourceGroup": names["rgManagement"],
            "name": names["nvaKeyVault"],
            "location": loc,
            "sku": "standard",
            "allowedIps": [],
            "generate": [{"name": ev["nvaSecret"], "length": NVA_PASSWORD_LENGTH}],
            "external": external,
        })
    dc_secrets = [
        {"name": dc["adminSecret"], "length": DC_PASSWORD_LENGTH}
        for i in range(len(regions))
        for dc in ev[f"region{i}"]["dcs"]
    ]
    key_vaults.append({
        "purpose": "tier-0 domain controller passwords",
        "subscriptionId": ident,
        "resourceGroup": names["rgIdentityMgmt"],
        "name": names["identityKeyVault"],
        "location": loc,
        "sku": "premium",
        "allowedIps": p["identityKeyVaultAllowedIps"],
        "generate": dc_secrets,
        "external": [],
    })

    marketplace = None
    if vendor != "linux" and p["nvaAcceptMarketplaceTerms"]:
        profile = ev["profile"]
        marketplace = {
            "subscriptionId": conn,
            "publisher": profile["publisher"],
            "offer": p["nvaMarketplaceOffer"] or profile["offer"],
            "plan": p["nvaMarketplaceSku"] or profile["skus"][ev["license"]],
        }

    vip = None
    if vendor != "linux" and ha == "active-standby":
        vip = {"subscriptionId": conn, "resourceGroup": names["rgConnectivity"], "ip": ev["vip"]}

    watchers = []
    if p["enableFlowLogs"]:
        sub_ids = {
            "connectivity": conn,
            "shared": p["sharedServicesSubscriptionId"],
            "prod": p["productionSubscriptionId"],
            "avd": p["avdSubscriptionId"],
        }
        pairs = [(conn, loc)]
        pairs += [(sub_ids[s.get("subscription", "connectivity")], loc) for s in p["spokes"].values()]
        pairs += [(ident, r["location"]) for r in regions]
        for sub, region in dict.fromkeys(pairs):
            watchers.append({
                "subscriptionId": sub,
                "location": region,
                "resourceGroup": p["networkWatcherResourceGroup"],
            })

    return {
        "connectivitySubscriptionId": conn,
        "identitySubscriptionId": ident,
        "location": loc,
        "keyVaults": key_vaults,
        "marketplace": marketplace,
        "vip": vip,
        "networkWatchers": watchers,
    }


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--validate"] and len(args) == 2:
        errors = landing_zone_errors(args[1])
        print("\n".join(errors))
        sys.exit(1 if errors else 0)
    if len(args) != 1:
        sys.exit(f"usage: {sys.argv[0]} [--validate] <file.bicepparam>")
    print(json.dumps(plan(args[0]), indent=2))
