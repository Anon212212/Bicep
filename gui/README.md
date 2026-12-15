# Landing Zone Designer

![Landing Zone Designer: settings on the left, framework scores and the live architecture on the right](../docs/images/designer-overview.png)

A simple front end for this Bicep landing zone. It is ported from the [Terraform repo's designer](https://github.com/Anon212212/LandingZones/tree/main/gui) and opens its project files. Users pick options from dropdowns, switches and presets. As they do, the designer:

- **draws the architecture live**: NVAs, DCs, regions, zones and IPs follow the choices,
- **plans central DNS**: a DNS Private Resolver in the hub, AD and conditional forwarding rules, and the private endpoint zones (compliance control SEC-19),
- **validates every input** with the same rules as `lib/validation.bicep` (plus overlap and region checks), and the integration tests prove the two agree,
- **enforces the compliance baseline** for the frameworks you switch on (WAF always, plus NIS2 and DORA), locking the settings they require,
- **writes `environments/<env>.bicepparam`** for `main.bicep`, and exports the diagram (editable draw.io), a compliance report and a re-openable project file,
- **lets you pick the hub firewall** (built-in Linux, FortiGate, Palo Alto VM-Series, SonicWall NSv or pfSense Plus), its HA mode and licence from dropdowns,
- **lets you add workload spokes** with their own NSG rules,
- **estimates the monthly cost in euro** as you choose (bundled EUR baseline, or live prices from the Azure Retail Prices API),
- **signs in to Azure (optional)** to pick subscriptions and run **pre-flight checks** against your tenant,
- **imports a landing zone that's already deployed** and shows what your changes would do to it before you deploy (brownfield),
- **imports a high-level design document** (Word, PDF, Markdown) and turns it into the design, with every setting traced to the sentence it came from,
- **plans and deploys** from the designer (dev and test) or **through the pipeline** (production), and **documents the deployment as it goes**: a journal of every step and an as-built document in Markdown and Word,
- **prepares the deployment pipeline**: the bootstrap command and the repository variables for the approval-gated GitHub Actions workflow.

The complexity stays in the Bicep templates and the rules engine. The front end only asks for decisions.

For a step-by-step walkthrough with screenshots and use cases, see the **[user guide](../docs/user-guide.md)**.

## Run it

Create a virtual environment and install the requirements:

```bash
python -m venv .venv
```

```bash
.venv/bin/pip install -r gui/requirements.txt
```

Then start the app. It opens http://localhost:8080:

```bash
.venv/bin/python gui/app.py
```

To try sign-in and pre-flight without Azure access, start it with a fictional demo tenant:

```bash
LZDESIGNER_DEMO=1 .venv/bin/python gui/app.py
```

For a desktop window instead of a browser tab, install `pywebview` and run with `--native`:

```bash
.venv/bin/python gui/app.py --native
```

## Start: choose a task

The designer does several jobs, so it starts by asking what you're working on. Pick a task and a step bar under the header walks you through it: each step shows a tick once it's done, **Next** takes you to the tab or dialog for the current step, and **Change task** (or **Tasks** in the header) brings the list back. Every tab stays available whichever task you pick, and **Skip – show me everything** hides the bar.

![Start screen: choose a task](../docs/images/designer-tasks.png)

| Task | Steps |
|---|---|
| Design a new landing zone | Basics → Network → Firewall → Resilience → Identity → Security → Operations → Compliance → Write → Plan → Deploy → Document |
| Start from a high-level design | Import HLD → Review → Fix what's left → Write → Plan → Deploy → Document |
| Change a deployed landing zone | Sign in → Import from Azure → Make changes → Review changes → Fix what's left → Write → Plan → Deploy → Document |
| Open a saved design | Open (a parameter file in `environments/`, or `landingzone.json`) → Fix what's left → Write → Plan → Deploy → Document |
| Document a deployment | Choose the environment → Plan (optional) → Document |

Progress is judged from the design itself, not from clicks: *Fix what's left* is done when there are no input issues and no unmet required controls, *Plan* when a what-if succeeded or a pull request was opened, and so on. Opening a parameter file from `environments/` needs the Bicep CLI on `PATH`.

To skip the question, link straight to a task with `?task=`: `design`, `hld`, `brownfield`, `open` or `document`, for example http://localhost:8080/?task=hld. Use `?task=none` for the designer without the wizard.

## Workflow

1. **Basics**: org prefix, environment, owner and cost centre (mandatory tags), primary region, and the five subscriptions: connectivity, identity, shared services, production and AVD.
2. **Network**: one base `/16`. Every address space is planned for you (or switch to manual). Add, rename or remove **spokes**, choose each spoke's **subscription** (connectivity, shared services, production or AVD), and give each one NSG rules. Choose NAT Gateway egress. Under **DNS**, keep the DNS Private Resolver (the hint shows the inbound IP every spoke will use), enter the AD domain to forward to the DCs, add conditional forwarding rules, and pick the private endpoint zones.
3. **Firewall**: choose the hub firewall vendor, its **high availability** mode (active/active behind the internal load balancer, active/standby with Azure API failover, or single), the **licence** (BYOL or Marketplace PAYG), a VM size (≥ 4 vCPUs for vendors), and whether `scripts/pre-deploy.sh` accepts the Marketplace terms. The panel below explains routing, NIC layout, management and licensing for your choice.
4. **Resilience**: Standard / High / Maximum, or fine-tune zones, NVA size and delete locks.
5. **Identity**: identity regions and DC zones, DC size and image, backup redundancy, tier-0 access and Key Vault firewall.
6. **Security**: NVA SSH key, Bastion SKU, encryption at host, DDoS plan.
7. **Operations**: alert recipients, log retention, flow logs, budget and its start month, CPU scaling signal.
8. **Compliance**: switch on NIS2 and/or DORA and review every control and its references.
9. **Export**: name the GitHub environment, then **Plan, deploy and document** (below), or download the parameter file, the draw.io diagram, the compliance report and the project file. The commands to deploy by hand and the `scripts/bootstrap.sh` command for the pipeline are shown too.

Alongside the diagram:

- **Estimated monthly cost** breaks the total down by category and separates fixed from usage-based charges. Expand it for the line items and the usage assumptions. It shows euro by default. Press ⟳ to load live VM prices from `prices.azure.com` (EUR, or switch to USD or GBP). Offline, it shows the bundled EUR baseline.
- **Pre-flight checks** (after *Sign in to Azure*) use your Azure CLI session, a browser sign-in or a device code. Only Reader-level calls are made, and the designer stores no tokens. The checks are:
  - all five subscriptions exist and are enabled,
  - you hold deploy permissions (Owner, or Contributor + User Access Administrator),
  - no **overlap with existing VNets**,
  - a Network Watcher exists per region,
  - EncryptionAtHost is registered,
  - each VM size is available in the chosen zones,
  - there's enough **vCPU quota**.

  Click a result to jump to the tab that fixes it.

## Brownfield: start from what's in Azure

After *Sign in to Azure*, **Import from Azure** (pre-flight panel) lists the landing zone deployments on the connectivity subscription. Azure keeps the parameters of every `az deployment sub create`, so the designer rebuilds the design from them exactly. Nothing is guessed from resources. Your frameworks, GitHub settings and spoke labels are kept, because Azure doesn't store them. The designer lists anything it can't carry over, such as a parameter it doesn't manage.

The Export tab then shows **Changes against Azure**: what deploying the current design would change, before you write the parameter file.

- **Red**: Azure rejects the change, or it replaces running resources. For example, a different firewall vendor or licence (new image on an existing VM), a VM moving zone, a different admin username or SSH key, a re-addressed VNet or renamed subnet, a backup vault's redundancy (DORA asks for geo-redundant), a smaller disk, a Bastion downgrade, or a new prefix, environment or region (a second landing zone next to the first).
- **Amber**: needs a plan. VMs resized (restart), the egress IP changing, a spoke or region removed (deployments are incremental, so it stays in Azure), or a setting the designer doesn't manage going back to its default.
- **Grey**: applied in place.

Under it, **Networks in Azure** compares the design's VNets with the tenant's, found with one Azure Resource Graph query. Each VNet is shown as matching, not deployed yet, or different (address space or subscription). It also lists VNets an earlier design left behind, such as a spoke removed from the parameters.

For a new landing zone in a busy tenant, **Find free address space** (Network tab) picks the first /16 whose whole plan, every identity region included, overlaps no VNet you can see.

![Changes against Azure: a firewall vendor change marked red, an unmanaged setting, and a spoke VNet left behind by an earlier design](../docs/images/designer-brownfield.png)

A deployment made before the DNS Private Resolver existed imports with the resolver off and no private DNS zones, so nothing changes until you switch it on (an amber change appears if you turn it off on a landing zone that has it).

Everything is read-only: deployment history, Resource Graph and the pre-flight calls need Reader on the subscriptions.

The header shows a score per framework and a **Ready to export** state once there are no input issues and no unmet required controls. *What needs attention* jumps to the tab to fix.

## From a high-level design

**Import HLD** (header) reads a high-level design document and turns it into the design. Nothing is deployed.

1. Upload the HLD: `.docx`, `.pdf`, `.md` or `.txt`.
2. Choose how to read it:
   - **Template layout (offline).** For HLDs written with the template: [docs/hld-template.md](../docs/hld-template.md) or [the Word version](../docs/hld-template.docx). It's a normal HLD with a settings table per section. The reader also accepts "Label: value" lines and Word tables, so a document close to the template usually works. The fictional [Fabrikam HLD](../docs/examples/hld-fabrikam.md) ([Word](../docs/examples/hld-fabrikam.docx)) shows a complete one.
   - **Free-form, read by Claude or GitHub Copilot.** For HLDs in any layout. The designer sends the document to the model, which returns the decisions it states, each with a verbatim quote and a confidence. Both get the same instructions and JSON schema, and their answers go through the same checks and review. Each is offered only when it's installed and signed in:

     | | Claude | GitHub Copilot |
     |---|---|---|
     | Install | `pip install anthropic` | `pip install microsoft-copilot-sdk` (fetches the Copilot runtime from GitHub Releases on first use, checksum-verified) |
     | Sign in | `ant auth login`, or `ANTHROPIC_API_KEY` | A GitHub account with a **Copilot licence**: `COPILOT_GITHUB_TOKEN`, `GH_TOKEN` or `GITHUB_TOKEN`, or else the GitHub CLI's sign-in (`gh auth login`) |
     | Model | Claude Opus 5.5 | Your organisation's default Copilot model, or `LZDESIGNER_COPILOT_MODEL` |
     | Cost | Billed to your Claude account | Counted against your Copilot plan |
     | Documents | PDF sent as is; Word as text | Sent as text (Word as Markdown; PDF text extracted locally, so scanned PDFs are refused) |

     The Copilot session is locked down: Copilot is normally an agent that runs commands and edits files, but here it gets no tools, no sub-agents, no repository instructions or MCP servers, and an empty temporary working directory. It can only read the document and answer. Its state lives in the designer's cache folder (`~/.cache/lzdesigner/copilot`), and the session is deleted once the answer is in.

     The document leaves your machine either way, so use these only where your organisation allows that for the document. `LZDESIGNER_AI=0` turns both off.
3. **Review.** Every setting is listed with its value and the sentence it came from. Low-confidence readings start unticked. Untick anything you don't accept. **Conflicts** (the HLD states two values) use the first one. Requirements the templates don't build, such as ExpressRoute or Azure Policy, are listed as **open requirements**. They're reported, never generated as code.
4. **Apply.** The design is rebuilt from the accepted decisions. The designer tells you what it adjusted: addresses it had to plan, firewall settings that suit the vendor, and settings the compliance baseline overrides.

The Export tab then shows where the design came from, and **Traceability** compares each HLD decision with the design: *as designed*, *changed* (you changed it afterwards) or *not applied* (rejected in the review). The HLD travels with the design: it's saved in the project file and in `environments/<env>.design.json`, so the pipeline's as-built document traces to it too.

![Import a high-level design: each setting with the sentence it came from, and the requirements the templates don't build](../docs/images/designer-hld-import.png)

Use the template when you can. The template reader is deterministic and offline. `gui/tools/hld_eval.py` measures how close a model gets on the prose version of the Fabrikam HLD: `--provider claude` or `--provider copilot` (it needs that provider's sign-in).

## Plan, deploy and document

The Export tab's **Plan, deploy and document** panel runs the deployment and writes its record. Each run gets a folder, `docs/deployments/<env>/<run>/`, that collects:

- `journal.jsonl`: every step with a timestamp: the HLD import, writing the parameter file (with its SHA-256), the plan, each resource as it finishes, the outcome,
- `what-if.json`, `operations.json` and `outputs.json`,
- the **as-built document**, `as-built.md` and `as-built.docx`, with the diagram, compliance report, parameter file and project file.

**From here** (dev and test) uses your `az login`:

1. **Write** `environments/<env>.bicepparam` and its `.design.json`.
2. **Plan**: `scripts/pre-deploy.sh --read-only`, then `az deployment sub what-if`. The change plan is listed by resource.
3. **Deploy**: only after a plan of the same file, and once you type the environment name. It's blocked while *Changes against Azure* has red changes. `pre-deploy.sh` prepares the subscriptions, then the deployment is followed resource by resource, nested modules included, in the log and the journal.
4. The **as-built document** is written when the deployment finishes. **As-built document** writes it at any time: before a deployment it's the design document.

**Through the pipeline** (production):

1. **Propose pull request** commits the parameter file and `.design.json` to a new branch off `main` and opens a pull request (the what-if runs on it). Your working tree isn't touched. It needs `git` and `gh` signed in, and the GitHub repository set below.
2. After the merge, **Run pipeline** starts `deploy.yml` on `main` and follows it. The deployment waits for the environment's approval. The pipeline writes the as-built document itself and publishes it as the `deploy-as-built-<sha>` artifact.

The as-built document covers document control, a summary, **traceability to the HLD** (each decision against what's deployed), **deviations** with their reason (rejected in the review, a compliance baseline override, or changed in the designer), open HLD requirements, the architecture, address plan, configuration, compliance, cost, the change plan, the deployment record and outputs, and operating notes.

![Plan, deploy and document: the parameter file, plan and deployment state, the change plan, the run's journal and the live log](../docs/images/designer-deploy.png)

With `LZDESIGNER_DEMO=1`, the panel runs against a simulated `az`, `git` and `gh`: nothing reaches Azure or GitHub.

## Work with an AI assistant (MCP)

The designer's engine is also an MCP server, so an AI assistant can do the same work in a conversation: Claude in Cowork or Claude Code, GitHub Copilot in VS Code, or any other MCP client. It's packaged as a plugin in [`plugin/landing-zone-designer`](../plugin/landing-zone-designer/README.md) (install and setup are there), with a skill that tells the assistant how to do the job. In VS Code, `.vscode/mcp.json` starts the same server for Copilot's agent mode.

You might say: *"Here's docs/examples/hld-fabrikam.md. Turn it into a landing zone, tell me what doesn't meet NIS2, and open a PR."* The assistant then:

| Step | Tools |
|---|---|
| Start | `new_design`, `open_design`, `list_environments`, `describe_options` |
| Read an HLD | `read_hld` for the template layout. For any other layout, the assistant reads it itself (`hld_reading_guide`, then `record_hld_reading`) and you review every decision with its quote before `apply_hld_reading` |
| Change and check | `update_design`, `check_design`, `compliance_report`, `cost_estimate`, `get_design` |
| Deliver | `write_parameter_file`, `plan` (your `az login`), `propose_pull_request` (your git / gh), `write_document` |

The assistant proposes; the designer's rules decide, as in the app:

- **Required controls stay on.** Every change goes through the compliance baseline. If an enabled framework requires a setting, the change is refused and the reason is returned to the assistant.
- **Only clean designs are written.** The parameter file isn't written while there are input issues or unmet required controls, and an existing file with a different design isn't overwritten until you agree.
- **The HLD reading is checked.** An HLD the assistant reads goes through the same interpretation and checks as the designer's own reading. It's recorded as read by an AI assistant in the traceability. Requirements the templates don't build are reported, never generated.
- **There's no deploy tool.** The assistant stops at the pull request. Deployment goes through `deploy.yml` and its approval gate, or a person deploys dev / test from the app.
- **Files stay in the repository.** HLDs are read from paths inside it, and nothing outside it is opened.
- **Each run keeps one journal.** Everything the assistant does is journalled in the same `docs/deployments/<env>/<run>/` folder as a run in the app.

The server runs on your computer with your own sign-ins (stdio). That's enough for Claude Cowork on the desktop, Claude Code and VS Code. Microsoft's Copilot Cowork (Microsoft 365) needs MCP servers hosted over HTTPS with sign-in. That's the next step, and it hasn't been built: the same server can serve HTTP, but it needs hosting in Azure, per-user sessions and OAuth.

## Screenshots

### Start: what needs attention

A new design shows what's missing. Each item links to the tab where it's fixed, and export stays blocked until the list is empty.

![What needs attention: missing owner, cost centre, subscription IDs and SSH key](../docs/images/designer-attention.png)

### Firewall appliance

The **Firewall** tab picks what inspects all spoke, east-west and Internet traffic in the hub. Each choice is a dropdown. Options that don't apply are hidden: for example, pfSense offers no active/standby mode because CARP needs multicast, which Azure doesn't carry.

Under the dropdowns, *What you get* summarises the result for the current choice: Marketplace image, routing (UDR next hop), NIC layout, management access and probe port, where the admin password is kept (generated into the connectivity Key Vault by `scripts/pre-deploy.sh`), licensing and vendor notes. The diagram, cost estimate, compliance controls (SEC-18 inspecting firewall, REL-13 no single point of failure) and pre-flight follow the choice. In active/standby the diagram shows the floating trust VIP instead of the load balancer.

![Firewall tab with FortiGate active/standby selected](../docs/images/designer-firewall.png)

### Export and pipeline

Export writes `environments/<env>.bicepparam`, with the commands to deploy it from a workstation, the `scripts/bootstrap.sh` command for the pipeline (prefilled with the subscriptions your spokes use) and the repository variables it sets. Further down: the downloads and a live preview of the parameter file.

![Export tab: write environments/production.bicepparam, workstation commands and the bootstrap command](../docs/images/designer-export.png)

## How the guardrails work

`lzdesigner/compliance.py` holds a catalogue of controls. Each one maps a technical measure to:

- **WAF**: Well-Architected recommendation IDs (e.g. `SE:06`, `RE:09`, `OE:07`)
- **NIS2**: Directive (EU) 2022/2555, Art. 21(2)(a)–(j) and Art. 23
- **DORA**: Regulation (EU) 2022/2554, e.g. Art. 9 (protection), 10 (detection), 11 (response & recovery), 12 (backup), 17 (incident management)

There are two kinds of control:

- **Built-in** controls are always enforced by the Bicep templates (e.g. NSGs everywhere, Trusted Launch, tier-0 subscription, immutable backups). They're listed as evidence.
- **Setting** controls depend on a choice. If an enabled framework *requires* one, it is applied automatically and locked (🔒, with the article shown). If the framework only *recommends* it, it's shown as advisory. If it needs a value only you can give (e.g. alert recipients), it blocks export until you provide it.

Examples: DORA locks geo-redundant backups with Cross Region Restore (Art. 12(3)) and 365-day log retention. NIS2 and DORA both require alert recipients (NIS2 Art. 23 early warning, DORA Art. 17).

> This maps technical controls in the landing zone to framework requirements. It is not legal advice. NIS2 and DORA also require organisational measures (governance, incident reporting, third-party risk, resilience testing, training) that sit outside infrastructure code.

## Structure

| Path | Purpose |
|---|---|
| `app.py` | Entry point: the `Designer` page (state, layout, refresh) combined from the panels below |
| `views/tabs.py` | The option tabs: basics, network (DNS, spokes, addresses), firewall, resilience, identity, security, operations |
| `views/overview.py` | Cost, live diagram, status, compliance and the Export tab |
| `views/azure_panel.py` | Azure sign-in, account and pre-flight checks |
| `views/brownfield_panel.py` | Import from Azure, changes against Azure, VNet inventory |
| `views/hld_panel.py` | Import HLD dialog and traceability |
| `views/deploy_panel.py` | Write, plan, deploy, pull request, as-built document |
| `views/wizard.py` | Start wizard: task list, step bar, open a saved design |
| `views/common.py` | Constants and helpers shared by the panels |
| `lzdesigner/journeys.py` | The start wizard's tasks: their steps and how progress is judged (no UI, unit-tested) |
| `lzdesigner/model.py` | Configuration model (snake_case, compatible with the Terraform designer's project files); address planning and presets |
| `lzdesigner/catalog.py` | Zone-capable regions, sizes, images, presets |
| `lzdesigner/validation.py` | Input validation (incl. SSH key decoding, CIDR overlap) |
| `lzdesigner/compliance.py` | WAF / NIS2 / DORA controls, scoring, enforcement, report |
| `lzdesigner/diagram.py` | Live SVG + editable draw.io export |
| `lzdesigner/bicepparam.py` | `.bicepparam` renderer: maps each field to its `main.bicep` parameter |
| `lzdesigner/pricing.py` | Cost estimate: bundled baseline + live Azure Retail Prices |
| `lzdesigner/azure.py` | Optional sign-in (CLI / browser / device code) and read-only pre-flight checks |
| `lzdesigner/brownfield.py` | Import from a deployment, change risk against Azure, VNet inventory, free address space |
| `lzdesigner/hld.py` | HLD import: reads Word, PDF, Markdown and text, interprets the template layout, applies the decisions, traces them; generates the template |
| `lzdesigner/hld_ai.py` | Optional: free-form HLDs read by an AI model; shared instructions and schema, the provider list, and the Claude API provider |
| `lzdesigner/hld_copilot.py` | Optional: the GitHub Copilot provider (Copilot SDK, locked-down session, structured output) |
| `lzdesigner/journal.py` | Per-run deployment journal (`docs/deployments/<env>/<run>/journal.jsonl`) |
| `lzdesigner/deploy.py` | Plan (what-if) and deploy with `az`, propose a pull request, run the pipeline; CLI used by `deploy.yml` |
| `lzdesigner/asbuilt.py` | Design / as-built document (Markdown and Word) and its evidence bundle; CLI used by `deploy.yml` |
| `lzdesigner/demo.py` | Fictional tenant and simulated `az` / `git` / `gh` for demos and UI tests (`LZDESIGNER_DEMO=1`) |
| `lzdesigner/workbench.py` | The engine for AI assistants: one working design, its checks, the HLD reading, write / plan / pull request / document, under the designer's rules |
| `lzdesigner/mcp_server.py` | MCP server over the workbench (17 tools, read-only and open-world hints, no deploy tool) |
| `tools/hld_eval.py` | Measures Claude's HLD extraction against the template answer key (needs API access) |
| `tests/` | pytest suite: pre-flight against a fake tenant, brownfield import (round trip, change risks, inventory), pricing incl. a mocked Retail API, the bootstrap script in dry-run, HLD import (template, Word, PDF, and both AI providers with fake clients), plan and deploy against a fake `az`, the as-built document and its pipeline CLI, the start wizard's tasks, the assistant workbench and its MCP server, a smoke test that the page and its panels fit together, and `test_bicep_integration.py`, which builds the generated parameter files with `bicep build-params` and runs `landingZoneErrors()` from `lib/validation.bicep` on them |

## Tests

```bash
pip install -r gui/requirements-dev.txt
```

```bash
python -m pytest gui/tests -q
```

The integration and pipeline tests need the Bicep CLI on `PATH` (`az bicep install`, or the standalone binary). They're skipped otherwise. CI runs them on every PR.

## Adding a Bicep parameter

1. Add it to `main.bicep` (and to the validation in `lib/validation.bicep` if it has rules).
2. Add the field to `LandingZoneConfig` and to a section in `bicepparam.SECTIONS`. Brownfield import picks it up from there; add a risk to `brownfield.RISKS` if Azure can't change it in place.
3. Add a control on the relevant tab in `views/tabs.py`, and a matching check in `validation.py`.
4. If it's governed, add or extend a control in `compliance.py`.

`tests/test_bicepparam.py` fails if a `main.bicep` parameter isn't covered by the designer (or deliberately listed in `NOT_EXPOSED`), and `tests/test_brownfield.py` if the import doesn't handle it.
