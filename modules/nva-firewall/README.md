# Third-party firewalls for client subscriptions

Deploy FortiGate, SonicWall NSv, Palo Alto VM-Series or Netgate pfSense Plus into a client's Azure subscription, in one of three HA patterns, from one codebase. The landing zone's hub uses the same vendor module.

```
modules/
├── nva-firewall/
│   ├── main.bicep          ← subscription scope: the only template a client deploys
│   └── network.bicep       ← layer 1: Azure plumbing per haMode
└── firewall/
    ├── appliance.bicep     ← layer 2: any vendor, same interface (also used by the hub)
    └── failover-identity.bicep
lib/
├── firewall.bicep          ← vendor profiles, NIC order, FortiOS / PAN-OS day-0 config
├── network.bicep           ← clientFirewallPlan(): subnets, VIPs, node IPs
└── validation.bicep        ← clientFirewallErrors()
environments/clients/
├── client-a-sonicwall-single.bicepparam
├── client-b-pfsense-active-active.bicepparam
└── client-c-fortinet-active-standby.bicepparam
```

| Layer | Responsibility |
|---|---|
| `network.bicep` | VNet, subnets (`untrust`, `trust`, `mgmt`, conditional `hasync`), NSGs, public IPs, management NAT Gateway, trust route table, availability set fallback, internal + external load balancers (active-active), diagnostics |
| `firewall/appliance.bicep` | NIC layout and order, VMs with the Marketplace `plan`, day-0 bootstrap, LB pool membership, floating VIPs, failover identity |
| `main.bicep` | Resource group, input validation, failover identity (active-standby), wires the layers together for the chosen `vendor` and `haMode` |

---

## How traffic is routed in each HA mode

The `/24` is split into `/27`s: untrust `.0`, trust `.32`, mgmt `.64`, hasync `.96`. Azure reserves `.0–.3` of each subnet, so `.4` is the first usable address. **Associate the `routeTableId` output with every protected subnet.**

### `single`: one firewall

```mermaid
flowchart LR
  spoke[Protected subnets<br/>UDR 0.0.0.0/0 → .36] --> trust
  subgraph FW[Firewall]
    trust[trust NIC .36] --- untrust[untrust NIC .4]
  end
  untrust --- pip((Public IP)) --- internet((Internet))
```

- One VM. The untrust NIC holds the public IP, used for ingress (the firewall DNATs) and egress (the firewall SNATs).
- The trust route table sends `0.0.0.0/0` to the firewall's **trust IP** (`.36`).

### `active-standby`: two firewalls, Azure API failover (no load balancer)

```mermaid
flowchart LR
  spoke[Protected subnets<br/>UDR 0.0.0.0/0 → trust VIP .36] --> vip
  subgraph A[fw01 – active, zone 1]
    vip[trust VIP .36<br/>+ trust .37] --- uvip[untrust VIP .4 + cluster PIP<br/>+ untrust .5]
  end
  subgraph B[fw02 – standby, zone 2]
    t2[trust .38] --- u2[untrust .6]
  end
  A <-. HA sync / heartbeat .-> B
  uvip --- internet((Internet))
```

- Two VMs in different zones, or in an availability set where the region has no zones (`zones = []`).
- **The floating addresses start on node `vipNodeIndex`** (fw01 by default). A secondary IP config `ipconfig-vip` holds the trust VIP (`.36`) on the trust NIC, and the untrust VIP (`.4`) plus the **cluster public IP** on the untrust NIC.
- **Spokes route to the trust VIP**, never to a node, so a failover changes no UDR.
- **On failover, the new active firewall moves `ipconfig-vip` and the cluster public IP onto its own NICs** through the Azure API. It authenticates with the cluster's **user-assigned managed identity**. That identity's custom role, scoped to the firewall resource group, allows only:
  - writes: `routeTables/routes/write`, `networkInterfaces/write`, `publicIPAddresses/write`;
  - joins, needed to move IP configs between NICs: `publicIPAddresses/join`, `subnets/join`, `networkSecurityGroups/join`;
  - the matching read actions.
- **Redeploying after a failover:** Bicep has no `ignore_changes`, so pass the live owner back in, or the deployment moves the VIP back:

  ```bash
  export VIP_NODE_INDEX=$(scripts/vip-owner.sh --resource-group rg-clientc-fw-prod --ip 10.130.0.36 --subscription <client-sub>)
  ```

  The example parameter file reads `VIP_NODE_INDEX`.
