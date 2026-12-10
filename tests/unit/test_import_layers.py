"""Import layers: shared code (app/lib, the game systems, the kettlewright engine) never imports a route module
(app.main, app.blueprints.*), and nothing uses star imports. Route modules import helpers, not the reverse."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROUTES = ('app.main', 'app.blueprints')


def modules(*folders):
    for folder in folders:
        yield from (p for p in (ROOT / folder).rglob('*.py') if 'obsolete' not in p.parts)


def imported(path):
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module, [alias.name for alias in node.names]
        elif isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, []
        elif (  # importlib.import_module('app.blueprints.party') counts too.
            isinstance(node, ast.Call)
            and getattr(node.func, 'attr', getattr(node.func, 'id', None)) == 'import_module'
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            yield node.args[0].value, []


def test_shared_code_never_imports_route_modules():
    offenders = [
        f'{path.relative_to(ROOT)}: {module}'
        for path in modules('app/lib', 'system', 'kettlewright')
        for module, _ in imported(path)
        if module.startswith(ROUTES)
    ]
    assert offenders == []


def test_no_star_imports():
    offenders = [
        str(path.relative_to(ROOT))
        for path in modules('app', 'system', 'kettlewright', 'tests', 'scripts')
        for _, names in imported(path)
        if '*' in names
    ]
    assert offenders == []
