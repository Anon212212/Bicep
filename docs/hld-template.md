# <Landing zone name> – High-level design

<!-- Fill in the Value column. Leave a row empty (or TBC) to use the designer's default. Rows you don't need can be deleted. Don't rename the labels in the first column: the Landing Zone Designer reads them (Import HLD). Free-form documents work too, with AI extraction. -->

## Document control

| Item | Value |
|---|---|
| Title | <Landing zone name> high-level design |
| Version | 0.1 |
| Author | <name> |
| Date | <YYYY-MM-DD> |
| Status | Draft |

## 1. Organisation

Who owns the landing zone and where it runs. Compliance frameworks switch on the designer's NIS2 and DORA baselines.

| Setting | Value | Notes |
|---|---|---|
| Organisation prefix | contoso | 2–15 lowercase letters/digits |
| Environment | prod | prod, nonprod, uat, test, dev or sandbox |
| Primary region | North Europe |  |
| Owner | platform-team@contoso.com |  |
| Cost centre | CC-1234 |  |
| Additional tags | department=it, criticality=high |  |
| Compliance frameworks | WAF, NIS2, DORA | WAF always applies; add NIS2 and/or DORA |

## 2. Subscriptions

One subscription per landing zone. Connectivity and identity must differ.

| Setting | Value | Notes |
|---|---|---|
| Connectivity subscription | 00000000-0000-0000-0000-000000000000 |  |
| Identity subscription | 11111111-1111-1111-1111-111111111111 |  |
| Shared services subscription | 44444444-4444-4444-4444-444444444444 |  |
| Production subscription | 55555555-5555-5555-5555-555555555555 |  |
| Azure Virtual Desktop subscription | 66666666-6666-6666-6666-666666666666 |  |

## 3. Network

Give one /16 Address range and the designer plans every address space, or state each one.

| Setting | Value | Notes |
|---|---|---|
| Address range | 10.145.0.0/16 | a /16: every address space is planned from it |
| Hub address space | 10.145.0.0/24 |  |
| NAT Gateway | Yes |  |
| Firewall management sources | 10.10.0.0/16 |  |

### Workload spokes

| Spoke | Purpose | Subscription | Address space | Subnet |
|---|---|---|---|---|
| shared | Shared services | Shared services | 10.145.1.0/24 | snet-shared-app |
| prod | Production | Production | 10.145.2.0/24 | snet-prod-app |

### Spoke inbound rules

| Spoke | Rule | Priority | Source | Ports | Protocol |
|---|---|---|---|---|---|
| prod | allow-https-from-shared | 300 | 10.145.1.0/24 | 443 | Tcp |

## 4. DNS

The DNS Private Resolver answers every spoke and forwards the AD domain to the domain controllers.

| Setting | Value | Notes |
|---|---|---|
| DNS Private Resolver | Yes |  |
| Active Directory domain | corp.contoso.com |  |
| Private DNS zones | privatelink.vaultcore.azure.net, privatelink.blob.core.windows.net |  |

### DNS forwarding rules

| Rule | Domain | Dns servers |
|---|---|---|
| onprem | corp.example.com | 192.168.10.4, 192.168.10.5 |

## 5. Firewall

The hub firewall every spoke routes through.

| Setting | Value | Notes |
|---|---|---|
| Firewall vendor | Palo Alto VM-Series | built-in Linux router, FortiGate, Palo Alto VM-Series, SonicWall NSv or pfSense Plus |
| Firewall high availability | Active/active | active/active, active/standby or single |
| Firewall licence | BYOL |  |
| Firewall VM size | Standard_D4s_v5 |  |
| Firewall zones | 1, 2 |  |
| Accept Marketplace terms | Yes |  |
| Firewall admin username | nvaadmin |  |
| Firewall CPU alert (%) | 75 |  |

## 6. Identity

Tier-0 domain controllers in their own subscription, in two or more regions.

| Setting | Value | Notes |
|---|---|---|
| Domain controller VM size | Standard_D2s_v5 |  |
| Domain controller OS | Windows Server 2025 |  |
| Domain controller admin username | dcadmin |  |
| Domain controller data disk (GB) | 64 |  |
| Azure Hybrid Benefit | No |  |
| Backup redundancy | Geo-redundant | zone-redundant or geo-redundant |
| Tier-0 admin sources | 10.10.50.0/24 |  |
| Tier-0 access through the hub Bastion | Yes |  |
| Identity DNS servers | 10.145.4.4, 10.145.4.5 |  |
| Tier-0 Key Vault allowed IPs | 203.0.113.10 |  |

### Identity regions

| Region | Azure region | Address space | Dc zones |
|---|---|---|---|
| primary | North Europe | 10.145.4.0/24 | 1, 2 |
| secondary | West Europe | 10.146.4.0/24 | 1, 2 |

## 7. Security

| Setting | Value | Notes |
|---|---|---|
| Bastion SKU | Standard |  |
| DDoS protection plan |  | resource ID of an existing plan, or empty |
| Encryption at host | No |  |
| Delete locks | Yes |  |

## 8. Operations

| Setting | Value | Notes |
|---|---|---|
| Log retention (days) | 365 |  |
| Log daily cap (GB) | -1 | -1 = no cap |
| VNet flow logs | Yes |  |
| Flow log retention (days) | 30 |  |
| Alert recipients | noc@contoso.com |  |
| Monthly budget | 10000 | 0 = no budget |
| Budget start | 2027-01-01 |  |

## 9. Other requirements

List anything else the landing zone must provide, one bullet each. The designer reports these as gaps to plan separately (for example hybrid connectivity, Azure Policy, Defender for Cloud).

- <requirement>
