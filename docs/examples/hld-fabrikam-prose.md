# Fabrikam Financial Services – Azure platform high-level design

Version 1.2, 20 November 2026. Prepared by the Cloud Architecture Team and approved by the Architecture Review Board.

## Introduction

Fabrikam Financial Services is moving its core banking support systems and virtual desktops to Azure. This document describes the platform those systems will land on. Because Fabrikam is a financial entity, the platform must meet DORA and NIS2 in addition to the Azure Well-Architected Framework.

All Azure resources carry the naming prefix "fabrikam" and the environment code for production. The platform is owned by the cloud platform team (cloud-platform@fabrikam.example) and charged to cost centre FIN-4410. Besides the mandatory tags, every resource is tagged department=it-platform, criticality=high and data-classification=confidential.

## Regions and subscriptions

The primary region is West Europe (Amsterdam). Identity is also deployed to North Europe so that the directory survives the loss of a region.

The cloud office has issued five subscriptions: connectivity (2b7f6c1e-3a4d-4e8f-9b1a-0c2d3e4f5a60), identity (7c8d9e0f-1a2b-4c3d-8e4f-5a6b7c8d9e01), shared services (3d4e5f60-7a8b-4c9d-8e0f-1a2b3c4d5e02), production (4e5f6071-8b9c-4dae-9f10-2b3c4d5e6f03) and Azure Virtual Desktop (5f607182-9cad-4ebf-8021-3c4d5e6f7004).

## Networking

IP address management has allocated 10.60.0.0/16 to Azure (ticket NET-2291), and the platform plans its networks from that range. The design is hub and spoke: every spoke sends its traffic, including traffic to other spokes, through the firewall in the hub. Internet egress leaves through a NAT Gateway so that partners can allow-list a stable address. Network operations manage the firewalls from their on-premises jump hosts in 10.10.20.0/24.

There are four workload spokes. The shared services spoke (subnet snet-shared-app) sits in the shared services subscription. Core banking support runs in the prod spoke (subnet snet-prod-app) and the reporting databases in a separate data spoke (subnet snet-data), both in the production subscription. Virtual desktop session hosts use the avd spoke (subnet snet-avd-sessionhosts) in the Azure Virtual Desktop subscription.

Desktop users reach the core banking applications over HTTPS: the prod spoke allows TCP 443 from 10.60.3.0/24 with a rule named allow-https-from-avd at priority 300. The data spoke accepts SQL Server traffic (TCP 1433) from the prod spoke's range 10.60.2.0/24 only, with the rule allow-sql-from-prod, also at priority 300.

## Name resolution

The hub runs an Azure DNS Private Resolver that every spoke uses as its DNS server. Queries for the Active Directory domain corp.fabrikam.example go to the Azure domain controllers. The legacy zone fabrikam.local stays on the datacentre DNS servers 10.10.0.10 and 10.10.0.11, so the resolver forwards it there with a rule called legacy.

Private endpoints are resolved through central private DNS zones for Key Vault (privatelink.vaultcore.azure.net), Blob and File storage (privatelink.blob.core.windows.net, privatelink.file.core.windows.net), Azure SQL (privatelink.database.windows.net), Container Registry (privatelink.azurecr.io) and Azure Monitor (privatelink.monitor.azure.com, privatelink.oms.opinsights.azure.com, privatelink.ods.opinsights.azure.com, privatelink.agentsvc.azure-automation.net).

## Firewall

Following decision ADR-007, the hub firewall is Palo Alto Networks VM-Series, to match the on-premises estate and its Panorama management. Two firewalls run active/active behind the internal load balancer, one in Availability Zone 1 and one in Zone 2, on Standard_D8s_v5. Licences come from the existing enterprise agreement (bring your own licence), and the deployment may accept the Marketplace terms for the image.

## Identity

The domain controllers live in the dedicated identity subscription, three per region across all three Availability Zones, on Standard_D4s_v5 running Windows Server 2025 with Azure Hybrid Benefit. DORA requires that backups survive a regional outage, so the Recovery Services vaults are geo-redundant. Tier-0 administration happens only from the privileged access workstations in 10.10.50.0/24; the shared hub Bastion must not reach the domain controllers.

## Security and operations

Azure Bastion runs the Premium SKU so that sessions are recorded. Encryption at host is enabled on the firewalls, and every platform resource has a delete lock. Logs are kept for 365 days and VNet flow logs are enabled. Alerts go to noc@fabrikam.example and cloud-platform@fabrikam.example. The monthly platform budget is 25,000.

## Further requirements

Connectivity to the Amsterdam datacentre uses a 1 Gbps ExpressRoute circuit, with a site-to-site VPN with BGP as backup. Azure Policy must allow only West Europe and North Europe and deny public IP addresses on workload resources. Microsoft Defender for Cloud is enabled on every subscription, with Defender for Servers Plan 2, and Privileged Identity Management governs every role with write access to the platform subscriptions.
