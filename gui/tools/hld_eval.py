"""Measure AI extraction against a known answer.

Each case pairs a free-form HLD with the same design in the template layout.
The template import is exact, so it is the answer key: the script reads the
free-form document with an AI provider (Claude or GitHub Copilot) and reports, per case, which decisions match,
which are wrong, which are missing, which the model added, and how many gaps it
found.

    python gui/tools/hld_eval.py                          # the bundled Fabrikam case, Claude
    python gui/tools/hld_eval.py --provider copilot       # the same with GitHub Copilot
    python gui/tools/hld_eval.py PROSE TEMPLATE           # your own pair

It makes one request per case, billed to your Claude account or counted against
your Copilot plan, and needs that provider's sign-in. It isn't part of the test
suite.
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
    ap.add_argument("--provider", default="claude", choices=[p.key for p in hld_ai.providers()])
    a = ap.parse_args()
    cases = [tuple(Path(p) for p in a.pair)] if len(a.pair) == 2 else CASES
    provider = hld_ai.provider(a.provider)
    ok, why = provider.available()
    if not ok:
        print(why, file=sys.stderr)
        return 2
    results = {}
    for prose, template in cases:
        want = hld.import_document(template.name, template.read_bytes())
        got = provider.extract(prose.name, prose.read_bytes())
        results[prose.name] = compare(got, want)
    print(json.dumps(results, indent=2, default=str))
    return 0 if all(r["recall"] >= 0.9 and not r["wrong"] for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
