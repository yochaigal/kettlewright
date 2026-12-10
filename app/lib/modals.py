"""The close button every modal has: × in its top-right corner, styled by .modal-card-close (modals.scss).

{{ modal_close() }}                    closes its <dialog>, or a modal in #modal-anchor (main.js kwCloseModal)
{{ modal_close(alpine='hide()') }}     an Alpine modal's own way of closing
{{ modal_close(id='close-tokens') }}   with an id, for a script that listens to it
"""

from __future__ import annotations

from flask_babel import gettext
from markupsafe import Markup, escape


def modal_close(alpine: str | None = None, id: str | None = None, onclick: str | None = 'kwCloseModal(this)') -> Markup:
    label = escape(gettext('Close'))
    action = f'@click="{escape(alpine)}"' if alpine else (f'onclick="{escape(onclick)}"' if onclick else '')
    ident = f' id="{escape(id)}"' if id else ''
    return Markup(
        f'<button type="button" class="modal-card-close"{ident} {action} aria-label="{label}" '
        f'title="{label}">×</button>'
    )
