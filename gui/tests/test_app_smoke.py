"""The designer's page imports, and every panel's self.<name> exists on Designer.

The page is split into one mixin per panel (views/). Nothing else in the suite
imports the UI, so this catches a broken import or a method that moved panel and
lost a caller, without starting a browser.
"""

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

pytest.importorskip("nicegui")

GUI = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def designer():
    spec = importlib.util.spec_from_file_location("lz_app", GUI / "app.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["lz_app"] = module
    spec.loader.exec_module(module)
    return module.Designer


def attributes_used(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    return {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self"
            and isinstance(n.ctx, ast.Load)}


def attributes_set(paths) -> set[str]:
    names = set()
    for path in paths:
        for n in ast.walk(ast.parse(path.read_text())):
            targets = []
            if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            elif isinstance(n, (ast.With, ast.AsyncWith)):
                targets = [i.optional_vars for i in n.items if i.optional_vars is not None]
            for t in targets:
                for sub in ast.walk(t):
                    if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and sub.value.id == "self":
                        names.add(sub.attr)
    return names


def test_every_panel_is_part_of_the_designer(designer):
    mixins = {c.__name__ for c in designer.__mro__}
    for path in (GUI / "views").glob("*.py"):
        for node in ast.parse(path.read_text()).body:
            if isinstance(node, ast.ClassDef):
                assert node.name in mixins, f"{path.name}: {node.name} isn't combined into Designer"


def test_every_self_attribute_exists(designer):
    files = [GUI / "app.py", *sorted((GUI / "views").glob("*.py"))]
    assigned = attributes_set(files)
    for path in files:
        missing = sorted(a for a in attributes_used(path) if not hasattr(designer, a) and a not in assigned)
        assert not missing, f"{path.name} uses self.{', self.'.join(missing)}, which nothing defines"


def test_panels_do_not_define_the_same_method_twice():
    seen: dict[str, str] = {}
    for path in [GUI / "app.py", *sorted((GUI / "views").glob("*.py"))]:
        for cls in (n for n in ast.parse(path.read_text()).body if isinstance(n, ast.ClassDef)):
            for fn in cls.body:
                if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    assert fn.name not in seen, f"{fn.name} is in both {seen[fn.name]} and {path.name}"
                    seen[fn.name] = path.name
