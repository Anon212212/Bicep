"""The start wizard's tasks: what the user is doing, and the steps that get it done.

The designer does several jobs: design a new landing zone, start from an HLD,
change a deployed one, reopen a saved design, document a deployment. Each task
is a list of steps. A step says where it happens (a tab, a dialog or an action)
and when it's done, judged from a State snapshot the app builds. This module
holds no UI, so the tasks and their progress are unit-tested.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass
class State:
    """What the designer knows right now, for judging progress."""
    issues: int = 0                      # input issues (validation)
    unmet: int = 0                       # required compliance controls not met
    hld: bool = False                    # the design came from an HLD
    signed_in: bool = False              # Azure sign-in
    baseline: bool = False               # a deployed landing zone was imported
    red_changes: int = 0                 # changes against Azure that replace resources or are rejected
    loaded: bool = False                 # a saved design (project file or parameter file) was opened
    written: bool = False                # environments/<env>.bicepparam is this design
    planned: bool = False                # a what-if of this design succeeded
    deployed: bool = False               # a deployment (or pipeline run) succeeded
    proposed: bool = False               # a pull request was opened
    documented: bool = False             # the design / as-built document was written
    visited: set[str] = field(default_factory=set)   # tabs the user has opened

    @property
    def ready(self) -> bool:
        return self.issues == 0 and self.unmet == 0


@dataclass(frozen=True)
class Step:
    key: str
    label: str
    hint: str
    target: str                          # "tab:<name>" or "do:<action>" (the app maps actions to dialogs)
    done: Callable[[State], bool]
    optional: bool = False


@dataclass(frozen=True)
class Journey:
    key: str
    title: str
    summary: str
    icon: str
    steps: tuple[Step, ...]

    def progress(self, state: State) -> list[bool]:
        return [s.done(state) for s in self.steps]

    def current(self, state: State) -> int:
        """The first required step not done yet (the last step when all are)."""
        for i, s in enumerate(self.steps):
            if not s.optional and not s.done(state):
                return i
        return len(self.steps) - 1

    def complete(self, state: State) -> bool:
        return all(s.done(state) for s in self.steps if not s.optional)


def _tab(name: str, label: str, hint: str, done: Callable[[State], bool] | None = None,
         optional: bool = False) -> Step:
    return Step(name.lower(), label, hint, f"tab:{name}", done or (lambda s, n=name: n in s.visited), optional)


FIX = Step("fix", "Fix what's left", "Clear the input issues and required controls in “What needs attention”.",
           "do:attention", lambda s: s.ready)
WRITE = Step("write", "Write", "Write environments/<env>.bicepparam and its .design.json (Export tab).",
             "do:write", lambda s: s.written or s.planned or s.deployed)
PLAN = Step("plan", "Plan", "Preview the changes with a what-if, or open a pull request for the pipeline.",
            "do:plan", lambda s: s.planned or s.proposed or s.deployed)
DEPLOY = Step("deploy", "Deploy", "Deploy from the designer (dev / test) or run the pipeline (production).",
              "do:deploy", lambda s: s.deployed)
DOCUMENT = Step("document", "Document", "Write the as-built document (the design document before a deployment).",
                "do:document", lambda s: s.documented)
DELIVER = (WRITE, PLAN, DEPLOY, DOCUMENT)

JOURNEYS: tuple[Journey, ...] = (
    Journey("design", "Design a new landing zone",
            "Choose the options tab by tab: network, firewall, resilience, identity, security, operations and "
            "compliance. Then write, plan, deploy and document it.",
            "architecture", (
                # Basics is the tab the designer opens on: it's done once the user moves on to another tab.
                _tab("Basics", "Basics", "Organisation prefix, environment, owner, region and subscriptions.",
                     lambda s: bool(s.visited)),
                _tab("Network", "Network", "Address plan, spokes and their NSG rules, egress and DNS."),
                _tab("Firewall", "Firewall", "Hub firewall vendor, HA mode, licence and size."),
                _tab("Resilience", "Resilience", "Zones, sizes and delete locks: Standard, High or Maximum."),
                _tab("Identity", "Identity", "Identity regions, domain controllers and backup."),
                _tab("Security", "Security", "SSH key, Bastion, encryption at host, DDoS."),
                _tab("Operations", "Operations", "Alerts, log retention, flow logs and budget."),
                _tab("Compliance", "Compliance", "Switch on NIS2 / DORA and check every control.",
                     lambda s: "Compliance" in s.visited and s.ready),
                *DELIVER)),
    Journey("hld", "Start from a high-level design",
            "Import an HLD (Word, PDF or Markdown), review what it says, fill in what it leaves open, then "
            "write, plan, deploy and document it, traced back to the HLD.",
            "article", (
                Step("import", "Import HLD", "Upload the HLD, review each decision with its quote, and apply.",
                     "do:hld", lambda s: s.hld),
                Step("trace", "Review", "Check traceability and the open requirements the templates don't build.",
                     "tab:Export", lambda s: s.hld and "Export" in s.visited),
                FIX, *DELIVER)),
    Journey("brownfield", "Change a deployed landing zone",
            "Sign in to Azure, import the landing zone from its deployment history, make your changes and see "
            "what they would do to it before you deploy.",
            "published_with_changes", (
                Step("signin", "Sign in", "Sign in to Azure (read-only).", "do:signin", lambda s: s.signed_in),
                Step("import", "Import from Azure", "Load the design from a deployment of main.bicep.",
                     "do:import", lambda s: s.baseline),
                _tab("Basics", "Make changes", "Change what you need on any tab.",
                     lambda s: s.baseline and bool(s.visited - {"Export"})),
                Step("review", "Review changes", "Changes against Azure: undo or plan anything marked red.",
                     "tab:Export", lambda s: s.baseline and "Export" in s.visited and s.red_changes == 0),
                FIX, *DELIVER)),
    Journey("open", "Open a saved design",
            "Reopen a project file (landingzone.json) or a parameter file in environments/, then carry on: "
            "change it, write, plan, deploy and document.",
            "folder_open", (
                Step("open", "Open", "Choose a parameter file in environments/ or upload landingzone.json.",
                     "do:open", lambda s: s.loaded),
                FIX, *DELIVER)),
    Journey("document", "Document a deployment",
            "Write the design or as-built document for an environment in this repository, with the diagram, "
            "compliance report and traceability to its HLD.",
            "description", (
                Step("open", "Choose the environment", "Pick its parameter file in environments/.",
                     "do:open", lambda s: s.loaded),
                Step("plan", "Plan (optional)", "Add the current change plan (what-if) to the document.",
                     "do:plan", lambda s: s.planned, optional=True),
                DOCUMENT)),
)

BY_KEY = {j.key: j for j in JOURNEYS}
