# Well-Architected, NIS2 and DORA alignment

This maps the landing zone against the five [Well-Architected Framework](https://learn.microsoft.com/azure/well-architected/) pillars, with the NIS2 (Art. 21, 23) and DORA (Art. 9–12) obligations each control supports. Resources use the [Cloud Adoption Framework](https://learn.microsoft.com/azure/cloud-adoption-framework/ready/azure-best-practices/resource-naming) naming convention.

How each control is enforced:

- **validation**: `lib/validation.bicep` rejects the parameters before anything deploys (tests: `tests/lib.tests.bicep`).
- **guardrail**: `tests/guardrails.py` checks the compiled templates on every pull request.
- **code**: set in the module, with no parameter to turn it off.

Legend: ✅ implemented · ⚙️ implemented, off by default (cost or prerequisite) · ⚠️ accepted trade-off · ⛔ out of scope for this repo

---

## 1. Reliability (DORA Art. 11, 12)

| Control | Status | Enforced by | Where |
|---|---|---|---|
| Firewalls spread across Availability Zones (≥ 2 distinct zones) | ✅ | validation | `nvaZones`, `modules/hub/nva-linux.bicep`, `modules/firewall/appliance.bicep` |
| Zone-redundant ILB frontend, HA Ports, 5 s probe / 2 failures (about 10 s failover) | ✅ | code | `modules/hub/ilb.bicep` |
| Active-standby: floating VIP moved through the Azure API; redeploys keep it on the live node | ✅ | code + `scripts/pre-deploy.sh` | `modules/firewall/`, `scripts/vip-owner.sh` |
| Zone-redundant Bastion and public IPs | ✅ | code | `modules/hub/bastion.bicep` |
| DNS Private Resolver (managed, zone-redundant where the region supports it); AD forwarding to up to six DCs across regions | ✅ | code | `modules/hub/dns.bicep` |
| Platform-orchestrated patching (`AutomaticByPlatform`), so firewalls and DCs are never rebooted together | ✅ | guardrail | `modules/hub/nva-linux.bicep`, `modules/identity/dc.bicep` |
| Stateless Linux NVA rebuilt from code (Custom Script extension); no backup needed | ✅ | code | `modules/hub/nva-linux.bicep` |
| `CanNotDelete` locks on hub VNet, workspaces, Key Vaults, identity VNets, DCs and vaults | ✅ | guardrail | `enableResourceLocks` |
| ZRS storage for flow logs | ✅ | code | `modules/management/main.bicep` |
| Alerts: ILB data path and backend health, firewall availability and CPU, NAT SNAT, Service Health, Resource Health, DC availability per region | ✅ | guardrail | `modules/monitoring/` |
| **Identity**: DCs in ≥ 2 regions × ≥ 2 zones, direct identity mesh peering for replication | ✅ | validation | `identityRegions`, `modules/identity/` |
| **Identity**: a Recovery Services vault per region, ZRS, Enhanced daily policy, immutability, soft delete | ✅ | guardrail | `modules/identity/region-backup.bicep` |
| Standard NAT Gateway is zonal and left non-zonal | ⚠️ | – | A zone outage could interrupt Internet egress. Use StandardV2 NAT Gateway once it's available in your region. |
| The Linux NVA's TCP 22 probe proves `sshd` is up, not that forwarding works | ⚠️ | – | Vendor appliances answer on their own probe ports (FortiGate 8008, others 443). |
| Secondary-region DCs route egress through the primary hub | ⚠️ | – | Set `identityRegions.<region>.nextHopIp` once a secondary hub exists. |
| Multi-region DR for workloads (secondary hub) | ⛔ | – | Add a second hub per region. |

## 2. Security (NIS2 Art. 21(2)(d)(e)(h)(i)(j))

| Control | Status | Enforced by | Where |
|---|---|---|---|
| NSG on every subnet (incl. the Microsoft rule set on `AzureBastionSubnet`) and a NIC-level NSG on the firewalls, each ending in an explicit deny-all | ✅ | guardrail | `modules/hub/network.bicep`, `modules/spoke/network.bicep`, `modules/identity/region-network.bicep` |
| No NSG allows inbound from the Internet, except Bastion's own rules | ✅ | validation + guardrail | spoke `nsgRules` |
| Private subnets (`defaultOutboundAccess: false`); egress only through firewall → NAT Gateway | ✅ | guardrail | all VNets |
| All spoke traffic forced through the firewall; BGP propagation off | ✅ | code | `modules/spoke/network.bicep` |
| No public IPs on VMs; SSH/RDP only through Bastion or the mgmt subnet | ✅ | code | `modules/hub/` |
| Bastion shareable links off | ✅ | code | `modules/hub/bastion.bicep` |
| Trusted Launch (Secure Boot + vTPM); SSH keys only on the Linux NVA | ✅ | guardrail | first-party VMs |
| Log Analytics local auth off (Entra ID only) | ✅ | guardrail | `modules/management/`, `modules/identity/workspace.bicep` |
| Storage: TLS 1.2, HTTPS only, no public blobs, OAuth by default, firewall default-deny | ✅ | guardrail | flow-log storage |
| Key Vaults: RBAC, purge protection, 90-day soft delete, audit logs | ✅ | guardrail | `modules/shared/key-vault.bicep`, `scripts/pre-deploy.sh` |
| Generated admin passwords never pass through parameter files, pipeline variables or deployment history (`@secure()`, `getSecret()`) | ✅ | guardrail + linter | `scripts/pre-deploy.sh`, `bicepconfig.json` |
| Pull-request identity can only read and what-if: it can't deploy or read Key Vault secrets | ✅ | code | `scripts/bootstrap.sh` |
| Failover identity limited to moving IPs and routes (no wildcards) | ✅ | guardrail | `lib/firewall.bicep` `failoverRoleActions` |
| VNet flow logs + Traffic Analytics on every VNet | ✅ | code | `enableFlowLogs` |
| Inspecting NGFW in the hub (FortiGate, Palo Alto, SonicWall, pfSense) | ⚙️ | – | `nvaVendor`. The default Linux NVA routes and SNATs but doesn't inspect. |
| Encryption at host | ⚙️ | – | `nvaEncryptionAtHost` (register the feature first) |
| DDoS Network Protection | ⚙️ | – | `ddosProtectionPlanId` (about €2.7k/month: share one plan across the tenant) |
| Flow-log storage keeps shared-key access | ⚠️ | – | Needed by Network Watcher. The templates never use keys. |
| Tier-0 RDP through the shared hub Bastion by default | ⚠️ | – | Set `identityAllowHubBastion = false` and use PAWs or a tier-0 Bastion. |
| Tier-0 Key Vault firewall open unless `identityKeyVaultAllowedIps` is set | ⚠️ | – | Set it to the deployment agent's egress IPs. |
| Workloads, connectivity and identity in separate subscriptions | ✅ | validation | subscription parameters |
| Central DNS: DNS Private Resolver in the hub (static inbound IP, delegated subnets, NSG allowing only DNS from the VNets), AD domain and conditional forwarders, private endpoint zones linked to the hub and locked | ✅ | validation | `enableDnsResolver`, `adDomainName`, `dnsForwardingRules`, `privateDnsZones`, `modules/hub/dns.bicep`, `modules/shared/private-dns-zones.bicep` |
| Azure Policy (ALZ policy set incl. DINE for private endpoint DNS), Defender for Cloud / Identity, PIM | ⛔ | – | Management-group layer. See `docs/identity.md` and `docs/togaf.md`. |

## 3. Cost Optimization

| Control | Status | Enforced by | Where |
|---|---|---|---|
| Mandatory `environment`, `owner`, `cost-center` tags on every resource | ✅ | guardrail (RGs) + required parameters | `main.bicep` |
| Monthly budget across the landing-zone RGs (80 % actual, 100 % forecast, 100 % actual) | ⚙️ | validation (`budgetStartDate`) | `monthlyBudgetAmount`, `modules/monitoring/budget.bicep` |
| Log Analytics retention and optional daily cap | ✅ | code | `logRetentionDays`, `logDailyQuotaGb` |
| Resource-specific diagnostic tables (cheaper than `AzureDiagnostics`) | ✅ | code | diagnostic settings |
| Raw flow-log retention capped | ✅ | code | `flowLogRetentionDays` |
| Right-sized current-gen NVA (`Standard_D2s_v5`), StandardSSD OS disk for a stateless appliance | ✅ | code | `nvaSize` |
| Optional cost levers: NAT Gateway, Bastion SKU, DDoS, firewall count | ✅ | – | parameters |
| Azure Hybrid Benefit for DCs | ⚙️ | – | `dcHybridBenefit` |
| Reservations / savings plan for always-on VMs | ⛔ | – | Purchase decision |

## 4. Operational Excellence (NIS2 Art. 21(2)(f), DORA Art. 9)

| Control | Status | Enforced by | Where |
|---|---|---|---|
| Everything as code, CAF naming from one library (`lib/naming.bicep`) shared by templates, tests and scripts | ✅ | unit tests | `lib/` |
| Input validation with every broken rule listed before deployment | ✅ | unit tests | `lib/validation.bicep` |
| CI: build + lint (security rules as errors), parameter files, `bicep test`, guardrails, shellcheck, PSRule for Azure | ✅ | CI | `.github/workflows/bicep.yml` |
| What-if on pull requests; approval-gated deployment; what-if and outputs kept 90 days as evidence | ✅ | CI | `.github/workflows/deploy.yml` |
| OIDC only: no stored credentials in GitHub | ✅ | code | `scripts/bootstrap.sh` |
| Central Log Analytics with diagnostics from Bastion, ILB, NSGs, VNets, public IPs and the NAT Gateway | ✅ | guardrail | `modules/` |
| Guest telemetry through Azure Monitor Agent + DCR (syslog, perf; AD DS, DNS, DFSR events) | ✅ | code | `modules/management/`, `modules/identity/workspace.bicep` |
| Common-schema action group for all alerts | ✅ | code | `modules/management/main.bicep` |
| Documented build → promote → DNS cutover → restore runbook | ✅ | – | `docs/identity.md` |
| Removed resources are not deleted (incremental deployments) | ⚠️ | – | Delete removed spokes/regions yourself, locks first, or use deployment stacks. |

## 5. Performance Efficiency

| Control | Status | Enforced by | Where |
|---|---|---|---|
| Accelerated networking on all data-plane NICs | ✅ | code | firewall and DC NICs |
| Vendor appliances ≥ 4 vCPUs (needed for accelerated networking on several NICs) | ✅ | validation | `nvaSize` |
| Horizontal scale-out: add zones to `nvaZones` (HA Ports spreads flows) | ✅ | – | `nvaZones` |
| CPU alert as the scaling signal | ✅ | code | `nvaCpuAlertThreshold` |
| SNAT exhaustion alert on the NAT Gateway | ✅ | code | `modules/monitoring/alerts.bicep` |
| Traffic Analytics for top talkers and capacity planning | ✅ | code | flow logs |
| Load testing of firewall throughput | ⛔ | – | Validate with `iperf3`/`ntttcp` across zones before production. |
