# TOGAF architecture review

This reviews the landing zone against the [TOGAF Standard, 10th Edition](https://www.opengroup.org/togaf): the Architecture Development Method (ADM), architecture principles, building blocks, the Architecture Repository and architecture governance. It shows what the repository already provides as TOGAF artefacts, where the gaps are, and a roadmap to close them.

**Scope.** A landing zone is mainly **Technology Architecture** (Phase D): it provides the platform that business applications run on. So Phase D is assessed in depth, and the other phases are assessed by how well the repository supports them. This is a self-assessment, not a certification.

Legend: ● addressed · ◐ partly addressed · ○ gap

---

## Summary

| ADM phase | Rating | What the repository provides | Main gap |
|---|---|---|---|
| Preliminary | ◐ | Implicit principles enforced in code; WAF, NIS2 and DORA as the chosen frameworks; CAF naming | No management-group / Azure Policy layer; principles not written down (now [below](#preliminary-architecture-principles)) |
| A. Architecture Vision | ◐ | README, architecture diagrams, the designer's framework scores | No stakeholder map or measurable business goals |
| B. Business Architecture | ○ | Out of scope for a platform | No capability map tying the platform to business outcomes |
| C. Information Systems (Data, Application) | ◐ | Log retention, backup immutability, EU regions, secrets handling | No data classification or workload onboarding catalogue |
| D. Technology Architecture | ● | Hub & spoke, five firewall vendors, tier-0 identity, central DNS, observability, all as reusable building blocks | Hybrid connectivity and multi-region DR |
| E. Opportunities and Solutions | ◐ | Five firewall vendors and three HA modes as evaluated options; cost estimate | No documented option analysis (ADRs) |
| F. Migration Planning | ◐ | Brownfield import and *Changes against Azure* (risk-rated transition plan); HLD import turns the target architecture document into the design | Removal isn't handled (incremental deployments); no transition architectures |
| G. Implementation Governance | ● | Validation, guardrails, PSRule, what-if on PRs, approval-gated deploy, deployment journal and as-built document traced to the HLD | No CODEOWNERS, architecture board or dispensation register |
| H. Architecture Change Management | ◐ | Every change goes through a PR with what-if | No scheduled drift detection; no policy compliance view |
| Requirements Management | ● | Every WAF/NIS2/DORA control traced to the code that enforces it and the test that proves it; every HLD decision traced to the deployed configuration, and HLD requirements the templates don't build kept open | No shared requirement IDs across docs, designer and tests |

**Overall:** strong where TOGAF meets engineering: Technology Architecture, implementation governance and requirements traceability. Weakest in the "upper" phases (vision, business, migration planning) and in enterprise-wide governance (management groups and Azure Policy), which this repository deliberately leaves out of scope today.

---

## Preliminary: architecture principles

TOGAF asks for principles with a statement, rationale and implications. The repository already follows these principles; this section writes them down. Each one names how it's enforced.

| # | Principle | Statement | Rationale | Implications | Enforced by |
|---|---|---|---|---|---|
| P1 | **Everything as code** | The platform is defined only in version-controlled Bicep and parameter files | Repeatable, reviewable, auditable (DORA Art. 9) | No portal changes; drift is a defect | Pipeline, what-if |
| P2 | **Validate before deploy** | Invalid designs are rejected before any resource is created | Failures are cheap at design time | Every rule lives in `lib/validation.bicep` and is unit tested | `fail()`, `bicep test`, designer |
| P3 | **Deny by default** | No inbound from the Internet; every NSG ends in deny-all; subnets have no implicit outbound access | Smallest attack surface (NIS2 Art. 21(2)) | Workloads must request every flow as an NSG rule | Guardrails |
| P4 | **Single path for traffic** | All spoke egress and spoke-to-spoke traffic crosses the hub firewall | One inspection and logging point | Firewall capacity and HA are critical; BGP propagation off | Code, route tables |
| P5 | **Tier-0 isolation** | Identity lives in its own subscription with its own Key Vault, workspace and backup | Contain compromise of the control plane | Separate access path; replication over direct peering | Validation (separate subscriptions) |
| P6 | **No standing secrets** | No passwords in parameters, pipelines or deployment history; OIDC only | Credential theft is the main cloud risk | Key Vault + `getSecret()`; read-only PR identity | Guardrails, linter |
| P7 | **Zone redundancy by default** | Every stateful platform component spans ≥ 2 zones | Survive a datacentre failure (DORA Art. 11) | Higher cost; single mode only for dev/test | Validation |
| P8 | **One source of truth** | Names and addresses come from one function library | Templates, tests, scripts and the designer agree | Changing a convention is one change in `lib/` | Unit tests |
| P9 | **Central shared services** | Connectivity, DNS and monitoring are provided once, in the hub | Consistency, lower cost, one place to govern | Spokes consume, don't build, these services | Code |
| P10 | **Cost is visible** | Every resource is tagged; budgets and cost estimates are part of the design | Accountability (FinOps) | Mandatory `owner` and `cost-center` | Required parameters, guardrails |

**Gap: the organisational context.** TOGAF's Preliminary phase also sets up the governance framework and how this architecture fits the enterprise's. In Azure that means the **management-group hierarchy and Azure Policy** (the ALZ reference). The repository deploys into subscriptions it's given and doesn't create that layer. See recommendation R1.

## Phase A: Architecture Vision

**Provided.** The README states the purpose and scope (five subscriptions, hub & spoke, tier-0 identity). It has the target architecture as diagrams, and the frameworks it aligns to. The designer shows framework scores and a "Ready to export" state, which works as an executive summary of the design.

**Stakeholders and concerns** (implied by the design; to confirm with the organisation):

| Stakeholder | Concerns | Addressed by |
|---|---|---|
| Platform team | Repeatability, safe change, low toil | IaC, validation, designer, brownfield compare |
| CISO / security | Attack surface, inspection, secrets, logging | Deny by default, NGFW options, Key Vault, flow logs |
| Identity / AD team | Tier-0 isolation, DC resilience, DNS | Identity subscription, DCs in 2 regions × 2 zones, resolver forwarding |
| Workload teams | Fast onboarding, connectivity, name resolution | Spokes with own NSG rules, central DNS and private endpoint zones |
| Finance | Predictable cost | Tags, budgets, cost estimate in EUR |
| Auditors / regulators | Evidence of controls (NIS2, DORA) | Control matrix, what-if and output artefacts, compliance report |

**Gaps.** There's no Statement of Architecture Work and no measurable goals (for example "a new workload spoke in under a day", "RTO for identity under 4 hours"). See R9.

## Phase B: Business Architecture

Out of scope for a platform repository, which is acceptable. TOGAF still expects a trace from business capabilities to the technology that supports them. The landing zone supports these generic capabilities: *secure connectivity*, *identity and access*, *workload hosting*, *observability* and *resilience*. A one-page capability map owned by enterprise architecture would close the gap (R9).

## Phase C: Information Systems Architectures

**Data.**

| Concern | Status | Where |
|---|---|---|
| Data residency | ◐ | You choose the regions (the designer offers only regions with Availability Zones). Nothing yet stops a workload deploying elsewhere: an allowed-locations policy (R1) would |
| Retention | ● | Log Analytics 90 days (365 for tier-0), flow-log retention, DC backups kept 30 days daily, 12 weeks weekly and longer yearly, immutable vaults |
| Secrets | ● | Key Vaults with RBAC, purge protection, soft delete |
| Name resolution for data services | ● | Private endpoint zones (`privatelink.*`) in the hub, resolved by the DNS Private Resolver |
| Classification and policy | ○ | No data classification, encryption or private-endpoint-only policy. Needs Azure Policy (R1) |

**Application.** The platform's own application components are the Bicep templates, the scripts (`pre-deploy.sh`, `bootstrap.sh`, `lz_plan.py`) and the Landing Zone Designer. Business applications are out of scope. **Gap:** there's no workload onboarding catalogue (what a team gets with a spoke, and how it asks for one). Subscription vending (R5) is the natural home for it.

## Phase D: Technology Architecture

This is where the repository is strongest. TOGAF separates **Architecture Building Blocks** (ABBs, *what* is needed) from **Solution Building Blocks** (SBBs, *how* it's built). Each SBB below is a reusable Bicep module with a typed interface.

| ABB (capability) | SBB (implementation) | Options / variants | Interface |
|---|---|---|---|
| Connectivity hub | `modules/hub/network.bicep` | Address plan from one CIDR | `hubAddressSpace` |
| Perimeter firewall | `modules/firewall/appliance.bicep`, `modules/hub/nva-linux.bicep` | Linux, FortiGate, Palo Alto, SonicWall, pfSense; active/active, active/standby, single | `nvaVendor`, `nvaHaMode`, `nvaLicenseType` |
| Firewall HA | `modules/hub/ilb.bicep`, failover identity in `modules/firewall/` | HA Ports ILB, or API-moved VIP | `nvaZones` |
| Internet egress | NAT Gateway in the hub | On / off | `enableNatGateway` |
| Privileged access | `modules/hub/bastion.bicep` | Basic, Standard, Premium | `bastionSku` |
| **Name resolution** | `modules/hub/dns.bicep` (DNS Private Resolver, forwarding ruleset) | Resolver or Azure-provided DNS; AD and conditional forwarders | `enableDnsResolver`, `adDomainName`, `dnsForwardingRules` |
| **Private endpoint DNS** | `modules/shared/private-dns-zones.bicep` | Any zone list | `privateDnsZones` |
| Directory service | `modules/identity/` (DCs, per-region network) | ≥ 2 regions × ≥ 2 zones | `identityRegions` |
| Backup and recovery | `modules/identity/region-backup.bicep` | Zone- or geo-redundant vault | `identityBackupStorageMode` |
| Secrets management | `modules/shared/key-vault.bicep` | Per platform and tier-0 | – |
| Observability | `modules/management/`, `modules/monitoring/` | Retention, daily cap, alerts, flow logs | `logRetentionDays`, `enableFlowLogs` |
| Workload landing zone | `modules/spoke/` | Any number of spokes, four target subscriptions | `spokes` |
| Cost control | `modules/monitoring/budget.bicep` | Budget on or off | `monthlyBudgetAmount` |
| Client firewall | `modules/nva-firewall/` | Same vendors and modes, in a client subscription | own parameter files |

**Standards Information Base.** The technology standards are explicit: Bicep with pinned API versions, linter rules as errors (`bicepconfig.json`), CAF naming (`lib/naming.bicep`), RFC 1918 addressing derived by `lib/network.bicep`, Windows Server 2025 for DCs, Ubuntu 24.04 for the Linux NVA.

**Recent change: central DNS.** The DNS Private Resolver closes a gap that the previous version listed as out of scope ("Private DNS"). It realises principle P9 for name resolution. The spokes resolve the AD domain and private endpoints through one inbound IP, without custom DNS VMs. The same inbound endpoint is the integration point for on-premises conditional forwarders once hybrid connectivity exists (R3).

**Gaps.**

- **Hybrid connectivity** (VPN Gateway / ExpressRoute, route server for the NVAs). R3.
- **Multi-region DR** for workloads: a secondary hub per region, already listed in `docs/well-architected.md`. R10.
- **Platform security services**: Defender for Cloud, Defender for Identity on the DCs, PIM for tier-0 roles. R6.

## Phase E: Opportunities and Solutions

**Provided.** The repository evaluates solution options rather than prescribing one: five firewall vendors with their licensing, three HA modes, Bastion SKUs, resolver or Azure DNS, and resilience presets in the designer, each with a cost estimate and compliance impact. This is an Opportunities and Solutions analysis built into the tool.

**Gap.** The reasons behind the defaults (for example "active/active Linux router by default", "resolver on by default", "no Azure Firewall") aren't recorded. TOGAF and good practice both call for **Architecture Decision Records**. R4.

## Phase F: Migration Planning

**Provided.**

- **Brownfield import** rebuilds the design that's deployed from Azure's deployment history. **Changes against Azure** then rates each change red (replaces resources or is rejected), amber (needs a plan) or grey (in place). This is a transition plan between the baseline and the target, produced automatically.
- **Networks in Azure** finds overlaps and VNets left behind, and **Find free address space** plans a greenfield landing zone in a busy tenant.
- Deployments made before the resolver existed import with it off, so introducing DNS is an explicit step in the transition rather than a surprise.
- **HLD import** reads the target architecture as the architects wrote it (a high-level design document) into the design, quoting the sentence behind each setting. What the templates don't build is listed as open work rather than silently dropped, which is the input a migration plan needs.

**Gaps.**

- **Removal.** Deployments are incremental, so removing a spoke or region from the parameters leaves it in Azure. **Deployment stacks** with `deny` settings and `delete` on unmanage would make the target state authoritative. R2.
- **Transition architectures** aren't documented. The roadmap below proposes four.

## Phase G: Implementation Governance

TOGAF governs implementation through **architecture contracts** and **compliance reviews**. Here the contract is executable:

| Governance mechanism | TOGAF equivalent | Where |
|---|---|---|
| `lib/validation.bicep` with `fail()` | Architecture contract: the design must conform before deployment | `main.bicep` |
| `tests/guardrails.py`, PSRule for Azure, linter | Compliance review of the implementation | `.github/workflows/bicep.yml` |
| What-if on every PR with a read-only identity | Impact assessment | `.github/workflows/deploy.yml` |
| GitHub environment approval | Architecture board sign-off for deployment | `deploy.yml` |
| What-if and outputs kept 90 days | Governance log / evidence | workflow artefacts |
| Designer compliance report | Compliance assessment for NIS2 / DORA | Export tab |
| Deployment journal and as-built document | Implementation record; compliance review of the implementation against the architecture definition (the HLD), with every deviation and its reason | `docs/deployments/<env>/<run>/`, `deploy-as-built-<sha>` artefact |

**Gaps.**

- No **CODEOWNERS**, so a change to `lib/validation.bicep` or `tests/guardrails.py` (the contract itself) needs no architecture review. R4.
- No **dispensation process**. Today an exception means editing the rule. A waiver register with an owner and expiry date, read by the guardrails, would make exceptions visible and time-bound. R4.
- **Evidence retention** is 90 days. Audits usually look back further: align artefact retention with your record-keeping policy, or copy evidence to immutable storage. R7.

## Phase H: Architecture Change Management

**Provided.** Every change is a PR with what-if, tests and approval. The brownfield compare shows the change against what's deployed.

**Gaps.**

- **Drift detection** only happens when someone opens a PR. A scheduled what-if (for example nightly) that opens an issue on drift would give continuous assurance. R8.
- **Technology change.** API versions, images and the Bicep CLI change over time. Dependabot or Renovate for Bicep modules and workflow actions, plus a quarterly image review, would keep the SIB current. R8.
- **Policy compliance** across the estate (including resources this repository doesn't deploy) needs Azure Policy. R1.

## Requirements Management

**Provided.** This is a strength. `docs/well-architected.md` traces each control to the WAF pillar and the NIS2 / DORA article it supports, to how it's enforced (validation, guardrail or code) and to where it lives. The designer's compliance controls (`gui/lzdesigner/compliance.py`, REL-, SEC-, OPS-, GOV- IDs) carry the same references. The tests prove that the designer and Bicep reject the same mistakes.

**HLD traceability.** When the design comes from an HLD, each decision keeps its quote and section, and the as-built document reports it as *as designed*, *changed* or *not applied*, with the reason for each deviation (rejected in review, a compliance baseline override, or a later change). Requirements the templates don't build stay open in the as-built document until someone plans them.

**Gap.** The IDs in the designer don't appear in `docs/well-architected.md` or in the guardrail names, so one requirement can't be followed end to end by ID. R4.

## Architecture Repository and Enterprise Continuum

| Architecture Repository part | In this repository |
|---|---|
| Architecture Metamodel | `lib/types.bicep` (typed parameters: spokes, regions, rules) |
| Architecture Landscape (target) | `main.bicep` + `environments/*.bicepparam`; diagrams in the README and the designer |
| Standards Information Base | `bicepconfig.json`, `lib/naming.bicep`, `lib/network.bicep`, `ps-rule.yaml` |
| Reference Library | `docs/`, module READMEs, `modules/nva-firewall/README.md` |
| Governance Log | PR history, what-if and output artefacts |
| Requirements Repository | `docs/well-architected.md`, `gui/lzdesigner/compliance.py` |
| Solutions Landscape (baseline) | Azure deployment history, read by brownfield import |

**Enterprise Continuum.** Foundation: Azure. Common systems: Cloud Adoption Framework and Azure landing zone reference. Industry: NIS2 and DORA (EU financial sector). Organisation-specific: this repository and its parameter files. The client firewall framework (`modules/nva-firewall`) shows SBB reuse across the continuum: the same vendor module serves the hub and client subscriptions.

**Architecture content.** Diagrams (Mermaid, draw.io export), catalogues (parameters, address plan, firewall vendors) and matrices (control to framework) exist. TOGAF artefacts still missing: a stakeholder map, an interface catalogue (which ports and flows each spoke may use toward shared services) and a RACI for platform operations.

---

## Recommendations

| # | Recommendation | ADM phase | Priority | Effort |
|---|---|---|---|---|
| R1 | **Management groups and Azure Policy**: the ALZ hierarchy (platform / landing zones / sandbox / decommissioned) and policy assignments (allowed regions, deny public IPs, DINE for private endpoint DNS zone groups pointing at `privateDnsZoneIds`, diagnostics, Defender) | Preliminary, D, G, H | High | L |
| R2 | **Deployment stacks** for the landing zone, with deny settings on platform resources and delete on unmanage | F, H | High | M |
| R3 | **Hybrid connectivity**: VPN Gateway or ExpressRoute in the hub, Azure Route Server for the NVAs, and on-premises conditional forwarders to the resolver's inbound IP | D | High | M |
| R4 | **Governance artefacts**: ADRs in `docs/adr/` (starting with firewall default, resolver default and incremental deployments), CODEOWNERS on `lib/` and `tests/`, a waiver register, one requirement ID scheme across docs, designer and guardrails | E, G, RM | Medium | S |
| R5 | **Subscription vending**: create and onboard a workload subscription and spoke from a request | C, E, F | Medium | M |
| R6 | **Platform security services**: Defender for Cloud plans, Defender for Identity on the DCs, PIM for tier-0 and platform roles | D | Medium | M |
| R7 | **Evidence retention** aligned with record-keeping policy; copy what-if and outputs to immutable storage | G | Medium | S |
| R8 | **Continuous change management**: nightly what-if drift check that opens an issue; Dependabot or Renovate for actions and modules | H | Medium | S |
| R9 | **Vision and business trace**: a Statement of Architecture Work, stakeholder map, capability map and measurable goals (onboarding time, RTO/RPO) | A, B | Low | S |
| R10 | **Multi-region**: a secondary hub with its own firewall and resolver, and a DR runbook for workloads | D, F | Low | L |

## Roadmap (transition architectures)

```mermaid
flowchart LR
    T1["T1 · Today<br/>Hub & spoke, five firewall vendors,<br/>tier-0 identity, central DNS,<br/>validation and guardrails"]
    T2["T2 · Governed<br/>Management groups + Policy (R1)<br/>Deployment stacks (R2)<br/>ADRs, CODEOWNERS, drift (R4, R8)"]
    T3["T3 · Connected<br/>Hybrid connectivity (R3)<br/>Subscription vending (R5)<br/>Defender, PIM (R6)"]
    T4["T4 · Resilient<br/>Secondary hub and resolver (R10)<br/>Workload DR"]
    T1 --> T2 --> T3 --> T4
```

- **T1 (this release)**: the baseline described above, now with the DNS Private Resolver and central private endpoint zones.
- **T2 (governed)**: put the enterprise governance layer in place and make the deployed state authoritative. This mostly adds new building blocks and changes few existing ones.
- **T3 (connected)**: connect on-premises and make onboarding self-service. It depends on T2's policies for safe vending.
- **T4 (resilient)**: extend the hub pattern to a second region. The address plan and naming already support it (`identityRegions.<region>.nextHopIp`).
