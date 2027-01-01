"""Every text the program asks to have translated has an Italian and a Polish entry."""

import ast
from pathlib import Path

import pytest

from localization_it import ITALIAN
from localization_pl import POLISH

ROOT = Path(__file__).resolve().parent.parent
NOT_SHIPPED = {"tests", "tools", "museai_cli_patch", "build", "dist", "venv", "env", "__pycache__"}


def literals(node: ast.AST) -> list[str]:
    """Every whole text this argument can be; empty when it is only known at run time."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return literals(node.body) + literals(node.orelse)
    if isinstance(node, ast.BoolOp):
        return [text for value in node.values for text in literals(value)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return [a + b for a in literals(node.left) for b in literals(node.right)]
    return []


def texts(source: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        name = getattr(node.func, "id", getattr(node.func, "attr", ""))
        if name not in ("tr", "menu_label"):
            continue
        for text in literals(node.args[0]):
            if name == "menu_label":
                text = text.partition("\t")[0]
            found.setdefault(text, node.lineno)
    return found


def shipped_texts() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in sorted(ROOT.rglob("*.py")):
        folders = path.relative_to(ROOT).parts[:-1]
        if any(part in NOT_SHIPPED or part.startswith(".") for part in folders):
            continue
        for text, line in texts(path.read_text(encoding="utf-8")).items():
            found.setdefault(text, f"{path.relative_to(ROOT)}:{line}")
    return found


def test_conditional_joined_and_menu_texts_are_all_read():
    source = (
        'tr("One" if x else "Many" + " more")\ntr(name or "Default")\n'
        'menu_label("&Open\\tCtrl+O")\ntr(value)\n'
    )
    assert set(texts(source)) == {"One", "Many more", "Default", "&Open"}


@pytest.mark.parametrize(
    "language, catalog", [("Italian", ITALIAN), ("Polish", POLISH)], ids=["Italian", "Polish"]
)
def test_every_translated_text_is_in_the_catalog(language, catalog):
    found = shipped_texts()
    assert len(found) > 1000, "the search for texts found almost nothing"
    missing = [
        f"{where}: {text!r}" for text, where in found.items() if text and text not in catalog
    ]
    assert not missing, f"Missing from the {language} catalog:\n" + "\n".join(missing)
