"""Apps started side by side (pytest's workers on a fresh checkout) build the stylesheets at once: the output
folder must not be raced for (make_output_dirs, app/assets.py)."""

import pytest
import webassets.bundle
from webassets import Bundle, Environment

from app.assets import make_output_dirs


def _bundle(tmp_path):
    (tmp_path / 'a.css').write_text('a { color: red; }')
    env = Environment(directory=str(tmp_path), url='/static')
    env.cache = env.manifest = False  # The cache folder's race is the app's own (#625); this is the output's.
    bundle = Bundle('a.css', output='dist/css/out.css')
    env.register('out', bundle)
    return env, bundle


def another_worker_made_it(monkeypatch):
    """From now on makedirs loses the race: another worker made the folder between webassets' check and its call."""

    def makedirs(path, *args, **kwargs):
        raise FileExistsError(17, 'File exists', path)

    monkeypatch.setattr(webassets.bundle.os, 'makedirs', makedirs)


def test_without_the_folder_made_first_the_losing_worker_fails(tmp_path, monkeypatch):
    _env, bundle = _bundle(tmp_path)
    another_worker_made_it(monkeypatch)
    with pytest.raises(FileExistsError):
        bundle.build()


def test_with_the_folder_made_first_every_worker_builds(tmp_path, monkeypatch):
    env, bundle = _bundle(tmp_path)
    make_output_dirs(env.directory, [bundle.output])  # At start-up, before any build.
    another_worker_made_it(monkeypatch)
    bundle.build()
    assert 'color: red' in (tmp_path / 'dist/css/out.css').read_text()


def test_making_the_folders_again_is_harmless(tmp_path):
    make_output_dirs(str(tmp_path), ['dist/css/style.css', 'dist/css/board-modals.css'])
    make_output_dirs(str(tmp_path), ['dist/css/style.css'])
    assert (tmp_path / 'dist/css').is_dir()
