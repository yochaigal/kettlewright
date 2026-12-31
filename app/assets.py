from __future__ import annotations

import os
import sys

from flask_assets import Bundle, Environment
from typing import TYPE_CHECKING

from app.static_cache import static_url

if TYPE_CHECKING:
    from flask import Flask
    from flask_assets import Environment as AssetsEnvironment

STYLESHEETS = {'scss_all': 'dist/css/style.css', 'board_modals': 'dist/css/board-modals.css'}


def make_output_dirs(directory: str, outputs: list[str]) -> None:
    """The folders the bundles are written to, made up front. webassets makes a missing one without
    exist_ok: apps started side by side (pytest's workers on a fresh checkout) race to make it, and the losers
    fail with FileExistsError. Once it exists, webassets doesn't try."""
    for output in outputs:
        os.makedirs(os.path.dirname(os.path.join(directory, output)), exist_ok=True)


def compile_static_assets(app: Flask) -> AssetsEnvironment:
    assets = Environment(app)
    # In debug, a page whose stylesheet's SCSS changed rebuilds it. In production the bundles are built once,
    # below, instead of checking every SCSS file's date on every page.
    assets.auto_build = bool(app.config['DEBUG'])
    assets.debug = app.config['DEBUG']

    # Ensure cache is always enabled, but set to False in debug mode
    assets.cache = True
    assets.manifest = 'file'  # Use file-based manifest

    if app.config['DEBUG']:
        assets.cache = False
        assets.manifest = False  # Disable manifest in debug mode
    else:
        # webassets makes its cache folder without exist_ok; apps built side by side (test workers, a fresh
        # checkout) can race to make it. Making it here first is safe for all of them.
        cache_dir = app.config.get('ASSETS_CACHE_DIR') or os.path.join(app.static_folder or '', '.webassets-cache')
        os.makedirs(cache_dir, exist_ok=True)
        if app.config.get('ASSETS_CACHE_DIR'):
            assets.cache = cache_dir

    scss = Bundle(
        'src/scss/magic.css/normalize.css',
        'src/scss/magic.css/magick.css',
        'src/scss/main.scss',
        'src/scss/modals.scss',
        'src/scss/components.scss',
        'src/scss/inventory.scss',
        'src/scss/create.scss',
        'src/scss/character.scss',
        'src/scss/characters-parties.scss',
        'src/scss/party.scss',
        'src/scss/tools.scss',
        'src/scss/cards.scss',
        'src/scss/adventures.scss',
        'src/scss/sheet-clean.scss',  # The character sheet's cleaner look.
        'src/scss/party-page.scss',  # Last: the party page's layout.
        filters='libsass',
        # SCSS must be compiled even when Flask debug mode is enabled.
        debug=False,
        output=STYLESHEETS['scss_all'],
        depends=('**/*.scss'),
    )

    assets.register('scss_all', scss)
    # Share the site's modal layout without applying its global typography/reset
    # to the standalone Excalidraw editor.
    board_modals = Bundle(
        'src/scss/board-modals.scss',
        filters='libsass',
        debug=False,
        output=STYLESHEETS['board_modals'],
        depends=('**/*.scss'),
    )
    assets.register('board_modals', board_modals)
    make_output_dirs(assets.directory, [scss.output, board_modals.output])

    if app.config['DEBUG']:
        print('Compiling static assets in debug mode', file=sys.stderr)
        try:
            scss.build(force=True)
            print('Assets compiled successfully', file=sys.stderr)
        except Exception as e:
            print(f'Error compiling assets: {e}', file=sys.stderr)
    else:
        scss.build()
        board_modals.build()

    @app.template_global()
    def stylesheet(name: str) -> str:
        """A bundle's address, with its version. In debug, asking for it builds it again if its SCSS changed."""
        return assets[name].urls()[0] if app.debug else static_url(STYLESHEETS[name])

    return assets
