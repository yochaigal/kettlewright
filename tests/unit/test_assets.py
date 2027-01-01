"""The stylesheets are compiled when their SCSS has changed, and only then (app/assets.py)."""

import os
import shutil
import sys

import pytest
from flask import render_template_string

from app import assets
from app.assets import compile_stylesheets
from app.lib.files import write_whole


@pytest.fixture
def static(tmp_path):
    """A static folder with the site's SCSS, and nothing compiled."""
    shutil.copytree('app/static/src/scss', tmp_path / 'src/scss')
    return tmp_path


def test_a_server_whose_stylesheets_are_there_never_loads_the_compiler(static, monkeypatch):
    assert compile_stylesheets(static)
    made = {path.name: path.read_text() for path in (static / 'dist/css').iterdir()}
    assert set(made) == {'style.css', 'board-modals.css'}
    monkeypatch.setitem(sys.modules, 'sass', None)  # Importing it fails.
    assert not compile_stylesheets(static)
    (static / 'dist/css/board-modals.css').unlink()
    with pytest.raises(ImportError):
        compile_stylesheets(static)


def test_any_change_in_their_sources_compiles_them_again(static):
    compile_stylesheets(static)
    partial, added = static / 'src/scss/_tokens.scss', static / 'src/scss/cards.scss'
    partial.write_text(partial.read_text() + '\n// One more line.\n')
    assert compile_stylesheets(static) and not compile_stylesheets(static)
    added.write_text('.a-new-rule { color: red; }')
    assert compile_stylesheets(static)
    assert '.a-new-rule{color:red}' in (static / 'dist/css/style.css').read_text()
    (static / 'src/scss/not-used.scss').touch()
    assert compile_stylesheets(static)
    (static / 'src/scss/not-used.scss').unlink()
    assert compile_stylesheets(static) and not compile_stylesheets(static)


def test_every_part_keeps_its_first_rule(static):
    """libsass starts a part that isn't plain ASCII with a BOM: in the middle of a file it spoils the rule after it."""
    (static / 'src/scss/cards.scss').write_text('.first { content: "·"; }')
    compile_stylesheets(static)
    css = (static / 'dist/css/style.css').read_text()
    assert '\n.first{content:"·"}' in css and '\ufeff' not in css


def test_in_debug_a_page_compiles_what_changed(app, monkeypatch):
    asked = []
    monkeypatch.setattr(assets, 'compile_stylesheets', lambda static, readable=False: asked.append(readable))
    with app.test_request_context():
        render_template_string("{{ stylesheet('board_modals') }}")
        assert asked == []
        monkeypatch.setattr(app, 'debug', True)
        render_template_string("{{ stylesheet('board_modals') }}")
    assert asked == [True]


def test_a_file_is_replaced_whole_or_not_at_all(tmp_path, monkeypatch):
    path = tmp_path / 'a folder' / 'file.css'
    write_whole(path, b'one')
    with path.open('rb') as reading:
        write_whole(path, b'two')
        assert reading.read() == b'one' and path.read_bytes() == b'two'
    assert path.stat().st_mode & 0o777 == 0o644

    def full(*args):
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(os, 'chmod', full)
    with pytest.raises(OSError, match='No space'):
        write_whole(path, b'three')
    assert [(each.name, each.read_bytes()) for each in path.parent.iterdir()] == [('file.css', b'two')]
