"""The site's stylesheets, compiled from their SCSS (static/src/scss) to static/dist/css.

They are compiled again when a source has changed: in debug by the page that asks for one, otherwise when the app
starts. The Docker image comes with them (Dockerfile), so a server never loads the compiler."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from app.lib.files import write_whole
from app.static_cache import static_url

if TYPE_CHECKING:
    from flask import Flask

SCSS = 'src/scss'
# Each stylesheet and what it is made of, in order.
STYLESHEETS = {
    'scss_all': (
        'dist/css/style.css',
        (
            'magic.css/normalize.css',
            'magic.css/magick.css',
            'main.scss',
            'modals.scss',
            'components.scss',
            'inventory.scss',
            'create.scss',
            'character.scss',
            'characters-parties.scss',
            'party.scss',
            'tools.scss',
            'cards.scss',
            'adventures.scss',
            'sheet-clean.scss',  # The character sheet's cleaner look.
            'party-page.scss',  # Last: the party page's layout.
        ),
    ),
    # The site's modal layout for the whiteboard's page, without the global typography and reset.
    'board_modals': ('dist/css/board-modals.css', ('board-modals.scss',)),
}


def compile_stylesheets(static: Path, readable: bool = False) -> bool:
    """Compile them, unless no source has changed since they were. A stylesheet has the date of the newest source it
    was compiled with, this file among them: another date means that one was added, changed or taken out."""
    sources = (path for path in (static / SCSS).rglob('*') if path.is_file())
    newest = max(path.stat().st_mtime_ns for path in (Path(__file__), *sources))
    outputs = [static / output for output, _ in STYLESHEETS.values()]
    if all(output.is_file() and output.stat().st_mtime_ns == newest for output in outputs):
        return False

    import sass

    for output, (_, files) in zip(outputs, STYLESHEETS.values(), strict=True):
        parts = (
            sass.compile(filename=str(static / SCSS / name), output_style='nested' if readable else 'compressed')
            for name in files
        )
        # libsass marks each part that isn't plain ASCII with a BOM, which only a file's beginning can have.
        write_whole(output, '\n'.join(part.removeprefix('\ufeff') for part in parts).encode())
        os.utime(output, ns=(newest, newest))
    return True


def init_stylesheets(app: Flask) -> None:
    static = Path(str(app.static_folder))
    if not app.debug:
        compile_stylesheets(static)

    @app.template_global()
    def stylesheet(name: str) -> str:
        """A stylesheet's address, with its version."""
        if app.debug:
            compile_stylesheets(static, readable=True)
        return static_url(STYLESHEETS[name][0])