- **HA sync** runs over a dedicated `hasync` NIC and subnet (FortiGate `port3`, Palo Alto HA2 `ethernet1/3`, SonicWall `X2`).

### `active-active`: two or more firewalls behind Azure Standard Load Balancers

```mermaid
flowchart LR
  spoke[Protected subnets<br/>UDR 0.0.0.0/0 → ILB .36] --> ilb[Internal LB .36<br/>HA Ports, protocol All, port 0]
  ilb --> f1[fw01 trust .37] & f2[fw02 trust .38]
  internet((Internet)) --> elb[External LB<br/>public IP, floating IP rules] --> u1[fw01 untrust .5] & u2[fw02 untrust .6]
  u1 & u2 -. outbound rule SNAT .-> elb
```

- **Internal Standard LB**: frontend `.36` in trust, with an **HA Ports** rule (protocol `All`, port `0`). It carries east-west traffic and egress from the spokes, and the trust UDR points `0.0.0.0/0` at it.
- **External Standard LB**: one public IP. Each entry in `inboundRules` becomes an LB rule with floating IP, so each firewall sees the public IP as the destination and DNATs it. An **outbound rule** gives the firewalls SNAT for egress through the same public IP.
- **Symmetry**: HA Ports hashes both directions of a flow to the same firewall. For traffic that enters from the Internet, the firewalls should SNAT towards the inside. For pfSense, configure **outbound NAT on WAN** on every node.
- **Health probes** come from `168.63.129.16` on the vendor's probe port (FortiGate 8008, the others 443). Allow that source in the firewall policy on trust and untrust.

---

## Vendor matrix

| | FortiGate | SonicWall NSv | Palo Alto VM-Series | pfSense Plus |
|---|---|---|---|---|
| **NIC order** (first = primary) | `untrust` (port1), `trust` (port2), `hasync` (port3, A-S only), `mgmt` (port4, or port3 without HA) | `trust` (X0, management), `untrust` (X1), `hasync` (X2, A-S only) | `mgmt` (NIC0), `untrust` (ethernet1/1), `trust` (ethernet1/2), `hasync` (ethernet1/3, A-S only). `paloAltoMgmtInterfaceSwap` puts `untrust` first | `untrust` (hn0, WAN), `trust` (hn1, LAN) |
| **HA modes** | single · A-S (FGCP unicast + Azure SDN connector) · A-A | single · A-S (stateful HA over X2 + managed identity) · A-A | single · A-S (HA1/HA2 + managed identity) · A-A | single · A-A. **A-S is rejected**: CARP needs multicast |
| **Day-0** | MIME multipart `customData`: FortiOS CLI (interfaces, routes, probe responder, HA, SDN connector) and a licence part (`LICENSE-TOKEN:` FortiFlex token or `.lic`), one per instance | Optional `customData` | `paloAltoBootstrap` (storage account, file share, directory) → bootstrap `customData` | Optional `customData` |
| **Default admin** | `fgtadmin` | `nsvadmin` | `panadmin` | `pfsenseadmin` |
| **Publisher / offer** | `fortinet` / `fortinet_fortigate-vm_v5` | `sonicwall-inc` / `sonicwall-nsz-azure` | `paloaltonetworks` / `vmseries-flex` | `netgate` / `pfsense-plus-public-cloud-fw-vpn-router` |
| **Default SKUs** | byol `fortinet_fg-vm_g2` · payg `fortinet_fg-vm_payg_2023_g2` | byol `snwl-nsz-byol` · payg `snwl-nsz-payg` | `byol` · `bundle1` · `bundle2` · `bundle3` | `pfsense-plus-public-tac-lite` |

Every vendor gets:

- IP forwarding and accelerated networking on the `untrust` and `trust` NICs;
- a VM size of **4 or more vCPUs**, enforced (default `Standard_D4s_v5`);
- a VM `plan` that matches the image.

`admin`, `root` and `administrator` are rejected as admin names. Management sources can't be `0.0.0.0/0`.

> **Check the Marketplace names before the first deployment.** Publishers rename offers and SKUs, especially across new generations (SonicWall NSv and pfSense Plus in particular). Override them with `marketplacePublisher`, `marketplaceOffer` and `marketplaceSku`.

## Looking up current Marketplace images

```bash
az vm image list --publisher fortinet --offer fortinet_fortigate-vm_v5 --all -o table
```

```bash
az vm image list --publisher sonicwall-inc --all -o table
```

