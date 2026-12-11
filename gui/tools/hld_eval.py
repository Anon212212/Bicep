"""Measure AI extraction against a known answer.

Each case pairs a free-form HLD with the same design in the template layout.
The template import is exact, so it is the answer key: the script reads the
free-form document with Claude and reports, per case, which decisions match,
which are wrong, which are missing, which Claude added, and how many gaps it
found.

    python gui/tools/hld_eval.py                  # the bundled Fabrikam case
    python gui/tools/hld_eval.py PROSE TEMPLATE   # your own pair

It calls the Claude API (one request per case, billed to your account) and
needs `ant auth login` or ANTHROPIC_API_KEY. It isn't part of the test suite.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gui"))

from lzdesigner import hld, hld_ai  # noqa: E402

CASES = [(ROOT / "docs/examples/hld-fabrikam-prose.md", ROOT / "docs/examples/hld-fabrikam.md")]


def compare(got: hld.HldExtraction, want: hld.HldExtraction) -> dict:
    g = {d.param: d.value for d in got.decisions}
    w = {d.param: d.value for d in want.decisions}
    same = [p for p in w if p in g and hld._same(w[p], g[p]) and hld._same(g[p], w[p])]
    wrong = [p for p in w if p in g and p not in same]
    missing = [p for p in w if p not in g]
    extra = [p for p in g if p not in w]
    return {"decisions": len(w), "correct": len(same), "wrong": {p: [w[p], g[p]] for p in wrong},
            "missing": missing, "extra": {p: g[p] for p in extra},
            "gaps": [len(got.gaps), len(want.gaps)], "conflicts": len(got.conflicts),
            "recall": round(len(same) / max(len(w), 1), 3)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pair", nargs="*", help="PROSE TEMPLATE")
    a = ap.parse_args()
    cases = [tuple(Path(p) for p in a.pair)] if len(a.pair) == 2 else CASES
    ok, why = hld_ai.available()
    if not ok:
        print(why, file=sys.stderr)
        return 2
    results = {}
    for prose, template in cases:
        want = hld.import_document(template.name, template.read_bytes())
        got = hld_ai.extract(prose.name, prose.read_bytes())
        results[prose.name] = compare(got, want)
    print(json.dumps(results, indent=2, default=str))
    return 0 if all(r["recall"] >= 0.9 and not r["wrong"] for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
