# Landing Zone Designer: user guide

This guide walks through the Landing Zone Designer step by step, one use case at a time. Every screenshot was taken in demo mode, so you can follow along without an Azure subscription or a GitHub repository.

| If you want to… | Go to |
|---|---|
| Design a landing zone from scratch and deploy it to a test environment | [1. Design a new landing zone](#1-design-a-new-landing-zone) |
| Turn a high-level design (HLD) document into a deployable design | [2. Start from a high-level design](#2-start-from-a-high-level-design) |
| Change a landing zone that's already in Azure without surprises | [3. Change a deployed landing zone](#3-change-a-deployed-landing-zone) |
| Pick up a design someone saved earlier | [4. Open a saved design](#4-open-a-saved-design) |
| Produce the as-built document for an environment | [5. Document a deployment](#5-document-a-deployment) |
| Deploy to production with review and approval | [6. Deploy to production through the pipeline](#6-deploy-to-production-through-the-pipeline) |
| Have Claude or GitHub Copilot do the work in a conversation | [7. Work with an AI assistant](#7-work-with-an-ai-assistant) |

## Before you start

You need Python 3.10 or later. From the root of the repository, create a virtual environment and install the requirements:

```bash
python -m venv .venv
```

```bash
.venv/bin/pip install -r gui/requirements.txt
```

To try the designer without Azure or GitHub, start it in **demo mode**:

```bash
LZDESIGNER_DEMO=1 .venv/bin/python gui/app.py
```

Then open http://localhost:8080. Demo mode signs in to a fictional tenant and simulates `az`, `git` and `gh`: plans, deployments and pull requests look real, but nothing reaches Azure or GitHub.

For real work, start it without `LZDESIGNER_DEMO`. You'll also need:

- the Azure CLI, signed in with `az login`, to sign in from the designer, plan and deploy;
- the Bicep CLI (`az bicep install`) to open saved parameter files;
- the GitHub CLI, signed in with `gh auth login`, to open pull requests and run the pipeline.

The designer writes into the repository it runs from: parameter files go in `environments/`, and deployment records go in `docs/deployments/`.

## Find your way around

When the designer opens, it asks what you're working on. Each task comes with its own list of steps.

![The start screen: five tasks, each with its steps](images/guide/01-start.png)

Pick a task and a **step bar** appears under the header. It shows where you are, ticks off each step as you finish it, and **Next** takes you to the next step. **Change task** brings this screen back, and **Skip – show me everything** hides the step bar. Every tab and button stays available whichever task you pick: the steps are a guide, not a lock.

The rest of the screen is always the same:

- **Left: the tabs.** Basics, Network, Firewall, Resilience, Identity, Security, Operations and Compliance hold the design. Export writes, plans, deploys and documents it.
- **Right, top: the scores.** One score per compliance framework, and a red badge counting **input issues** (values that are missing or wrong) and **required controls** (settings an enabled framework insists on). **What needs attention** lists them all.
- **Right, middle: cost and pre-flight.** An estimated monthly cost, and checks against your tenant once you're signed in.
- **Right, bottom: the live architecture.** The diagram redraws as you change the design.

---

## 1. Design a new landing zone

**Use case:** you're building a new hub-and-spoke landing zone. You want to choose the options yourself, meet NIS2, and try the result in a test environment before production.

**Steps:** Basics → Network → Firewall → Resilience → Identity → Security → Operations → Compliance → Write → Plan → Deploy → Document.

### Step 1: Basics

Choose **Design a new landing zone**. The designer opens on **Basics**. Fill in:

- the organisation prefix and the environment (they go into every resource name);
- an owner and a cost centre (they become tags);
- the primary region (only regions with Availability Zones are offered);
- one subscription ID for each part of the landing zone: connectivity, identity (tier-0), shared services, production and Azure Virtual Desktop.

![Basics: organisation, region and subscriptions](images/guide/02-design-basics.png)

The step is ticked once you move on to another tab. Click **Next**.

### Step 2: Network

Set the address space for the hub and every spoke, and decide whether to deploy the DNS Private Resolver. The diagram on the right shows the address plan as you type. An overlap between ranges shows up as an input issue.

![The Network tab](images/guide/03-network.png)

### Step 3: Firewall

Choose the firewall vendor for the network virtual appliances (NVAs) in the hub, the high-availability mode, the licence and the VM size.

![The Firewall tab](images/guide/04-firewall.png)

### Steps 4 to 7: Resilience, Identity, Security and Operations

Work through the remaining tabs the same way:

- **Resilience:** availability zones, backup and the secondary region.
- **Identity:** the tier-0 domain controllers.
- **Security:** Bastion and the management VMs, and the **NVA SSH public key**. The parameter file can't be written without the key, so the designer lists it as an input issue until you paste it in.
- **Operations:** log retention, alerts and the on-call address for alerts.

![The Security tab](images/guide/05-security.png)

### Step 8: Compliance

Switch on the frameworks you need: **WAF** (Azure Well-Architected), **NIS2** and **DORA**. Switching on NIS2 or DORA applies the settings that framework requires and **locks** them (marked with a padlock on each tab), so they can't be turned off by mistake. Each framework gets its own score.

![Compliance with NIS2 switched on](images/guide/06-compliance-nis2.png)

If a framework needs something only you can provide, it shows up in **What needs attention**. In this example NIS2 needs an on-call email address for alerts (control OPS-10):

![What needs attention: one required control left](images/guide/07-attention.png)

Add the address under **Operations**, and the badge goes to **0 input issues · 0 required controls**.

> **Tip:** the controls under **Compliance** each list the framework articles they cover and the Bicep module that implements them. That's what goes into the compliance report.

### Step 9: Write the parameter file

Click **Next** to go to **Export**. Under **GitHub environment**, type the name of the environment you're deploying to, such as `test`. This also names the parameter file. Then click **Write environments/test.bicepparam**.

![Export: write, plan, deploy and document](images/guide/08-export.png)

**Write** stays disabled while there are input issues. The designer also writes `environments/test.design.json` next to it, which holds what the parameter file can't: the frameworks, spoke labels and HLD traceability.

### Step 10: Plan

Make sure **From here** is selected, then click **Plan**. The designer runs `scripts/pre-deploy.sh` (resource providers, Network Watcher, Marketplace terms, Key Vault secrets), then `az deployment sub what-if`. The result is summarised in the panel, and **Change plan** lists every resource.

![Plan done: 5 to create, 1 to modify, 0 to delete](images/guide/09-planned.png)

Everything that happens is recorded in the **Journal**, under `docs/deployments/test/<run>/`.

### Step 11: Deploy

Click **Deploy**. To confirm, type the name of the environment:

![Confirm the deployment by typing the environment name](images/guide/10-confirm-deploy.png)

The deployment runs with your `az login`. It can take an hour or more, because firewalls and gateways are slow to create. The journal records every resource as it finishes.

![Deployed, with each resource in the journal](images/guide/11-deployed.png)

### Step 12: Document

Click **As-built document**. The designer writes the as-built document in Markdown and Word into the run folder, along with the diagram, the compliance report, the parameter file and the journal.

![The as-built document](images/guide/12-as-built.png)

Commit the run folder so the record stays with the code. Every step is now ticked:

![All twelve steps done](images/guide/13-done.png)

> **Production goes through the pipeline.** Deploying *from here* is meant for dev and test. For production, see [use case 6](#6-deploy-to-production-through-the-pipeline).

---

## 2. Start from a high-level design

**Use case:** an architect has written a high-level design (HLD) in Word. You want the landing zone to match it, with proof of where each setting came from, and a clear list of what the HLD asks for that the templates don't build.

**Steps:** Import HLD → Review → Fix what's left → Write → Plan → Deploy → Document.

### Step 1: Import the HLD

Choose **Start from a high-level design**. The import dialog opens.

![The Import HLD dialog](images/guide/20-hld-dialog.png)

Upload the HLD as `.docx`, `.pdf`, `.md` or `.txt`. Then choose how to read it:

- **Template layout (offline).** For HLDs written from the designer's template. The reading is deterministic and nothing leaves your computer. Download the template from the links in the dialog (Markdown or Word). The example HLD is `docs/examples/hld-fabrikam.docx`.
- **Claude** or **GitHub Copilot.** For HLDs in any layout. These options appear only when the provider is installed and signed in: see the [designer's README](../gui/README.md) for setup.

### Step 2: Review what the HLD says

The designer lists every decision it found. Each one shows the value and the sentence it came from, so you can check it against the document. Clear the box next to any decision you don't want applied.

![Review: each decision with its quote, and what the templates don't build](images/guide/21-hld-review.png)

At the bottom, **Requirements the templates don't build** lists what the HLD asks for that this landing zone doesn't deploy: in this example, a site-to-site VPN, ExpressRoute, Azure Policy, Defender for Cloud and PIM. They're **reported, never generated as code**: the as-built document lists them, so they can't be forgotten.

Click **Apply 44 decisions**. If the HLD leaves something out that the design needs, the designer fills it in and tells you what it did:

![What the designer adjusted](images/guide/22-hld-adjusted.png)

### Step 3: Fix what's left

The design now matches the HLD. The step bar moves on to **Fix what's left**: work through **What needs attention** as in [use case 1](#step-8-compliance). An HLD rarely contains secrets such as the SSH key, so you'll usually need to add those yourself.

![The design after applying the HLD](images/guide/23-hld-applied.png)

### Step 4: Check the traceability

**Traceability**, in the *Designed from* card at the top of the Export tab, shows each decision in the HLD against what the design will deploy. If you change a setting after importing, it shows here as a deviation, and the as-built document records the same with the reason.

![HLD traceability](images/guide/24-hld-trace.png)

### Steps 5 to 8: Write, plan, deploy and document

These are the same as in [use case 1](#step-9-write-the-parameter-file). Click **Next** to go to Export:

![Next: write the parameter file](images/guide/25-hld-next.png)

The as-built document then includes the HLD's traceability and the list of requirements the templates don't build.

---

## 3. Change a deployed landing zone

**Use case:** a landing zone is already running in Azure. You need to change it, for example to upgrade Bastion, and you want to know exactly what the change will do to the live resources before you deploy.

**Steps:** Sign in → Import from Azure → Make changes → Review changes → Fix what's left → Write → Plan → Deploy → Document.

### Step 1: Sign in to Azure

Choose **Change a deployed landing zone**, then sign in. The designer uses your Azure CLI sign-in (`az login`). In demo mode, choose **Demo tenant**.

![Sign in to Azure](images/guide/30-signin.png)

### Step 2: Import the landing zone

Choose the connectivity subscription. The designer finds the landing zone deployments in its deployment history. Pick one and click **Load**.

![Import from Azure](images/guide/31-import.png)

The designer rebuilds the design from what was deployed. It tells you what it couldn't carry over, so nothing is lost by accident:

![Notes from the import](images/guide/32-import-notes.png)

In this example, one parameter was deployed with a value the designer doesn't manage, and the DNS Private Resolver didn't exist when the landing zone was deployed.

![The imported design](images/guide/33-imported.png)

### Step 3: Make your changes

Change what you need, on any tab. This example makes two changes: it upgrades the **Bastion SKU** to Premium (Security tab), and changes the **Org prefix** to `contoso2` (Basics tab).

### Step 4: Review the changes against Azure

**Changes against Azure** compares your design with what's deployed. Each change is marked:

- **Red: needs care.** Azure would reject the change, or it would replace running resources. Changing the org prefix renames every resource, so Azure would build a second landing zone next to the first.
- **Orange: to check.** Settings the designer doesn't manage, which would go back to their defaults.
- **Grey: in place.** Safe changes, such as the Bastion upgrade.

![Changes against Azure](images/guide/35-changes.png)

While a change needs care, **Deploy** from here is blocked. Undo the change, or deploy it through the pipeline, where it's reviewed in a pull request:

![Deploy is blocked while a change needs care](images/guide/34-deploy-blocked.png)

### Steps 5 to 9

Fix what's left, then write, plan, deploy and document as in [use case 1](#step-9-write-the-parameter-file). Check the plan carefully: it's the final word on what Azure will change.

---

## 4. Open a saved design

**Use case:** you, or a colleague, saved a design earlier, and you want to carry on with it.

**Steps:** Open → Fix what's left → Write → Plan → Deploy → Document.

Choose **Open a saved design**. The dialog lists every parameter file in `environments/`. A file with a design record (`.design.json`) opens with its frameworks, spoke labels and HLD traceability. A parameter file on its own opens with defaults for those. You can also upload a project file (`landingzone.json`, saved with **Export → Project file**).

![Open a saved design](images/guide/40-open.png)

Click **Open**. The designer reads the file (it needs the Bicep CLI for this) and moves on to **Fix what's left**. In this example, one input issue is left, listed under **What needs attention**.

![The design, opened](images/guide/41-opened.png)

Carry on from [step 9 of use case 1](#step-9-write-the-parameter-file).

---

## 5. Document a deployment

**Use case:** an auditor, or the operations team, needs the documentation for an environment: what was deployed, how it maps to NIS2 or DORA, and how it traces back to the HLD.

**Steps:** Choose the environment → Plan (optional) → Document.

1. Choose **Document a deployment**, and open the environment's parameter file as in [use case 4](#4-open-a-saved-design).
2. Optionally, click **Plan**. The document then records what a deployment would change today, which shows whether Azure still matches the design.
3. Click **As-built document**.

![The as-built document](images/guide/12-as-built.png)

You get `as-built.md` and `as-built.docx`. They contain:

- the design, setting by setting;
- the live architecture diagram;
- the compliance report, control by control, with the framework articles and the Bicep that implements each control;
- the cost estimate;
- the HLD traceability, with the reason for every deviation, and the requirements the templates don't build;
- the plan and the deployment journal, when there are any.

Without a deployment, the same document is a **design document**, so you can send it for review before anything is built. The pipeline writes the same document after each production deployment (see [use case 6](#6-deploy-to-production-through-the-pipeline)).

---

## 6. Deploy to production through the pipeline

**Use case:** production changes need review and approval. Nobody deploys to production from their laptop.

On the **Export** tab, choose **Through the pipeline**, and set the GitHub environment to `production`.

![Through the pipeline](images/guide/60-pipeline.png)

1. **Write** the parameter file.
2. **Propose pull request.** The designer commits the parameter file and the design record on a new branch and opens a pull request (with your `git` and `gh` sign-ins). `deploy.yml` runs the what-if on the pull request with a read-only identity, so reviewers see what will change (set the `AZURE_PLAN_CLIENT_ID` repository variable to turn this on).
3. Review and merge the pull request.
4. **Run pipeline.** This starts `deploy.yml` on `main` and follows it. The deployment waits for the `production` environment's approval in GitHub.
5. Once the deployment has run, the pipeline writes the as-built document and publishes it as the `deploy-as-built-<sha>` artifact.

Set the GitHub repository on the Export tab first (the panel reminds you). Who can approve a deployment is set in the repository's settings, under **Environments → production → Required reviewers**.

---

## 7. Work with an AI assistant

**Use case:** you'd rather describe what you want in a conversation, for example *"Turn this HLD into a landing zone, tell me what doesn't meet NIS2, and open a PR"*, and let an assistant do the clicking.

The designer's engine is also an **MCP server**, so Claude (in Claude Cowork or Claude Code), GitHub Copilot in VS Code or any other MCP client can use it. It follows the same rules as the app: required controls stay on, only clean designs are written, and every step goes into the same journal.

> This section has no screenshots: the conversation happens in your assistant, not in the designer. The example below follows a real run of the server in demo mode.

### Set it up

**Claude Code**, from the repository:

```bash
claude --plugin-dir plugin/landing-zone-designer
```

Or install the plugin from this repository's marketplace, inside Claude Code:

```
/plugin install landing-zone-designer --marketplace Anon212212/Bicep
```

**Claude Cowork:** install the plugin in the Claude desktop app, and set the **repository** option to your checkout. The server runs on your computer with your sign-ins, so use Cowork on the desktop.

**GitHub Copilot in VS Code:** open the repository. `.vscode/mcp.json` starts the server for Copilot's agent mode.

In every case the server needs the same Python packages as the app, plus `mcp` (it's in `gui/requirements.txt`). For a dry run, set `LZDESIGNER_DEMO=1` before starting your assistant. More detail is in the [plugin's README](../plugin/landing-zone-designer/README.md).

### Example: from an HLD to a pull request

The plugin adds two commands: `/landing-zone-designer:from-hld` and `/landing-zone-designer:review`. You can also just ask:

> **You:** Here's docs/examples/hld-fabrikam.docx. Turn it into a landing zone for production and open a pull request.

The assistant:

1. **Reads the HLD** with `read_hld`, and shows you the decisions with their quotes and the requirements the templates don't build. It applies them with `apply_hld_reading` once you agree. For an HLD that isn't in the template layout, the assistant reads it itself (`hld_reading_guide`, then `record_hld_reading`). The designer checks its answer the same way as its own reading.
2. **Checks the design** with `check_design`. It tells you what's left, for example: *"The NVA SSH public key is missing. Paste the key, or tell me where it is."*
3. **Makes your changes** with `update_design`. If you ask for something an enabled framework forbids, the change is **refused** and the assistant tells you why.
4. **Writes the parameter file** with `write_parameter_file`. If a file with a different design is already there, it's refused until you say it may be overwritten.
5. **Plans** with `plan`, using your `az login`: *"5 to create, 1 to modify, 0 to delete."*
6. **Opens the pull request** with `propose_pull_request`, using your `git` and `gh`, and gives you the link.
7. **Writes the design document** with `write_document`, in the same run folder as everything else.

Then it stops. **There is no deploy tool:** deployment goes through the pipeline and its approval ([use case 6](#6-deploy-to-production-through-the-pipeline)), or a person deploys dev and test from the app.

### Other things to ask

- *"Review production against DORA and tell me what it would cost to fix."* (`compliance_report`, `cost_estimate`)
- *"What would it cost to switch the firewalls to the next VM size up?"*
- *"Which environments are in this repository, and are their parameter files up to date?"* (`list_environments`, `check_design`)

> **Microsoft 365 Copilot Cowork** needs MCP servers hosted over HTTPS with sign-in. That isn't built yet: today the server runs on your own computer.

---

## Troubleshooting

| What you see | What to do |
|---|---|
| **Write** is greyed out | Open **What needs attention** and clear the input issues. |
| A setting can't be changed and has a padlock | An enabled framework requires it. Switch the framework off under **Compliance** if it really doesn't apply. |
| **Deploy** says changes against Azure need care | Undo the changes marked red, or deploy through the pipeline. See [use case 3](#step-4-review-the-changes-against-azure). |
| **Open** fails to read a parameter file | Install the Bicep CLI: `az bicep install`. |
| Claude or Copilot isn't offered in the HLD import | Install and sign in to that provider: see the [designer's README](../gui/README.md). |
| The assistant can't find the designer | Point it at the repository: the plugin's **repository** option, or `LZ_REPO`. |
