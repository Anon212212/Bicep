"""The start wizard's tasks: steps, progress and the current step."""

import pytest

from lzdesigner.journeys import BY_KEY, JOURNEYS, State

TABS = {"Basics", "Network", "Firewall", "Resilience", "Identity", "Security", "Operations",
        "Compliance", "Export"}
ACTIONS = {"attention", "write", "plan", "deploy", "document", "hld", "signin", "import", "open"}


def labels(journey):
    return [s.label for s in journey.steps]


def test_five_tasks_with_unique_keys():
    assert [j.key for j in JOURNEYS] == ["design", "hld", "brownfield", "open", "document"]
    assert set(BY_KEY) == {j.key for j in JOURNEYS}


@pytest.mark.parametrize("journey", JOURNEYS, ids=lambda j: j.key)
def test_every_target_is_a_known_tab_or_action(journey):
    for step in journey.steps:
        kind, _, name = step.target.partition(":")
        assert kind in ("tab", "do"), step.target
        assert name in (TABS if kind == "tab" else ACTIONS), step.target
        assert step.hint and step.label


@pytest.mark.parametrize("journey", JOURNEYS, ids=lambda j: j.key)
def test_nothing_done_starts_at_the_first_step(journey):
    s = State(issues=1)
    assert journey.current(s) == 0
    assert not journey.complete(s)


def test_design_walks_the_tabs_then_delivers():
    j = BY_KEY["design"]
    assert labels(j)[-4:] == ["Write", "Plan", "Deploy", "Document"]
    s = State()
    assert labels(j)[j.current(s)] == "Basics"              # the tab the designer opens on
    s.visited.add("Network")                                # moving on completes it
    assert j.current(s) == 2                                # Firewall
    s.visited |= {"Firewall", "Resilience", "Identity", "Security", "Operations", "Compliance"}
    s.issues = 2
    assert labels(j)[j.current(s)] == "Compliance"          # compliance waits for a clean design
    s.issues = 0
    assert labels(j)[j.current(s)] == "Write"


def test_delivery_steps_count_later_progress():
    j = BY_KEY["open"]
    s = State(loaded=True, deployed=True)
    assert j.progress(s) == [True, True, True, True, True, False]
    assert labels(j)[j.current(s)] == "Document"
    s.documented = True
    assert j.complete(s)
    assert j.current(s) == len(j.steps) - 1


def test_a_pull_request_counts_as_planned():
    j = BY_KEY["open"]
    s = State(loaded=True, written=True, proposed=True)
    assert labels(j)[j.current(s)] == "Deploy"


def test_hld_review_needs_the_export_tab():
    j = BY_KEY["hld"]
    s = State(hld=True, issues=1)
    assert labels(j)[j.current(s)] == "Review"
    s.visited.add("Export")
    assert labels(j)[j.current(s)] == "Fix what's left"
    s.issues = 0
    assert labels(j)[j.current(s)] == "Write"


def test_brownfield_order_and_red_changes():
    j = BY_KEY["brownfield"]
    s = State()
    assert labels(j)[j.current(s)] == "Sign in"
    s.signed_in = True
    assert labels(j)[j.current(s)] == "Import from Azure"
    s.baseline = True
    s.visited.add("Export")                                 # the Export tab alone isn't a change
    assert labels(j)[j.current(s)] == "Make changes"
    s.visited.add("Network")
    s.red_changes = 1
    assert labels(j)[j.current(s)] == "Review changes"
    s.red_changes = 0
    assert labels(j)[j.current(s)] == "Write"


def test_document_skips_the_optional_plan():
    j = BY_KEY["document"]
    s = State(loaded=True)
    assert labels(j)[j.current(s)] == "Document"
    assert j.progress(s) == [True, False, False]
    s.documented = True
    assert j.complete(s)
