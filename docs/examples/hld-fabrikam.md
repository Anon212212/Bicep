# Fabrikam Azure Landing Zone – High-level design

## Document control

| Item | Value |
|---|---|
| Title | Fabrikam Azure Landing Zone high-level design |
| Version | 1.2 |
| Author | Cloud Architecture Team |
| Date | 2026-11-20 |
| Status | Approved by the Architecture Review Board |

## 1. Purpose and scope

Fabrikam Financial Services is moving its core banking support systems and virtual desktops to Azure. This document sets out the target platform: a hub-and-spoke landing zone in West Europe with a tier-0 identity estate in two regions. As a financial entity Fabrikam is in scope for DORA and NIS2, so both baselines apply on top of the Azure Well-Architected Framework.

Application landing zones (the workloads themselves) are out of scope and are described in their own designs.

## 2. Organisation

| Setting | Value | Notes |
|---|---|---|
| Organisation prefix | fabrikam | Used in every resource name |
| Environment | Production | |
| Primary region | Azure West Europe (Amsterdam) | Secondary region for identity: North Europe |
| Owner | cloud-platform@fabrikam.example | |
| Cost centre | FIN-4410 | |
| Additional tags | department=it-platform, criticality=high, data-classification=confidential | |
| Compliance frameworks | Well-Architected, NIS2, DORA | |

## 3. Subscriptions

Each landing zone gets its own subscription, provided by the Fabrikam cloud office.

| Setting | Value |
|---|---|
| Connectivity subscription | 2b7f6c1e-3a4d-4e8f-9b1a-0c2d3e4f5a60 |
| Identity subscription | 7c8d9e0f-1a2b-4c3d-8e4f-5a6b7c8d9e01 |
| Shared services subscription | 3d4e5f60-7a8b-4c9d-8e0f-1a2b3c4d5e02 |
| Production subscription | 4e5f6071-8b9c-4dae-9f10-2b3c4d5e6f03 |
| Azure Virtual Desktop subscription | 5f607182-9cad-4ebf-8021-3c4d5e6f7004 |

## 4. Network

Fabrikam's IP address management team has allocated 10.60.0.0/16 to Azure. All traffic between spokes, and all Internet egress, passes the hub firewall. Internet egress uses a NAT Gateway so the outbound address is stable for partner allow-lists.

| Setting | Value | Notes |
|---|---|---|
| Address range | 10.60.0.0/16 | Allocated by IPAM, ticket NET-2291 |
| NAT Gateway | Yes | |
| Firewall management sources | 10.10.20.0/24 | Network operations jump hosts on-premises |

### Workload spokes

| Spoke | Purpose | Subscription | Address space | Subnet |
|---|---|---|---|---|
| shared | Shared services | Shared services | | snet-shared-app |
| prod | Core banking support | Production | | snet-prod-app |
| avd | Virtual desktops | Azure Virtual Desktop | | snet-avd-sessionhosts |
| data | Reporting databases | Production | | snet-data |

### Spoke inbound rules

| Spoke | Rule | Priority | Source | Ports | Protocol |
|---|---|---|---|---|---|
| prod | allow-https-from-avd | 300 | 10.60.3.0/24 | 443 | TCP |
| data | allow-sql-from-prod | 300 | 10.60.2.0/24 | 1433 | TCP |

## 5. DNS

Azure workloads resolve names through the Azure DNS Private Resolver in the hub. Fabrikam's Active Directory domain is forwarded to the Azure domain controllers, and the legacy on-premises zone to the datacentre DNS servers.

| Setting | Value |
|---|---|
| DNS Private Resolver | Yes |
| Active Directory domain | corp.fabrikam.example |
| Private DNS zones | privatelink.vaultcore.azure.net, privatelink.blob.core.windows.net, privatelink.file.core.windows.net, privatelink.database.windows.net, privatelink.azurecr.io, privatelink.monitor.azure.com, privatelink.oms.opinsights.azure.com, privatelink.ods.opinsights.azure.com, privatelink.agentsvc.azure-automation.net |

### DNS forwarding rules

| Rule | Domain | DNS servers |
|---|---|---|
| legacy | fabrikam.local | 10.10.0.10, 10.10.0.11 |

## 6. Firewall

The Architecture Review Board selected Palo Alto Networks VM-Series (decision ADR-007) to match the on-premises firewall estate and its Panorama management. Two firewalls run active/active behind the internal load balancer, one per Availability Zone. Licences come from the existing enterprise agreement.

| Setting | Value |
|---|---|
| Firewall vendor | Palo Alto VM-Series |
| Firewall high availability | Active/active |
| Firewall licence | BYOL |
| Firewall VM size | Standard_D8s_v5 |
| Firewall zones | 1, 2 |
| Accept Marketplace terms | Yes |

## 7. Identity

Domain controllers run in a dedicated tier-0 subscription, with three domain controllers per region spread across all three zones. DORA requires that backups survive the loss of a region, so the vaults are geo-redundant.

| Setting | Value |
|---|---|
| Domain controller VM size | Standard_D4s_v5 |
| Domain controller OS | Windows Server 2025 |
| Azure Hybrid Benefit | Yes |
| Backup redundancy | Geo-redundant |
| Tier-0 access through the hub Bastion | No |
| Tier-0 admin sources | 10.10.50.0/24 |

### Identity regions

| Region | Azure region | Address space | DC zones |
|---|---|---|---|
| primary | West Europe | | 1, 2, 3 |
| secondary | North Europe | | 1, 2, 3 |

## 8. Security

| Setting | Value |
|---|---|
| Bastion SKU | Premium |
| Encryption at host | Yes |
| Delete locks | Yes |

## 9. Operations

| Setting | Value |
|---|---|
| Log retention (days) | 365 |
| VNet flow logs | Yes |
| Alert recipients | noc@fabrikam.example, cloud-platform@fabrikam.example |
| Monthly budget | 25,000 |

## 10. Other requirements

- Site-to-site VPN from the hub to the Amsterdam datacentre, with BGP, as a backup to ExpressRoute.
- ExpressRoute circuit (1 Gbps) to the Amsterdam datacentre.
- Azure Policy: allow only West Europe and North Europe, and deny public IP addresses on workload resources.
- Microsoft Defender for Cloud on every subscription, with Defender for Servers Plan 2.
- Privileged Identity Management for every role with write access in the platform subscriptions.