```bash
az vm image list --publisher paloaltonetworks --offer vmseries-flex --all -o table
```

```bash
az vm image list --publisher netgate --all -o table
```

Offers and SKUs available in a specific region:

```bash
az vm image list-offers --location northeurope --publisher netgate -o table
```

```bash
az vm image list-skus --location northeurope --publisher netgate --offer pfsense-plus-public-cloud-fw-vpn-router -o table
```

Accept the legal terms once per client subscription before the first deployment (the `plan` is the SKU):

```bash
az vm image terms accept --subscription <client-sub> --publisher fortinet --offer fortinet_fortigate-vm_v5 --plan fortinet_fg-vm_g2
```

The deployment's `marketplace` output shows the publisher, offer and plan it used.

---

## Onboarding a new client

1. **Copy the closest example:**

   ```bash
   cp environments/clients/client-c-fortinet-active-standby.bicepparam environments/clients/client-d-paloalto-active-active.bicepparam
   ```

2. **Edit it**: `clientName`, `location`, `addressSpace` (unique per client if you'll ever peer them), `vendor`, `haMode`, `vmSize`, `licenseType`, `mgmtSourceCidrs`, `inboundRules`, `logAnalyticsWorkspaceId` (the client's SIEM workspace), and any vendor settings:
   - **FortiGate:** `fortigateLicenseTokens`, `fortigateInternalCidrs`, `fortigateExtraConfig`.
   - **Palo Alto:** `paloAltoBootstrap`, `paloAltoBootstrapAccessKey`, `paloAltoMgmtInterfaceSwap`.
   - **SonicWall / pfSense:** `customData`.

3. **Store the secrets in a Key Vault** that has `enabledForTemplateDeployment`, and reference them with `az.getSecret()` in the parameter file: the admin password, FortiFlex tokens, the Palo Alto bootstrap key. Never commit them. Generate a password, for example:

   ```bash
   az keyvault secret set --vault-name kv-clients-secrets --name clientd-fw-admin --value "$(openssl rand -base64 24)"
   ```

4. **Look up the image** and accept its terms (previous section).

5. **Validate and preview:**

   ```bash
   az deployment sub what-if --subscription <client-sub> --location <region> \
     --template-file modules/nva-firewall/main.bicep \
     --parameters environments/clients/client-d-paloalto-active-active.bicepparam
   ```

6. **Deploy** with `az deployment sub create` and the same arguments.

7. **Route the spokes through the firewall:**
   - Set each protected subnet's route table to the `routeTableId` output, in the template that owns the subnet.
   - Peer the spoke VNets with the firewall VNet (`vnetId` output).

8. **Finish the vendor configuration:**
   - security policies and NAT;
   - allow LB probes from `168.63.129.16`;
   - for active-standby, confirm the HA cluster forms and test a failover: stop the active VM, then check that the VIP and cluster public IP moved.

## Security notes

- **Management**: reachable only from `mgmtSourceCidrs`. Management egress goes through a NAT Gateway by default, so management NICs have no public IPs unless `managementEgress = 'public_ip'`.
- **Private subnets**: no subnet has implicit default outbound access. Egress uses only the paths you chose: the firewall or cluster public IP, the external LB outbound rule, or the management NAT Gateway.
- **Failover permissions**: the custom role is scoped to the client's firewall resource group. The firewalls can't write spoke UDRs in other resource groups or subscriptions, and they don't need to, because those UDRs target the VIP.
- **Secrets** are `@secure()` parameters: they never appear in deployment history or outputs. The FortiGate tokens and Palo Alto bootstrap key do end up in VM custom data, so rotate the bootstrap key after the firewalls have bootstrapped.
- **customData can't change on an existing VM.** Day-0 changes after the first deployment are made in the firewall itself (or by rebuilding the VM).

## Tests

`tests/run.sh` covers the framework with no Azure access:

- `tests/cases/network.bicep`: subnets, VIPs and node IPs for every HA mode, the zone spread and the availability set fallback (no zones);
- `tests/cases/firewall.bicep`: NIC order per vendor and mode (including Palo Alto's interface swap), Marketplace SKUs, the management interface, the narrow failover role, and the FortiGate HA config;
- `tests/cases/client-validation.bicep`: pfSense active-standby, licence types, the 4-vCPU minimum, reserved admin names, Internet-open management and the address space size;
- `tests/guardrails.py`: NSGs, private subnets, Standard SKUs, `@secure()` secrets, diagnostics;
- the three example parameter files are built against the template.
