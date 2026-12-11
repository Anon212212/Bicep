# Environments

| File | Template | Deployed by |
|---|---|---|
| `production.bicepparam` | `main.bicep` (the landing zone) | `.github/workflows/deploy.yml` deploys `environments/${LZ_ENVIRONMENT}.bicepparam` (default `production`) |
| `clients/*.bicepparam` | `modules/nva-firewall/main.bicep` (a client firewall) | `az deployment sub create` in the client's subscription |

The parameter files hold no secrets, so they're committed. Subscription IDs and the NVA SSH public key come from environment variables (`readEnvironmentVariable`), which the pipeline sets from repository variables. Generated passwords live in Key Vault: the landing zone reads them with `getSecret()` after `scripts/pre-deploy.sh` seeds them, and client files use `az.getSecret()`. Every change goes through a pull request (what-if) and an approved deployment.

A `<name>.design.json` next to a parameter file is written by the Landing Zone Designer. It holds what Azure doesn't keep (frameworks, spoke labels) and, for a design imported from an HLD, the HLD's decisions, so the pipeline's as-built document can trace the deployment to the HLD. It holds no secrets; commit it with the parameter file.

Add an environment by copying `production.bicepparam` to `<name>.bicepparam`. Set the `LZ_ENVIRONMENT` repository variable (or use a branch/fork per environment) and create a GitHub environment with the same name and required reviewers.

## Client firewall deployments

| File | Vendor | HA mode |
|---|---|---|
| `clients/client-a-sonicwall-single.bicepparam` | SonicWall NSv | single |
| `clients/client-b-pfsense-active-active.bicepparam` | pfSense Plus | active-active (internal + external Standard LB) |
| `clients/client-c-fortinet-active-standby.bicepparam` | FortiGate | active-standby (Azure SDN failover, managed identity) |

To onboard a new client and look up Marketplace SKUs, see [modules/nva-firewall/README.md](../modules/nva-firewall/README.md).
