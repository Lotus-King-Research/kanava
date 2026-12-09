import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def is_private(name):
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def test_backend_imports_use_public_names():
    # Ruff's SLF001 checks attribute access. Direct imports need a separate check.
    private = []
    for package in ("kanava", "scripts"):
        for path in sorted((ROOT / package).rglob("*.py")):
            relative = path.relative_to(ROOT)
            if relative.parts[:2] == ("kanava", "vendor"):
                continue
            for node in ast.walk(ast.parse(path.read_bytes(), filename=str(relative))):
                if not isinstance(node, ast.ImportFrom):
                    continue
                if not node.level and (node.module or "").split(".")[0] not in {"kanava", "scripts"}:
                    continue
                for alias in node.names:
                    if is_private(alias.name):
                        private.append(f"{relative}:{node.lineno} imports {alias.name}")
    assert not private, "\n".join(private)


def test_docx_private_access_stays_on_word_xml_objects():
    renderer = ROOT / "kanava" / "publication_docx.py"
    tree = ast.parse(renderer.read_bytes())
    word_xml = {"table._blob", "run._r", "paragraph._p", "p._p", "picture._inline"}
    private = {
        ast.unparse(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and is_private(node.attr)
    }
    assert private <= word_xml, sorted(private - word_xml)
