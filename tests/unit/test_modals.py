"""Every modal closes the same way: a × in its top-right corner (modal_close(), .modal-card-close)."""

import re
from pathlib import Path

ROOTS = [Path('app/templates'), Path('system'), Path('kettlewright/templates')]
# Old pages' modals, only included by app/obsolete (which no route renders).
LEGACY = {'app/templates/main/inventory.html', 'app/templates/main/edit_portrait_modal.html'}


def live_templates():
    for root in ROOTS:
        for path in root.rglob('*.html'):
            if 'obsolete' not in path.parts and str(path) not in LEGACY:
                yield path


def test_every_dialog_and_modal_card_has_the_close_button():
    missing = []
    for path in live_templates():
        text = path.read_text()
        for match in re.finditer(r'<dialog\b[^>]*>', text):
            body = text[match.end() : text.find('</dialog>', match.end())]
            if 'modal_close(' not in body and 'modal-card-close' not in body:
                missing.append(f'{path}: {match.group(0)[:60]}')
        for match in re.finditer(r'<header class="modal-card-head[^"]*">', text):
            head = text[match.end() : text.find('</header>', match.end())]
            if 'modal_close(' not in head and 'modal-card-close' not in head:
                missing.append(f'{path}: modal-card-head')
    assert missing == []


def test_the_close_button_is_labelled_and_closes(app_with_babel):
    from app.lib.modals import modal_close

    with app_with_babel.test_request_context():
        button = str(modal_close())
        assert 'class="modal-card-close"' in button and 'aria-label="Close"' in button and 'title="Close"' in button
        assert 'onclick="kwCloseModal(this)"' in button and button.endswith('>×</button>')
        assert '@click="hide()"' in str(modal_close(alpine='hide()')) and 'onclick' not in str(
            modal_close(alpine='hide()')
        )
        scripted = str(modal_close(id='close-tokens', onclick=None))
        assert 'id="close-tokens"' in scripted and 'onclick' not in scripted


def test_closing_from_scripts_and_the_keyboard():
    """main.js closes a <dialog>, or an HTMX modal through its Cancel; Escape and the backdrop do the same."""
    script = Path('app/static/src/js/main.js').read_text()
    assert 'function kwCloseModal(from)' in script and '.inventory-modal-cancel-button, [data-modal-cancel]' in script
    assert len(re.findall(r'\},\s*true,?\s*\);', script)) >= 2  # Captured, before the inventory's own handlers.
