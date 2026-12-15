---
name: landing-zone-design
description: Design, change, check or document an Azure landing zone (hub and spoke, firewall appliances, tier-0 identity) with the Landing Zone Designer tools. Use when the user mentions a landing zone, a high-level design (HLD) for Azure, a .bicepparam parameter file for main.bicep, WAF / NIS2 / DORA compliance of an Azure design, a what-if, or a design or as-built document.
---

# Landing zone design

The Landing Zone Designer's tools hold one working design and apply the same rules as the designer app. You
propose; the tools decide what's allowed. Every answer from a design tool ends with `next_step`: follow it.

## Pick the starting point

| The user has | Start with |
|---|---|
| Nothing yet | `new_design` (org prefix, environment, region), then `describe_options` |
| An HLD in the designer's template layout | `read_hld` |
| An HLD in any other layout (Word, PDF, Markdown, prose) | `hld_reading_guide`, read the document yourself, `record_hld_reading` |
| A landing zone in this repository | `list_environments`, then `open_design` |
| A request for documentation only | `open_design`, then `write_document` |

The HLD tools take a path inside the repository. If the user gives you a file elsewhere, ask them to copy it in.

## Reading an HLD

- Follow the rules from `hld_reading_guide` exactly. Quote the document verbatim for every decision. Record
  anything the settings can't express (ExpressRoute, VPN, Azure Policy, …) as a gap.
- Set confidence honestly. Low confidence is better than a guess.
- Before `apply_hld_reading`, show the user every decision with its quote, the conflicts, and the open
  requirements. Low-confidence decisions and conflicts need the user's explicit yes. Pass the ones they turn down
  in `reject`.
- Open requirements are reported, never built. Don't invent Bicep or settings for them. Tell the user they stay
  open and appear in the design document.

## Changing the design

- Use `update_design` with field names from `describe_options`. Lists (spokes, DNS rules, identity regions) are
  replaced whole: read the current list with `get_design` first.
- Read `refused`, `enforced` and `also_changed` in every answer and tell the user. A refusal means an enabled
  framework requires that setting. Explain the reason; don't try to work around it.
- Never make up subscription IDs, SSH public keys, owners, cost centres or email addresses. Ask the user. Never
  ask for, or put, passwords or private keys in the design.

## Checking

- `check_design` gives the input issues, the compliance score per framework, the required controls not met, and
  the monthly cost. Summarise them in plain words, required controls first.
- `compliance_report` and `cost_estimate` give the detail when the user wants it.

## Delivering

1. `write_parameter_file` writes `environments/<env>.bicepparam`. It's refused while anything is unfixed. If the
   file holds a different design, ask the user before calling again with `overwrite: true`.
2. `plan` runs a what-if with the user's own `az login`. It changes nothing in Azure but takes minutes. Summarise
   creates, modifies and deletes, and call out every delete.
3. `propose_pull_request` opens a pull request with the user's git and gh sign-in. Confirm the repository
   (OWNER/REPO) first.
4. `write_document` writes the design document (the as-built document after a deployment) with the diagram,
   compliance report and HLD traceability.

There is no deploy tool, on purpose. Deployment runs in the pipeline after the pull request is merged and an
approver signs it off on the GitHub environment. If the user asks you to deploy, explain this and offer to open
the pull request. Development and test environments can also be deployed by a person from the designer app
(`python gui/app.py`).

## If the tools are missing

The server runs from the user's checkout of the repository. If the tools don't appear or fail to start:
set the plugin's "Landing zone repository" setting (or the `LZ_REPO` environment variable) to the checkout, and
install the packages with `python -m pip install -r gui/requirements.txt`.
