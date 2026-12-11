# Identity (tier-0)

Domain controllers are **tier-0**: anyone who controls them controls the whole forest. They're deployed in a **dedicated identity subscription**, isolated from connectivity and workloads. They are **zone-redundant within each region and redundant across regions**.

## Layout

```
 Identity subscription (tier-0)                       Connectivity subscription
 ┌───────────────────────────────────────────────┐    ┌─────────────────────────┐
 │ rg-<org>-identity-mgmt-<env>-<region>         │    │  vnet-<org>-hub-...     │
 │   log-…-identity  (tier-0 workspace, 365 d)   │    │   NVA ILB 10.145.0.36   │
 │   kv…id…          (DC admin secrets, premium) │    │   Bastion               │
 │   dcr-…-dc        (AD/DNS/DFSR events + perf) │    └──────▲──────────▲───────┘
 │                                               │      peering    global peering
 │ primary – northeurope  10.145.4.0/24 ─────────┼───────┘             │
 │   vnet-…-identity-…-neu / snet-dc /27         │                    │
 │   DC01 zone 1  10.145.4.4                     │                    │
 │   DC02 zone 2  10.145.4.5                     │◄── identity mesh   │
 │   rsv-…-identity-…-neu  (ZRS, immutable)      │    peering         │
 │                                               │       │            │
 │ secondary – westeurope 10.146.4.0/24 ─────────┼───────┴────────────┘
 │   DC01 zone 1  10.146.4.4                     │
 │   DC02 zone 2  10.146.4.5                     │
 │   rsv-…-identity-…-weu  (ZRS, immutable)      │
 └───────────────────────────────────────────────┘
```

| Failure | What keeps working |
|---|---|
| One zone | The other DC(s) in the region; ZRS vault and disks in other zones |
| One region | The DCs and vault in the other region (separate VNet, separate vault) |
| Hub firewall | DC↔DC replication over the direct identity mesh peering |
| Accidental deletion | Delete locks on DCs, VNets, vaults, Key Vault and workspace; vault soft delete + immutability; Key Vault purge protection |
| Ransomware / bad change | Immutable backups, 30 daily / 12 weekly / 5 monthly recovery points |

Add regions or zones in `identityRegions` (`dcZones` per region). You need at least two regions, each with at least two zones. Validation enforces both and lists every violation before anything is deployed.

## Tier-0 controls

- **Own subscription**: validation rejects an `identitySubscriptionId` that equals the connectivity subscription. Grant RBAC on it to tier-0 admins only.
- **Own Log Analytics and Key Vault.** Lower-tier admins with access to the platform workspace can't read or change tier-0 logs or secrets.
- **Generated admin passwords**: `scripts/pre-deploy.sh` generates a 32-character password per DC, once, and stores it in the tier-0 Key Vault (premium, RBAC, purge protection). The templates read it with `getSecret()`, so nobody types it and no parameter file or pipeline variable holds it. Re-runs never rotate it.
- **AD DS ports open only to landing-zone CIDRs** (hub, spokes and identity networks), not the `VirtualNetwork` tag. With a `0.0.0.0/0` UDR, that tag also matches anything routed through the firewall.
- **RDP only from the hub Bastion subnet and `identityAdminSourceCidrs`.** Set `identityAllowHubBastion = false` once tier-0 admins use dedicated PAWs or a tier-0 Bastion.
- **Hardened VMs**: Trusted Launch, no public IPs, private subnets, platform patching (one DC at a time), and host caching **off** on the NTDS disk.
- **Logging**: the identity subscription's activity log goes to the tier-0 workspace, together with Key Vault audit logs, NSG, VNet and vault diagnostics, and VNet flow logs.
- **The tier-0 Key Vault firewall** stays open (RBAC still applies) until you set `identityKeyVaultAllowedIps`. Include the egress IP of whatever runs `pre-deploy.sh`.

## Backup (a Recovery Services vault per region)

- **ZoneRedundant** storage by default. Each region has its own vault, so losing a region never loses all backups. Set `identityBackupStorageMode = 'GeoRedundant'` for Cross Region Restore as well.
- **Enhanced (V2) policy**, required for Trusted Launch: daily at 22:00 UTC with 7 days of instant restore.
- **Retention stays within the 180-day AD tombstone lifetime.** Older system-state backups can't be restored into a live forest.
- **Immutability is `Unlocked`.** Lock it in the portal once retention is final. Locking is irreversible.
- Built-in Azure Monitor alerts for job failures and critical operations are on.

## Build → promote → cut over

The deployment builds the servers ready for promotion: a Custom Script extension initialises the `F:` data disk and installs the AD DS and DNS role binaries. Promotion is a deliberate, audited step that no template re-runs.

1. **Deploy** the landing zone. The output `identityDomainControllers` lists each DC with its NetBIOS name, IP and Key Vault secret name. Read the build password with:

   ```bash
   az keyvault secret show --vault-name <identityKeyVaultName> --name <keyVaultSecret> --query value -o tsv
   ```

2. **First DC (new forest)**: connect through Bastion, then run:

   ```powershell
   Install-ADDSForest -DomainName corp.contoso.com -DomainNetbiosName CORP `
     -DatabasePath F:\NTDS -LogPath F:\NTDS -SysvolPath F:\SYSVOL `
     -InstallDns -SafeModeAdministratorPassword (Read-Host -AsSecureString "DSRM")
   ```

   Store the DSRM password in the tier-0 Key Vault.

3. **The other DCs** (other zone, then the secondary region):

   ```powershell
   Install-ADDSDomainController -DomainName corp.contoso.com -InstallDns `
     -DatabasePath F:\NTDS -LogPath F:\NTDS -SysvolPath F:\SYSVOL `
     -SiteName <region-site> -Credential (Get-Credential) `
     -SafeModeAdministratorPassword (Read-Host -AsSecureString "DSRM")
   ```

4. **Sites and Services**: create one AD site per region with its identity subnet (`10.145.4.0/24`, `10.146.4.0/24`) and a site link between them. Map the spoke subnets to the primary site.

5. **DNS cutover**: set `identityDnsServers` to the output `identityDcIps` (local region first) and deploy again. Set `adDomainName` so the hub's DNS Private Resolver forwards the AD domain to the DCs: the spokes already use the resolver's inbound IP (`dnsResolverInboundIp` output) as their DNS server. On the DCs, set the DNS forwarder to the inbound IP so they resolve the private endpoint zones (`privatelink.*`) too.

6. **After promotion**:
   - Rotate the build admin password (it's now a domain account) and store the new value under the same secret name. `pre-deploy.sh` only creates missing secrets and never overwrites one.
   - Lock vault immutability.
   - Deploy **Defender for Identity** sensors.
   - Enable Defender for Servers on the identity subscription.

## Restore

- **Lost one DC**: remove its delete lock, delete the VM, and deploy again to rebuild it. Then promote it as an additional DC. Don't restore a DC from backup while healthy DCs remain.
- **Forest recovery**: restore one DC per domain from the vault (system state, authoritative restore per the [AD Forest Recovery guide](https://learn.microsoft.com/windows-server/identity/ad-ds/manage/forest-recovery-guide/ad-forest-recovery-guide)), then re-promote the others.

## Not covered here

- A dedicated tier-0 Bastion or PAW network (recommended once your tiering matures).
- Azure Policy on the identity subscription or management group (deny public IPs, require Trusted Launch, restrict RBAC).
- Entra Connect / Cloud Sync servers. They are tier-0 too and belong in this subscription.
