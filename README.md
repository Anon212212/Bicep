# Bicep landing zone

**An Azure landing zone in Bicep:** a hub & spoke network with a highly available firewall, tier-0 identity in its own subscription and workloads in their own subscriptions. Guardrails from the **Azure Well-Architected Framework**, **NIS2** and **DORA** are built into the code.

It is the Bicep port of [Anon212212/LandingZones](https://github.com/Anon212212/LandingZones) (Terraform). It deploys the same architecture with the same CAF names and addresses, and the same guardrails, validation rules, firewall vendors and HA modes. It has its own passwordless pipeline, and the same [Landing Zone Designer](gui/README.md) GUI, which writes the `.bicepparam` file for you.

## Contents

- [What you get](#what-you-get)
- [Architecture](#architecture)
- [Getting started](#getting-started)
- [Landing Zone Designer (GUI)](#landing-zone-designer-gui)
- [Deployment pipeline](#deployment-pipeline)
- [Tests and guardrails](#tests-and-guardrails)
- [Third-party firewalls for client subscriptions](#third-party-firewalls-for-client-subscriptions)
- [How the Bicep port differs from Terraform](#how-the-bicep-port-differs-from-terraform)
- [Key parameters](#key-parameters)
- [Repository layout](#repository-layout)

---

## What you get

- **Hub & spoke networking.** Every spoke routes `0.0.0.0/0` through the hub firewall. All subnets are private, and Internet egress leaves through a NAT Gateway.
- **The firewall you want:** the built-in Linux router, **Fortinet FortiGate**, **Palo Alto VM-Series**, **SonicWall NSv** or **Netgate pfSense Plus**. Run it as an active/active pair behind a load balancer, an active/standby pair with Azure API failover, or a single appliance.
- **Tier-0 identity, isolated and redundant.** Domain controllers sit in a dedicated subscription across two or more regions and two or more zones. Each region has an immutable Recovery Services vault.
- **Central DNS.** An Azure DNS Private Resolver in the hub answers every spoke, forwards your AD domain to the domain controllers, and resolves the private endpoint zones (`privatelink.*`) that are kept centrally in the connectivity subscription.
- **Workloads in their own subscriptions.** Shared services, production and Azure Virtual Desktop each get a landing-zone subscription. Add as many spokes as you need, each with its own NSG rules.
- **Operations built in:** Log Analytics, VNet flow logs with Traffic Analytics, alerts, delete locks, mandatory tags and a monthly budget.
- **Compliance as code.** Every rule is checked before anything is created: invalid input stops the deployment with a list of what's wrong. Static guardrail tests check the compiled templates on every pull request.
- **Passwordless pipeline:** what-if on every pull request with a read-only identity, then deployment on `main` after an approval.

## Architecture

### Subscriptions

| Subscription | Contents | Parameter |
|---|---|---|
| **Connectivity** | Hub VNet, firewall, Bastion, NAT Gateway, DNS Private Resolver, private DNS zones, platform monitoring | `connectivitySubscriptionId` (the one you deploy to) |
| **Identity (tier-0)** | DCs in two regions × two zones, a Recovery Services vault per region, tier-0 Key Vault and Log Analytics | `identitySubscriptionId` |
| **Shared services** | The `shared` spoke: resource group, VNet, NSG, route table, peered to the hub | `sharedServicesSubscriptionId` |
| **Production** | The `prod` spoke | `productionSubscriptionId` |
| **Azure Virtual Desktop** | The `avd` spoke | `avdSubscriptionId` |

`main.bicep` is deployed at subscription scope to the connectivity subscription. It reaches the other four through module scopes (`subscription(id)`), so a single deployment builds all five. Each spoke's `subscription` (`connectivity`, `shared`, `prod` or `avd`) decides where it goes.

### Traffic flow

```mermaid
flowchart TB
    ADM["Admins"] -->|HTTPS 443| BAS
    subgraph HUB["Connectivity subscription (hub)"]
        BAS["Azure Bastion"]
        FW{{"Firewall"}}
        NAT["NAT Gateway"]
    end
    subgraph LZ["Landing-zone subscriptions"]
        SP["Workload spokes<br/>shared · prod · avd · …"]
    end
    subgraph T0["Identity subscription"]
        DC["Domain controllers"]
    end
    SP <-->|"UDR 0.0.0.0/0<br/>spoke ↔ spoke, egress"| FW
    FW <-->|"AD DS, DNS"| DC
    FW -->|SNAT| NAT --> NET(("Internet"))
    BAS -.->|SSH / RDP| SP & DC
```

Every spoke subnet has a route table that sends `0.0.0.0/0` to the firewall, with BGP route propagation off, so nothing bypasses it. The DCs of different regions replicate over direct mesh peering, so replication survives a firewall outage.

### DNS

```mermaid
flowchart LR
    SP["Spoke VMs"] -->|"VNet DNS server<br/>10.145.0.164"| IN["Resolver inbound endpoint<br/>snet-dns-inbound"]
    IN --> R["DNS Private Resolver"]
    R -->|"privatelink.* zones<br/>linked to the hub"| PZ["Private DNS zones<br/>rg-…-dns-…"]
    R -->|"forwarding ruleset<br/>corp.contoso.com."| OUT["Outbound endpoint<br/>snet-dns-outbound"] --> DC["Domain controllers"]
    R -->|everything else| AZ["Azure DNS / Internet"]
```

With `enableDnsResolver` (default `true`) the hub gets two delegated `/27`s, a resolver with a static inbound IP (`.164`) and an outbound endpoint, and a forwarding ruleset linked to the hub. Every spoke VNet uses the inbound IP as its DNS server. Spoke-to-hub traffic follows the peering route, which is more specific than the `0.0.0.0/0` UDR, so DNS queries don't cross the firewall.

- **AD domain.** Set `adDomainName` (for example `corp.contoso.com`) and a rule `ad-domain` forwards it to the first six DC IPs. Add more conditional forwarders (on-premises, partners) with `dnsForwardingRules`.
- **Private endpoints.** `privateDnsZones` creates the `privatelink.*` zones (13 common ones by default: Key Vault, Blob, File, Queue, Table, DFS, SQL, ACR, App Service, Azure Monitor) in `rg-<org>-dns-<env>-<region>`, linked to the hub and locked. Point private endpoint DNS zone groups at the `privateDnsZoneIds` output.
- **Identity.** The identity VNets keep using the DCs directly (`identityDnsServers`). The DCs' own forwarders can point at the inbound IP to resolve the private endpoint zones.

Turn the resolver off (`enableDnsResolver = false`) to keep Azure-provided DNS. `adDomainName` and `dnsForwardingRules` are then rejected.

### Hub firewall options

| `nvaVendor` | Appliance | HA modes (`nvaHaMode`) | Licence (`nvaLicenseType`) |
|---|---|---|---|
| `linux` (default) | Ubuntu 24.04 router with SNAT. Routes, doesn't inspect | active-active | none |
| `fortigate` | Fortinet FortiGate-VM | active-active, active-standby, single | `byol` (FortiFlex / `.lic`) or `payg` |
| `paloalto` | Palo Alto VM-Series | active-active, active-standby, single | `byol`, `bundle1`, `bundle2`, `bundle3` |
| `sonicwall` | SonicWall NSv | active-active, active-standby, single | `byol` or `payg` |
| `pfsense` | Netgate pfSense Plus | active-active, single (CARP needs multicast) | `payg` (default) or `byol` |

```mermaid
flowchart TB
    subgraph SG["single"]
        direction TB
        c1["Spoke UDR → .37"] --> c2["One firewall"]
    end
    subgraph AS["active-standby"]
        direction TB
        b1["Spoke UDR → VIP .36"] --> b2["Floating trust IP"]
        b2 --> b3["FW active"]
        b2 -. "moved by Azure API<br/>on failover" .-> b4["FW standby"]
        b3 <-->|HA sync subnet| b4
    end
    subgraph AA["active-active"]
        direction TB
        a1["Spoke UDR → ILB .36"] --> a2["Internal LB<br/>HA Ports"]
        a2 --> a3["FW zone 1"] & a4["FW zone 2"]
    end
```

- **Active/active**: one firewall per zone in `nvaZones`, behind an HA Ports internal load balancer (5 s probe, 2 failures: about 10 s failover).
- **Active/standby**: two firewalls and no load balancer. On failover the cluster moves the floating trust IP through the Azure API. It uses a user-assigned managed identity whose custom role allows only that. Sessions sync over a dedicated HA subnet.
- **Single**: one appliance, for dev/test.

Vendor admin passwords are generated by `scripts/pre-deploy.sh` and kept in a Key Vault. The templates read them with `getSecret()`, so no pipeline variable or parameter file ever holds them.

### Tier-0 identity

Each region in `identityRegions` gets its own resource groups, VNet, NSG (AD DS ports open to the landing-zone CIDRs only), route table, one Windows Server 2025 DC per zone and a Recovery Services vault. Each DC has a static IP, Trusted Launch, and NTDS on a data disk with host caching off. Regions share a tier-0 Key Vault (premium, RBAC, purge protection) and a tier-0 Log Analytics workspace (365 days, Entra ID only). See [docs/identity.md](docs/identity.md) for DC promotion, DNS cutover and restore.

### Address plan (defaults)

| Network | CIDR | Notes |
|---|---|---|
| Hub | `10.145.0.0/24` | `/27`s: firewall external `.0`, internal `.32`, mgmt `.64`, `AzureBastionSubnet` `.96`, HA sync `.128`, DNS inbound `.160`, DNS outbound `.192` |
| DNS resolver | `10.145.0.164` | Static inbound endpoint IP: the DNS server of every spoke |
| Firewall next hop | `10.145.0.36` | ILB frontend (active-active) or floating VIP (active-standby); `.37` for single |
| Spokes | `10.145.1.0/24`, `10.145.2.0/24`, `10.145.3.0/24` | shared, prod, avd |
| Identity | `10.145.4.0/24` (northeurope), `10.146.4.0/24` (westeurope) | DCs at `.4`, `.5` |

Every address is derived from the CIDRs by the functions in `lib/network.bicep`, and the unit tests pin them.

## Getting started

### Prerequisites

- Five subscriptions (connectivity, identity, shared services, production, AVD). Spokes may share the connectivity subscription if you don't need all of them.
- Azure CLI 2.60+ with Bicep (`az bicep install`) or the standalone Bicep CLI, plus Python 3.
- Owner, or Contributor + User Access Administrator, on all five subscriptions.

### 1. Parameters

Copy `environments/production.bicepparam` and set your prefix, owner, cost center, CIDRs and firewall. The subscription IDs and the NVA SSH public key come from environment variables, so the same file works in the pipeline:

```bash
export AZURE_CONNECTIVITY_SUBSCRIPTION_ID=<guid> AZURE_IDENTITY_SUBSCRIPTION_ID=<guid> \
  AZURE_SHARED_SUBSCRIPTION_ID=<guid> AZURE_PROD_SUBSCRIPTION_ID=<guid> AZURE_AVD_SUBSCRIPTION_ID=<guid> \
  NVA_ADMIN_SSH_PUBLIC_KEY="$(cat ~/.ssh/id_ed25519.pub)"
```

### 2. Pre-deploy

```bash
eval "$(scripts/pre-deploy.sh environments/production.bicepparam)"
```

This is idempotent, so run it before every deployment. It creates the Key Vaults and seeds the generated admin passwords: only missing ones, and existing passwords are never rotated. It also accepts the firewall image's Marketplace terms and makes sure Network Watcher exists for flow logs. For active-standby it exports `NVA_VIP_NODE_INDEX`: the firewall that holds the floating VIP right now. Add `--dry-run` to see what it would do.

### 3. Preview and deploy

```bash
az deployment sub what-if --location northeurope \
  --template-file main.bicep --parameters environments/production.bicepparam
```

```bash
az deployment sub create --location northeurope \
  --template-file main.bicep --parameters environments/production.bicepparam
```

Invalid input fails before anything is created, with every broken rule listed, for example: `Invalid landing zone parameters: nvaZones needs at least two distinct zones for an HA firewall pair. | ...`.

## Landing Zone Designer (GUI)

![Landing Zone Designer: settings on the left, framework scores and the live architecture on the right](docs/images/designer-overview.png)

Instead of editing the parameter file by hand, you can design the landing zone in a browser. You pick options from dropdowns and presets, and the designer draws the architecture live, validates every input, locks the settings NIS2 and DORA require, and estimates the monthly cost. It then writes `environments/<env>.bicepparam`, with the deploy commands and the bootstrap command for the pipeline. For a landing zone that's already deployed, it imports the design from the deployment history and shows which changes Azure would reject or that replace running resources, before you deploy.

```bash
pip install -r gui/requirements.txt
```

```bash
python gui/app.py
```

It opens http://localhost:8080.

The **[user guide](docs/user-guide.md)** walks through it step by step, with screenshots, for each use case: a new design, an HLD, a deployed landing zone, a saved design, the as-built document, production through the pipeline, and working with an AI assistant.

### From a high-level design to an as-built record

The designer can start from a **high-level design document**. It reads the HLD (Word, PDF or Markdown) into the landing zone's settings, shows each with the sentence it came from for review, and reports what the templates don't build (ExpressRoute or Azure Policy, for example) as open requirements instead of generating code for them. The output is still the parameter file for the same reviewed templates.

| Step | What happens | Record |
|---|---|---|
| Import HLD | Template layout read offline ([template](docs/hld-template.md), [example](docs/examples/hld-fabrikam.md)), or any layout read by Claude or GitHub Copilot (optional) | Decisions with quotes, gaps, conflicts |
| Review and apply | Accept or reject each decision; the compliance baseline still applies | Traceability: each decision *as designed*, *changed* or *not applied* |
| Write | `environments/<env>.bicepparam` and `<env>.design.json` (the HLD trace) | Journal, file SHA-256 |
| Plan | `pre-deploy.sh --read-only` and what-if | `what-if.json` |
| Deploy | From the designer for dev and test; through a pull request and `deploy.yml` for production | Every resource operation, outputs |
| Document | `as-built.md` and `as-built.docx`: trace to the HLD, deviations and why, change plan, deployment record | `docs/deployments/<env>/<run>/`, or the `deploy-as-built-<sha>` pipeline artifact |

The designer starts by asking what you're working on (design a new landing zone, start from an HLD, change a deployed one, open a saved design, or document a deployment) and walks you through that task step by step.

### With an AI assistant

The designer's engine is also an MCP server, packaged as a plugin for Claude Cowork and Claude Code ([`plugin/landing-zone-designer`](plugin/landing-zone-designer/README.md)). In VS Code, `.vscode/mcp.json` starts it for GitHub Copilot. An assistant can read an HLD, change and check the design, write the parameter file, plan it, open a pull request and write the design document, under the same guardrails as the app. There's no deploy tool: deployment stays with the pipeline's approval gate.

See [gui/README.md](gui/README.md) for the workflow, the optional Azure sign-in and pre-flight checks, and how its guardrails map to WAF, NIS2 and DORA. It also opens project files (`landingzone.json`) saved by the Terraform repo's designer.

## Deployment pipeline

| Workflow | Trigger | What it does |
|---|---|---|
| `.github/workflows/bicep.yml` | every PR and push | `tests/run.sh` (no Azure sign-in) + PSRule for Azure (report-only) |
| `.github/workflows/deploy.yml` | PR | **what-if** with the read-only *plan* identity. Secrets are replaced by placeholders (`USE_KEY_VAULT_SECRETS=false`). The result goes to the job summary and an artifact kept 90 days |
| | push to `main` | after approval on the GitHub environment: `pre-deploy.sh`, a recorded what-if (artifact, 90 days), `az deployment sub create`, outputs as an artifact |

Set it up once:

```bash
scripts/bootstrap.sh --connectivity-sub <guid> --identity-sub <guid> \
  --shared-sub <guid> --prod-sub <guid> --avd-sub <guid> --github-repo <owner>/<repo>
```

It creates two Entra ID applications with GitHub OIDC federated credentials, so there are no secrets:

- **`lz-pipeline-plan`**: Reader plus a custom *Landing zone what-if* role that can only validate and what-if deployments. It can't deploy, change anything or read Key Vault secrets.
- **`lz-pipeline-apply`**: Contributor + User Access Administrator, usable only from the protected GitHub environment.

The script prints the repository variables to set. Then add required reviewers to the GitHub environment. The deploy workflow stays inactive until those variables exist.

## Tests and guardrails

```bash
tests/run.sh
```

It needs no Azure credentials and runs:

1. **Build and lint** every template. Security-relevant linter rules are errors (`bicepconfig.json`), and any warning fails the run.
2. **Build every parameter file** against its template.
3. **Unit tests** for `lib/` with `bicep test` (`tests/lib.tests.bicep`, 43 tests): addressing, CAF names, vendor NIC order and day-0 config, and every validation rule (each mistake must produce its message, and a valid design none).
4. **Guardrails** (`tests/guardrails.py`) over the compiled templates and every nested module. Key Vaults use RBAC, purge protection and 90-day soft delete. Storage has TLS 1.2 and no public access. VMs use Trusted Launch, platform patching and SSH keys only. NSGs allow no inbound from the Internet and end in deny-all. Subnets have no implicit outbound access. Custom roles have no wildcards. Secrets are `@secure()` and never output. Backups have soft delete and immutability. Diagnostics and delete locks are present, and resource groups are tagged. Each check must match at least one resource, so it can't pass by finding nothing.
5. A **dry run of `pre-deploy.sh`** against the example environment.
6. **shellcheck** on the scripts.
7. The **designer's tests** (`gui/tests`, when pytest is installed). Among them, every generated parameter file must build and pass `lib/validation.bicep`, and every mistake the designer rejects must also be rejected by Bicep.

See [docs/well-architected.md](docs/well-architected.md) for how each control maps to the WAF pillars, NIS2 and DORA, and [docs/togaf.md](docs/togaf.md) for a TOGAF architecture review: ADM phases, principles, building blocks, gaps and roadmap.

## Third-party firewalls for client subscriptions

`modules/nva-firewall` deploys FortiGate, Palo Alto VM-Series, SonicWall NSv or pfSense Plus into a client's own subscription, separate from the landing zone. It uses the same vendor module as the hub (`modules/firewall/appliance.bicep`) and supports single, active-standby and active-active. Examples:

| Parameter file | Vendor | HA mode |
|---|---|---|
| `environments/clients/client-a-sonicwall-single.bicepparam` | SonicWall NSv | single |
| `environments/clients/client-b-pfsense-active-active.bicepparam` | pfSense Plus | active-active (internal + external Standard LB) |
| `environments/clients/client-c-fortinet-active-standby.bicepparam` | FortiGate | active-standby (Azure SDN failover, managed identity) |

```bash
az deployment sub create --subscription <client-sub> --location westeurope \
  --template-file modules/nva-firewall/main.bicep \
  --parameters environments/clients/client-a-sonicwall-single.bicepparam
```

See [modules/nva-firewall/README.md](modules/nva-firewall/README.md) for routing per HA mode, the vendor matrix and Marketplace lookups.

## How the Bicep port differs from Terraform

| Topic | Terraform | Bicep |
|---|---|---|
| State | Remote state in a storage account | None: Azure is the state. `bootstrap.sh` creates no storage |
| Generated passwords | `random_password` in state | `pre-deploy.sh` generates them once into Key Vault; templates read them with `getSecret()` |
| Active-standby VIP drift | `ignore_changes` on the NIC IP configs | `pre-deploy.sh` finds the node that holds the VIP and passes `nvaVipNodeIndex`, so a redeploy never moves it back |
| Day-0 config changes | `ignore_changes` on `custom_data` | `customData` can't change on an existing VM: the built-in Linux NVA uses a Custom Script extension (re-runs on change), and FortiGate's internal CIDRs default to RFC 1918 so the config stays stable |
| Marketplace terms | `azurerm_marketplace_agreement` | `az vm image terms accept` in `pre-deploy.sh` (`nvaAcceptMarketplaceTerms`) |
| Validation | `validation` blocks on variables | `lib/validation.bicep` collects every broken rule; `fail()` stops the deployment before anything is created |
| Removing resources | `terraform apply` deletes what you removed | Deployments are incremental: removing a spoke or region from the parameters **does not delete it**. Delete it yourself (locks first) |
| Plan | `terraform plan` | `az deployment sub what-if` |
| DNS | Azure-provided DNS (Private DNS out of scope) | DNS Private Resolver, AD forwarding and central private endpoint zones (Bicep only) |

## Key parameters

| Parameter | Default | Purpose |
|---|---|---|
| `orgPrefix`, `environment`, `location` | – , `prod`, `northeurope` | CAF names: `vnet-<org>-hub-<env>-<region>` |
| `owner`, `costCenter`, `tags` | required | Mandatory tags on every resource |
| `connectivitySubscriptionId`, `identitySubscriptionId` | required | Must differ; you deploy to the connectivity subscription |
| `hubAddressSpace`, `spokes`, `identityRegions` | see above | Address plan; overlaps are rejected |
| `nvaVendor`, `nvaHaMode`, `nvaLicenseType`, `nvaSize`, `nvaZones` | `linux`, `active-active`, vendor default, `Standard_D2s_v5`, `['1','2']` | Hub firewall (vendors need ≥ 4 vCPUs) |
| `nvaAcceptMarketplaceTerms` | `false` | Let `pre-deploy.sh` accept the image terms |
| `nvaFortigateLicenseTokensSecretName`, `nvaPaloAltoBootstrapAccessKeySecretName` | `''` | Key Vault secrets you store yourself (FortiFlex tokens, bootstrap storage key) |
| `identityDnsServers`, `identityAdminSourceCidrs`, `identityAllowHubBastion`, `identityKeyVaultAllowedIps` | `[]`, `[]`, `true`, `[]` | Tier-0 DNS cutover and admin access |
| `enableDnsResolver`, `adDomainName`, `dnsForwardingRules`, `privateDnsZones` | `true`, `''`, `{}`, 13 `privatelink.*` zones | Central DNS: resolver, AD and conditional forwarders, private endpoint zones |
| `enableResourceLocks`, `enableFlowLogs`, `enableNatGateway` | `true` | Reliability, visibility and egress |
| `bastionSku`, `logRetentionDays`, `logDailyQuotaGb`, `monthlyBudgetAmount`, `budgetStartDate` | `Standard`, `90`, `-1`, `0`, `''` | Cost levers and budget |
| `nvaEncryptionAtHost`, `ddosProtectionPlanId` | `false`, `''` | Optional hardening (register the feature / bring a plan) |

Every parameter has a description in `main.bicep`. Run `az bicep generate-params --file main.bicep` to see them all.

## Repository layout

```
main.bicep                     orchestration: five subscriptions, validation, outputs
bicepconfig.json               linter rules (security rules are errors)
lib/                           pure functions and types shared by templates, tests and scripts
  types.bicep  naming.bicep  network.bicep  firewall.bicep  validation.bicep
modules/
  management/                  Log Analytics, flow-log storage, DCR, action group
  hub/                         hub network + NSGs, Bastion, ILB, built-in Linux NVA, DNS Private Resolver
  firewall/                    vendor appliance (all four vendors) + failover identity
  identity/                    tier-0 platform, per-region network, DCs, backup
  spoke/                       workload spoke (own subscription)
  monitoring/                  alerts, DC alerts, budget
  shared/                      Key Vault, peering, flow log, private DNS zones
  nva-firewall/                client firewall framework (own subscription)
environments/                  production.bicepparam + clients/*.bicepparam
scripts/
  bootstrap.sh                 OIDC identities for the pipeline
  pre-deploy.sh                Key Vaults + passwords, Marketplace terms, Network Watcher, VIP owner
  lz_plan.py                   resolves parameters and names offline for pre-deploy.sh
  bicep-eval.sh                evaluates lib functions offline
  vip-owner.sh                 which active-standby firewall holds the VIP
tests/                         run.sh, lib unit tests (bicep test), guardrails.py
gui/                           Landing Zone Designer (NiceGUI): writes environments/<env>.bicepparam
plugin/                        Claude plugin: the designer's MCP server, a skill and commands
.claude-plugin/                marketplace.json (install the plugin from this repository)
docs/                          well-architected.md, togaf.md, identity.md, designer screenshots,
                               hld-template.md/.docx, examples/ (sample HLDs), deployments/ (run records)
.github/workflows/             bicep.yml (checks), deploy.yml (what-if / deploy)
```
